#!/usr/bin/env python3
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause-Clear

"""
preflight_check.py — Deploy skill preflight subcommand.

Verifies all prerequisites for qimsdk-deploy before any deploy run.
Prints a formatted [ OK ] / [WARN] / [FAIL] report and exits 0 if ready, 1 if not.

── How to invoke ────────────────────────────────────────────────────────────────

As the deploy skill's preflight subcommand (interactive):
  python preflight_check.py --mode A
  python preflight_check.py --mode B
  python preflight_check.py --mode C
  python preflight_check.py --mode M --artifact-path <imsdk-postproc-module-dir>

From the eval skill (before KPI 1 runs):
  python preflight_check.py --mode A

From any other skill or script:
  python preflight_check.py --mode <A|B|C|P|D|M>
  # exit code: 0 = ready, 1 = not ready

── Credentials (configs/.env) ───────────────────────────────────────────────────

All credentials are read from configs/.env in the repo root (gitignored).
The script loads this file automatically — no shell export needed.

Required for all modes:
  DEVICE_IP=<device-ip>
  DEVICE_USER=ubuntu
  DEVICE_PASSWORD=<password>
  HOST_KEY=SHA256:cKvXMnoKhO6g+fnn17WzmrpnfSSXW+MwzwFNiUu/gC4

If HOST_KEY is not set, preflight connects anyway and shows the actual fingerprint.

Mode B additional:
  SOURCE_ROOT=<path-to-qimsdk-source-tree>

Mode C additional:
  LINUX_WORKSTATION_HOST=<linux-workstation-hostname>
  LINUX_WORKSTATION_USER=<username>
  LINUX_WORKSTATION_KEY=~/.ssh/id_ed25519_workstation
  LINUX_WORKSTATION_BUILD_DIR=<path-to-build-dir>  (Yocto SDK env script must be at {BUILD_DIR}/qcom-sdk/environment-setup-*-qcom-linux and qimsdk must be at {BUILD_DIR}/qimsdk/)

Mode M additional (both optional):
  DEVICE_MODELS_DIR=/root/models    where the model file is pushed
  DEVICE_LABELS_DIR=/root/labels    where labels/settings are pushed
  DEVICE_USER must be root — QLI images ship without sudo, so no other account can
  write the qtimlpostprocess module directory. Mode M is also the one mode that does
  not require a Windows host: it cross-compiles locally on this Linux/WSL machine
  (see workspace_setup_m.py), so the Windows-host check is skipped for it.

── Behavior on failure ───────────────────────────────────────────────────────────

Print the exact error and the fix instruction. Stop. Do NOT attempt workarounds.
"""

import os
import re
import sys
import io
import json
import time
import socket
import shlex
import shutil
import hashlib
import pathlib
import tempfile
import argparse
import subprocess

# Force UTF-8 stdout on Windows (cp1252 default breaks box-drawing chars in output)
if sys.platform == 'win32':
    # Reconfigure in place rather than wrapping .buffer in a NEW TextIOWrapper —
    # the latter orphans the original stream, whose buffer is closed at interpreter
    # shutdown, raising 'I/O operation on closed file' / 'lost sys.stderr' (seen when
    # a test imports this module).
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding='utf-8', errors='replace')
        except (AttributeError, ValueError):
            pass


def _load_dotenv():
    """Load configs/.env into os.environ. Shell env takes precedence over .env.

    Search order for configs/.env:
      1. Walk up from CWD — user's working directory has priority
      2. Walk up from script file — fallback for in-repo/installed-skill runs
    The user's working directory always wins over the skill install location.
    """
    cwd = pathlib.Path.cwd()
    here = pathlib.Path(__file__).resolve().parent

    # Walk CWD first (user directory wins), then script location (in-repo fallback)
    for start in [cwd, here]:
        for candidate in [start] + list(start.parents):
            env_candidate = candidate / "configs" / ".env"
            if env_candidate.exists():
                env_file = env_candidate
                root = candidate
                break
        else:
            continue
        break
    else:
        return cwd  # no .env anywhere

    loaded = []
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip()
        if key and key not in os.environ:
            os.environ[key] = val
            loaded.append(key)
    if loaded:
        print(f"  [env]  Loaded from {env_file}: {', '.join(loaded)}", flush=True)
    return root

_REPO_ROOT = _load_dotenv()


# ── Colour helpers ────────────────────────────────────────────────────────────

GREEN  = '\033[92m'
RED    = '\033[91m'
YELLOW = '\033[93m'
RESET  = '\033[0m'
BOLD   = '\033[1m'

def ok(msg):   return f'{GREEN}[ OK ]{RESET}  {msg}'
def fail(msg): return f'{RED}[FAIL]{RESET}  {msg}'
def warn(msg): return f'{YELLOW}[WARN]{RESET}  {msg}'
def bold(msg): return f'{BOLD}{msg}{RESET}'
def indent(msg): return f'       {msg}'


# ── Python version ────────────────────────────────────────────────────────────

def check_host_platform():
    """Verify the host machine can run deploy. Deploy scripts use paramiko for
    all SSH/SCP, which is cross-platform, so Linux/macOS hosts are supported —
    they're just less exercised than Windows in practice."""
    if sys.platform != 'win32':
        return True, f'{sys.platform} host — supported via paramiko (less tested than Windows)'
    return True, 'Windows host confirmed'


def check_device_os(client, expected_distro=None, out=None):
    """
    Verify the device is Linux aarch64. Optionally assert a specific distro.
    expected_distro: 'ubuntu' | None (Mode A requires only Linux; Mode B requires Ubuntu)
    out: pre-fetched `uname -s && uname -m` output from a batched probe; when
         provided the uname round-trip is skipped. Returns (ok, message).
    """
    try:
        if out is None:
            _, stdout, _ = client.exec_command(_CMD_UNAME, timeout=10)
            out = stdout.read().decode('utf-8', errors='replace').strip()
        lines  = out.strip().splitlines()
        kernel = lines[0].strip() if len(lines) > 0 else ''
        arch   = lines[1].strip() if len(lines) > 1 else ''
    except Exception as e:
        return False, f'Could not run uname on device: {e}'

    if kernel != 'Linux':
        return False, f'Device kernel is {kernel!r} — expected Linux'
    if arch != 'aarch64':
        return False, f'Device arch is {arch!r} — expected aarch64'

    if expected_distro:
        try:
            _, stdout, _ = client.exec_command(
                "grep '^ID=' /etc/os-release 2>/dev/null | cut -d= -f2 | tr -d '\"'",
                timeout=10
            )
            distro_id = stdout.read().decode('utf-8', errors='replace').strip().lower()
        except Exception as e:
            return False, f'Could not read /etc/os-release: {e}'

        if distro_id != expected_distro.lower():
            return False, (
                f'Device OS is {distro_id!r} — expected {expected_distro!r} '
                f'(set DEPLOY_MODE={expected_distro} only when targeting a {expected_distro} device)'
            )
        return True, f'Device OS: Linux aarch64 ({distro_id})'

    return True, f'Device OS: Linux {arch}'


def check_python():
    major, minor = sys.version_info[:2]
    if major < 3 or (major == 3 and minor < 8):
        return False, f'Python {major}.{minor} found — Python 3.8+ required.'
    return True, f'Python {major}.{minor}'


# ── Python dependencies ───────────────────────────────────────────────────────

def install_requirements(requirements_path):
    """Auto-install Python deps. Returns (ok, message).

    Skips the pip call entirely if the required packages already import —
    avoids failing on Linux distros with an externally-managed Python
    environment (PEP 668, e.g. Ubuntu 23.04+), where pip refuses to install
    system-wide without --break-system-packages even for a package that's
    already present via apt. If a real install is needed, this still runs
    plain pip (no extra flags) first so a genuinely externally-managed
    environment surfaces its own actionable error rather than being silently
    overridden -- but if pip specifically refuses with
    'externally-managed-environment', self-heal by creating a dedicated venv
    (never --break-system-packages, consistent with every other qimsdk skill's
    install convention) and re-executing this script under that venv's
    interpreter, so the one-time PEP 668 failure doesn't require manual
    `python3 -m venv` intervention on every fresh host.
    """
    try:
        import paramiko  # noqa: F401
        import yaml  # noqa: F401
        return True, 'paramiko and pyyaml already importable — skipped pip install'
    except ImportError:
        pass

    if not requirements_path.exists():
        return False, (
            f'requirements.txt not found at {requirements_path}.'
        )
    result = subprocess.run(
        [sys.executable, '-m', 'pip', 'install', '-r', str(requirements_path),
         '--quiet', '--disable-pip-version-check'],
        capture_output=True, text=True, timeout=60
    )
    if result.returncode == 0:
        return True, f'paramiko installed from {requirements_path.name}'

    if 'externally-managed-environment' not in result.stderr:
        return False, (
            f'pip install failed:\n{result.stderr.strip()}'
        )

    if os.environ.get('_QIMSDK_DEPLOY_VENV_RETRY') == '1':
        return False, (
            'pip install still failing inside the dedicated venv:\n'
            f'{result.stderr.strip()}'
        )

    venv_dir = pathlib.Path.home() / '.cache' / 'qimsdk-deploy' / '.venv'
    venv_py = venv_dir / ('Scripts/python.exe' if sys.platform == 'win32' else 'bin/python3')
    if not venv_py.exists():
        venv_result = subprocess.run(
            [sys.executable, '-m', 'venv', str(venv_dir)],
            capture_output=True, text=True, timeout=60,
        )
        if venv_result.returncode != 0:
            return False, (
                f'externally-managed-environment: tried to self-heal with a venv at '
                f'{venv_dir} but venv creation failed:\n{venv_result.stderr.strip()}'
            )
    install_result = subprocess.run(
        [str(venv_py), '-m', 'pip', 'install', '-r', str(requirements_path),
         '--quiet', '--disable-pip-version-check'],
        capture_output=True, text=True, timeout=60,
    )
    if install_result.returncode != 0:
        return False, (
            f'externally-managed-environment: self-heal venv install failed:\n'
            f'{install_result.stderr.strip()}'
        )

    os.environ['_QIMSDK_DEPLOY_VENV_RETRY'] = '1'
    os.execv(str(venv_py), [str(venv_py)] + sys.argv)


def check_imports():
    """Verify paramiko is importable after install attempt."""
    missing = []
    for pkg in ['paramiko']:
        try:
            __import__(pkg)
        except ImportError:
            missing.append(pkg)
    if missing:
        return False, (
            f'Still missing after install: {", ".join(missing)}.'
        )
    return True, 'paramiko importable'


# ── PuTTY tools (Windows interactive use) ────────────────────────────────────

def check_putty():
    """Check plink and pscp are available. Returns dict: tool -> (found, path)."""
    results = {}
    for tool in ['plink', 'pscp']:
        found, path = shutil.which(tool) is not None, shutil.which(tool) or ''
        if not found:
            for win_path in [
                pathlib.Path(r'C:\Program Files\PuTTY') / f'{tool}.exe',
                pathlib.Path(r'C:\Program Files (x86)\PuTTY') / f'{tool}.exe',
            ]:
                if win_path.exists():
                    found, path = True, str(win_path)
                    break
        results[tool] = (found, path)
    return results


# ── Local filesystem checks ───────────────────────────────────────────────────

