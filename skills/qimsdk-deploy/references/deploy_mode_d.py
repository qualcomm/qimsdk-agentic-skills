#!/usr/bin/env python3
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause-Clear

"""
deploy_mode_d.py — Host-build a qimsdk-cpp-app-builder C++ app on a Linux/WSL
workstation, deploy the ARM64 binary to a QLI/Yocto device, and run it.

Mode D targets the qimsdk-cpp-app-builder artifact contract:
  main.cc + CMakeLists.txt (set(TEST_TARGET "...")) using the qti::Pipeline /
  <qti/qimsdk.h> C++ API, linking a single qimsdk-app-builder library.

It is the C++-SDK sibling of Mode C (which builds gstreamer-app-builder C sample
apps inside the qimsdk source tree). Mode D instead cross-builds each
app OUT OF TREE as a standalone SDK consumer against the Yocto standard SDK, so
no shared source tree is mutated. See workspace_setup_d.py for the build recipe.

Mode D uses TWO SSH connections (identical pattern to Mode C):
  - ssh_dc  : key/password connection to the Linux/WSL workstation (x86_64 or aarch64, arch auto-detected)
  - ssh_dev : key/password connection to the QLI device (same as Mode A/B/C)

Usage:
  python3 deploy_mode_d.py \\
      --artifact-path outputs/qimsdk-cpp-app-builder/qimsdk-cpp-camera-yolo

Credentials from configs/.env (DEVICE_IP, DEVICE_USER, DEVICE_KEY/PASSWORD,
HOST_KEY, LINUX_WORKSTATION_HOST/USER/KEY|PASSWORD/PORT/BUILD_DIR, and optional
LINUX_WORKSTATION_SDK_URL). See SKILL.md for the full template.

Output per artifact:
  <DEPLOY_OUTPUT_DIR>/<artifact-name>/
  ├── device.log    — full app stdout/stderr (always written)
  ├── build.log     — cmake configure + cross-build output (if build attempted)
  ├── result.json   — structured result dict (always written)
  └── output.<ext>  — pulled output file (if the app has a filesink)

Exits 0 if build passed, PLAYING reached and no real errors, 1 otherwise.

What this script does NOT do (same non-goals as Mode C):
  - Diagnose why a build or run failed
  - Suggest code or CMake fixes
  - Modify source files before pushing
  - Retry failed builds (it does retry a run ONCE after a SIGSEGV — a known
    device-state timing issue, not a code bug)
"""

import argparse
import json
import os
import pathlib
import posixpath
import re
import shlex
import sys
import time

# Force UTF-8 stdout/stderr on Windows (cp1252 default rejects box-drawing chars).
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

# Ensure workspace_setup_d and workspace_state (same directory) are importable
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))


# ── Device path constants ──────────────────────────────────────────────────────
_INSTALL_BINDIR   = '/usr/bin'
_OUTPUT_MEDIA_DIR = '/root/media/output'


# ── .env loader ───────────────────────────────────────────────────────────────

# Shared SSH + log/output helpers (was duplicated per mode — see _ssh_common.py).
from _ssh_common import (
    load_dotenv as _load_dotenv,
    SSH as _SSH,
    SSHKey as _SSH_Key,
    sudo_run as _sudo_run,
    check_moov_atom as _check_moov_atom,
    check_rtsp_listening as _check_rtsp_listening,
    artifact_output_dir as _artifact_output_dir,
    write_result as _write_result,
    human_size as _human_size,
    step as _step,
    wayland_prefix as _wayland_prefix,
    BENIGN_EXTENDED as _BENIGN,
)


REPO_ROOT = _load_dotenv()


# ── Benign GStreamer/IMSDK log noise — never counted as real errors ─────────────
# Shared with Mode C's list (qti C++ SDK apps drive the same GStreamer stack).

# ── Artifact metadata parsing ─────────────────────────────────────────────────

