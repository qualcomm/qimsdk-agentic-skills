#!/usr/bin/env python3
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause-Clear

"""
deploy_mode_c.py — Host-build a C app artifact on a Linux workstation,
deploy the ARM64 binary to a QLI/Yocto device, and run it.

Mode C uses TWO SSH connections:
  - ssh_dc  : Paramiko key-auth connection to Linux workstation (Linux x86_64)
  - ssh_dev : Paramiko password-auth connection to QLI device (same as Mode A/B)

Usage:
  python3 deploy_mode_c.py \\
      --artifact-path outputs/qimsdk-gstreamer-dev/c-app/gst-qimsdk-object-detection

Credentials from configs/.env (DEVICE_IP, DEVICE_USER, DEVICE_PASSWORD, HOST_KEY,
LINUX_WORKSTATION_HOST, LINUX_WORKSTATION_USER, LINUX_WORKSTATION_BUILD_DIR).
See SKILL.md for the full .env template.

Output per artifact:
  <DEPLOY_OUTPUT_DIR>/<artifact-name>/
  ├── device.log    — full app stdout/stderr (always written)
  ├── build.log     — cmake + cross-build output (always written if build attempted)
  ├── result.json   — structured result dict (always written)
  └── output.<ext>  — pulled output file    (if app has a filesink)

Exits 0 if build passed, PLAYING reached and no real errors, 1 otherwise.

What this script does NOT do:
  - Diagnose why a build or run failed
  - Suggest code fixes or CMake changes
  - Retry failed builds or runs
  - Modify source files before pushing
  Those are the user's responsibility. This script host-builds, deploys, runs, reports, and pulls.
"""

import argparse
import json
import os
import pathlib
import posixpath
import re
import shlex
import sys
import threading
import time

# Force UTF-8 stdout/stderr on Windows (cp1252 default rejects box-drawing and non-ASCII chars).
# Only do this when running as __main__ — replacing sys.stdout at import time causes
# ValueError('I/O operation on closed file') at CPython shutdown when used as a module.
if sys.platform == 'win32' and __name__ == '__main__':
    # Reconfigure in place rather than wrapping .buffer in a NEW TextIOWrapper —
    # the latter orphans the original stream, whose buffer is closed at interpreter
    # shutdown, raising 'I/O operation on closed file' / 'lost sys.stderr' (seen when
    # a test imports this module).
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding='utf-8', errors='replace')
        except (AttributeError, ValueError):
            pass


def _ensure_paramiko():
    """Self-heal into the dedicated venv preflight_check.py's install_requirements()
    creates when pip refuses a system-wide install (externally-managed-environment,
    PEP 668) -- so running this script standalone doesn't need a manual venv."""
    try:
        import paramiko  # noqa: F401
        return
    except ImportError:
        pass
    venv_py = pathlib.Path.home() / '.cache' / 'qimsdk-deploy' / '.venv' / (
        'Scripts/python.exe' if sys.platform == 'win32' else 'bin/python3')
    if venv_py.exists() and os.environ.get('_QIMSDK_DEPLOY_VENV_RETRY') != '1':
        os.environ['_QIMSDK_DEPLOY_VENV_RETRY'] = '1'
        os.execv(str(venv_py), [str(venv_py)] + sys.argv)
    raise RuntimeError(
        'paramiko not installed. Run preflight_check.py first (it self-heals into '
        'a dedicated venv on externally-managed-environment systems), or: '
        'pip install paramiko'
    )


_ensure_paramiko()

# Ensure workspace_setup_c and workspace_state (same directory) are importable
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))


# ── Device path constants ──────────────────────────────────────────────────────
_SAMPLE_APPS_SUBDIR = 'gst-sample-apps'
_INSTALL_BINDIR     = '/usr/bin'
_GST_SUBDIR         = 'gstreamer'  # qimsdk repo: gst-sample-apps lives under gstreamer/, not repo root
# Output dir is derived from the artifact's parsed output_path at deploy time.
# This fallback is used only when no output path is found in the artifact README.
_OUTPUT_MEDIA_DIR   = '/root/Downloads/qimsdk_samples/media/output'


# ── .env loader ───────────────────────────────────────────────────────────────

# Shared SSH + log/output helpers (was duplicated per mode — see _ssh_common.py).
from _ssh_common import (
    load_dotenv as _load_dotenv,
    SSH as _SSH,
    SSHKey as _SSH_Key,
    sudo_run as _sudo_run,
    check_moov_atom as _check_moov_atom,
    check_rtsp_listening as _check_rtsp_port_listening,
    artifact_output_dir as _artifact_output_dir,
    write_result as _write_result,
    human_size as _human_size,
    step as _step,
    BENIGN_EXTENDED as _BENIGN,
)


REPO_ROOT = _load_dotenv()


# ── Benign GStreamer log noise — never counted as real errors ──────────────────
# These appear in normal healthy runs. Reporting them as errors would be misleading.

# ── Artifact metadata parsing ─────────────────────────────────────────────────

