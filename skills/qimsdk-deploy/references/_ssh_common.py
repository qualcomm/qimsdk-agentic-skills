# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause-Clear

"""Shared SSH + log/output helpers for the pipeline deploy modes (A/B/C/D/P).

Before this module each of deploy_mode_{a,b,c,d,p}.py carried its own near-identical
copies of the device SSH wrapper, the workstation SSH wrapper, the sudo helper, the
`configs/.env` loader, the benign-noise lists, the log scanner, the moov-atom /
RTSP checks, and the small result-file helpers — ~1000 duplicated lines. They now
all live here, once.

Behaviour is preserved exactly: the per-mode differences that mattered
(benign-noise tiers, prefix- vs token-based ERROR matching, per-mode SIGSEGV
wording) are expressed as *parameters*, not forks. `scan_log` takes the benign
list + error-token set + crash messages the caller used before, so each mode gets
byte-identical results.

Mode M (deploy_mode_m.py) intentionally does NOT use this module: it must run on a
stdlib-only, SDK-shadowed `python3`, redacts a password into result.json via a
config object, and uses a different run()/timeout contract. Its small amount of
duplication is the price of that isolation.

paramiko is imported lazily inside the methods that need it, so importing this
module never requires paramiko at module load (matches the old per-file pattern).
"""

import os
import re
import sys
import json
import base64
import hashlib
import pathlib
import posixpath
import warnings


# ── configs/.env loader ────────────────────────────────────────────────────────

def load_dotenv():
    """Load configs/.env into os.environ. Shell env takes precedence over .env.

    Search order for configs/.env:
      1. Walk up from CWD — the user's working directory has priority
      2. Walk up from this file — fallback for in-repo / installed-skill runs
    Returns the repo root (the dir that contained configs/.env), or CWD if none.
    """
    cwd = pathlib.Path.cwd()
    here = pathlib.Path(__file__).resolve().parent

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


# ── Benign GStreamer log noise — never counted as real errors ──────────────────
# These appear in normal, healthy runs; reporting them as errors would mislead.

BENIGN_BASE = [
    'MapGbmBufInfoAddress: Mmap failed',
    'Failed to initialize Wayland EGL display',  # harmless if no display
    'Failed to initialize X11 EGL display',
    'SetupXcbConnection: Failed to get xcb connection',
    'Initialize: Failed to setup xcb connection',
    'tiling.h WARNING',
    'concat_opts WARNING',
    'Internal data stream error',   # normal with mp4mux + gst-launch -e flag at EOS
    'Got EOS from element',
    'MESA-LOADER: failed to retrieve device information',
    'failed to get driver name',
]

# Modes C/D/P additionally tolerate QNN HTP init + GEM/DMA buffer noise that shows
# up on multi-stream / camera pipelines.
BENIGN_EXTENDED = BENIGN_BASE + [
    'Failed to set RPC polling time',    # benign QNN HTP init noise on multi-stream pipelines
    'Failed to set rpc polling',         # same
    'Failed to set powerConfig',         # same
    'bo cpu address failed',             # benign GEM/DMA noise on Qualcomm devices
    'GEM Handle for BO=',                # buffer object cleanup during shutdown
]


# ── Device SSH session (key or password auth, host-key pinning) ────────────────