def check_local_artifact(artifact_path, mode):
    """
    Verify the local artifact folder exists and contains the required files.
    Mode B/C: needs main.c + CMakeLists.txt + README.md
    Mode A:   needs pipeline.sh + README.md
    Mode M:   needs ml-postprocess-<module>.cc + CMakeLists.txt (no README required —
              a post-process module artifact is a library, not a runnable app)
    """
    p = pathlib.Path(artifact_path)
    if not p.exists():
        return False, (
            f'Artifact path not found: {artifact_path}.'
        )
    if not p.is_dir():
        return False, (
            f'Artifact path is not a directory: {artifact_path}.'
        )

    if mode == 'C':
        required = ['main.c', 'CMakeLists.txt', 'README.md']
    elif mode == 'B':
        required = ['main.c', 'CMakeLists.txt', 'README.md']
    elif mode == 'D':
        required = ['main.cc', 'CMakeLists.txt', 'README.md']
    elif mode == 'M':
        # The library filename is the module's identity, so the source must be named
        # ml-postprocess-<module>.cc — workspace_setup_m.py gates on that.
        sources = sorted(p.glob('ml-postprocess-*.cc'))
        if not sources:
            return False, (
                f'Artifact folder {artifact_path} has no ml-postprocess-<module>.cc — '
                f'expected an imsdk-postproc-<module>/ artifact from '
                f'qimsdk-model-onboarding.'
            )
        if len(sources) > 1:
            return False, (
                f'Artifact folder {artifact_path} has more than one ml-postprocess-*.cc '
                f'({", ".join(s.name for s in sources)}) — one module per artifact.'
            )
        if not (p / 'CMakeLists.txt').exists():
            return False, f'Artifact folder {artifact_path} is missing: CMakeLists.txt.'
        return True, f'{artifact_path} — {sources[0].name}, CMakeLists.txt present'
    elif mode == 'P':
        # python-app-builder emits main.py; app.py accepted as legacy fallback.
        if not ((p / 'main.py').exists() or (p / 'app.py').exists()):
            return False, (
                f'Artifact folder {artifact_path} is missing an app entry point '
                f'(expected main.py or app.py).'
            )
        if not (p / 'README.md').exists():
            return False, f'Artifact folder {artifact_path} is missing: README.md.'
        app_file = 'main.py' if (p / 'main.py').exists() else 'app.py'
        return True, f'{artifact_path} — {app_file}, README.md present'
    else:
        required = ['pipeline.sh', 'README.md']

    missing = [f for f in required if not (p / f).exists()]
    if missing:
        return False, (
            f'Artifact folder {artifact_path} is missing: {", ".join(missing)}.'
        )
    return True, f'{artifact_path} — {", ".join(required)} present'


def check_local_output_dir(output_dir, repo_root=None):
    """
    Ensure local output directory exists and is writable.
    If output_dir is relative, it is resolved relative to repo_root (where configs/.env lives).
    Creates the directory if it does not exist yet (mkdir -p — this is expected first-run behavior).
    """
    p = pathlib.Path(output_dir)
    if not p.is_absolute() and repo_root:
        p = pathlib.Path(repo_root) / p
    p = p.resolve()
    try:
        p.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        return False, (
            f'Cannot create local output directory {p}: {e}.'
        )
    test_file = p / '.preflight_write_test'
    try:
        test_file.write_text('test', encoding='utf-8')
        test_file.unlink()
    except Exception as e:
        return False, (
            f'Local output directory {p} is not writable: {e}.'
        )
    return True, f'{p} — exists and writable'


def check_local_tmp_writable():
    """Mode C/D: verify the local staging dir for pulled binaries is writable —
    C:/tmp/ on Windows (pscp long-path workaround), /tmp/ elsewhere."""
    local_tmp = 'C:/tmp' if sys.platform == 'win32' else '/tmp'
    tmp = pathlib.Path(f'{local_tmp}/qimsdk_preflight_test')
    try:
        tmp.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text('test', encoding='utf-8')
        tmp.unlink()
        return True, f'{local_tmp}/ is writable'
    except Exception as e:
        return False, (
            f'{local_tmp}/ is not writable: {e}.'
        )


# ── Network / SSH ─────────────────────────────────────────────────────────────