def _parse_artifact(artifact_path, device_user=None):
    """
    Parse CMakeLists.txt and README.md from artifact folder locally.
    Returns dict with: binary_name, source_type, output_path, output_paths, rtsp_out.
    Raises ValueError with exact message if binary name cannot be extracted.
    """
    art = pathlib.Path(artifact_path)
    cmake_file = art / 'CMakeLists.txt'
    readme_file = art / 'README.md'

    if not cmake_file.exists():
        raise ValueError(f'CMakeLists.txt not found in {artifact_path}')

    cmake_text = cmake_file.read_text(encoding='utf-8', errors='replace')

    # Extract binary name from: set(GST_EXAMPLE_BIN <name>)
    m = re.search(r'set\s*\(\s*GST_EXAMPLE_BIN\s+(\S+)\s*\)', cmake_text)
    if not m:
        raise ValueError(
            f'GST_EXAMPLE_BIN not found in CMakeLists.txt — '
            f'expected: set(GST_EXAMPLE_BIN <name>)'
        )
    binary_name = m.group(1)

    # Source type: prefer main.c (authoritative source element); fall back to the
    # README keyword only when main.c names no recognizable source (avoids a
    # false "camera" match on phrases like "no camera required").
    source_type = 'file-source'

    main_c = art / 'main.c'
    main_text = main_c.read_text(encoding='utf-8', errors='replace') if main_c.exists() else ''
    main_has_camera = bool(re.search(r'\bqtiqmmfsrc\b|\bqticamsrc\b', main_text))
    main_has_known_source = main_has_camera or bool(
        re.search(r'\bvideotestsrc\b|\bfilesrc\b|\bappsrc\b', main_text))
    if main_has_camera:
        source_type = 'camera'

    # RTSP-out detection: qtirtspbin is a serving sink (streams instead of/besides
    # writing a file).
    rtsp_out = bool(re.search(r'\bqtirtspbin\b', main_text))

    # ALL filesink locations straight from main.c are authoritative for output
    # paths, order-preserved and de-duplicated. output_path stays a scalar for
    # back-compat = the first one found.
    output_paths = []
    for loc in re.findall(r'"location"\s*,\s*"(/(?:root|home/\w+|tmp)/[^"]+)"', main_text):
        loc = loc.strip()
        if loc not in output_paths:
            output_paths.append(loc)

    if readme_file.exists():
        readme = readme_file.read_text(encoding='utf-8', errors='replace')

        if not main_has_known_source and re.search(
                r'\bqtiqmmfsrc\b|\bqticamsrc\b|\bcamera\b', readme, re.IGNORECASE):
            source_type = 'camera'

        if not output_paths:
            # Absolute-path form first ('/root/...', '/home/user/...', '/tmp/...').
            m_out = re.search(
                r'(?:OUTPUT_FILE[^|]*\|[^|`/]*|output[\w\s]*[|:]\s*|location\s*=\s*)'
                r'[`\s]*(/(?:root|home/\w+|tmp)/[^\s`|<>\'\"\\]+)',
                readme,
                re.IGNORECASE
            )
            if m_out:
                output_paths.append(m_out.group(1).strip())
            else:
                # $HOME-relative form (main.c's filesink location is set via a C
                # variable, not an inline literal, so the main.c regex above never
                # matches — this is the only place the real path is documented).
                # Anchored to the OUTPUT_FILE row specifically — an unanchored
                # $HOME/... search would match INPUT_FILE/MODEL_PATH/LABELS_PATH
                # rows first, since $HOME-relative paths are used for all of them.
                # Resolve $HOME using device_user, same convention as C source:
                # root -> /root, otherwise -> /home/{user}.
                m_home = re.search(
                    r'OUTPUT_FILE[^|]*\|[^|`/]*\|[`\s]*\$HOME(/[^\s`|<>\'\"\\]+)',
                    readme,
                    re.IGNORECASE
                )
                if m_home and device_user:
                    home_dir = '/root' if device_user == 'root' else f'/home/{device_user}'
                    output_paths.append(f'{home_dir}{m_home.group(1).strip()}')

    output_path = output_paths[0] if output_paths else None

    return {
        'binary_name': binary_name,
        'source_type': source_type,
        'output_path': output_path,
        'output_paths': output_paths,
        'rtsp_out': rtsp_out,
    }


# ── Log scanning ──────────────────────────────────────────────────────────────

def _scan_log(log_text):
    """
    Parse GStreamer C app output. Returns (playing_reached, real_error_lines, crash_reason).

    PLAYING detection covers both log formats:
      gst-launch: 'Setting pipeline to PLAYING ...'
      C app:      'Pipeline state changed from PAUSED to PLAYING'

    ERROR lines are filtered against _BENIGN — benign noise is never reported.

    crash_reason is set if the process crashed (SIGSEGV etc.) — this means dirty
    device state, not a pipeline bug. The caller should surface it clearly.
    """
    playing = bool(re.search(
        r'Setting pipeline to PLAYING'
        r'|Pipeline state changed from PAUSED to PLAYING'
        r'|State changed.*PAUSED.*PLAYING',
        log_text
    ))

    # Crash detection — SIGSEGV during preroll = dirty device state
    crash_reason = None
    if 'Caught SIGSEGV' in log_text:
        crash_reason = (
            'Pipeline crashed with SIGSEGV during preroll. '
            'This is a device state issue (GPU/driver memory corruption), not a pipeline bug.'
        )
    elif 'Caught SIGABRT' in log_text:
        crash_reason = (
            'Pipeline crashed with SIGABRT.'
        )

    errors = []
    for line in log_text.splitlines():
        stripped = line.strip()
        if not stripped.startswith('ERROR:'):
            continue
        if any(b in stripped for b in _BENIGN):
            continue
        errors.append(stripped)

    return playing, errors, crash_reason


# ── Output helpers ────────────────────────────────────────────────────────────