class SSH:
    """
    Minimal Paramiko SSH wrapper for deploy operations against the target device.
    Verifies host key fingerprint on connect.
    Auth priority: key_path (if set and file exists) -> password -> fail.
    All commands run through run(); all file transfers through push()/pull().
    """

    def __init__(self, ip, user, host_key_fp, password=None, key_path=None):
        self.ip          = ip
        self.user        = user
        self.password    = password
        self.key_path    = str(pathlib.Path(key_path).expanduser()) if key_path else None
        self.host_key_fp = (host_key_fp or '').strip()
        self._client     = None
        self._sftp       = None

    def connect(self):
        try:
            import paramiko
            warnings.filterwarnings('ignore', category=UserWarning, module='paramiko')
        except ImportError:
            raise RuntimeError('paramiko not installed. Run: pip install paramiko')

        if self._client and self._client.get_transport() and \
                self._client.get_transport().is_active():
            return

        use_key = bool(self.key_path and pathlib.Path(self.key_path).exists())
        if use_key and sys.platform != 'win32':
            key_stat = pathlib.Path(self.key_path).stat()
            key_mode = key_stat.st_mode & 0o777
            if key_mode & 0o077:  # world or group readable/writable
                raise RuntimeError(
                    f'SSH key {self.key_path} has insecure permissions {oct(key_mode)}. '
                    f'Fix with: chmod 600 "{self.key_path}"'
                )
        if not use_key and not self.password:
            raise RuntimeError(
                'No SSH auth configured — set DEVICE_KEY or DEVICE_PASSWORD in configs/.env\n'
                '  See ssh-setup.md for setup instructions.'
            )

        expected_fp = self.host_key_fp

        class _FPPolicy(paramiko.MissingHostKeyPolicy):
            def missing_host_key(self, client, hostname, key):
                actual = 'SHA256:' + base64.b64encode(
                    hashlib.sha256(key.asbytes()).digest()
                ).rstrip(b'=').decode()
                if expected_fp and actual != expected_fp:
                    raise paramiko.SSHException(
                        f'Host key mismatch for {hostname}: '
                        f'got {actual}, expected {expected_fp}.'
                    )

        import paramiko
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(_FPPolicy())
        try:
            client.connect(
                self.ip, username=self.user,
                key_filename=self.key_path if use_key else None,
                password=self.password if not use_key else None,
                timeout=15, banner_timeout=20, auth_timeout=15,
                allow_agent=False, look_for_keys=False,
            )
        except paramiko.AuthenticationException:
            auth_type = 'key' if use_key else 'password'
            fallback_hint = (
                ' Try password auth: set DEVICE_PASSWORD and remove DEVICE_KEY.'
                if use_key else
                ' Try key auth: set DEVICE_KEY — see ssh-setup.md.'
            )
            raise RuntimeError(
                f'SSH {auth_type} authentication failed for {self.user}@{self.ip}.{fallback_hint}'
            )
        self._client = client
        self._sftp   = client.open_sftp()
        auth_label = f'key ({pathlib.Path(self.key_path).name})' if use_key else 'password'
        print(f'  [ssh]  Connected to {self.user}@{self.ip} ({auth_label})', flush=True)

    def close(self):
        if self._sftp:
            try: self._sftp.close()
            except Exception: pass
            self._sftp = None
        if self._client:
            try: self._client.close()
            except Exception: pass
            self._client = None

    def run(self, cmd, timeout=30):
        """
        Run a command. Returns (stdout_str, stderr_str, exit_code).

        Uses a recv() polling loop with a wall-clock deadline. This handles
        long-running commands (e.g. a 15s pipeline) correctly — blocking
        stdout.read() with a per-read timeout drops output on long runs.
        """
        import time
        self.connect()
        stdin, stdout, stderr = self._client.exec_command(cmd)
        channel = stdout.channel

        deadline = time.time() + timeout
        chunks = []
        while True:
            if channel.recv_ready():
                data = channel.recv(65536)
                if data:
                    chunks.append(data)
                    continue
            if channel.closed and not channel.recv_ready():
                break
            if time.time() > deadline:
                channel.close()
                break
            time.sleep(0.05)

        out = b''.join(chunks).decode('utf-8', errors='replace').strip()

        err_chunks = []
        while channel.recv_stderr_ready():
            data = channel.recv_stderr(65536)
            if data:
                err_chunks.append(data)
        err = b''.join(err_chunks).decode('utf-8', errors='replace').strip()

        rc = channel.recv_exit_status()
        return out, err, rc

    def push_bytes(self, content_bytes, remote_path):
        """Push bytes directly to a remote path via SFTP (no temp file needed)."""
        self.connect()
        remote_dir = posixpath.dirname(remote_path)
        if remote_dir:
            self.run(f"mkdir -p '{remote_dir}'")
        with self._sftp.open(remote_path, 'wb') as f:
            f.write(content_bytes)

    def push(self, local_path, remote_path):
        """Push a local file to device via SFTP."""
        self.connect()
        remote_dir = posixpath.dirname(remote_path)
        if remote_dir:
            self.run(f"mkdir -p '{remote_dir}'")
        lp = local_path
        if sys.platform == 'win32' and not str(lp).startswith('\\\\?\\'):
            lp = '\\\\?\\' + os.path.abspath(str(lp))
        self._sftp.put(str(lp), remote_path)

    def pull(self, remote_path, local_path):
        """Pull a file from device to local via SFTP."""
        self.connect()
        local_path = pathlib.Path(local_path)
        local_path.parent.mkdir(parents=True, exist_ok=True)
        lp = str(local_path)
        if sys.platform == 'win32' and not lp.startswith('\\\\?\\'):
            lp = '\\\\?\\' + os.path.abspath(lp)
        self._sftp.get(remote_path, lp)

    def file_size(self, remote_path):
        """Return remote file size in bytes, or 0 if missing/empty/inaccessible."""
        out, _, _ = self.run(f"stat -c%s '{remote_path}' 2>/dev/null || echo 0")
        try:
            return int(out.strip())
        except ValueError:
            return 0