def check_tcp(host, port=22, timeout=5):
    """Check TCP reachability. Returns (ok, message)."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, f'{host}:{port} reachable'
    except socket.timeout:
        return False, (
            f'TCP connection to {host}:{port} timed out after {timeout}s.'
        )
    except OSError as e:
        return False, (
            f'TCP connection to {host}:{port} failed: {e}.'
        )


def _fingerprint(pkey):
    """Return SHA256:<base64> fingerprint of a paramiko PKey object."""
    import hashlib, base64
    digest = hashlib.sha256(pkey.asbytes()).digest()
    return 'SHA256:' + base64.b64encode(digest).rstrip(b'=').decode()


def check_device_auth_method(device_key, device_password, mode):
    """
    Check that at least one auth method is configured for the device.
    Returns (ok, message, severity) where severity is 'ok', 'warn', or 'fail'.
    """
    key_path = pathlib.Path(device_key).expanduser() if device_key else None
    key_exists = bool(key_path and key_path.exists())
    has_password = bool(device_password)

    # Key path set but file missing
    if device_key and not key_exists:
        return False, (
            f'DEVICE_KEY file not found: {device_key}\n'
            '       Check the path in configs/.env or regenerate the key — see ssh-setup.md Step A'
        ), 'fail'

    if not key_exists and not has_password:
        return False, (
            'No device auth configured — set DEVICE_KEY or DEVICE_PASSWORD in configs/.env\n'
            '       See ssh-setup.md (in the same references/ folder)'
        ), 'fail'

    if key_path and key_path.exists() and sys.platform != 'win32':
        mode = key_path.stat().st_mode & 0o777
        if mode & 0o077:
            return False, (
                f'SSH key {key_path} has insecure permissions {oct(mode)} — '
                f'run: chmod 600 "{key_path}"'
            ), 'fail'

    if key_exists:
        msg = f'Key auth configured ({key_path.name})'
        if has_password:
            msg += ' — password kept as fallback'
        return True, msg, 'ok'

    # password only
    return True, (
        'Password auth configured — consider adding DEVICE_KEY for better security (ssh-setup.md)'
    ), 'warn'


def check_linux_workstation_auth_method(linux_workstation_key, linux_workstation_password):
    """
    Check that at least one auth method is configured for Linux workstation (Mode C only).
    """
    has_key = bool(linux_workstation_key and pathlib.Path(linux_workstation_key).expanduser().exists())
    has_password = bool(linux_workstation_password)

    if not has_key and not has_password:
        return False, (
            'No Linux workstation auth configured — set LINUX_WORKSTATION_KEY or LINUX_WORKSTATION_PASSWORD in configs/.env\n'
            '       See ssh-setup.md Step C (in the same references/ folder)'
        ), 'fail'

    if has_key:
        key_name = pathlib.Path(linux_workstation_key).expanduser().name
        msg = f'Key auth configured ({key_name})'
        if has_password:
            msg += ' — password kept as fallback'
        return True, msg, 'ok'

    return True, (
        'Password auth configured — consider adding LINUX_WORKSTATION_KEY for better security (ssh-setup.md)'
    ), 'warn'


def check_ssh_login(host, user, password, host_key, timeout=10, key_path=None):
    """
    SSH login check. Returns a fixed 5-tuple:
        (ok, message, device_info_lines, key_warn_or_None, client_or_None)

    On success the paramiko client is returned STILL OPEN so the caller can reuse
    it for the mode-specific device checks — this avoids a second full SSH
    handshake to the same device (the dominant preflight cost on password auth).
    The caller is responsible for closing it. On any failure the client slot is
    None.

    Tries key auth first if key_path provided, falls back to password.
    Connects with AutoAddPolicy, then compares the actual server fingerprint
    against the configured HOST_KEY. Surfaces a WARN if they don't match.
    Runs uname, os-release, and ls ~ to confirm filesystem access.
    """
    try:
        import paramiko
        import warnings
        warnings.filterwarnings('ignore', category=UserWarning, module='paramiko')
    except ImportError:
        return False, 'paramiko not available — run pip install again', [], None, None

    use_key = bool(key_path and pathlib.Path(key_path).expanduser().exists())

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

    try:
        client.connect(
            hostname=host, username=user,
            key_filename=str(pathlib.Path(key_path).expanduser()) if use_key else None,
            password=password if not use_key else None,
            timeout=timeout, allow_agent=False, look_for_keys=False,
        )
    except paramiko.AuthenticationException:
        auth_type = 'key' if use_key else 'password'
        fallback = (
            ' Try password: ensure DEVICE_PASSWORD is set.'
            if use_key else
            ' Try key auth: see ssh-setup.md.'
        )
        return False, f'SSH {auth_type} authentication failed for {user}@{host}.{fallback}', [], None, None
    except paramiko.SSHException as e:
        return False, (
            f'SSH error connecting to {host}: {e}.'
        ), [], None, None
    except Exception as e:
        return False, (
            f'SSH connection to {host} failed: {e}.'
        ), [], None, None

    # Verify host key fingerprint
    key_warn = None
    try:
        transport = client.get_transport()
        remote_key = transport.get_remote_server_key()
        actual_fp = _fingerprint(remote_key)
        configured_fp = (host_key or '').strip()
        if not configured_fp:
            # No HOST_KEY provided — tell user what the device's actual key is
            key_warn = (
                f'HOST_KEY not configured. Device presented: {actual_fp}\n'
                f'       Add to configs/.env:  HOST_KEY={actual_fp}'
            )
        elif actual_fp != configured_fp:
            key_warn = (
                f'Host key mismatch for {host}!\n'
                f'       Configured: {configured_fp}\n'
                f'       Actual:     {actual_fp}'
            )
    except Exception:
        pass

    info_lines = []
    try:
        _, stdout, _ = client.exec_command(
            'uname -a && echo "---OS---" && cat /etc/os-release 2>/dev/null | head -5 '
            '&& echo "---HOME LS---" && ls ~ 2>&1 | head -10',
            timeout=10
        )
        raw = stdout.read().decode('utf-8', errors='replace').strip()
        info_lines = raw.splitlines()
    except Exception:
        info_lines = ['(could not read device info)']
    # NOTE: client is intentionally left OPEN and returned so the caller can reuse
    # it for the mode-specific device checks (one handshake instead of two). The
    # caller closes it in its finally block.

    auth_label = f'key ({pathlib.Path(key_path).expanduser().name})' if use_key else 'password'
    msg = f'SSH login OK as {user}@{host} ({auth_label})'
    # ok=True; attach key_warn (or None) and the live client as fixed positions.
    return True, msg, info_lines, (key_warn or None), client


# ── Config helpers ────────────────────────────────────────────────────────────

def check_host_key(host_key):
    if not host_key or not host_key.strip():
        return False, (
            'HOST_KEY not set — the script will connect and show the actual key for you to save. '
            'Add HOST_KEY=<SHA256:...> to configs/.env after the first run.'
        ), 'warn'
    return True, 'host key present'


def check_password_env():
    pw = os.environ.get('DEVICE_PASSWORD', '')
    if not pw:
        return False, (
            'DEVICE_PASSWORD env var not set.'
        )
    return True, 'DEVICE_PASSWORD env var set'


# ── Device tool/path checks (shared SSH client) ───────────────────────────────

def _ssh_run(client, cmd, timeout=10):
    """Run a command on an open SSH client. Returns stdout string."""
    _, stdout, _ = client.exec_command(cmd, timeout=timeout)
    return stdout.read().decode('utf-8', errors='replace').strip()


# ── Opt-in session preflight cache (batch/eval fast path) ─────────────────────
# Default OFF. When QIMSDK_DEPLOY_FAST_PREFLIGHT is truthy, a full preflight that
# PASSES writes a short-lived marker keyed by (mode + the exact credential set in
# the environment). A subsequent preflight for the SAME mode+config within the TTL
# is skipped entirely — the batch/eval case where N artifacts would otherwise each
# re-run the full handshake suite. The full preflight remains the default; the
# deploy scripts still open their own connection and fail-fast if the device went
# away, so a stale cache can never cause a silent bad deploy.

_PREFLIGHT_TTL = int(os.environ.get('QIMSDK_DEPLOY_FAST_PREFLIGHT_TTL', '300') or '300')


def _fast_preflight_enabled():
    return os.environ.get('QIMSDK_DEPLOY_FAST_PREFLIGHT', '').strip().lower() not in ('', '0', 'false', 'no')


def _preflight_cache_fingerprint(mode):
    """Hash of mode + the credentials that would change what preflight verifies.
    The hash (not the values) is all that touches disk — no secrets are written."""
    keys = ['DEVICE_IP', 'DEVICE_USER', 'DEVICE_PASSWORD', 'DEVICE_KEY', 'HOST_KEY']
    if mode in ('C', 'D'):
        keys += ['LINUX_WORKSTATION_HOST', 'LINUX_WORKSTATION_USER', 'LINUX_WORKSTATION_PORT',
                 'LINUX_WORKSTATION_KEY', 'LINUX_WORKSTATION_PASSWORD', 'LINUX_WORKSTATION_BUILD_DIR']
    h = hashlib.sha256(mode.encode())
    for k in keys:
        h.update(b'\x00' + k.encode() + b'=' + os.environ.get(k, '').encode('utf-8', 'replace'))
    return h.hexdigest()[:16]


def _preflight_cache_file(mode):
    base = pathlib.Path(tempfile.gettempdir()) / 'qimsdk_deploy_preflight_cache'
    return base / f'preflight_{mode}_{_preflight_cache_fingerprint(mode)}.json'


def _preflight_cache_fresh(mode):
    """Return (fresh, age_seconds) — fresh=True iff a PASS marker exists and is < TTL old."""
    f = _preflight_cache_file(mode)
    try:
        if not f.exists():
            return False, None
        data = json.loads(f.read_text(encoding='utf-8'))
        age = time.time() - float(data.get('ts', 0))
        if data.get('ok') and 0 <= age < _PREFLIGHT_TTL:
            return True, int(age)
    except Exception:
        return False, None
    return False, None


def _preflight_cache_write(mode):
    f = _preflight_cache_file(mode)
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({'ts': time.time(), 'ok': True, 'mode': mode}), encoding='utf-8')
    except Exception:
        pass  # cache is best-effort; a write failure just means no fast path next time


# ── Device probe commands (single source of truth) ────────────────────────────
# These exact strings are used both by the individual check_* functions (their
# fallback, one-round-trip path) and by _batch_probe (which runs several of them
# in ONE round-trip). Keeping them here means the batched and non-batched paths
# can never drift apart.

_DEFAULT_OUTPUT_DIR = '/home/ubuntu/Downloads/qimsdk_samples/media/output'

_CMD_UNAME      = 'uname -s && uname -m'
_CMD_TIMEOUT    = 'which timeout 2>&1'
_CMD_GST_LAUNCH = 'which gst-launch-1.0 2>&1 && gst-launch-1.0 --version 2>&1 | head -2'
_CMD_CAM_SERVER = 'systemctl is-active cam-server 2>&1'
_CMD_PY3        = 'python3 --version 2>&1'
_CMD_QIMSDK     = 'python3 -c "from qimsdk import Pipeline; print(\'qimsdk ok\')" 2>&1'
# Mode D runtime lib: look only where it actually installs. The old command also ran
# `find /` as a fallback, which walks the WHOLE rootfs (~1.4s) when the lib is absent
# — a bounded lib-dir search is instant and loses no real signal.
_CMD_LIB_APPBUILDER = ('ls /usr/lib/libqimsdk-app-builder.so* /lib/libqimsdk-app-builder.so* '
                       '/usr/local/lib/libqimsdk-app-builder.so* 2>/dev/null | head -1')


def _cmd_mkdir_out(output_dir):
    return f'mkdir -p {output_dir} && echo OK || echo FAIL'


def _cmd_disk(output_dir):
    return (f'df -BM {output_dir} 2>/dev/null || df -BM $(dirname {output_dir}) '
            f'2>/dev/null || df -BM /home')


def _batch_probe(client, items, timeout=20):
    """Run several independent read-only probes in a SINGLE SSH round-trip.

    `items` is a list of (key, command) pairs. Each command runs in its own
    subshell, separated by a unique marker line, so one exec_command call gathers
    all outputs instead of paying one channel round-trip per probe. Returns
    {key: output_text} where each value is exactly what that command printed to
    stdout (with its own `2>&1` folds intact) — i.e. identical to what the
    standalone check would have read.
    """
    marker = '<<<@@PFPROBE@@>>>'
    parts = []
    for key, cmd in items:
        parts.append(f'echo "{marker}{key}"')
        parts.append(f'( {cmd} )')
    script = ' ; '.join(parts)
    raw = _ssh_run(client, 'bash -c ' + shlex.quote(script), timeout=timeout)

    out, cur, buf = {}, None, []
    for line in raw.splitlines():
        if line.startswith(marker):
            if cur is not None:
                out[cur] = '\n'.join(buf).strip()
            cur = line[len(marker):].strip()
            buf = []
        else:
            buf.append(line)
    if cur is not None:
        out[cur] = '\n'.join(buf).strip()
    return out


def check_device_cmake(client):
    out = _ssh_run(client, 'which cmake 2>&1 && cmake --version 2>&1 | head -1')
    if 'cmake version' in out.lower():
        # Extract the version line regardless of which line which returned
        version_line = next((l for l in out.splitlines() if 'cmake version' in l.lower()), out.splitlines()[0])
        return True, f'cmake found: {version_line.strip()}'
    if out.startswith('/') and out.strip():
        return True, f'cmake found: {out.splitlines()[0].strip()}'
    return False, (
        'cmake not found on device.'
    )


def check_device_make(client):
    out = _ssh_run(client, 'which make 2>&1 && make --version 2>&1 | head -1')
    if 'gnu make' in out.lower():
        version_line = next((l for l in out.splitlines() if 'gnu make' in l.lower()), out.splitlines()[0])
        return True, f'make found: {version_line.strip()}'
    if out.startswith('/') and out.strip():
        return True, f'make found: {out.splitlines()[0].strip()}'
    return False, (
        'make not found on device.'
    )


def check_device_sudo(client, password):
    """Test that the device user can sudo (required for cmake, make install, chown).
    If password is None (key-only auth), tries sudo without password first."""
    stdin, stdout, stderr = client.exec_command('sudo -S true 2>&1', timeout=10)
    if password:
        stdin.write(password + '\n')
        stdin.flush()
    stdin.close()
    out = stdout.read().decode('utf-8', errors='replace').strip()
    err = stderr.read().decode('utf-8', errors='replace').strip()
    combined = (out + err).lower()
    if 'incorrect password' in combined or 'authentication failure' in combined:
        return False, (
            'sudo authentication failed on device.'
        )
    if 'not allowed' in combined or 'not in sudoers' in combined or 'sudoers' in combined:
        return False, (
            'Device user does not have sudo access.'
        )
    return True, 'sudo access confirmed'


def check_device_timeout(client, out=None):
    if out is None:
        out = _ssh_run(client, _CMD_TIMEOUT)
    if out.startswith('/'):
        return True, f'timeout found at {out}'
    return False, (
        'timeout command not found on device.'
    )


def check_device_build_dir(client, source_root):
    """Check BUILD_DIR (SOURCE_ROOT/build) exists — cmake runs from here."""
    build_dir = f'{source_root}/build'
    out = _ssh_run(client, f'test -d {build_dir} && echo EXISTS || echo NOT_EXISTS')
    if out == 'EXISTS':
        return True, f'{build_dir} exists'
    return False, (
        f'Build directory not found: {build_dir}.'
    )


def check_device_output_dir(client, output_dir=_DEFAULT_OUTPUT_DIR, out=None):
    """Ensure output directory exists on device (mkdir -p — safe even if already there)."""
    if out is None:
        out = _ssh_run(client, _cmd_mkdir_out(output_dir))
    if 'OK' in out:
        return True, f'{output_dir} ready (mkdir -p)'
    return False, (
        f'Could not create output directory {output_dir} on device.'
    )


def check_device_cam_server(client, out=None):
    """WARN-only: check cam-server is active (it gets restarted before every run anyway)."""
    if out is None:
        out = _ssh_run(client, _CMD_CAM_SERVER)
    if 'active' in out and 'inactive' not in out:
        return True, f'cam-server is active'
    return False, (
        f'cam-server is {out.strip() or "not found"} — '
        'it will be restarted before each camera pipeline run (this is WARN not FAIL).'
    )


def check_artifact_files_on_device(client, artifact_path):
    """
    Parse pipeline.sh from the artifact and verify every input file and model path
    referenced by filesrc location= exists on device. Shell variables ($HOME) are
    expanded on device via `eval echo`.
    Returns list of (path, expanded, exists) tuples.
    """
    import re
    artifact_path = pathlib.Path(artifact_path)
    pipeline_sh = artifact_path / 'pipeline.sh'
    if not pipeline_sh.exists():
        return []

    content = pipeline_sh.read_text(encoding='utf-8', errors='replace')

    # Collect all file paths: filesrc location= and common model/label options
    paths = []
    for raw in re.findall(r'\bfilesrc\s+location\s*=\s*["\']?([^\s"\'!\\]+)', content):
        p = raw.strip('\'"')
        if p and p not in paths:
            paths.append(p)
    # model= and labels= paths (tflite, dlc, json, etc.)
    for raw in re.findall(r'\b(?:model|labels|label-path)\s*=\s*["\']?([^\s"\'\\]+)', content):
        p = raw.strip('\'"')
        if p and p not in paths:
            paths.append(p)

    results = []
    for path in paths:
        expanded = _ssh_run(client, f'eval echo {path}').strip() or path
        exists = _ssh_run(client, f'test -f "{expanded}" && echo EXISTS || echo MISSING').strip() == 'EXISTS'
        results.append((path, expanded, exists))
    return results


def check_device_gst_launch(client, out=None):
    """Verify gst-launch-1.0 is installed and return its version."""
    if out is None:
        out = _ssh_run(client, _CMD_GST_LAUNCH)
    if 'gst-launch-1.0' in out and ('version' in out.lower() or out.startswith('/')):
        version_line = next((l for l in out.splitlines() if 'version' in l.lower()), out.splitlines()[0])
        return True, f'gst-launch-1.0 found: {version_line.strip()}'
    return False, (
        'gst-launch-1.0 not found on device.'
    )


def check_device_disk_space(client, output_dir=_DEFAULT_OUTPUT_DIR, min_mb=500, out=None):
    """WARN if available disk space at output dir is less than min_mb MB."""
    # Get the filesystem where output_dir lives (or its closest existing parent)
    if out is None:
        out = _ssh_run(client, _cmd_disk(output_dir), timeout=10)
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[3].endswith('M'):
            try:
                avail_mb = int(parts[3].rstrip('M'))
                filesystem = parts[0]
                if avail_mb < min_mb:
                    return False, (
                        f'Low disk space: only {avail_mb}MB available on {filesystem} '
                        f'(need at least {min_mb}MB for output files).'
                    ), 'warn'
                return True, f'{avail_mb}MB available on {filesystem} at {output_dir}'
            except ValueError:
                continue
    return False, 'Could not parse disk space — verify manually.', 'warn'


def check_device_camera_plugin(client, deploy_mode):
    """FAIL: verify the camera GStreamer plugin is installed for the target platform."""
    plugin = 'qtiqmmfsrc' if deploy_mode == 'ubuntu' else 'qticamsrc'
    out = _ssh_run(client, f'gst-inspect-1.0 {plugin} 2>/dev/null | head -1')
    if out.strip():
        return True, f'Camera plugin {plugin} is available'
    return False, (
        f'Camera plugin {plugin} not found — camera pipelines will fail. '
        f'Install the QIMSDK GStreamer plugins package for this device.'
    )


def check_device_usb_camera(client):
    """FAIL: verify at least one USB camera device node exists."""
    out = _ssh_run(client, 'ls /dev/video* 2>/dev/null')
    devices = [d.strip() for d in out.splitlines() if d.strip().startswith('/dev/video')]
    if devices:
        return True, f'USB camera device(s): {", ".join(devices)}'
    return False, (
        'No /dev/video* devices found — USB camera pipeline will fail. '
        'Connect a USB camera and verify it appears as /dev/video*.'
    )


def check_device_wayland(client):
    """FAIL: verify a Wayland socket exists anywhere under /run (any owning user)."""
    out = _ssh_run(client, 'find /run -maxdepth 3 -name "wayland-*" ! -name "*.lock" 2>/dev/null | head -1')
    socket = out.strip()
    if socket:
        return True, f'Wayland socket: {socket}'
    return False, (
        'No Wayland socket found anywhere under /run — '
        'display pipelines (waylandsink) will fail. '
        'Ensure a graphical session is running on the device.'
    )


def check_device_git(client):
    out = _ssh_run(client, 'which git 2>&1')
    if out.startswith('/'):
        return True, f'git at {out}'
    return False, (
        'git not found on device.'
    )


def check_device_network(client):
    out = _ssh_run(
        client,
        'curl -s --max-time 5 https://github.com -o /dev/null -w "%{http_code}" 2>&1',
        timeout=15
    )
    if out.startswith('2') or out.startswith('3'):
        return True, 'device can reach github.com'
    return False, (
        f'Device cannot reach github.com (http code: {out!r}).'
    )


def check_device_usr_bin_writable(client):
    """Check /usr/bin is writable; if not, attempt mount -o remount,rw /usr.

    Returns (ok, msg) where ok=True means writable (after remount if needed).
    A successful remount returns a WARN tuple (True, msg, 'warn') to signal the
    caller that writable state was restored but won't persist across reboots.
    """
    writable = _ssh_run(client, 'touch /usr/bin/.preflight_write_test 2>&1 && rm -f /usr/bin/.preflight_write_test && echo OK || echo RO')
    if 'OK' in writable:
        return True, '/usr/bin is writable'

    # Attempt remount
    remount = _ssh_run(client, 'mount -o remount,rw /usr 2>&1 && echo OK || echo FAIL')
    if 'OK' not in remount:
        return False, (
            '/usr/bin is read-only and remount failed. Run `mount -o remount,rw /usr` '
            'manually on the device before deploying.'
        )

    # Verify writable after remount
    verify = _ssh_run(client, 'touch /usr/bin/.preflight_write_test 2>&1 && rm -f /usr/bin/.preflight_write_test && echo OK || echo RO')
    if 'OK' in verify:
        return True, '/usr/bin was read-only — remounted rw (NOTE: does not persist across reboots)', 'warn'

    return False, '/usr/bin is read-only and could not be made writable. Run `mount -o remount,rw /usr` manually.'


# ── Mode M — host cross-toolchain + device module checks ─────────────────────────────

def check_mode_m_host(artifact_path, imsdk_include=None):
    """Mode M host side: cross-compiler, cmake/make/binutils, artifact shape, headers.

    Delegates to workspace_setup_m.run_preflight — the same code path the build itself
    runs, so preflight cannot pass an environment the build would then reject. Returns
    (all_ok, [(severity, message)]) where severity is 'ok' | 'warn' | 'fail'.
    """
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    try:
        import workspace_setup_m as wsm
    except ImportError as e:
        return False, [('fail', f'workspace_setup_m.py is not importable: {e}')]

    report, checks = wsm.run_preflight(artifact_path, imsdk_include)
    lines = []
    for c in checks:
        sev = 'ok' if (c.ok and not c.warn) else ('warn' if c.warn else 'fail')
        msg = f'{c.name:<24} {c.detail}'
        if c.remedy and sev != 'ok':
            msg += f'\n       -> {c.remedy}'
        lines.append((sev, msg))
    if report['module_name']:
        lines.append(('ok', f'module identity resolved: module={report["module_name"]} '
                            f'-> {report["lib_filename"]}'))
    return report['passed'], lines


def check_device_qtimlpostprocess(client):
    """Mode M: the plugin must exist on the device or no module can ever load."""
    out = _ssh_run(client, 'gst-inspect-1.0 qtimlpostprocess 2>&1 | head -40')
    if not out or 'No such element' in out:
        return False, (
            'qtimlpostprocess is not available on this device, so a post-process module '
            'cannot load there at all. It ships in QLI 2.0. If the image has only the '
            'older split plugin family (qtimlvdetection, qtimlvclassification, …), that '
            'is a different module contract — not a deployment problem.'
        )
    m = re.search(r'^\s*Filename\s*:?\s+(\S+)', out, re.MULTILINE)
    where = f' (plugin {m.group(1)})' if m else ''
    return True, f'qtimlpostprocess present{where}'


def check_device_root(client):
    """Mode M: DEVICE_USER must be root — QLI images have no sudo."""
    uid = _ssh_run(client, 'id -u').strip()
    if uid == '0':
        return True, 'DEVICE_USER is root (uid 0) — can write the module directory'
    return False, (
        f'Connected as uid {uid or "?"}, not root. QLI images ship without sudo, so only '
        f'root can write the qtimlpostprocess module directory and the model/label dirs. '
        f'Set DEVICE_USER=root in configs/.env.'
    )


def check_device_module_tools(client):
    """Mode M: optional device diagnostics. Absence degrades a diagnostic, never the install."""
    missing = [t for t in ('strings', 'ldd', 'df')
               if _ssh_run(client, f'command -v {t} >/dev/null 2>&1 && echo YES || echo NO')
               .strip() != 'YES']
    if not missing:
        return True, 'strings, ldd, df present (module dir derivation, dep check, space warning)'
    return False, (
        f'Optional device tools missing: {", ".join(missing)}. '
        f'strings absent → the module directory falls back to the default path and the '
        f'result says it was assumed; ldd absent → the dependency check is reported as '
        f'unavailable; df absent → the free-space warning is skipped. None is required.'
    ), 'warn'


def check_source_root(client, source_root):
    """Check QIMSDK source tree and gst-sample-apps exist on device."""
    out = _ssh_run(
        client,
        f'test -d {source_root}/gst-sample-apps && echo EXISTS || echo NOT_EXISTS'
    )
    if out == 'EXISTS':
        return True, f'{source_root}/gst-sample-apps found'
    # WARN not FAIL — device may still work for gst-launch (Mode A fallback)
    return False, (
        f'QIMSDK source tree not found at {source_root}.'
    ), 'warn'


# ── Mode C — Linux workstation checks ────────────────────────────────────────────────

def _linux_workstation_client(host, user, key_path=None, password=None, timeout=10, port=22):
    """Open a paramiko client to Linux workstation. Prefers key auth; falls back to password."""
    import paramiko
    use_key = False
    if key_path:
        kp = pathlib.Path(key_path).expanduser()
        if kp.exists():
            use_key = True
        elif not password:
            return None, f'SSH key not found at {kp} and LINUX_WORKSTATION_PASSWORD not set.'
    elif not password:
        return None, 'No auth available: LINUX_WORKSTATION_KEY not set and LINUX_WORKSTATION_PASSWORD not set.'

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(
            hostname=host, username=user, port=port,
            key_filename=str(pathlib.Path(key_path).expanduser()) if use_key else None,
            password=password if not use_key else None,
            timeout=timeout, allow_agent=False, look_for_keys=False,
        )
        return client, None
    except paramiko.AuthenticationException:
        method = 'key' if use_key else 'password'
        return None, f'SSH {method} auth failed for {user}@{host}:{port}.'
    except Exception as e:
        return None, f'SSH to Linux workstation {host}:{port} failed: {e}.'


def check_linux_workstation_ssh(host, user, key_path, password=None, timeout=10, port=22, client=None):
    """SSH login + ls $HOME to confirm filesystem access. Returns (ok, msg, home_ls_lines).

    If `client` is supplied it is reused (one pooled workstation connection across
    all Mode C/D checks) and left open; otherwise a client is opened and closed here.
    """
    try:
        import paramiko
    except ImportError:
        return False, 'paramiko not available', []

    _owned = client is None
    if _owned:
        client, err = _linux_workstation_client(host, user, key_path, password, timeout, port=port)
        if client is None:
            return False, err, []

    ls_lines = []
    try:
        out = _ssh_run(client, 'echo connected && echo "---HOME LS---" && ls $HOME 2>&1 | head -10')
        ls_lines = out.splitlines()
    except Exception:
        ls_lines = ['(could not ls home directory)']
    finally:
        if _owned:
            client.close()

    return True, f'SSH login OK as {user}@{host}:{port}', ls_lines


def check_sdk_env(host, user, key_path, build_dir, password=None, timeout=15, port=22, client=None):
    """
    Verify SDK env script exists in build_dir and compiler works.

    The env-setup script name is version-specific (e.g.
    environment-setup-armv8-2a-qcom-linux), so it is discovered by glob.
    If `client` is supplied it is reused and left open.
    """
    try:
        import paramiko
    except ImportError:
        return False, 'paramiko not available'

    _owned = client is None
    if _owned:
        client, err = _linux_workstation_client(host, user, key_path, password, timeout, port=port)
        if client is None:
            return False, f'Could not connect to Linux workstation to check SDK: {err}'

    try:
        sdk_dir = f'{build_dir}/qcom-sdk'
        env_script = _ssh_run(
            client, f'ls {sdk_dir}/environment-setup-*-qcom-linux 2>/dev/null | head -1'
        ).strip()

        if not env_script:
            # SDK isn't at the configured path — before concluding it needs
            # provisioning, check common alternate mount points on the same
            # workstation. Misconfigured LINUX_WORKSTATION_BUILD_DIR (e.g.
            # /home/<user>/... when the SDK actually lives under the shared
            # /local/mnt/workspace/<user>/... mount) otherwise silently
            # triggers an unnecessary multi-GB re-download on first deploy.
            candidates = [
                f'/local/mnt/workspace/{user}/qimsdk-build',
                f'/home/{user}/qimsdk-build',
                f'/local/mnt/workspace/{user}',
                f'/home/{user}',
            ]
            found_elsewhere = []
            for cand in candidates:
                cand_sdk_dir = f'{cand}/qcom-sdk'
                if cand_sdk_dir == sdk_dir:
                    continue
                probe_script = _ssh_run(
                    client, f'ls {cand_sdk_dir}/environment-setup-*-qcom-linux 2>/dev/null | head -1'
                ).strip()
                if probe_script:
                    found_elsewhere.append(cand)
            if found_elsewhere:
                return False, (
                    f'SDK env script not found under {sdk_dir}, but a valid SDK IS installed under: '
                    f'{", ".join(f"{c}/qcom-sdk" for c in found_elsewhere)}. LINUX_WORKSTATION_BUILD_DIR is very likely '
                    f'misconfigured — update configs/.env to point there instead of triggering an '
                    f'unnecessary re-download.'
                )
            return False, (
                f'SDK env script not found under {sdk_dir}.'
            )

        out = _ssh_run(
            client,
            f"bash -c '. {env_script} && aarch64-qcom-linux-gcc --version 2>&1 | head -1'",
            timeout=15
        )
        compiler_ok = 'aarch64-qcom-linux-gcc' in out and ('(GCC)' in out or 'gcc version' in out.lower())
        if compiler_ok:
            return True, f'SDK validated ({env_script}): {out}'
        return False, f'SDK env script found at {env_script} but compiler not working. Output: {out!r}.'
    finally:
        if _owned:
            client.close()


def check_qimsdk_sdk_env(host, user, key_path, build_dir, password=None, timeout=20, port=22, client=None):
    """
    Mode D: verify the Yocto standard SDK is installed under {build_dir}/qcom-sdk,
    that the cross C++ compiler works, and that libqimsdk-app-builder + qimsdk.h resolve
    in the SDK target sysroot (so a standalone SDK-consumer build can link).

    The env-setup script name is version-specific (e.g.
    environment-setup-armv8-2a-qcom-linux), so it is discovered by glob.

    Returns (ok: bool, msg: str, severity: 'ok'|'warn'|'fail').
    """
    try:
        import paramiko  # noqa: F401
    except ImportError:
        return False, 'paramiko not available', 'fail'

    _owned = client is None
    if _owned:
        client, err = _linux_workstation_client(host, user, key_path, password, timeout, port=port)
        if client is None:
            return False, f'Could not connect to workstation to check SDK: {err}', 'fail'

    try:
        sdk_dir = f'{build_dir}/qcom-sdk'
        env_script = _ssh_run(
            client,
            f'ls {sdk_dir}/environment-setup-*-qcom-linux 2>/dev/null | head -1'
        ).strip()
        if not env_script:
            # Not installed at the configured path — check common alternate
            # workstation mounts before assuming it needs provisioning.
            # A misconfigured LINUX_WORKSTATION_BUILD_DIR otherwise silently
            # triggers an unnecessary multi-GB re-download on first deploy.
            candidates = [
                f'/local/mnt/workspace/{user}/qimsdk-build',
                f'/home/{user}/qimsdk-build',
            ]
            found_elsewhere = []
            for cand in candidates:
                cand_sdk_dir = f'{cand}/qcom-sdk'
                if cand_sdk_dir == sdk_dir:
                    continue
                probe_script = _ssh_run(
                    client,
                    f'ls {cand_sdk_dir}/environment-setup-*-qcom-linux 2>/dev/null | head -1'
                ).strip()
                if probe_script:
                    found_elsewhere.append(cand)
            if found_elsewhere:
                return False, (
                    f'Yocto SDK not found under {sdk_dir}, but a valid SDK IS installed under: '
                    f'{", ".join(f"{c}/qcom-sdk" for c in found_elsewhere)}. '
                    f'LINUX_WORKSTATION_BUILD_DIR is very likely misconfigured — update '
                    f'configs/.env to point there instead of triggering an unnecessary re-download.'
                ), 'fail'
            # Not installed anywhere checked — deploy auto-provisions from the SDK zip on first run.
            return False, (
                f'Yocto SDK not found under {sdk_dir}'
            ), 'warn'

        # Confirm the cross C++ compiler runs and sysroot ships libqimsdk-app-builder + header.
        probe = _ssh_run(
            client,
            f"bash -c '. {env_script} && "
            f'echo CXX=$CXX && '
            f'$CXX --version 2>&1 | head -1 && '
            f'echo SYSROOT=$SDKTARGETSYSROOT && '
            f'ls "$SDKTARGETSYSROOT"/usr/lib/libqimsdk-app-builder.so* 2>/dev/null | head -1 && '
            f'(find "$SDKTARGETSYSROOT" -name qimsdk.h 2>/dev/null | head -1)\'',
            timeout=timeout,
        )
        has_lib = 'libqimsdk-app-builder.so' in probe
        has_hdr = 'qimsdk.h' in probe
        compiler_ok = 'qcom-linux' in probe and ('(GCC)' in probe or 'clang version' in probe.lower()
                                                 or 'gcc version' in probe.lower())
        if compiler_ok and has_lib and has_hdr:
            return True, f'Yocto SDK validated ({env_script}); libqimsdk-app-builder + qimsdk.h resolvable in sysroot', 'ok'
        if compiler_ok and not (has_lib and has_hdr):
            # Toolchain is fine but the SDK sysroot lacks the C++ IMSDK dev files —
            # a standalone build's target_link_libraries(qimsdk-app-builder) will fail. WARN loudly.
            missing = ', '.join(
                m for m, present in (('libqimsdk-app-builder.so', has_lib), ('qimsdk.h', has_hdr)) if not present
            )
            return False, (
                f'SDK toolchain works but sysroot is missing {missing} — a standalone '
                f'cpp-app-builder build cannot link qimsdk-app-builder. Probe: {probe!r}'
            ), 'warn'
        return False, f'SDK env found at {env_script} but cross compiler not working. Probe: {probe!r}', 'fail'
    finally:
        if _owned:
            client.close()


def check_linux_workstation_disk(host, user, key_path, build_dir=None, password=None, timeout=10, port=22, client=None):
    """
    Check available disk space on Linux workstation.
    SDK ~5GB + imsdk repo ~500MB + build artifacts ~2GB = ~7.5GB needed.
    WARN if <8GB available on the filesystem containing build_dir.
    """
    try:
        import paramiko
    except ImportError:
        return False, 'paramiko not available'

    _owned = client is None
    if _owned:
        client, err = _linux_workstation_client(host, user, key_path, password, timeout, port=port)
        if client is None:
            return False, f'Could not connect to Linux workstation to check disk: {err}'

    try:
        # Check the filesystem the build will actually use, fall back to $HOME
        target = build_dir if build_dir else '$HOME'
        out = _ssh_run(
            client,
            f"df -BG {target} 2>/dev/null || df -BG $HOME",
            timeout=10
        )
        # Parse available column from df output (column 4, strip 'G')
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[3].endswith('G'):
                try:
                    avail_gb = int(parts[3].rstrip('G'))
                    filesystem = parts[0]
                    if avail_gb < 8:
                        return False, (
                            f'Only {avail_gb}GB available on {filesystem} (need ~8GB for SDK+build).'
                        ), 'warn'
                    return True, f'{avail_gb}GB available on {filesystem}'
                except ValueError:
                    continue
        return False, 'Could not parse disk space from df output — verify manually.', 'warn'
    finally:
        if _owned:
            client.close()


def check_linux_workstation_imsdk_dir(host, user, key_path, imsdk_dir, password=None, timeout=10, port=22, client=None):
    """Verify qimsdk exists at imsdk_dir and ls gstreamer/gst-sample-apps."""
    try:
        import paramiko
    except ImportError:
        return False, 'paramiko not available'

    _owned = client is None
    if _owned:
        client, err = _linux_workstation_client(host, user, key_path, password, timeout, port=port)
        if client is None:
            return False, f'Could not connect to Linux workstation to check imsdk dir: {err}'

    try:
        exists = _ssh_run(
            client,
            f'test -d {imsdk_dir}/gstreamer/gst-sample-apps && echo EXISTS || echo NOT_EXISTS'
        )
        if exists != 'EXISTS':
            return False, (
                f'qimsdk not found at {imsdk_dir} (missing gstreamer/gst-sample-apps/).'
            )
        ls_out = _ssh_run(client, f'ls {imsdk_dir}/gstreamer/gst-sample-apps 2>&1 | head -5')
        return True, f'{imsdk_dir}/gstreamer/gst-sample-apps/ found:\n       {ls_out.replace(chr(10), chr(10) + "       ")}'
    finally:
        if _owned:
            client.close()


def check_linux_workstation_path_exists(host, user, key_path, path, password=None, timeout=10, port=22, client=None):
    """Verify a specific file exists on the workstation (e.g. LINUX_WORKSTATION_SDK_PATH).
    Wrapped in bash -c so it works regardless of the remote login shell (tcsh/sh/bash)."""
    try:
        import paramiko  # noqa: F401
    except ImportError:
        return False, 'paramiko not available'

    _owned = client is None
    if _owned:
        client, err = _linux_workstation_client(host, user, key_path, password, timeout, port=port)
        if client is None:
            return False, f'Could not connect to workstation to check path: {err}'

    try:
        out = _ssh_run(client, f"bash -c \"test -f '{path}' && echo EXISTS || echo NOT_EXISTS\"")
        if 'EXISTS' in out and 'NOT_EXISTS' not in out:
            return True, f'{path} found on workstation'
        return False, f'{path} not found on workstation'
    finally:
        if _owned:
            client.close()


# ── Main report ───────────────────────────────────────────────────────────────


def run(mode, device_ip, device_user, host_key,
        source_root, linux_workstation_host, linux_workstation_user,
        linux_workstation_key_path, linux_workstation_password,
        linux_workstation_build_dir, linux_workstation_port,
        artifact_path, output_dir,
        linux_workstation_imsdk_path=None,
        linux_workstation_sdk_path=None):

    # ── 0. Opt-in fast path — skip a redundant full preflight in a batch ──────
    if _fast_preflight_enabled():
        fresh, age = _preflight_cache_fresh(mode)
        if fresh:
            print(f'  [fast]  Preflight skipped for Mode {mode} — a full preflight passed {age}s '
                  f'ago for this exact configs/.env (QIMSDK_DEPLOY_FAST_PREFLIGHT set; TTL '
                  f'{_PREFLIGHT_TTL}s). Unset it, or wait out the TTL, to force a full check.',
                  flush=True)
            return 0

    requirements_path = pathlib.Path(__file__).parent / 'requirements.txt'
    all_ok = True
    lines = []

    def add(line): lines.append(line)
    def section(title): lines.extend(['', bold(title)])
    def stop():
        add('')
        add(f'{RED}{BOLD}  Stopping — resolve the FAIL above before continuing.{RESET}')
        add('')
        print('\n'.join(lines))
        sys.exit(1)

    add('')
    add(bold('=' * 64))
    add(bold(f'    qimsdk-deploy Pre-flight Check  (Mode {mode})'))
    add(bold('=' * 64))

    # ── 1. Python + deps ─────────────────────────────────────────────────────
    section('Environment')
    # Mode M is the one mode that does not need a Windows host: it cross-compiles
    # locally on this Linux/WSL machine instead of driving a remote workstation.
    if mode == 'M':
        add(ok(f'Host platform {sys.platform!r} — Mode M builds locally, '
               f'no Windows host required'))
    else:
        host_ok, host_msg = check_host_platform()
        add(ok(host_msg) if host_ok else fail(host_msg))
        if not host_ok:
            stop()

    py_ok, py_msg = check_python()
    add(ok(py_msg) if py_ok else fail(py_msg))
    if not py_ok:
        stop()

    req_ok, req_msg = install_requirements(requirements_path)
    add(ok(req_msg) if req_ok else fail(req_msg))
    if not req_ok:
        stop()

    imp_ok, imp_msg = check_imports()
    add(ok(imp_msg) if imp_ok else fail(imp_msg))
    if not imp_ok:
        stop()

    # ── 2. PuTTY tools (optional — deploy scripts use paramiko, not PuTTY) ─────
    if sys.platform == 'win32':
        section('PuTTY Tools (optional — deploy scripts use paramiko)')
        putty = check_putty()
        for tool, (found, path) in putty.items():
            add(ok(f'{tool:<8} {path}') if found
                else warn(f'{tool:<8} not found — not required for deploy (paramiko handles SSH/SCP). '
                          f'Only needed for manual plink/pscp commands.'))

    # ── 3. Local artifact path ────────────────────────────────────────────────
    section('Local Artifact')
    if artifact_path:
        art_ok, art_msg = check_local_artifact(artifact_path, mode)
        add(ok(art_msg) if art_ok else fail(art_msg))
        if not art_ok:
            all_ok = False
            stop()
    elif mode == 'M':
        # Mode M's host checks (module identity, headers) are artifact-relative, so
        # there is nothing meaningful to verify without one.
        add(fail('Mode M requires --artifact-path <imsdk-postproc-module-dir> — the '
                 'toolchain and header checks are relative to the artifact.'))
        all_ok = False
        stop()
    else:
        add(warn(
            'No artifact path provided — skipping artifact check. '
            'Pass --artifact-path <folder> to verify the artifact before deploying.'
        ))

    # ── 4. Local output directory ─────────────────────────────────────────────
    section('Local Output Directory')
    out_ok, out_msg = check_local_output_dir(output_dir, repo_root=_REPO_ROOT)
    add(ok(out_msg) if out_ok else fail(out_msg))
    if not out_ok:
        all_ok = False
        stop()

    # ── 5. Local staging dir writable (Mode C/D — C:/tmp/ on Windows, /tmp/ elsewhere) ──
    if mode in ('C', 'D'):
        tmp_ok, tmp_msg = check_local_tmp_writable()
        add(ok(tmp_msg) if tmp_ok else fail(tmp_msg))
        if not tmp_ok:
            all_ok = False

    # ── 5b. Mode M host cross-toolchain (local build — no workstation) ───────
    if mode == 'M':
        section('Mode M — Host Cross-Toolchain and Module Headers')
        m_ok, m_lines = check_mode_m_host(artifact_path)
        for sev, msg in m_lines:
            add(ok(msg) if sev == 'ok' else (warn(msg) if sev == 'warn' else fail(msg)))
        if not m_ok:
            all_ok = False
            stop()

    # ── 6. Device credentials ─────────────────────────────────────────────────
    section('Device Credentials')
    hk_result = check_host_key(host_key)
    hk_ok, hk_msg = hk_result[0], hk_result[1]
    hk_is_warn = len(hk_result) == 3 and hk_result[2] == 'warn'
    add(ok(hk_msg) if hk_ok else (warn(hk_msg) if hk_is_warn else fail(hk_msg)))
    if not hk_ok and not hk_is_warn:
        all_ok = False

    device_key = os.environ.get('DEVICE_KEY', '') or None
    device_password = os.environ.get('DEVICE_PASSWORD', '') or None
    auth_ok, auth_msg, auth_sev = check_device_auth_method(device_key, device_password, mode)
    add(ok(auth_msg) if auth_sev == 'ok' else (warn(auth_msg) if auth_sev == 'warn' else fail(auth_msg)))
    if not auth_ok:
        all_ok = False

    if not all_ok:
        stop()

    # ── 7. Device TCP + SSH login + ls ────────────────────────────────────────
    section('Device Network')
    tcp_ok, tcp_msg = check_tcp(device_ip)
    add(ok(tcp_msg) if tcp_ok else fail(tcp_msg))
    if not tcp_ok:
        stop()

    password = os.environ.get('DEVICE_PASSWORD', '') or None
    ssh_ok, ssh_msg, device_info, key_warn, device_client = check_ssh_login(
        device_ip, device_user, password, host_key, key_path=device_key)
    add(ok(ssh_msg) if ssh_ok else fail(ssh_msg))
    if key_warn:
        add(warn(key_warn))
    if not ssh_ok:
        stop()

    # ── 8. Device info (show for user confirmation) ───────────────────────────
    add('')
    add(bold('Device Information — please confirm this is the correct device:'))
    for line in device_info:
        add(indent(line))
    add('')

    # ── 9. Mode-specific device checks via the SAME SSH client ───────────────
    # Reuse the connection check_ssh_login already opened — one handshake, not two.
    if device_client is None:
        add(fail('Could not open SSH session for device checks (login client missing).'))
        stop()

    try:
        # ── 9a. Device OS check (all modes) ──────────────────────────────────
        # Mode A batches OS + all its read-only device probes into ONE round-trip
        # (see below); other modes keep the standalone OS check.
        section('Device OS')
        expected_distro = 'ubuntu' if mode == 'B' else None
        mode_a_probes = None
        mode_p_probes = None
        mode_cd_probes = None
        if mode == 'A':
            mode_a_probes = _batch_probe(device_client, [
                ('os',      _CMD_UNAME),
                ('timeout', _CMD_TIMEOUT),
                ('gst',     _CMD_GST_LAUNCH),
                ('outdir',  _cmd_mkdir_out(_DEFAULT_OUTPUT_DIR)),
                ('disk',    _cmd_disk(_DEFAULT_OUTPUT_DIR)),
                ('cam',     _CMD_CAM_SERVER),
            ])
            os_ok, os_msg = check_device_os(device_client, expected_distro=None,
                                            out=mode_a_probes.get('os'))
        elif mode == 'P':
            mode_p_probes = _batch_probe(device_client, [
                ('os',      _CMD_UNAME),
                ('py',      _CMD_PY3),
                ('qimsdk',  _CMD_QIMSDK),
                ('timeout', _CMD_TIMEOUT),
                ('outdir',  _cmd_mkdir_out(_DEFAULT_OUTPUT_DIR)),
                ('disk',    _cmd_disk(_DEFAULT_OUTPUT_DIR)),
                ('cam',     _CMD_CAM_SERVER),
            ])
            os_ok, os_msg = check_device_os(device_client, expected_distro=None,
                                            out=mode_p_probes.get('os'))
        elif mode in ('C', 'D'):
            # Same one-round-trip batching A/P use. usr_bin_writable is NOT here —
            # it is stateful (touch -> maybe remount -> re-verify), kept standalone.
            cd_items = [
                ('os',      _CMD_UNAME),
                ('timeout', _CMD_TIMEOUT),
                ('outdir',  _cmd_mkdir_out(_DEFAULT_OUTPUT_DIR)),
            ]
            if mode == 'D':
                cd_items += [('lib', _CMD_LIB_APPBUILDER), ('cam', _CMD_CAM_SERVER)]
            mode_cd_probes = _batch_probe(device_client, cd_items)
            os_ok, os_msg = check_device_os(device_client, expected_distro=None,
                                            out=mode_cd_probes.get('os'))
        else:
            os_ok, os_msg = check_device_os(device_client, expected_distro=expected_distro)
        add(ok(os_msg) if os_ok else fail(os_msg))
        if not os_ok:
            all_ok = False
            stop()

        if mode == 'B':
            section('Mode B — Device Build Environment')

            # SOURCE_ROOT is optional for Mode B — auto-discover via glob if not
            # set, same pattern deploy_mode_b.py/workspace_state.py use. Absence
            # of a source tree is informational (WARN), never a hard FAIL —
            # deploy_mode_b.py auto-provisions it from scratch on first deploy.
            if not source_root:
                glob_out = _ssh_run(
                    device_client,
                    "ls -d /home/ubuntu/Downloads/qimsdk_samples/gst-plugins-qti-oss-* 2>/dev/null | sort -V | tail -1"
                )
                source_root = glob_out.strip() or None

            for check_fn, args, is_warn in [
                (check_device_cmake,      (device_client,),                          False),
                (check_device_make,       (device_client,),                          False),
                (check_device_sudo,       (device_client, password),                 False),
                (check_device_timeout,    (device_client,),                          False),
                (check_device_git,        (device_client,),                          False),
                (check_device_network,    (device_client,),                          True),  # WARN
            ]:
                result = check_fn(*args)
                r_ok, r_msg = result[0], result[1]
                add(ok(r_msg) if r_ok else (warn(r_msg) if is_warn else fail(r_msg)))
                if not r_ok and not is_warn:
                    all_ok = False

            # source_root — informational: no source tree yet is fine, deploy
            # auto-provisions it. Only fail if a tree exists but build/ is broken.
            if not source_root:
                add(warn('QIMSDK source tree not found — will be auto-provisioned on first deploy (apt setup, cmake, build).'))
            else:
                build_dir_result = check_device_build_dir(device_client, source_root)
                bd_ok, bd_msg = build_dir_result[0], build_dir_result[1]
                add(ok(bd_msg) if bd_ok else warn(bd_msg + ' — cmake has not been run yet; deploy will configure it.'))

                src_result = check_source_root(device_client, source_root)
                src_ok, src_msg = src_result[0], src_result[1]
                src_is_warn = len(src_result) == 3 and src_result[2] == 'warn'
                add(ok(src_msg) if src_ok else (warn(src_msg) if src_is_warn else fail(src_msg)))
                if not src_ok and not src_is_warn:
                    all_ok = False

            # /usr/bin writable check — remount if needed
            usr_result = check_device_usr_bin_writable(device_client)
            usr_ok, usr_msg = usr_result[0], usr_result[1]
            is_usr_warn = len(usr_result) == 3 and usr_result[2] == 'warn'
            add(ok(usr_msg) if usr_ok and not is_usr_warn else (warn(usr_msg) if is_usr_warn else fail(usr_msg)))
            if not usr_ok:
                all_ok = False

            # output dir — mkdir -p
            odev_ok, odev_msg = check_device_output_dir(device_client)
            add(ok(odev_msg) if odev_ok else fail(odev_msg))
            if not odev_ok:
                all_ok = False

            # cam-server — WARN only
            cam_ok, cam_msg = check_device_cam_server(device_client)
            add(ok(cam_msg) if cam_ok else warn(cam_msg))

        elif mode == 'A':
            section('Mode A — Device Checks')

            # All five probes below were already gathered in the single batched
            # round-trip above (mode_a_probes) — pass each check its slice via out=.
            t_ok, t_msg = check_device_timeout(device_client, out=mode_a_probes.get('timeout'))
            add(ok(t_msg) if t_ok else fail(t_msg))
            if not t_ok:
                all_ok = False

            # gst-launch-1.0 — FAIL if missing (Mode A cannot work without it)
            gst_ok, gst_msg = check_device_gst_launch(device_client, out=mode_a_probes.get('gst'))
            add(ok(gst_msg) if gst_ok else fail(gst_msg))
            if not gst_ok:
                all_ok = False

            odev_ok, odev_msg = check_device_output_dir(device_client, out=mode_a_probes.get('outdir'))
            add(ok(odev_msg) if odev_ok else fail(odev_msg))
            if not odev_ok:
                all_ok = False

            # disk space — WARN if low
            disk_result = check_device_disk_space(device_client, out=mode_a_probes.get('disk'))
            disk_ok, disk_msg = disk_result[0], disk_result[1]
            is_disk_warn = len(disk_result) == 3 and disk_result[2] == 'warn'
            add(ok(disk_msg) if disk_ok else (warn(disk_msg) if is_disk_warn else fail(disk_msg)))
            if not disk_ok and not is_disk_warn:
                all_ok = False

            # cam-server — WARN only
            cam_ok, cam_msg = check_device_cam_server(device_client, out=mode_a_probes.get('cam'))
            add(ok(cam_msg) if cam_ok else warn(cam_msg))

            # Artifact file/model check — only when artifact path was provided
            if artifact_path:
                section('Mode A — Artifact Files on Device')
                file_results = check_artifact_files_on_device(device_client, artifact_path)
                if not file_results:
                    add(warn('No input files or model paths found in pipeline.sh — verify manually.'))
                else:
                    for path, expanded, exists in file_results:
                        if exists:
                            add(ok(f'{expanded}'))
                        else:
                            add(fail(f'{expanded} — not found on device'))
                            all_ok = False

            # Suite readiness — only for diverse-io (needs camera, USB cam, Wayland)
            suite = os.environ.get('SUITE', '')
            deploy_mode = os.environ.get('DEPLOY_MODE', 'ubuntu').lower()
            if suite == 'diverse-io':
                section('Suite Readiness — diverse-io')

                plug_ok, plug_msg = check_device_camera_plugin(device_client, deploy_mode)
                add(ok(plug_msg) if plug_ok else fail(plug_msg))
                if not plug_ok:
                    all_ok = False

                usb_ok, usb_msg = check_device_usb_camera(device_client)
                add(ok(usb_msg) if usb_ok else fail(usb_msg))
                if not usb_ok:
                    all_ok = False

                wl_ok, wl_msg = check_device_wayland(device_client)
                add(ok(wl_msg) if wl_ok else fail(wl_msg))
                if not wl_ok:
                    all_ok = False

        elif mode == 'C':
            section('Mode C — Device Checks')

            # timeout + output-dir came from the single batched probe above;
            # usr_bin_writable stays standalone (stateful: touch/remount/verify).
            t_ok, t_msg = check_device_timeout(device_client, out=mode_cd_probes.get('timeout'))
            add(ok(t_msg) if t_ok else fail(t_msg))
            if not t_ok:
                all_ok = False

            usr_result = check_device_usr_bin_writable(device_client)
            usr_ok, usr_msg = usr_result[0], usr_result[1]
            is_usr_warn = len(usr_result) == 3 and usr_result[2] == 'warn'
            add(ok(usr_msg) if usr_ok and not is_usr_warn else (warn(usr_msg) if is_usr_warn else fail(usr_msg)))
            if not usr_ok:
                all_ok = False

            odev_ok, odev_msg = check_device_output_dir(device_client, out=mode_cd_probes.get('outdir'))
            add(ok(odev_msg) if odev_ok else fail(odev_msg))
            if not odev_ok:
                all_ok = False

        elif mode == 'D':
            section('Mode D — Device Checks (C++ SDK app)')

            # timeout + output-dir + lib + cam came from the single batched probe
            # above; usr_bin_writable stays standalone (stateful).
            t_ok, t_msg = check_device_timeout(device_client, out=mode_cd_probes.get('timeout'))
            add(ok(t_msg) if t_ok else fail(t_msg))
            if not t_ok:
                all_ok = False

            usr_result = check_device_usr_bin_writable(device_client)
            usr_ok, usr_msg = usr_result[0], usr_result[1]
            is_usr_warn = len(usr_result) == 3 and usr_result[2] == 'warn'
            add(ok(usr_msg) if usr_ok and not is_usr_warn else (warn(usr_msg) if is_usr_warn else fail(usr_msg)))
            if not usr_ok:
                all_ok = False

            odev_ok, odev_msg = check_device_output_dir(device_client, out=mode_cd_probes.get('outdir'))
            add(ok(odev_msg) if odev_ok else fail(odev_msg))
            if not odev_ok:
                all_ok = False

            # Runtime lib: a cpp-app-builder binary dynamically links
            # libqimsdk-app-builder.so.1. If it's absent the binary won't start —
            # WARN (device-provisioning issue, not a build problem). Gathered in the
            # batch above via _CMD_LIB_APPBUILDER (bounded lib-dir search, no `find /`).
            lib_out = (mode_cd_probes.get('lib') or '')
            if 'libqimsdk-app-builder.so' in lib_out:
                add(ok(f'libqimsdk-app-builder runtime present: {lib_out.strip().splitlines()[0]}'))
            else:
                add(warn(
                    'libqimsdk-app-builder.so not found on device — a Mode D C++ binary links it at '
                    'runtime and will fail to start until the C++ IMSDK runtime library is '
                    'installed on the device (or shipped alongside the binary).'
                ))

            # cam-server — WARN only (restarted before every camera run anyway)
            cam_ok, cam_msg = check_device_cam_server(device_client, out=mode_cd_probes.get('cam'))
            add(ok(cam_msg) if cam_ok else warn(cam_msg))

        elif mode == 'P':
            section('Mode P — Python App Device Checks')

            # All probes below were gathered in the single batched round-trip above.
            # python3 installed — FAIL if missing
            py_out = (mode_p_probes.get('py') or '').strip()
            py_ok = 'Python' in py_out and '3.' in py_out
            add(ok(f'python3: {py_out.strip()}') if py_ok
                else fail('python3 not found on device. Install Python 3.'))
            if not py_ok:
                all_ok = False

            # qimsdk importable — FAIL if missing (no auto-install for Mode P)
            # Check the LAST line only, not a substring anywhere in the output: on
            # ModuleNotFoundError, Python's traceback echoes the failing source line
            # (which contains the same 'qimsdk ok' marker text as source, not output),
            # so a bare substring check false-positives on the traceback itself.
            qimsdk_out = (mode_p_probes.get('qimsdk') or '')
            qimsdk_last_line = qimsdk_out.strip().splitlines()[-1].strip() if qimsdk_out.strip() else ''
            qimsdk_ok = qimsdk_last_line == 'qimsdk ok'
            add(ok('qimsdk (Pipeline) importable') if qimsdk_ok
                else fail(
                    f'qimsdk not importable: {qimsdk_out.strip()[:120]}\n'
                    '       Install the QIM SDK Python package on the device before deploying.\n'
                    '       See device setup documentation for installation steps.'
                ))
            if not qimsdk_ok:
                all_ok = False

            # timeout command
            t_ok, t_msg = check_device_timeout(device_client, out=mode_p_probes.get('timeout'))
            add(ok(t_msg) if t_ok else fail(t_msg))
            if not t_ok:
                all_ok = False

            # output dir writable
            odev_ok, odev_msg = check_device_output_dir(device_client, out=mode_p_probes.get('outdir'))
            add(ok(odev_msg) if odev_ok else fail(odev_msg))
            if not odev_ok:
                all_ok = False

            # disk space — WARN
            disk_result = check_device_disk_space(device_client, out=mode_p_probes.get('disk'))
            disk_ok, disk_msg = disk_result[0], disk_result[1]
            is_disk_warn = len(disk_result) == 3 and disk_result[2] == 'warn'
            add(ok(disk_msg) if disk_ok else (warn(disk_msg) if is_disk_warn else fail(disk_msg)))
            if not disk_ok and not is_disk_warn:
                all_ok = False

            # cam-server — WARN only
            cam_ok, cam_msg = check_device_cam_server(device_client, out=mode_p_probes.get('cam'))
            add(ok(cam_msg) if cam_ok else warn(cam_msg))

            # Artifact input files on device (if artifact path provided)
            if artifact_path:
                section('Mode P — Artifact Files on Device')
                # Parse the app entry point for file paths (main.py primary, app.py legacy fallback)
                art = pathlib.Path(artifact_path)
                app_py = art / 'main.py'
                if not app_py.exists():
                    app_py = art / 'app.py'
                readme_md = art / 'README.md'
                input_paths = []
                if app_py.exists():
                    app_text = app_py.read_text(encoding='utf-8', errors='replace')
                    # Extract string literals that look like absolute device paths
                    for m in re.finditer(r'["\'](/(?:home/\w+|root)/[^"\']+)["\']', app_text):
                        p = m.group(1)
                        # Only include paths that look like input files (models, labels, video)
                        if any(p.endswith(ext) for ext in ('.tflite', '.onnx', '.json', '.mp4', '.h264', '.yuv')):
                            if p not in input_paths:
                                input_paths.append(p)
                if not input_paths and readme_md.exists():
                    # Fallback: parse README paths that are NOT output paths
                    readme = readme_md.read_text(encoding='utf-8', errors='replace')
                    for line in readme.splitlines():
                        if re.search(r'output|OUTPUT', line):
                            continue
                        for m in re.finditer(r'`(/(?:home/\w+|root)/[^`]+)`', line):
                            p = m.group(1)
                            if p not in input_paths:
                                input_paths.append(p)
                if not input_paths:
                    add(warn(f'No input file paths found in {app_py.name} — verify input files exist manually.'))
                else:
                    for path in input_paths:
                        expanded = _ssh_run(device_client, f'eval echo {path}').strip() or path
                        exists = _ssh_run(device_client, f'test -f "{expanded}" && echo EXISTS || echo MISSING').strip() == 'EXISTS'
                        if exists:
                            add(ok(f'{expanded}'))
                        else:
                            add(fail(f'{expanded} — not found on device'))
                            all_ok = False

        elif mode == 'M':
            section('Mode M — Post-Process Module Device Checks')

            # Root first: without it nothing below can be written, and the reason is
            # structural (QLI images have no sudo), not something deploy works around.
            root_ok, root_msg = check_device_root(device_client)
            add(ok(root_msg) if root_ok else fail(root_msg))
            if not root_ok:
                all_ok = False

            # The plugin must exist, or no module can ever load on this image.
            pp_ok, pp_msg = check_device_qtimlpostprocess(device_client)
            add(ok(pp_msg) if pp_ok else fail(pp_msg))
            if not pp_ok:
                all_ok = False

            # Optional diagnostics — WARN only.
            tools_result = check_device_module_tools(device_client)
            tools_ok, tools_msg = tools_result[0], tools_result[1]
            tools_warn = len(tools_result) == 3 and tools_result[2] == 'warn'
            add(ok(tools_msg) if tools_ok
                else (warn(tools_msg) if tools_warn else fail(tools_msg)))

            # Model/labels destinations — deploy creates them on demand, so a missing
            # directory is fine; an unwritable parent is not.
            for key, default in (('DEVICE_MODELS_DIR', '/root/models'),
                                 ('DEVICE_LABELS_DIR', '/root/labels')):
                d = os.environ.get(key, '') or default
                probe = _ssh_run(
                    device_client,
                    f'mkdir -p "{d}" 2>/dev/null && touch "{d}/.preflight_write_test" '
                    f'2>/dev/null && rm -f "{d}/.preflight_write_test" && echo OK || echo RO'
                ).strip()
                if 'OK' in probe:
                    add(ok(f'{key}={d} — writable'))
                else:
                    add(fail(f'{key}={d} — cannot create or write. Check the path and '
                             f'that the device filesystem is not read-only.'))
                    all_ok = False

    finally:
        device_client.close()

    # ── 10. Mode C — Linux workstation checks ────────────────────────────────────────
    if mode == 'C':
        section('Mode C — Linux workstation')

        if not linux_workstation_host:
            add(fail('--linux-workstation-host is required for Mode C.'))
            all_ok = False

        # Linux workstation auth method check
        dc_key = os.environ.get('LINUX_WORKSTATION_KEY', '') or None
        dc_password = os.environ.get('LINUX_WORKSTATION_PASSWORD', '') or None
        dc_auth_ok, dc_auth_msg, dc_auth_sev = check_linux_workstation_auth_method(dc_key, dc_password)
        add(ok(dc_auth_msg) if dc_auth_sev == 'ok' else (warn(dc_auth_msg) if dc_auth_sev == 'warn' else fail(dc_auth_msg)))
        if not dc_auth_ok:
            all_ok = False
            stop()
        else:
            dc_tcp_ok, dc_tcp_msg = check_tcp(linux_workstation_host, port=linux_workstation_port)
            add(ok(dc_tcp_msg) if dc_tcp_ok else fail(dc_tcp_msg))
            if not dc_tcp_ok:
                all_ok = False
            else:
                # Open ONE workstation connection and reuse it for every check below
                # (was 4 separate handshakes — ssh, sdk_env, disk, imsdk_dir).
                ws_client, ws_err = _linux_workstation_client(
                    linux_workstation_host, linux_workstation_user, linux_workstation_key_path,
                    password=linux_workstation_password, port=linux_workstation_port)
                if ws_client is None:
                    add(fail(f'SSH login failed for {linux_workstation_user}@'
                             f'{linux_workstation_host}:{linux_workstation_port}: {ws_err}'))
                    all_ok = False
                else:
                  try:
                    dc_ssh_ok, dc_ssh_msg, dc_ls = check_linux_workstation_ssh(
                        linux_workstation_host, linux_workstation_user, linux_workstation_key_path,
                        password=linux_workstation_password, port=linux_workstation_port,
                        client=ws_client
                    )
                    add(ok(dc_ssh_msg) if dc_ssh_ok else fail(dc_ssh_msg))
                    if not dc_ssh_ok:
                        all_ok = False
                    else:
                        add(bold('  Linux workstation home directory:'))
                        for line in dc_ls:
                            add(indent(line))
                        add('')

                        sdk_ok, sdk_msg = check_sdk_env(
                            linux_workstation_host, linux_workstation_user, linux_workstation_key_path,
                            linux_workstation_build_dir, password=linux_workstation_password,
                            port=linux_workstation_port, client=ws_client
                        )
                        # SDK not found is INFO not FAIL — deploy auto-provisions from state 0
                        add(ok(sdk_msg) if sdk_ok else warn(sdk_msg + ' — will be auto-provisioned on first deploy (download + install)'))

                        disk_result = check_linux_workstation_disk(
                            linux_workstation_host, linux_workstation_user, linux_workstation_key_path,
                            build_dir=linux_workstation_build_dir,
                            password=linux_workstation_password,
                            port=linux_workstation_port, client=ws_client
                        )
                        disk_ok, disk_msg = disk_result[0], disk_result[1]
                        is_warn = len(disk_result) == 3 and disk_result[2] == 'warn'
                        add(ok(disk_msg) if disk_ok else (warn(disk_msg) if is_warn else fail(disk_msg)))
                        if not disk_ok and not is_warn:
                            all_ok = False

                        # imsdk_dir: LINUX_WORKSTATION_IMSDK_PATH overrides the derived default
                        derived_imsdk = linux_workstation_imsdk_path.rstrip('/') if linux_workstation_imsdk_path \
                            else (f'{linux_workstation_build_dir}/qimsdk' if linux_workstation_build_dir else None)
                        if derived_imsdk:
                            imsdk_ok, imsdk_msg = check_linux_workstation_imsdk_dir(
                                linux_workstation_host, linux_workstation_user, linux_workstation_key_path,
                                derived_imsdk, password=linux_workstation_password,
                                port=linux_workstation_port, client=ws_client
                            )
                            if imsdk_ok:
                                add(ok(imsdk_msg))
                            elif linux_workstation_imsdk_path:
                                # User pointed at a specific path — missing repo there is a real
                                # problem, not something deploy will silently fix by cloning.
                                add(fail(imsdk_msg + f' — LINUX_WORKSTATION_IMSDK_PATH is set to '
                                                      f'{linux_workstation_imsdk_path}; check the path is correct.'))
                                all_ok = False
                            else:
                                # No override — imsdk not found is INFO not FAIL — deploy auto-provisions via git clone
                                add(warn(imsdk_msg + ' — will be auto-provisioned on first deploy (git clone)'))
                  finally:
                    ws_client.close()

    # ── 11. Mode D — workstation checks (Yocto SDK, standalone C++ build) ─────────
    if mode == 'D':
        section('Mode D — Linux/WSL workstation (Yocto SDK)')

        if not linux_workstation_host:
            add(fail('--linux-workstation-host is required for Mode D.'))
            all_ok = False

        dc_key = os.environ.get('LINUX_WORKSTATION_KEY', '') or None
        dc_password = os.environ.get('LINUX_WORKSTATION_PASSWORD', '') or None
        dc_auth_ok, dc_auth_msg, dc_auth_sev = check_linux_workstation_auth_method(dc_key, dc_password)
        add(ok(dc_auth_msg) if dc_auth_sev == 'ok' else (warn(dc_auth_msg) if dc_auth_sev == 'warn' else fail(dc_auth_msg)))
        if not dc_auth_ok:
            all_ok = False
            stop()
        else:
            dc_tcp_ok, dc_tcp_msg = check_tcp(linux_workstation_host, port=linux_workstation_port)
            add(ok(dc_tcp_msg) if dc_tcp_ok else fail(dc_tcp_msg))
            if not dc_tcp_ok:
                all_ok = False
            else:
                # One pooled workstation connection for every Mode D check below.
                ws_client, ws_err = _linux_workstation_client(
                    linux_workstation_host, linux_workstation_user, linux_workstation_key_path,
                    password=linux_workstation_password, port=linux_workstation_port)
                if ws_client is None:
                    add(fail(f'SSH login failed for {linux_workstation_user}@'
                             f'{linux_workstation_host}:{linux_workstation_port}: {ws_err}'))
                    all_ok = False
                else:
                  try:
                    dc_ssh_ok, dc_ssh_msg, dc_ls = check_linux_workstation_ssh(
                        linux_workstation_host, linux_workstation_user, linux_workstation_key_path,
                        password=linux_workstation_password, port=linux_workstation_port,
                        client=ws_client
                    )
                    add(ok(dc_ssh_msg) if dc_ssh_ok else fail(dc_ssh_msg))
                    if not dc_ssh_ok:
                        all_ok = False
                    else:
                        add(bold('  Workstation home directory:'))
                        for line in dc_ls:
                            add(indent(line))
                        add('')

                        # Yocto SDK + sysroot qimsdk-app-builder resolvability.
                        sdk_ok, sdk_msg, sdk_sev = check_qimsdk_sdk_env(
                            linux_workstation_host, linux_workstation_user, linux_workstation_key_path,
                            linux_workstation_build_dir, password=linux_workstation_password,
                            port=linux_workstation_port, client=ws_client
                        )
                        if sdk_sev == 'ok':
                            add(ok(sdk_msg))
                        elif sdk_sev == 'warn':
                            # Not installed yet → auto-provisioned on first deploy. Where it
                            # comes from depends on LINUX_WORKSTATION_SDK_PATH / _SDK_URL.
                            if linux_workstation_sdk_path:
                                # User pointed at a specific installer — verify it exists there.
                                path_ok, path_msg = check_linux_workstation_path_exists(
                                    linux_workstation_host, linux_workstation_user, linux_workstation_key_path,
                                    linux_workstation_sdk_path, password=linux_workstation_password,
                                    port=linux_workstation_port, client=ws_client
                                )
                                if path_ok:
                                    add(warn(sdk_msg + f' — will be installed on first deploy from '
                                                       f'LINUX_WORKSTATION_SDK_PATH ({linux_workstation_sdk_path})'))
                                else:
                                    add(fail(sdk_msg + f' — LINUX_WORKSTATION_SDK_PATH is set to '
                                                       f'{linux_workstation_sdk_path} but that file was not found '
                                                       f'on the workstation; check the path is correct.'))
                                    all_ok = False
                            else:
                                add(warn(sdk_msg + ' — will be auto-provisioned on first deploy (unzip + install)'))
                        else:
                            add(fail(sdk_msg))
                            all_ok = False

                        disk_result = check_linux_workstation_disk(
                            linux_workstation_host, linux_workstation_user, linux_workstation_key_path,
                            build_dir=linux_workstation_build_dir,
                            password=linux_workstation_password,
                            port=linux_workstation_port, client=ws_client
                        )
                        disk_ok, disk_msg = disk_result[0], disk_result[1]
                        is_warn = len(disk_result) == 3 and disk_result[2] == 'warn'
                        add(ok(disk_msg) if disk_ok else (warn(disk_msg) if is_warn else fail(disk_msg)))
                        if not disk_ok and not is_warn:
                            all_ok = False
                  finally:
                    ws_client.close()

    # ── Summary ───────────────────────────────────────────────────────────────
    add('')
    add(bold('-' * 64))
    if all_ok:
        add(f'{GREEN}{BOLD}  All checks passed. Ready to deploy.{RESET}')
    else:
        add(f'{RED}{BOLD}  One or more checks FAILED. Resolve the issues above and re-run.{RESET}')
    add(bold('-' * 64))
    add('')

    print('\n'.join(lines))

    # On a clean pass, record a short-lived marker so an opt-in fast-path run for
    # the same mode+config can skip the full suite (batch/eval). No-op unless the
    # fast path is enabled, so a normal run writes nothing.
    if all_ok and _fast_preflight_enabled():
        _preflight_cache_write(mode)

    return 0 if all_ok else 1


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='qimsdk-deploy pre-flight check')
    parser.add_argument('--mode', required=True, choices=['A', 'B', 'C', 'P', 'D', 'M'],
                        help='Deploy mode: A (gst-launch), B (Ubuntu on-device build), C (host build, '
                             'gstreamer-app-builder), P (Python qimsdk app), D (host build, cpp-app-builder), '
                             'M (post-process module — local cross-compile + device install)')
    parser.add_argument('--device-ip',   default=os.environ.get('DEVICE_IP', ''),
                        help='Device IP (or DEVICE_IP in configs/.env)')
    parser.add_argument('--device-user', default=os.environ.get('DEVICE_USER', ''),
                        help='Device SSH user (or DEVICE_USER in configs/.env)')
    parser.add_argument('--host-key',    default=os.environ.get('HOST_KEY', ''),
                        help='SSH host key fingerprint (or HOST_KEY in configs/.env)')
    parser.add_argument('--source-root', default=os.environ.get('SOURCE_ROOT', ''),
                        help='Mode B: QIMSDK source root on device (or SOURCE_ROOT in configs/.env)')
    parser.add_argument('--linux-workstation-host', default=os.environ.get('LINUX_WORKSTATION_HOST', ''),
                        help='Mode C/D: Linux/WSL workstation hostname or IP')
    parser.add_argument('--linux-workstation-user', default=os.environ.get('LINUX_WORKSTATION_USER', ''),
                        help='Mode C/D: Linux/WSL workstation SSH user')
    parser.add_argument('--linux-workstation-key',  default=os.environ.get('LINUX_WORKSTATION_KEY', ''),
                        help='Mode C/D: SSH key path for the workstation (optional if LINUX_WORKSTATION_PASSWORD set)')
    parser.add_argument('--linux-workstation-password', default=os.environ.get('LINUX_WORKSTATION_PASSWORD', ''),
                        help='Mode C/D: SSH password for the workstation (LINUX_WORKSTATION_PASSWORD in configs/.env)')
    parser.add_argument('--linux-workstation-build-dir',
                        default=os.environ.get('LINUX_WORKSTATION_BUILD_DIR', ''),
                        help='Mode C/D: build/workspace dir on the workstation (LINUX_WORKSTATION_BUILD_DIR)')
    parser.add_argument('--linux-workstation-imsdk-path',
                        default=os.environ.get('LINUX_WORKSTATION_IMSDK_PATH', ''),
                        help='Mode C: path on the workstation to an existing qimsdk clone '
                             '(LINUX_WORKSTATION_IMSDK_PATH). If unset, checks the default derived location.')
    parser.add_argument('--linux-workstation-sdk-path',
                        default=os.environ.get('LINUX_WORKSTATION_SDK_PATH', ''),
                        help='Mode C/D: path on the workstation to an SDK installer already present — '
                             '.zip or .sh (LINUX_WORKSTATION_SDK_PATH). If unset, SDK is auto-provisioned.')
    parser.add_argument('--linux-workstation-port',
                        default=int(os.environ.get('LINUX_WORKSTATION_PORT', '22') or '22'),
                        type=int,
                        help='Mode C/D: SSH port on the workstation (LINUX_WORKSTATION_PORT, default 22; WSL typically 2222)')
    parser.add_argument('--artifact-path', default=os.environ.get('ARTIFACT_PATH', ''),
                        help='Optional: path to local artifact folder to verify before deploy')
    parser.add_argument('--output-dir',  default=os.environ.get('DEPLOY_OUTPUT_DIR', ''),
                        help='Local directory for pulled logs and output files (or DEPLOY_OUTPUT_DIR in configs/.env)')
    parser.add_argument('--fast', action='store_true',
                        help='Opt-in batch/eval fast path: skip the full preflight when one passed '
                             'recently for this exact mode+configs/.env (TTL '
                             f'{_PREFLIGHT_TTL}s). Equivalent to QIMSDK_DEPLOY_FAST_PREFLIGHT=1. '
                             'Off by default — the full preflight always runs otherwise.')
    args = parser.parse_args()

    if args.fast:
        os.environ['QIMSDK_DEPLOY_FAST_PREFLIGHT'] = '1'

    # ── Mandatory field checks — fail immediately with exact fix instruction ───
    errors = []
    if not args.device_ip:
        errors.append('DEVICE_IP is not set.')
    if not args.device_user:
        errors.append('DEVICE_USER is not set.')
    if not os.environ.get('DEVICE_PASSWORD', '') and not os.environ.get('DEVICE_KEY', ''):
        errors.append('No device auth — set DEVICE_KEY or DEVICE_PASSWORD in configs/.env.')
    if not args.output_dir:
        errors.append('DEPLOY_OUTPUT_DIR is not set.')
    if args.mode in ('C', 'D') and not args.linux_workstation_host:
        errors.append(f'LINUX_WORKSTATION_HOST is not set (required for Mode {args.mode}).')
    if args.mode in ('C', 'D') and not (os.environ.get('LINUX_WORKSTATION_PASSWORD','') or args.linux_workstation_key):
        errors.append(f'LINUX_WORKSTATION_PASSWORD or LINUX_WORKSTATION_KEY is not set (required for Mode {args.mode}).')
    if args.mode in ('C', 'D') and not args.linux_workstation_build_dir:
        errors.append(f'LINUX_WORKSTATION_BUILD_DIR is not set (required for Mode {args.mode}).')
    if args.mode in ('C', 'D') and args.linux_workstation_build_dir and not args.linux_workstation_build_dir.startswith('/'):
        errors.append(f'LINUX_WORKSTATION_BUILD_DIR must be an absolute path starting with / — got: {args.linux_workstation_build_dir}')

    if errors:
        print(f'\n{RED}{BOLD}  Cannot run preflight — required config is missing:{RESET}')
        for e in errors:
            print(f'  {RED}[FAIL]{RESET}  {e}')
        print(f'\n  Create or update configs/.env in the repo root. See SKILL.md for the full template.\n')
        sys.exit(1)

    sys.exit(run(
        mode=args.mode,
        device_ip=args.device_ip,
        device_user=args.device_user,
        host_key=args.host_key,
        source_root=args.source_root,
        linux_workstation_host=args.linux_workstation_host,
        linux_workstation_user=args.linux_workstation_user,
        linux_workstation_key_path=args.linux_workstation_key,
        linux_workstation_password=args.linux_workstation_password or os.environ.get('LINUX_WORKSTATION_PASSWORD', '') or None,
        linux_workstation_build_dir=args.linux_workstation_build_dir,
        linux_workstation_port=args.linux_workstation_port,
        artifact_path=args.artifact_path,
        output_dir=args.output_dir,
        linux_workstation_imsdk_path=args.linux_workstation_imsdk_path or None,
        linux_workstation_sdk_path=args.linux_workstation_sdk_path or None,
    ))