def _print_summary(result, phase='all'):
    if phase == 'build':
        # Build-phase-only calls never execute the binary, so playing_reached
        # is always its unset default (False) — judging PASS/FAIL on it here
        # would misreport a clean build as a run failure. Report build status
        # only; the run phase's own call prints the real PASS/FAIL verdict.
        ok = result.get('build_passed') is True and not result.get('failure_reason')
        status = 'PASS' if ok else 'FAIL'
        print(f'\n  +-- Mode C build: {status} (not run in this phase)', flush=True)
        print(f'  |   build_passed    : {result["build_passed"]}', flush=True)
        if result.get('failure_reason'):
            print(f'  |   failure_reason  : {result["failure_reason"]}', flush=True)
        if result.get('linux_workstation_host'):
            print(f'  |   Linux workstation      : {result["linux_workstation_host"]}', flush=True)
        if result.get('build_log_path'):
            print(f'  +-- build_log       : {result.get("build_log_path")}', flush=True)
        return
    ok = (
        result.get('build_passed') is True
        and result['playing_reached']
        and not result['error_lines']
        and not result.get('failure_reason')
    )
    status = 'PASS' if ok else 'FAIL'
    print(f'\n  +-- Mode C result: {status}', flush=True)
    print(f'  |   build_passed    : {result["build_passed"]}', flush=True)
    print(f'  |   playing_reached : {result["playing_reached"]}', flush=True)
    print(f'  |   errors          : {len(result["error_lines"])}', flush=True)
    print(f'  |   output          : {result["output_file_size"]}', flush=True)
    if result.get('failure_reason'):
        print(f'  |   failure_reason  : {result["failure_reason"]}', flush=True)
    if result.get('linux_workstation_host'):
        print(f'  |   Linux workstation      : {result["linux_workstation_host"]}', flush=True)
    print(f'  +-- log             : {result.get("log_local_path")}', flush=True)
    if result.get('build_log_path'):
        print(f'  +-- build_log       : {result.get("build_log_path")}', flush=True)


# ── Sudo helper ───────────────────────────────────────────────────────────────

# ── Core deploy ───────────────────────────────────────────────────────────────