# ── Workstation SSH session (Mode C/D — key or password auth) ──────────────────

class SSHKey:
    """Paramiko SSH wrapper for the Linux workstation — key auth or password auth.

    run() combines stdout+stderr into the first return value (git and friends
    write to stderr) and uses a blocking read with no per-recv deadline, so a
    multi-GB wget/clone is governed by the caller's command, not a socket timeout.
    """
    def __init__(self, host, user, key_path=None, password=None, port=22):
        self.host = host
        self.user = user
        self.port = int(port) if port else 22
        self.key_path = pathlib.Path(key_path).expanduser() if key_path else None
        self.password = password
        self._client = None
        self._sftp = None

    def connect(self):
        import paramiko
        warnings.filterwarnings('ignore', category=UserWarning, module='paramiko')
        if self._client and self._client.get_transport() and \
                self._client.get_transport().is_active():
            return
        client = paramiko.SSHClient()
        _seen_fp = []

        class _LogFPPolicy(paramiko.MissingHostKeyPolicy):
            def missing_host_key(self, c, hostname, key):
                fp = 'SHA256:' + base64.b64encode(
                    hashlib.sha256(key.asbytes()).digest()
                ).rstrip(b'=').decode()
                _seen_fp.append(fp)
                c.get_host_keys().add(hostname, key.get_name(), key)

        client.set_missing_host_key_policy(_LogFPPolicy())
        use_key = self.key_path and self.key_path.exists()
        if not use_key and not self.password:
            raise RuntimeError(
                f'No auth available for Linux workstation {self.host}: '
                f'key not found at {self.key_path} and LINUX_WORKSTATION_PASSWORD not set.\n'
                '  See ssh-setup.md Step C'
            )
        try:
            client.connect(
                self.host, port=self.port, username=self.user,
                key_filename=str(self.key_path) if use_key else None,
                password=self.password if not use_key else None,
                timeout=15, banner_timeout=20, auth_timeout=15,
                allow_agent=False, look_for_keys=False,
            )
        except paramiko.AuthenticationException:
            auth_type = 'key' if use_key else 'password'
            fallback_hint = (
                ' Try password: set LINUX_WORKSTATION_PASSWORD.'
                if use_key else
                ' Try key auth: set LINUX_WORKSTATION_KEY — see ssh-setup.md Step C.'
            )
            raise RuntimeError(
                f'SSH {auth_type} authentication failed for {self.user}@{self.host}:{self.port}.{fallback_hint}'
            )
        self._client = client
        self._sftp = client.open_sftp()
        auth_label = f'key ({self.key_path.name})' if use_key else 'password'
        fp_note = f' [host key: {_seen_fp[0]}]' if _seen_fp else ''
        print(f'  [ssh-dc] Connected to {self.user}@{self.host}:{self.port} ({auth_label}){fp_note}', flush=True)

    def close(self):
        if self._sftp:
            try: self._sftp.close()
            except Exception: pass
            self._sftp = None
        if self._client:
            try: self._client.close()
            except Exception: pass
            self._client = None

    def run(self, cmd, timeout=30):
        self.connect()
        stdin, stdout, stderr = self._client.exec_command(cmd)
        stdout.channel.settimeout(None)  # blocking — no per-recv deadline
        out = stdout.read().decode('utf-8', errors='replace')
        err = stderr.read().decode('utf-8', errors='replace')
        rc  = stdout.channel.recv_exit_status()
        return (out + err).strip(), '', rc

    def push_bytes(self, content_bytes, remote_path):
        self.connect()
        remote_dir = posixpath.dirname(remote_path)
        if remote_dir:
            self.run(f"mkdir -p '{remote_dir}'")
        with self._sftp.open(remote_path, 'wb') as f:
            f.write(content_bytes)

    def push(self, local_path, remote_path):
        self.connect()
        remote_dir = posixpath.dirname(remote_path)
        if remote_dir:
            self.run(f"mkdir -p '{remote_dir}'")
        lp = local_path
        if sys.platform == 'win32' and not str(lp).startswith('\\\\?\\'):
            lp = '\\\\?\\' + os.path.abspath(str(lp))
        self._sftp.put(str(lp), remote_path)

    def pull(self, remote_path, local_path):
        self.connect()
        local_path = pathlib.Path(local_path)
        local_path.parent.mkdir(parents=True, exist_ok=True)
        lp = str(local_path)
        if sys.platform == 'win32' and not lp.startswith('\\\\?\\'):
            lp = '\\\\?\\' + os.path.abspath(lp)
        self._sftp.get(remote_path, lp)

    def pull_to_bytes(self, remote_path):
        self.connect()
        import io as _io
        buf = _io.BytesIO()
        self._sftp.getfo(remote_path, buf)
        return buf.getvalue()

    def file_size(self, remote_path):
        out, _, _ = self.run(f"stat -c%s '{remote_path}' 2>/dev/null || echo 0")
        try:
            return int(out.strip())
        except ValueError:
            return 0