def _parse_artifact(artifact_path):
    """
    Parse CMakeLists.txt and README.md from a cpp-app-builder artifact folder.
    Returns dict with: target_name, source_type, output_path, output_paths, rtsp_out.
    Raises ValueError with an exact message if the target name can't be extracted.
    """
    art = pathlib.Path(artifact_path)
    cmake_file = art / 'CMakeLists.txt'
    readme_file = art / 'README.md'

    if not cmake_file.exists():
        raise ValueError(f'CMakeLists.txt not found in {artifact_path}')
    if not (art / 'main.cc').exists():
        raise ValueError(f'main.cc not found in {artifact_path}')

    cmake_text = cmake_file.read_text(encoding='utf-8', errors='replace')

    # Extract target from: set(TEST_TARGET "<name>")  (quotes optional).
    # Fallbacks: add_executable(<name> ...) then project(<name> ...).
    m = re.search(r'set\s*\(\s*TEST_TARGET\s+"?([A-Za-z0-9_\-]+)"?\s*\)', cmake_text)
    if not m:
        m = re.search(r'add_executable\s*\(\s*"?([A-Za-z0-9_\-]+)"?', cmake_text)
    if not m:
        m = re.search(r'project\s*\(\s*"?([A-Za-z0-9_\-]+)"?', cmake_text)
    if not m:
        raise ValueError(
            'Could not determine target name from CMakeLists.txt — '
            'expected: set(TEST_TARGET "<name>")'
        )
    target_name = m.group(1)

    # Source type: camera if main.cc/README reference a camera source.
    # main.cc is authoritative — if it names ANY known source element we trust
    # it and do NOT consult the README keyword fallback (which false-positives on
    # phrases like "no camera required" in a videotestsrc/filesrc app).
    source_type = 'file-source'
    output_path = None
    main_text = (art / 'main.cc').read_text(encoding='utf-8', errors='replace')
    main_has_camera = bool(re.search(r'\bqtiqmmfsrc\b|\bqticamsrc\b', main_text))
    main_has_known_source = main_has_camera or bool(
        re.search(r'\bvideotestsrc\b|\bfilesrc\b|\bappsrc\b', main_text))
    if main_has_camera:
        source_type = 'camera'

    # Output file(s): prefer the filesink location(s) straight from main.cc
    # (authoritative), e.g. sink.set("location", "/root/.../out.mp4"). Only a
    # filesink counts as a file output; display/RTSP-only apps have no output_path.
    # output_paths collects ALL filesink locations (order-preserved, deduped);
    # output_path stays the scalar first-one for back-compat.
    main_has_filesink = bool(re.search(r'\bfilesink\b', main_text))
    output_paths = []
    if main_has_filesink:
        for loc in re.findall(
                r'\.set\s*\(\s*["\']location["\']\s*,\s*["\']'
                r'(/(?:root|home/\w+|tmp)/[^"\']+)["\']',
                main_text):
            loc = loc.strip()
            if loc not in output_paths:
                output_paths.append(loc)
        if output_paths:
            output_path = output_paths[0]

    # RTSP-out: a serving sink in the pipeline (qtirtspbin) rather than a filesink.
    rtsp_out = bool(re.search(r'\bqtirtspbin\b', main_text))

    if readme_file.exists():
        readme = readme_file.read_text(encoding='utf-8', errors='replace')
        # Only use the README camera hint when main.cc has no recognizable source.
        if not main_has_known_source and re.search(
                r'\bqtiqmmfsrc\b|\bqticamsrc\b|\bcamera\b', readme, re.IGNORECASE):
            source_type = 'camera'
        if output_path is None:
            m_out = re.search(
                r'(?:OUTPUT_FILE[^|]*\|[^|`/]*|output[\w\s]*[|:]\s*|location\s*=\s*)'
                r'[`\s]*(/(?:root|home/\w+|tmp)/[^\s`|<>\'"\\]+)',
                readme, re.IGNORECASE,
            )
            if m_out:
                output_path = m_out.group(1).strip()
                output_paths = [output_path]

    return {
        'target_name': target_name,
        'source_type': source_type,
        'output_path': output_path,
        'output_paths': output_paths,
        'rtsp_out': rtsp_out,
    }


# ── Log scanning ──────────────────────────────────────────────────────────────