def deploy_mode_c(
    artifact_path,
    deploy_output_dir,
    ssh_cfg,
    linux_workstation_host,
    linux_workstation_user,
    linux_workstation_key=None,
    linux_workstation_password=None,
    linux_workstation_port=22,
    build_dir=None,
    sdk_path=None,
    imsdk_path=None,
    dry_run=False,
    phase='all',
    run_timeout=0,
):
    """
    Mode C deploy: host-build C app on Linux workstation, push ARM64 binary to QLI device, run, pull.

    phase — 'build' (C0-C1, setup_and_build_c, C6-C9, then stop), 'run' (C0, connect
    device only, verify binary present, C9-C13), or 'all' (default, current behavior
    unchanged). run_timeout — if >0, overrides the file-source run's 300s cap in
    _run_on_device (camera timeout is untouched).

    Two SSH connections:
      ssh_dc  — key-auth to Linux workstation (Linux x86_64 host compiler)
      ssh_dev — password-auth to QLI device (same as Mode A/B)

    sdk_path / imsdk_path (both optional, from LINUX_WORKSTATION_SDK_PATH /
    LINUX_WORKSTATION_IMSDK_PATH in configs/.env) let the caller point at an
    SDK installer or an existing qimsdk clone already present on
    the workstation, instead of downloading/cloning fresh. See
    workspace_setup_c.setup_and_build_c for the exact precedence rules.

    This function builds and runs the app as-is and reports what happened.
    It does NOT diagnose failures, suggest fixes, modify source files,
    or retry. All that is the user's responsibility.

    Always returns a result dict and always writes result.json and device.log,
    even on failure, so failures are captured for the caller to inspect.
    """
    artifact_path = pathlib.Path(artifact_path).resolve()
    artifact_name = artifact_path.name
    out_dir = _artifact_output_dir(deploy_output_dir, artifact_name)

    result = {
        'mode':              'C',
        'phase':             phase,
        'artifact':          artifact_name,
        'build_passed':      'N/A',
        'playing_reached':   False,
        'error_lines':       [],
        'output_file_size':  'missing',
        'output_local_path': None,
        'output_local_paths': [],
        'rtsp_out':          False,
        'rtsp_url':          None,
        'log_local_path':    str(out_dir / 'device.log'),
        'build_log_path':    None,
        'failure_reason':    None,
        'linux_workstation_host':   linux_workstation_host,
        'steps': [
            {'step': 'parse_artifact', 'status': 'skip', 'detail': None},
            {'step': 'sdk_verify',     'status': 'skip', 'detail': None},
            {'step': 'imsdk_check',    'status': 'skip', 'detail': None},
            {'step': 'push_source',    'status': 'skip', 'detail': None},
            {'step': 'cross_compile',  'status': 'skip', 'detail': None},
            {'step': 'pull_binary',    'status': 'skip', 'detail': None},
            {'step': 'push_to_device', 'status': 'skip', 'detail': None},
            {'step': 'run',            'status': 'skip', 'detail': None},
            {'step': 'pull_output',    'status': 'skip', 'detail': None},
        ],
    }

    print(f'\n[Mode C] {artifact_name}', flush=True)
    print(f'  artifact      : {artifact_path}', flush=True)
    print(f'  output        : {out_dir}', flush=True)
    print(f'  Linux workstation    : {linux_workstation_user}@{linux_workstation_host}', flush=True)

    log_lines   = []
    build_lines = []
    ssh_dc  = None
    ssh_dev = None

    try:
        # ── C0: Parse artifact metadata locally (no SSH yet) ──────────────────
        try:
            meta = _parse_artifact(artifact_path, device_user=ssh_cfg.get('user'))
        except Exception as e:
            result['failure_reason'] = f'Artifact parse error: {e}'
            _step(result, 'parse_artifact', 'fail', str(e))
            _write_result(out_dir, result)
            print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
            return result

        binary_name = meta['binary_name']
        source_type = meta['source_type']
        output_path = meta['output_path']
        output_paths = meta['output_paths']
        rtsp_out = meta['rtsp_out']
        result['rtsp_out'] = rtsp_out

        print(f'  binary        : {binary_name}', flush=True)
        print(f'  source        : {source_type}', flush=True)
        print(f'  output        : {output_path or "(none — display-only)"}', flush=True)
        if rtsp_out:
            print(f'  rtsp-out      : detected (qtirtspbin)', flush=True)

        _step(result, 'parse_artifact', 'ok', f'binary={binary_name}, source={source_type}')

        if dry_run:
            print('  [dry-run] No device connection.', flush=True)
            result['failure_reason'] = 'dry-run'
            _write_result(out_dir, result)
            return result

        device_bin_path = f'{_INSTALL_BINDIR}/{binary_name}'
        pw = None
        local_bin = None

        if phase in ('build', 'all'):
            if not linux_workstation_host:
                result['failure_reason'] = 'LINUX_WORKSTATION_HOST not set in configs/.env'
                _write_result(out_dir, result)
                print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
                return result

            # ── C1–C5: Workspace setup and host build (idempotent) ──────────
            # workspace_setup_c detects current state (0-4) and runs only what's
            # needed: SDK install, git clone, cmake configure, push source, build.
            # Safe to re-run — each step is guarded. Fast on subsequent runs (~4s).
            print(f'  [C1]    Connecting to Linux workstation {linux_workstation_host} ...', flush=True)
            ssh_dc = _SSH_Key(
                host=linux_workstation_host, user=linux_workstation_user,
                key_path=linux_workstation_key, password=linux_workstation_password,
                port=linux_workstation_port,
            )
            try:
                ssh_dc.connect()
            except Exception as e:
                result['failure_reason'] = f'Linux workstation SSH connection failed: {e}'
                _write_result(out_dir, result)
                print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
                return result

            from workspace_setup_c import setup_and_build_c as _setup_c
            setup_result = _setup_c(
                ssh_dc=ssh_dc,
                artifact_path=artifact_path,
                binary_name=binary_name,
                build_dir=build_dir,
                sdk_path=sdk_path,
                imsdk_path=imsdk_path,
            )
            build_lines.append(setup_result.get('build_log', ''))
            build_log_path = out_dir / 'build.log'
            build_log_path.write_text('\n\n'.join(build_lines), encoding='utf-8')
            result['build_log_path'] = str(build_log_path)

            if not setup_result['success']:
                result['failure_reason'] = setup_result['failure_reason']
                result['build_passed']   = False
                _step(result, 'sdk_verify',    'fail', setup_result['failure_reason'])
                _step(result, 'imsdk_check',   'fail', setup_result['failure_reason'])
                _step(result, 'push_source',   'fail', setup_result['failure_reason'])
                _step(result, 'cross_compile', 'fail', setup_result['failure_reason'])
                _write_result(out_dir, result)
                print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
                return result

            result['build_passed'] = True
            imsdk_dir = setup_result['imsdk_dir']
            _step(result, 'sdk_verify',    'ok', 'handled by workspace_setup_c')
            _step(result, 'imsdk_check',   'ok', 'handled by workspace_setup_c')
            _step(result, 'push_source',   'ok', 'handled by workspace_setup_c')
            _step(result, 'cross_compile', 'ok', 'handled by workspace_setup_c')

            # ── C6: Pull binary from Linux workstation to local ───────────────────────────
            remote_bin_path = f'{imsdk_dir}/{_GST_SUBDIR}/build/{_SAMPLE_APPS_SUBDIR}/{binary_name}/{binary_name}'
            print(f'  [C6]    Pulling binary from Linux workstation: {remote_bin_path}', flush=True)

            # Staging dir for the pulled binary. On Windows, use a short absolute path to
            # avoid SFTP long-path failures (> 260 chars). On Linux, /tmp works fine.
            local_tmp = pathlib.Path('C:/tmp/qimsdk_compiled') if sys.platform == 'win32' \
                else pathlib.Path('/tmp/qimsdk_compiled')
            local_tmp.mkdir(parents=True, exist_ok=True)
            local_bin = local_tmp / binary_name

            try:
                ssh_dc.pull(remote_bin_path, str(local_bin))
            except Exception as e:
                result['failure_reason'] = f'Failed to pull binary from Linux workstation: {e}'
                _step(result, 'pull_binary', 'fail', str(e))
                _write_result(out_dir, result)
                print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
                return result

            if not local_bin.exists() or local_bin.stat().st_size == 0:
                result['failure_reason'] = 'binary not found at expected path after build'
                _step(result, 'pull_binary', 'fail', result['failure_reason'])
                _write_result(out_dir, result)
                print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
                return result

            print(f'  [C6]    Binary pulled: {local_bin} ({_human_size(local_bin.stat().st_size)})', flush=True)
            _step(result, 'pull_binary', 'ok', f'{local_bin} ({_human_size(local_bin.stat().st_size)})')

            # ── C7: Push binary to QLI device ─────────────────────────────────────
            print(f'  [C7]    Connecting to QLI device {ssh_cfg["ip"]} ...', flush=True)
            ssh_dev = _SSH(
                ip=ssh_cfg['ip'],
                user=ssh_cfg['user'],
                host_key_fp=ssh_cfg.get('host_key', ''),
                password=ssh_cfg.get('password'),
                key_path=ssh_cfg.get('key_path'),
            )
            try:
                ssh_dev.connect()
            except Exception as e:
                result['failure_reason'] = f'SSH connection to device failed: {e}'
                _write_result(out_dir, result)
                print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
                return result

            tmp_bin_path = f'/tmp/{binary_name}'
            pw = ssh_dev.password
            print(f'  [C7]    Pushing binary to device (via /tmp): {device_bin_path}', flush=True)
            try:
                # Push to /tmp first (writable without root/sudo), then move to /usr/bin.
                # Use plain mv if already root; sudo mv if not (sudo may not exist on QLI root).
                ssh_dev.push(str(local_bin), tmp_bin_path)
                if ssh_dev.user == 'root':
                    mv_cmd = f"mv '{tmp_bin_path}' '{device_bin_path}' 2>&1"
                    mv_out, mv_err, mv_rc = ssh_dev.run(mv_cmd)
                else:
                    mv_out, mv_err, mv_rc = _sudo_run(
                        ssh_dev, f"mv '{tmp_bin_path}' '{device_bin_path}' 2>&1", pw
                    )
                if mv_rc != 0:
                    raise RuntimeError(f'sudo mv failed: {mv_err or mv_out}')
            except Exception as e:
                result['failure_reason'] = f'Failed to push binary to device: {e}'
                _step(result, 'push_to_device', 'fail', str(e))
                _write_result(out_dir, result)
                print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
                return result

            if ssh_dev.user == 'root':
                ssh_dev.run(f"chmod +x {device_bin_path}")
            else:
                _sudo_run(ssh_dev, f"chmod +x {device_bin_path}", pw)

            # Verify binary on device
            verify_out, _, _ = ssh_dev.run(
                f"test -f '{device_bin_path}' && echo OK || echo MISSING"
            )
            if 'MISSING' in verify_out:
                result['failure_reason'] = f'binary not found on device after push: {device_bin_path}'
                _step(result, 'push_to_device', 'fail', result['failure_reason'])
                _write_result(out_dir, result)
                print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
                return result
            print(f'  [C7]    Binary verified on device at {device_bin_path}', flush=True)
            _step(result, 'push_to_device', 'ok', device_bin_path)

            # ── C8: Ensure output dir on device ───────────────────────────────────
            ssh_dev.run(f'mkdir -p {_OUTPUT_MEDIA_DIR}', timeout=15)

        if phase == 'run':
            # ── C0(run): connect DEVICE only, skip workstation + build entirely ───
            print(f'  [C1]    Connecting to QLI device {ssh_cfg["ip"]} (run phase — skipping build) ...', flush=True)
            ssh_dev = _SSH(
                ip=ssh_cfg['ip'],
                user=ssh_cfg['user'],
                host_key_fp=ssh_cfg.get('host_key', ''),
                password=ssh_cfg.get('password'),
                key_path=ssh_cfg.get('key_path'),
            )
            try:
                ssh_dev.connect()
            except Exception as e:
                result['failure_reason'] = f'SSH connection to device failed: {e}'
                _write_result(out_dir, result)
                print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
                return result
            pw = ssh_dev.password

            verify_out, _, _ = ssh_dev.run(
                f"test -f '{device_bin_path}' && echo OK || echo MISSING"
            )
            if 'MISSING' in verify_out:
                result['failure_reason'] = (
                    f'binary not on device ({device_bin_path}) — run --phase build first'
                )
                _step(result, 'push_to_device', 'fail', result['failure_reason'])
                _write_result(out_dir, result)
                print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
                return result
            print(f'  [C1]    Binary verified present on device at {device_bin_path}', flush=True)
            _step(result, 'push_to_device', 'ok', device_bin_path)

        if phase in ('build', 'run', 'all'):
            # ── C9: Kill stale processes on device ────────────────────────────────
            pw = ssh_dev.password
            print(f'  [C9]    Killing stale {binary_name} processes ...', flush=True)
            _sudo_run(
                ssh_dev, f"pkill -9 -f {shlex.quote(binary_name)} 2>/dev/null; true", pw, timeout=10
            )
            ssh_dev.run('sleep 1', timeout=5)

            still_running, _, _ = ssh_dev.run(
                f"ps -eo stat,pid,cmd | grep {shlex.quote(binary_name)} | grep -v grep | grep -v '^Z' | wc -l"
            )
            stale_count = 0
            try:
                stale_count = int(still_running.strip())
            except ValueError:
                pass

            if stale_count > 0:
                result['failure_reason'] = (
                    f'{stale_count} {binary_name} process(es) still running after SIGKILL — '
                    f'the device is busy; wait for it to go idle and re-run.'
                )
                _step(result, 'run', 'fail', f'{stale_count} stale process(es) after SIGKILL')
                _write_result(out_dir, result)
                print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
                return result
            print(f'  [C9]    Device clear', flush=True)

        if phase == 'build':
            # Build phase stops here — binary is pushed, device is clear, ready for run phase.
            _write_result(out_dir, result)
            _print_summary(result, phase='build')
            print(f'  [done]  build phase complete — binary at {device_bin_path}', flush=True)
            return result

        if phase in ('run', 'all'):
            # ── C10: Run binary on device ─────────────────────────────────────────
            wayland_prefix = (
                'export OCL_ICD_FILENAMES=/usr/lib/libOpenCL_adreno.so.1 && '
                'ulimit -n 10000 && '
                'WS=$(find /run -maxdepth 3 -name "wayland-*" ! -name "*.lock" 2>/dev/null | head -1) && '
                'export XDG_RUNTIME_DIR=$(dirname "$WS") && '
                'export WAYLAND_DISPLAY=$(basename "$WS")'
            )
            file_source_timeout = run_timeout if run_timeout > 0 else 300
            rtsp_serve_n = run_timeout if run_timeout > 0 else 30

            def _run_on_device():
                if rtsp_out:
                    # RTSP-out: bounded foreground serve, same camera-style timeout
                    # wrapper regardless of source_type (camera/file-source both feed
                    # a qtirtspbin serving sink that must be bounded, not run to EOS).
                    cmd = (
                        f'{wayland_prefix} && '
                        f"timeout --signal=SIGINT --kill-after=15 {rtsp_serve_n} "
                        f"{device_bin_path} 2>&1; exit 0"
                    )
                    holder = {}

                    def _bg():
                        holder['res'] = ssh_dev.run(cmd, timeout=rtsp_serve_n + 30)

                    t = threading.Thread(target=_bg)
                    t.start()
                    # Give the pipeline time to reach PLAYING and bind the RTSP port
                    # before checking — but not longer than the serve window itself.
                    time.sleep(min(5, rtsp_serve_n))
                    port_listening = _check_rtsp_port_listening(ssh_dev)
                    t.join()
                    return holder['res'], cmd, port_listening
                if source_type == 'camera':
                    cmd = (
                        f'{wayland_prefix} && '
                        f"timeout --signal=SIGINT --kill-after=15 30 {device_bin_path} 2>&1; exit 0"
                    )
                    return ssh_dev.run(cmd, timeout=60), cmd, False  # 30s run + 15s kill-after + 15s buffer
                cmd = f'{wayland_prefix} && {device_bin_path} 2>&1'
                return ssh_dev.run(cmd, timeout=file_source_timeout), cmd, False

            if source_type == 'camera':
                # Restart cam-server first
                print('  [C10]   Restarting cam-server (required before camera run) ...', flush=True)
                cam_out, _, _ = _sudo_run(
                    ssh_dev, 'systemctl restart cam-server 2>&1', pw, timeout=20
                )
                log_lines.append(f'[cam-server restart]\n{cam_out}')
                print('  [C10]   Waiting 3s for cam-server to settle ...', flush=True)
                time.sleep(3)
                if rtsp_out:
                    print(f'  [run]   camera+rtsp-out -- timeout --signal=SIGINT --kill-after=15 {rtsp_serve_n} {device_bin_path} ...', flush=True)
                else:
                    print(f'  [run]   camera -- timeout --signal=SIGINT --kill-after=15 30 {device_bin_path} ...', flush=True)
            elif rtsp_out:
                print(f'  [run]   file-source+rtsp-out -- timeout --signal=SIGINT --kill-after=15 {rtsp_serve_n} {device_bin_path} ...', flush=True)
            else:
                print(f'  [run]   file-source -- {device_bin_path} (to natural EOS) ...', flush=True)

            t0 = time.time()
            (run_out, run_err, run_rc), run_cmd, rtsp_port_listening = _run_on_device()
            elapsed = time.time() - t0
            print(f'  [run]   Done in {elapsed:.1f}s (exit {run_rc})', flush=True)
            log_lines.append(f'[app run — exit {run_rc}]\n{(run_out + chr(10) + run_err).strip()}')

            # ── C11: Save device log and scan ─────────────────────────────────────
            log_path = out_dir / 'device.log'
            log_path.write_text('\n\n'.join(log_lines), encoding='utf-8')
            result['log_local_path'] = str(log_path)
            print(f'  [log]   Saved -> {log_path}', flush=True)

            combined = '\n'.join(log_lines)
            playing, error_lines, crash_reason = _scan_log(combined)
            if rtsp_out and rtsp_port_listening:
                playing = True
                print('  [log]   RTSP port 8900 was LISTEN-ing during serve — playing_reached=True', flush=True)
            result['playing_reached'] = playing
            result['error_lines']     = error_lines

            # SIGSEGV auto-retry once after a settle — a device-state timing issue,
            # not a code bug (GPU/display buffers not yet released from a prior run).
            # Same working pattern as Mode A/D: re-run and rescan.
            if crash_reason:
                print('  [WARN]  SIGSEGV detected — waiting 15s for driver to settle, then retrying once ...', flush=True)
                time.sleep(15)
                print(f'  [run]   retry after SIGSEGV -- {run_cmd}', flush=True)
                t0 = time.time()
                (run_out, run_err, run_rc), run_cmd, rtsp_port_listening = _run_on_device()
                elapsed = time.time() - t0
                log_lines.append(f'[app run RETRY — exit {run_rc}]\n{(run_out + chr(10) + run_err).strip()}')
                log_path.write_text('\n\n'.join(log_lines), encoding='utf-8')
                # Scan only the retry attempt's output — don't resurface the first
                # attempt's stale crash/errors after a clean retry.
                playing, error_lines, crash_reason = _scan_log(run_out + '\n' + run_err)
                if rtsp_out and rtsp_port_listening:
                    playing = True
                result['playing_reached'] = playing
                result['error_lines']     = error_lines
                if crash_reason:
                    result['failure_reason'] = crash_reason
                    _step(result, 'run', 'fail', crash_reason)
                    print(f'  [FAIL]  {crash_reason}', flush=True)
                    _write_result(out_dir, result)
                    return result

            _step(result, 'run', 'ok' if playing else 'fail',
                  f'{elapsed:.1f}s, exit {run_rc}, playing={playing}')
            print(f'  [log]   playing_reached: {playing}', flush=True)
            if error_lines:
                print(f'  [log]   {len(error_lines)} ERROR line(s):', flush=True)
                for ln in error_lines[:5]:
                    print(f'           {ln}', flush=True)
                if len(error_lines) > 5:
                    print(f'           ... ({len(error_lines) - 5} more in device.log)', flush=True)

            if rtsp_out:
                result['rtsp_url'] = f'rtsp://{ssh_cfg["ip"]}:8900/live'
                print(f'  [rtsp]  rtsp_url: {result["rtsp_url"]}', flush=True)

            if not output_paths:
                # Pure rtsp-out (no filesink) or true display-only app — nothing to pull.
                result['output_file_size'] = 'N/A (RTSP stream)' if rtsp_out else 'N/A (no filesink)'
                _step(result, 'pull_output', 'ok',
                      'N/A — RTSP stream' if rtsp_out else 'N/A — display-only')
            else:
                # ── C12: Verify MP4 moov atom before pull ─────────────────────────
                # Host-built C apps use mp4mux — moov written at end after EOS. Uses the
                # real GStreamer demuxer (gst-discoverer-1.0) rather than a raw byte search —
                # confirms the container is actually well-formed, not just that the bytes
                # "moov" appear somewhere in the file. Applied to the primary (first)
                # output path only, matching prior single-output behavior.
                if output_path and output_path.endswith('.mp4') and playing:
                    if not _check_moov_atom(ssh_dev, output_path):
                        size = ssh_dev.file_size(output_path)
                        result['failure_reason'] = (
                            'Output MP4 is missing/invalid moov atom — mp4mux did not finalize. '
                            f'File has {size:,} bytes but is unplayable.'
                        )
                        result['output_file_size'] = f'{_human_size(size)} (no moov — unplayable)'
                        _step(result, 'pull_output', 'fail', result['failure_reason'])
                        print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
                        _write_result(out_dir, result)
                        return result

                # ── C13: Check output file size + pull, for every output_paths entry ──
                any_pull_failed = False
                first_size_label = None
                for i, p in enumerate(output_paths):
                    size = ssh_dev.file_size(p)
                    ext = posixpath.splitext(p)[1] or '.mp4'
                    local_out = out_dir / (f'output{ext}' if i == 0 else f'output_{i + 1}{ext}')

                    if size > 0:
                        size_label = _human_size(size)
                        if i == 0:
                            first_size_label = size_label
                        print(f'  [pull]  {p} ({size_label}) -> {local_out}', flush=True)
                        try:
                            ssh_dev.pull(p, str(local_out))
                            result['output_local_paths'].append(str(local_out))
                            if result['output_local_path'] is None:
                                result['output_local_path'] = str(local_out)
                        except Exception as e:
                            any_pull_failed = True
                            result['error_lines'].append(f'Output pull failed ({p}): {e}')
                            print(f'  [WARN]  Pull failed: {e}', flush=True)
                    elif size == 0:
                        any_pull_failed = True
                        if i == 0:
                            first_size_label = '0 bytes'
                        print(f'  [WARN]  Output file is 0 bytes: {p}', flush=True)
                    else:
                        any_pull_failed = True
                        if i == 0:
                            first_size_label = 'missing'
                        print(f'  [WARN]  Output file not found on device: {p}', flush=True)

                result['output_file_size'] = first_size_label if first_size_label else 'missing'
                _step(result, 'pull_output', 'fail' if any_pull_failed else 'ok',
                      result['output_file_size'])

            if phase == 'run':
                # Carry forward build_passed/build_log_path from the prior build-phase
                # result.json so the final json is complete.
                prior_result_path = out_dir / 'result.json'
                if prior_result_path.exists():
                    try:
                        prior = json.loads(prior_result_path.read_text(encoding='utf-8'))
                        if prior.get('build_passed') is not None:
                            result['build_passed'] = prior.get('build_passed')
                        if prior.get('build_log_path'):
                            result['build_log_path'] = prior.get('build_log_path')
                    except Exception:
                        pass

    except KeyboardInterrupt:
        result['failure_reason'] = 'Interrupted by user'
        print('\n  [ABORT] Interrupted.', flush=True)
    except Exception as e:
        msg = str(e).strip() or repr(e)
        result['failure_reason'] = msg
        print(f'  [FAIL]  {msg}', flush=True)
    finally:
        # Save whatever logs we have even if failing out
        if log_lines and not (out_dir / 'device.log').exists():
            try:
                (out_dir / 'device.log').write_text('\n\n'.join(log_lines), encoding='utf-8')
            except Exception:
                pass
        if build_lines:
            build_log_path = out_dir / 'build.log'
            try:
                build_log_path.write_text('\n\n'.join(build_lines), encoding='utf-8')
                result['build_log_path'] = str(build_log_path)
            except Exception:
                pass
        for conn in [ssh_dc, ssh_dev]:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    # ── C12: Write result.json (always) ──────────────────────────────────────
    result_path = _write_result(out_dir, result)
    _print_summary(result)
    print(f'  [done]  result.json -> {result_path}', flush=True)
    return result