# ── sudo helper ────────────────────────────────────────────────────────────────

def sudo_run(ssh, cmd, password, timeout=30):
    """Run a sudo command without exposing the password in `ps aux`.

    If password provided: uses exec_command with sudo -S and a stdin write.
    If no password (NOPASSWD device): uses ssh.run('sudo bash -c cmd').
    """
    import shlex as _shlex
    if not password:
        return ssh.run(f'sudo bash -c {_shlex.quote(cmd)}', timeout=timeout)

    ssh.connect()
    stdin, stdout, stderr = ssh._client.exec_command(
        f'sudo -S bash -c {_shlex.quote(cmd)}', timeout=timeout
    )
    stdin.write(password + '\n')
    stdin.flush()
    stdin.close()
    out_bytes = stdout.read()
    err_bytes = stderr.read()
    rc = stdout.channel.recv_exit_status()
    return (
        out_bytes.decode('utf-8', errors='replace'),
        err_bytes.decode('utf-8', errors='replace'),
        rc
    )


# ── Log scanning ────────────────────────────────────────────────────────────────

_PLAYING_RE = re.compile(
    r'\[STATE\].*PLAYING'                               # qti IMSDK / qimsdk-python [STATE] form
    r'|Setting pipeline to PLAYING'                     # gst-launch form
    r'|Pipeline state changed from PAUSED to PLAYING'   # C/C++ app form
    r'|State changed.*PAUSED.*PLAYING'                  # generic
)