def _scan_log(log_text):
    """
    Parse qti C++ SDK app output. Returns (playing_reached, real_error_lines, crash_reason).

    PLAYING detection covers the qti C++ SDK and gst forms. ERROR lines are
    filtered against _BENIGN. crash_reason is set on SIGSEGV/SIGABRT (dirty
    device state, retried once by the caller — not a code bug).
    """
    playing = bool(re.search(
        r'\[STATE\].*PLAYING'                               # qti IMSDK [STATE] form
        r'|Setting pipeline to PLAYING'                     # gst-launch form
        r'|Pipeline state changed from PAUSED to PLAYING'   # C/C++ app form
        r'|State changed.*PAUSED.*PLAYING',
        log_text
    ))

    crash_reason = None
    if 'Caught SIGSEGV' in log_text:
        crash_reason = (
            'Pipeline crashed with SIGSEGV during preroll. '
            'This is a device state issue (GPU/driver memory), not a pipeline bug.'
        )
    elif 'Caught SIGABRT' in log_text:
        crash_reason = 'Pipeline crashed with SIGABRT.'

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
        print(f'\n  +-- Mode D build: {status} (not run in this phase)', flush=True)
        print(f'  |   build_passed    : {result["build_passed"]}', flush=True)
        if result.get('failure_reason'):
            print(f'  |   failure_reason  : {result["failure_reason"]}', flush=True)
        if result.get('linux_workstation_host'):
            print(f'  |   workstation     : {result["linux_workstation_host"]}', flush=True)
        if result.get('build_log_path'):
            print(f'  +-- build_log       : {result.get("build_log_path")}', flush=True)
        return
    ok = (
        result.get('build_passed') is True
        and result['playing_reached']
        and not result['error_lines']
        and not result.get('failure_reason')
    )
    print(f'\n  +-- Mode D result: {"PASS" if ok else "FAIL"}', flush=True)
    print(f'  |   build_passed    : {result["build_passed"]}', flush=True)
    print(f'  |   playing_reached : {result["playing_reached"]}', flush=True)
    print(f'  |   errors          : {len(result["error_lines"])}', flush=True)
    print(f'  |   output          : {result["output_file_size"]}', flush=True)
    if result.get('failure_reason'):
        print(f'  |   failure_reason  : {result["failure_reason"]}', flush=True)
    if result.get('linux_workstation_host'):
        print(f'  |   workstation     : {result["linux_workstation_host"]}', flush=True)
    print(f'  +-- log             : {result.get("log_local_path")}', flush=True)
    if result.get('build_log_path'):
        print(f'  +-- build_log       : {result.get("build_log_path")}', flush=True)


# ── Sudo helper ───────────────────────────────────────────────────────────────

# ── Run-command builder ─────────────────────────────────────────────────────────

# ── Core deploy ───────────────────────────────────────────────────────────────