# ── Entry point ───────────────────────────────────────────────────────────────

def main():
    p = argparse.ArgumentParser(
        description='Mode C: host-build C app on Linux workstation, deploy ARM64 binary to QLI device, run.'
    )
    p.add_argument('--artifact-path', required=True,
                   help='Folder containing main.c, CMakeLists.txt, README.md')
    p.add_argument('--output-dir',
                   default=os.environ.get('DEPLOY_OUTPUT_DIR', ''),
                   help='Local dir for logs and output files (DEPLOY_OUTPUT_DIR in configs/.env)')
    p.add_argument('--device-ip',   default=os.environ.get('DEVICE_IP', ''))
    p.add_argument('--device-user', default=os.environ.get('DEVICE_USER', ''))
    p.add_argument('--host-key',    default=os.environ.get('HOST_KEY', ''))
    p.add_argument('--linux-workstation-host',
                   default=os.environ.get('LINUX_WORKSTATION_HOST', ''),
                   help='Hostname/IP of the Linux workstation')
    p.add_argument('--linux-workstation-user',
                   default=os.environ.get('LINUX_WORKSTATION_USER', ''),
                   help='SSH username on linux_workstation')
    p.add_argument('--linux-workstation-key',
                   default=os.environ.get('LINUX_WORKSTATION_KEY', ''),
                   help='Path to SSH private key for Linux workstation (LINUX_WORKSTATION_KEY in configs/.env)')
    p.add_argument('--linux-workstation-password',
                   default=os.environ.get('LINUX_WORKSTATION_PASSWORD', ''),
                   help='SSH password for Linux workstation (LINUX_WORKSTATION_PASSWORD in configs/.env — used if key not available)')
    p.add_argument('--linux-workstation-build-dir',
                   default=os.environ.get('LINUX_WORKSTATION_BUILD_DIR', ''),
                   help='Build dir on Linux workstation for cloning (default: /usr2/<user>/qimsdk-build)')
    p.add_argument('--linux-workstation-sdk-path',
                   default=os.environ.get('LINUX_WORKSTATION_SDK_PATH', ''),
                   help='Optional: path on the workstation to an SDK installer (.zip or .sh). '
                        'If not set, downloaded from codelinaro.org (LINUX_WORKSTATION_SDK_PATH)')
    p.add_argument('--linux-workstation-imsdk-path',
                   default=os.environ.get('LINUX_WORKSTATION_IMSDK_PATH', ''),
                   help='Optional: path on the workstation to an existing qimsdk clone. '
                        'If not set, cloned from GitHub (LINUX_WORKSTATION_IMSDK_PATH)')
    p.add_argument('--linux-workstation-port',
                   default=int(os.environ.get('LINUX_WORKSTATION_PORT', '22') or '22'),
                   type=int,
                   help='SSH port on Linux workstation (LINUX_WORKSTATION_PORT in configs/.env, default 22; WSL typically 2222)')
    p.add_argument('--dry-run', action='store_true',
                   help='Parse artifact and show plan without connecting to any host')
    p.add_argument('--phase', choices=['build', 'run', 'all'], default='all',
                   help='build: host-build + push binary to device, then stop. '
                        'run: skip build/workstation, verify binary present on device, run + pull. '
                        'all (default): current end-to-end behavior, unchanged.')
    p.add_argument('--run-timeout', type=int, default=0,
                   help='Override the file-source run timeout in seconds (0 = script default, '
                        'currently 300s). Camera timeout is not affected.')
    p.add_argument('--json', action='store_true',
                   help='Print result JSON to stdout on completion')
    args = p.parse_args()

    # Mandatory field enforcement — fail immediately with exact message
    # Workstation fields are only required when this phase actually needs to build
    # (phase in build/all); the run phase connects to the device only.
    needs_workstation = args.phase in ('build', 'all')
    errors = []
    if not args.device_ip and not args.dry_run:
        errors.append('DEVICE_IP not set in configs/.env')
    if not args.device_user and not args.dry_run:
        errors.append('DEVICE_USER not set in configs/.env')
    if not os.environ.get('DEVICE_PASSWORD', '') and \
       not os.environ.get('DEVICE_KEY', '') and not args.dry_run:
        errors.append(
            'No device auth configured — set DEVICE_KEY or DEVICE_PASSWORD in configs/.env\n'
            '  See ssh-setup.md'
        )
    if not args.output_dir:
        errors.append('DEPLOY_OUTPUT_DIR not set in configs/.env')
    if not args.linux_workstation_host and not args.dry_run and needs_workstation:
        errors.append('LINUX_WORKSTATION_HOST not set in configs/.env')
    if not args.linux_workstation_user and not args.dry_run and needs_workstation:
        errors.append('LINUX_WORKSTATION_USER not set in configs/.env')
    if not args.linux_workstation_build_dir and not args.dry_run and needs_workstation:
        errors.append('LINUX_WORKSTATION_BUILD_DIR not set in configs/.env')
    if args.linux_workstation_build_dir and not args.linux_workstation_build_dir.startswith('/') \
            and not args.dry_run and needs_workstation:
        errors.append(f'LINUX_WORKSTATION_BUILD_DIR must be an absolute path starting with / — got: {args.linux_workstation_build_dir}')
    if errors:
        for e in errors:
            print(f'[FAIL]  {e}', flush=True)
        sys.exit(1)

    # Resolve relative output_dir against repo root
    output_dir = args.output_dir
    if output_dir and not pathlib.Path(output_dir).is_absolute():
        output_dir = str(REPO_ROOT / output_dir)

    # Require LINUX_WORKSTATION_BUILD_DIR — no defaults (only when building)
    build_dir = args.linux_workstation_build_dir
    if not build_dir and not args.dry_run and needs_workstation:
        print('[FAIL]  LINUX_WORKSTATION_BUILD_DIR not set in configs/.env', flush=True)
        sys.exit(1)

    result = deploy_mode_c(
        artifact_path=args.artifact_path,
        deploy_output_dir=output_dir,
        ssh_cfg={
            'ip':       args.device_ip,
            'user':     args.device_user,
            'password': os.environ.get('DEVICE_PASSWORD', '') or None,
            'key_path': os.environ.get('DEVICE_KEY', '') or None,
            'host_key': args.host_key,
        },
        linux_workstation_host=args.linux_workstation_host,
        linux_workstation_user=args.linux_workstation_user,
        linux_workstation_key=args.linux_workstation_key or None,
        linux_workstation_password=os.environ.get('LINUX_WORKSTATION_PASSWORD', '') or args.linux_workstation_password or None,
        linux_workstation_port=args.linux_workstation_port,
        build_dir=build_dir,
        sdk_path=args.linux_workstation_sdk_path or None,
        imsdk_path=args.linux_workstation_imsdk_path or None,
        dry_run=args.dry_run,
        phase=args.phase,
        run_timeout=args.run_timeout,
    )

    if args.json:
        print(json.dumps(result, indent=2))

    if args.phase == 'build':
        ok = (
            result.get('build_passed') is True
            and not result.get('failure_reason')
        )
    elif args.phase == 'run':
        ok = (
            result.get('build_passed') in (True, 'N/A')
            and result.get('playing_reached')
            and not result.get('error_lines')
            and not result.get('failure_reason')
        )
    else:
        ok = (
            result.get('build_passed') is True
            and result['playing_reached']
            and not result['error_lines']
            and not result.get('failure_reason')
        )
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