def scan_log(log_text, benign, error_tokens=None,
             sigsegv_msg='Pipeline crashed with SIGSEGV during preroll. '
                         'This is a device state issue (GPU/driver memory corruption), not a pipeline bug.',
             sigabrt_msg='Pipeline crashed with SIGABRT.'):
    """
    Parse GStreamer / qti app output. Returns (playing_reached, real_error_lines, crash_reason).

    PLAYING detection uses the union of every mode's known forms — a superset is
    safe (it can only *find* PLAYING, and the patterns are specific).

    Error lines are kept unless they match an entry in `benign`:
      - error_tokens is None  -> a line counts only if it startswith('ERROR:')
                                   (Modes A/B/C/D).
      - error_tokens is a set -> a line counts if any token appears in its upper()
                                   form (Mode P uses ('ERROR', 'CRITICAL')).

    crash_reason is set on SIGSEGV/SIGABRT (dirty device state, not a code bug);
    the exact wording is the caller's, passed in so result.json is unchanged.
    """
    playing = bool(_PLAYING_RE.search(log_text))

    crash_reason = None
    if 'Caught SIGSEGV' in log_text:
        crash_reason = sigsegv_msg
    elif 'Caught SIGABRT' in log_text:
        crash_reason = sigabrt_msg

    errors = []
    for line in log_text.splitlines():
        stripped = line.strip()
        if error_tokens is None:
            if not stripped.startswith('ERROR:'):
                continue
        else:
            up = stripped.upper()
            if not any(tok in up for tok in error_tokens):
                continue
        if any(b in stripped for b in benign):
            continue
        errors.append(stripped)

    return playing, errors, crash_reason


# ── Output / MP4 / RTSP helpers ──────────────────────────────────────────────────

def check_moov_atom(ssh, output_path):
    """
    Verify output_path is a finalized, playable MP4 via gst-discoverer-1.0 — the
    same demuxer logic a real player uses, rather than grep'ing raw bytes for
    "moov". By the time this is called the run has returned (SIGINT -> EOS -> NULL
    on-device), so mp4mux has written its trailer synchronously; one check is
    enough. Returns True if valid.
    """
    disco_out, _, disco_rc = ssh.run(f"gst-discoverer-1.0 '{output_path}' 2>&1")
    return disco_rc == 0 and 'Duration:' in disco_out


def check_rtsp_listening(ssh, port_hex='22C4'):
    """
    Device-side check that something is LISTEN-ing on the given port (default
    8900 = 0x22C4, the qtirtspbin default), read straight from /proc/net/tcp
    (more reliable than netstat/ss on a minimal QLI rootfs). Field 1 is
    'local_address' as HEXIP:HEXPORT, field 3 is 'st'; 0A = TCP_LISTEN.
    """
    out, _, _ = ssh.run("cat /proc/net/tcp 2>/dev/null")
    for line in out.splitlines():
        fields = line.split()
        if len(fields) < 4:
            continue
        local_addr, state = fields[1], fields[3]
        if ':' not in local_addr:
            continue
        _, _, lport = local_addr.partition(':')
        if lport.upper() == port_hex.upper() and state.upper() == '0A':
            return True
    return False


def wayland_prefix(with_opencl=True):
    """Env prefix computed before every run: optional OpenCL ICD, raise fd limit,
    and discover the Wayland socket under /run (the compositor may run as a
    different uid). `with_opencl` matches Mode D's prefix; others omit it."""
    ocl = 'export OCL_ICD_FILENAMES=/usr/lib/libOpenCL_adreno.so.1 && ' if with_opencl else ''
    return (
        f'{ocl}'
        'ulimit -n 10000 && '
        'WS=$(find /run -maxdepth 3 -name "wayland-*" ! -name "*.lock" 2>/dev/null | head -1) && '
        'export XDG_RUNTIME_DIR=$(dirname "$WS") && '
        'export WAYLAND_DISPLAY=$(basename "$WS")'
    )


def artifact_output_dir(deploy_output_dir, artifact_name):
    d = pathlib.Path(deploy_output_dir) / artifact_name
    d.mkdir(parents=True, exist_ok=True)
    return d


def write_result(out_dir, result):
    """Write result.json. Always called — even on failure."""
    p = pathlib.Path(out_dir) / 'result.json'
    p.write_text(json.dumps(result, indent=2), encoding='utf-8')
    return str(p)


def human_size(n):
    for unit in ('bytes', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return f'{n:.1f} {unit}' if unit != 'bytes' else f'{n} bytes'
        n /= 1024


def step(result, name, status, detail=None):
    """Update a step entry in result['steps'] by name."""
    for s in result['steps']:
        if s['step'] == name:
            s['status'] = status
            s['detail'] = detail
            return