def deploy_mode_d(
    artifact_path,
    deploy_output_dir,
    ssh_cfg,
    linux_workstation_host,
    linux_workstation_user,
    linux_workstation_key=None,
    linux_workstation_password=None,
    linux_workstation_port=22,
    build_dir=None,
    sdk_url=None,
    sdk_path=None,
    dry_run=False,
    phase='all',
    run_timeout=0,
):
    """
    Mode D deploy: cross-build a cpp-app-builder C++ app on the Linux/WSL
    workstation, push the ARM64 binary to the QLI device, run it, and pull output.

    Builds and runs as-is and reports what happened. Does not diagnose, fix,
    modify source, or retry the build. Always writes result.json + device.log.

    sdk_path (LINUX_WORKSTATION_SDK_PATH) — see workspace_setup_d.setup_and_build_d
    for precedence rules against sdk_url and the build_dir zip lookup. Shared
    key/semantics with Mode C's LINUX_WORKSTATION_SDK_PATH.

    phase — 'build' (D0-D1, setup_and_build_d, D6-D9, then stop), 'run' (D0, connect
    device only, verify binary present, D9-D13), or 'all' (default, current behavior
    unchanged). run_timeout — if >0, overrides the file-source run's 300s cap in
    _run_on_device (camera timeout is untouched).
    """
    artifact_path = pathlib.Path(artifact_path).resolve()
    artifact_name = artifact_path.name
    out_dir = _artifact_output_dir(deploy_output_dir, artifact_name)

    result = {
        'mode':              'D',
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
        'linux_workstation_host': linux_workstation_host,
        'steps': [
            {'step': 'parse_artifact', 'status': 'skip', 'detail': None},
            {'step': 'sdk_verify',     'status': 'skip', 'detail': None},
            {'step': 'qimsdk_check',   'status': 'skip', 'detail': None},
            {'step': 'push_source',    'status': 'skip', 'detail': None},
            {'step': 'cross_compile',  'status': 'skip', 'detail': None},
            {'step': 'pull_binary',    'status': 'skip', 'detail': None},
            {'step': 'push_to_device', 'status': 'skip', 'detail': None},
            {'step': 'run',            'status': 'skip', 'detail': None},
            {'step': 'pull_output',    'status': 'skip', 'detail': None},
        ],
    }

    print(f'\n[Mode D] {artifact_name}', flush=True)
    print(f'  artifact      : {artifact_path}', flush=True)
    print(f'  output        : {out_dir}', flush=True)
    print(f'  workstation   : {linux_workstation_user}@{linux_workstation_host}', flush=True)

    log_lines   = []
    build_lines = []
    ssh_dc  = None
    ssh_dev = None

    try:
        # ── D0: Parse artifact metadata locally (no SSH yet) ──────────────────
        try:
            meta = _parse_artifact(artifact_path)
        except Exception as e:
            result['failure_reason'] = f'Artifact parse error: {e}'
            _step(result, 'parse_artifact', 'fail', str(e))
            _write_result(out_dir, result)
            print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
            return result

        target_name = meta['target_name']
        source_type = meta['source_type']
        output_path = meta['output_path']
        output_paths = meta['output_paths']
        rtsp_out = meta['rtsp_out']
        result['rtsp_out'] = rtsp_out

        print(f'  target        : {target_name}', flush=True)
        print(f'  source        : {source_type}', flush=True)
        print(f'  output        : {output_path or "(none — display-only)"}', flush=True)
        if rtsp_out:
            print(f'  rtsp_out      : True', flush=True)
        _step(result, 'parse_artifact', 'ok', f'target={target_name}, source={source_type}')

        if dry_run:
            print('  [dry-run] No host/device connection.', flush=True)
            result['failure_reason'] = 'dry-run'
            _write_result(out_dir, result)
            return result

        device_bin_path = f'{_INSTALL_BINDIR}/{target_name}'
        pw = None
        local_bin = None

        if phase in ('build', 'all'):
            if not linux_workstation_host:
                result['failure_reason'] = 'LINUX_WORKSTATION_HOST not set in configs/.env'
                _write_result(out_dir, result)
                print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
                return result

            # ── D1–D5: Workspace setup + standalone cross-build (idempotent) ──────
            print(f'  [D1]    Connecting to workstation {linux_workstation_host} ...', flush=True)
            ssh_dc = _SSH_Key(
                host=linux_workstation_host, user=linux_workstation_user,
                key_path=linux_workstation_key, password=linux_workstation_password,
                port=linux_workstation_port,
            )
            try:
                ssh_dc.connect()
            except Exception as e:
                result['failure_reason'] = f'Workstation SSH connection failed: {e}'
                _write_result(out_dir, result)
                print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
                return result

            from workspace_setup_d import setup_and_build_d as _setup_d
            setup_result = _setup_d(
                ssh_dc=ssh_dc,
                artifact_path=artifact_path,
                target_name=target_name,
                build_dir=build_dir,
                sdk_url=sdk_url,
                sdk_path=sdk_path,
            )
            build_lines.append(setup_result.get('build_log', ''))
            build_log_path = out_dir / 'build.log'
            build_log_path.write_text('\n\n'.join(build_lines), encoding='utf-8')
            result['build_log_path'] = str(build_log_path)

            if not setup_result['success']:
                result['failure_reason'] = setup_result['failure_reason']
                result['build_passed']   = False
                _step(result, 'sdk_verify',    'fail', setup_result['failure_reason'])
                _step(result, 'qimsdk_check',  'fail', setup_result['failure_reason'])
                _step(result, 'push_source',   'fail', setup_result['failure_reason'])
                _step(result, 'cross_compile', 'fail', setup_result['failure_reason'])
                _write_result(out_dir, result)
                print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
                return result

            result['build_passed'] = True
            _step(result, 'sdk_verify',    'ok', 'handled by workspace_setup_d')
            _step(result, 'qimsdk_check',  'ok', 'qimsdk-app-builder resolved from SDK sysroot')
            _step(result, 'push_source',   'ok', 'handled by workspace_setup_d')
            _step(result, 'cross_compile', 'ok', 'handled by workspace_setup_d')

            # ── D6: Pull binary from workstation to local ─────────────────────────
            remote_bin_path = setup_result['binary_path']
            print(f'  [D6]    Pulling binary from workstation: {remote_bin_path}', flush=True)
            local_tmp = pathlib.Path('C:/tmp/qimsdk_compiled') if sys.platform == 'win32' \
                else pathlib.Path('/tmp/qimsdk_compiled')
            local_tmp.mkdir(parents=True, exist_ok=True)
            local_bin = local_tmp / target_name
            try:
                ssh_dc.pull(remote_bin_path, str(local_bin))
            except Exception as e:
                result['failure_reason'] = f'Failed to pull binary from workstation: {e}'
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
            print(f'  [D6]    Binary pulled: {local_bin} ({_human_size(local_bin.stat().st_size)})', flush=True)
            _step(result, 'pull_binary', 'ok', f'{local_bin} ({_human_size(local_bin.stat().st_size)})')

            # ── D7: Push binary to QLI device ─────────────────────────────────────
            print(f'  [D7]    Connecting to QLI device {ssh_cfg["ip"]} ...', flush=True)
            ssh_dev = _SSH(
                ip=ssh_cfg['ip'], user=ssh_cfg['user'],
                host_key_fp=ssh_cfg.get('host_key', ''),
                password=ssh_cfg.get('password'), key_path=ssh_cfg.get('key_path'),
            )
            try:
                ssh_dev.connect()
            except Exception as e:
                result['failure_reason'] = f'SSH connection to device failed: {e}'
                _write_result(out_dir, result)
                print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
                return result

            tmp_bin_path = f'/tmp/{target_name}'
            pw = ssh_dev.password
            print(f'  [D7]    Pushing binary to device (via /tmp): {device_bin_path}', flush=True)
            try:
                # Push to /tmp (writable without root), then mv to /usr/bin.
                ssh_dev.push(str(local_bin), tmp_bin_path)
                if ssh_dev.user == 'root':
                    mv_out, mv_err, mv_rc = ssh_dev.run(f"mv '{tmp_bin_path}' '{device_bin_path}' 2>&1")
                else:
                    mv_out, mv_err, mv_rc = _sudo_run(
                        ssh_dev, f"mv '{tmp_bin_path}' '{device_bin_path}' 2>&1", pw
                    )
                if mv_rc != 0:
                    raise RuntimeError(f'mv failed: {mv_err or mv_out}')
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

            verify_out, _, _ = ssh_dev.run(f"test -f '{device_bin_path}' && echo OK || echo MISSING")
            if 'MISSING' in verify_out:
                result['failure_reason'] = f'binary not found on device after push: {device_bin_path}'
                _step(result, 'push_to_device', 'fail', result['failure_reason'])
                _write_result(out_dir, result)
                print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
                return result
            print(f'  [D7]    Binary verified on device at {device_bin_path}', flush=True)
            _step(result, 'push_to_device', 'ok', device_bin_path)

            # ── D8: Ensure output dir on device ───────────────────────────────────
            ssh_dev.run(f'mkdir -p {_OUTPUT_MEDIA_DIR}', timeout=15)

        if phase == 'run':
            # ── D0(run): connect DEVICE only, skip workstation + build entirely ───
            print(f'  [D1]    Connecting to QLI device {ssh_cfg["ip"]} (run phase — skipping build) ...', flush=True)
            ssh_dev = _SSH(
                ip=ssh_cfg['ip'], user=ssh_cfg['user'],
                host_key_fp=ssh_cfg.get('host_key', ''),
                password=ssh_cfg.get('password'), key_path=ssh_cfg.get('key_path'),
            )
            try:
                ssh_dev.connect()
            except Exception as e:
                result['failure_reason'] = f'SSH connection to device failed: {e}'
                _write_result(out_dir, result)
                print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
                return result
            pw = ssh_dev.password

            verify_out, _, _ = ssh_dev.run(f"test -f '{device_bin_path}' && echo OK || echo MISSING")
            if 'MISSING' in verify_out:
                result['failure_reason'] = (
                    f'binary not on device ({device_bin_path}) — run --phase build first'
                )
                _step(result, 'push_to_device', 'fail', result['failure_reason'])
                _write_result(out_dir, result)
                print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
                return result
            print(f'  [D1]    Binary verified present on device at {device_bin_path}', flush=True)
            _step(result, 'push_to_device', 'ok', device_bin_path)

        if phase in ('build', 'run', 'all'):
            # ── D9: Kill stale processes on device ────────────────────────────────
            print(f'  [D9]    Killing stale {target_name} processes ...', flush=True)
            _sudo_run(ssh_dev, f"pkill -9 -f {shlex.quote(target_name)} 2>/dev/null; true", pw, timeout=10)
            ssh_dev.run('sleep 1', timeout=5)
            still_running, _, _ = ssh_dev.run(
                f"ps -eo stat,pid,cmd | grep {shlex.quote(target_name)} | grep -v grep | grep -v '^Z' | wc -l"
            )
            try:
                stale_count = int(still_running.strip())
            except ValueError:
                stale_count = 0
            if stale_count > 0:
                result['failure_reason'] = (
                    f'{stale_count} {target_name} process(es) still running after SIGKILL — '
                    f'the device is busy; wait for it to go idle and re-run.'
                )
                _step(result, 'run', 'fail', f'{stale_count} stale process(es) after SIGKILL')
                _write_result(out_dir, result)
                print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
                return result
            print(f'  [D9]    Device clear', flush=True)

        if phase == 'build':
            # Build phase stops here — binary is pushed, device is clear, ready for run phase.
            _write_result(out_dir, result)
            _print_summary(result, phase='build')
            print(f'  [done]  build phase complete — binary at {device_bin_path}', flush=True)
            return result

        if phase in ('run', 'all'):
            # ── D10: Run binary on device ─────────────────────────────────────────
            # qti C++ SDK apps have no built-in SIGINT handler (same as gst C apps):
            #   file-source → run to natural EOS, no timeout (SIGINT before EOS corrupts MP4)
            #   camera      → SIGINT after a cam-server restart (kill-after SIGKILL fallback)
            #   rtsp_out    → bounded foreground serve (camera-style timeout wrapper),
            #                 regardless of source_type — the process never exits on its own.
            prefix = _wayland_prefix()
            file_source_timeout = run_timeout if run_timeout > 0 else 300
            rtsp_serve_timeout = run_timeout if run_timeout > 0 else 30

            def _run_on_device():
                if rtsp_out:
                    cmd = (
                        f'{prefix} && '
                        f'timeout --signal=SIGINT --kill-after=15 {rtsp_serve_timeout} '
                        f'{device_bin_path} 2>&1; exit 0'
                    )
                    return ssh_dev.run(cmd, timeout=rtsp_serve_timeout + 30), cmd
                if source_type == 'camera':
                    cmd = (
                        f'{prefix} && '
                        f'timeout --signal=SIGINT --kill-after=15 30 {device_bin_path} 2>&1; exit 0'
                    )
                    return ssh_dev.run(cmd, timeout=60), cmd  # 30s run + 15s kill-after + 15s buffer
                cmd = f'{prefix} && {device_bin_path} 2>&1'
                return ssh_dev.run(cmd, timeout=file_source_timeout), cmd

            if rtsp_out:
                print(f'  [run]   rtsp-out -- timeout --signal=SIGINT --kill-after=15 '
                      f'{rtsp_serve_timeout} {device_bin_path} ...', flush=True)
            elif source_type == 'camera':
                print('  [D10]   Restarting cam-server (required before camera run) ...', flush=True)
                cam_out, _, _ = _sudo_run(ssh_dev, 'systemctl restart cam-server 2>&1', pw, timeout=20)
                log_lines.append(f'[cam-server restart]\n{cam_out}')
                print('  [D10]   Waiting 3s for cam-server to settle ...', flush=True)
                time.sleep(3)
                print(f'  [run]   camera -- timeout --signal=SIGINT --kill-after=15 30 {device_bin_path} ...', flush=True)
            else:
                print(f'  [run]   file-source -- {device_bin_path} (to natural EOS) ...', flush=True)

            t0 = time.time()
            (run_out, run_err, run_rc), run_cmd = _run_on_device()
            elapsed = time.time() - t0
            print(f'  [run]   Done in {elapsed:.1f}s (exit {run_rc})', flush=True)
            log_lines.append(f'[app run — exit {run_rc}]\n{(run_out + chr(10) + run_err).strip()}')

            # ── D11: Save device log and scan ─────────────────────────────────────
            log_path = out_dir / 'device.log'
            log_path.write_text('\n\n'.join(log_lines), encoding='utf-8')
            result['log_local_path'] = str(log_path)
            print(f'  [log]   Saved -> {log_path}', flush=True)

            combined = '\n'.join(log_lines)
            playing, error_lines, crash_reason = _scan_log(combined)
            if rtsp_out:
                # RTSP servers rarely log a PLAYING-style line the same way; corroborate
                # (or establish) playing_reached via a device-side port-8900 LISTEN check.
                if _check_rtsp_listening(ssh_dev):
                    playing = True
            result['playing_reached'] = playing
            result['error_lines']     = error_lines

            # SIGSEGV auto-retry once after a settle — a device-state timing issue,
            # not a code bug (GPU/display buffers not yet released from a prior run).
            # This is the WORKING pattern from Mode A: re-run and rescan.
            if crash_reason:
                print('  [WARN]  SIGSEGV detected — waiting 15s for driver to settle, then retrying once ...', flush=True)
                time.sleep(15)
                print(f'  [run]   retry after SIGSEGV -- {run_cmd}', flush=True)
                t0 = time.time()
                (run_out, run_err, run_rc), run_cmd = _run_on_device()
                elapsed = time.time() - t0
                log_lines.append(f'[app run RETRY — exit {run_rc}]\n{(run_out + chr(10) + run_err).strip()}')
                log_path.write_text('\n\n'.join(log_lines), encoding='utf-8')
                # Scan only the retry attempt's output — don't resurface the first
                # attempt's stale crash/errors after a clean retry.
                playing, error_lines, crash_reason = _scan_log(run_out + '\n' + run_err)
                if rtsp_out and _check_rtsp_listening(ssh_dev):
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
                # Pure serving sink — no file to check/pull. rtsp_url reflects the
                # device the app is running on (ssh_cfg already carries its IP).
                result['rtsp_url'] = f'rtsp://{ssh_cfg["ip"]}:8900/live'
                result['output_file_size'] = 'N/A (RTSP stream)'
                _step(result, 'pull_output', 'ok', 'N/A — RTSP stream')
            elif output_paths:
                # ── D12: Verify MP4 moov atom before pull (per file) ───────────────
                pull_failed = False
                for i, opath in enumerate(output_paths):
                    if opath.endswith('.mp4') and playing:
                        if not _check_moov_atom(ssh_dev, opath):
                            size = ssh_dev.file_size(opath)
                            result['failure_reason'] = (
                                'Output MP4 is missing/invalid moov atom — mp4mux did not finalize. '
                                f'File has {size:,} bytes but is unplayable. ({opath})'
                            )
                            result['output_file_size'] = f'{_human_size(size)} (no moov — unplayable)'
                            _step(result, 'pull_output', 'fail', result['failure_reason'])
                            print(f'  [FAIL]  {result["failure_reason"]}', flush=True)
                            _write_result(out_dir, result)
                            return result

                # ── D13: Check output file size + pull (per file) ──────────────────
                for i, opath in enumerate(output_paths):
                    ext = posixpath.splitext(opath)[1] or '.mp4'
                    local_name = 'output' + ext if i == 0 else f'output_{i + 1}' + ext
                    local_out = out_dir / local_name
                    size = ssh_dev.file_size(opath)
                    if size > 0:
                        human_size = _human_size(size)
                        if i == 0:
                            result['output_file_size'] = human_size
                        print(f'  [pull]  {opath} ({human_size}) -> {local_out}', flush=True)
                        try:
                            ssh_dev.pull(opath, str(local_out))
                            result['output_local_paths'].append(str(local_out))
                            if not result['output_local_path']:
                                result['output_local_path'] = str(local_out)
                        except Exception as e:
                            result['error_lines'].append(f'Output pull failed: {e}')
                            print(f'  [WARN]  Pull failed: {e}', flush=True)
                            pull_failed = True
                    elif size == 0:
                        if i == 0:
                            result['output_file_size'] = '0 bytes'
                        print(f'  [WARN]  Output file is 0 bytes: {opath}', flush=True)
                        pull_failed = True
                    else:
                        if i == 0:
                            result['output_file_size'] = 'missing'
                        print(f'  [WARN]  Output file not found on device: {opath}', flush=True)
                        pull_failed = True
                if pull_failed:
                    _step(result, 'pull_output', 'fail', result['output_file_size'])
                else:
                    _step(result, 'pull_output', 'ok', result['output_file_size'])
            else:
                result['output_file_size'] = 'N/A (no filesink)'
                _step(result, 'pull_output', 'ok', 'N/A — display-only')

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
        if log_lines and not (out_dir / 'device.log').exists():
            try:
                (out_dir / 'device.log').write_text('\n\n'.join(log_lines), encoding='utf-8')
            except Exception:
                pass
        if build_lines:
            try:
                bp = out_dir / 'build.log'
                bp.write_text('\n\n'.join(build_lines), encoding='utf-8')
                result['build_log_path'] = str(bp)
            except Exception:
                pass
        for conn in [ssh_dc, ssh_dev]:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    result_path = _write_result(out_dir, result)
    _print_summary(result)
    print(f'  [done]  result.json -> {result_path}', flush=True)
    return result


# ── Entry point ───────────────────────────────────────────────────────────────

def main():
    p = argparse.ArgumentParser(
        description='Mode D: host-build a cpp-app-builder C++ app on a Linux/WSL '
                    'workstation, deploy the ARM64 binary to the QLI device, run.'
    )
    p.add_argument('--artifact-path', required=True,
                   help='Folder containing main.cc, CMakeLists.txt, README.md')
    p.add_argument('--output-dir', default=os.environ.get('DEPLOY_OUTPUT_DIR', ''),
                   help='Local dir for logs and output files (DEPLOY_OUTPUT_DIR in configs/.env)')
    p.add_argument('--device-ip',   default=os.environ.get('DEVICE_IP', ''))
    p.add_argument('--device-user', default=os.environ.get('DEVICE_USER', ''))
    p.add_argument('--host-key',    default=os.environ.get('HOST_KEY', ''))
    p.add_argument('--linux-workstation-host',
                   default=os.environ.get('LINUX_WORKSTATION_HOST', ''))
    p.add_argument('--linux-workstation-user',
                   default=os.environ.get('LINUX_WORKSTATION_USER', ''))
    p.add_argument('--linux-workstation-key',
                   default=os.environ.get('LINUX_WORKSTATION_KEY', ''))
    p.add_argument('--linux-workstation-password',
                   default=os.environ.get('LINUX_WORKSTATION_PASSWORD', ''))
    p.add_argument('--linux-workstation-build-dir',
                   default=os.environ.get('LINUX_WORKSTATION_BUILD_DIR', ''))
    p.add_argument('--linux-workstation-port',
                   default=int(os.environ.get('LINUX_WORKSTATION_PORT', '22') or '22'), type=int,
                   help='SSH port on workstation (default 22; WSL typically 2222)')
    p.add_argument('--sdk-url', default=os.environ.get('LINUX_WORKSTATION_SDK_URL', ''),
                   help='Yocto SDK source: file:// path or http(s):// URL (LINUX_WORKSTATION_SDK_URL)')
    p.add_argument('--linux-workstation-sdk-path',
                   default=os.environ.get('LINUX_WORKSTATION_SDK_PATH', ''),
                   help='Path on the workstation to an SDK installer already present — '
                        '.zip or .sh (LINUX_WORKSTATION_SDK_PATH). Same key as Mode C.')
    p.add_argument('--dry-run', action='store_true',
                   help='Parse artifact and show plan without connecting to any host')
    p.add_argument('--phase', choices=['build', 'run', 'all'], default='all',
                   help='build: cross-build + push binary to device, then stop. '
                        'run: skip build/workstation, verify binary present on device, run + pull. '
                        'all (default): current end-to-end behavior, unchanged.')
    p.add_argument('--run-timeout', type=int, default=0,
                   help='Override the file-source run timeout in seconds (0 = script default, '
                        'currently 300s). Camera timeout is not affected.')
    p.add_argument('--json', action='store_true',
                   help='Print result JSON to stdout on completion')
    args = p.parse_args()

    # Mandatory field enforcement — same rules as Mode C (reuses LINUX_WORKSTATION_*)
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
        errors.append('No device auth configured — set DEVICE_KEY or DEVICE_PASSWORD in configs/.env')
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
        errors.append(
            f'LINUX_WORKSTATION_BUILD_DIR must be an absolute path starting with / — '
            f'got: {args.linux_workstation_build_dir}'
        )
    if errors:
        for e in errors:
            print(f'[FAIL]  {e}', flush=True)
        sys.exit(1)

    output_dir = args.output_dir
    if output_dir and not pathlib.Path(output_dir).is_absolute():
        output_dir = str(REPO_ROOT / output_dir)

    result = deploy_mode_d(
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
        linux_workstation_password=os.environ.get('LINUX_WORKSTATION_PASSWORD', '')
            or args.linux_workstation_password or None,
        linux_workstation_port=args.linux_workstation_port,
        build_dir=args.linux_workstation_build_dir,
        sdk_url=args.sdk_url or None,
        sdk_path=args.linux_workstation_sdk_path or None,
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
            result.get('playing_reached')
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
