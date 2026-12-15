#!/usr/bin/env python3
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause-Clear

"""
workspace_state.py — Detect workspace setup state for Mode B and Mode C.

State detection is pure SSH inspection — no side effects, no changes.

Mode B states (Ubuntu on-device):
  0  SOURCE_ROOT dir does not exist
  1  SOURCE_ROOT exists, no build/Makefile (cmake not run)
  2  build/Makefile exists (cmake configured, app not registered)
  3  build/gst-sample-apps/{binary}/Makefile exists (app registered)
  4  build/gst-sample-apps/{binary}/{binary} exists (binary built)

Mode C states (Linux workstation host build):
  0  SDK env script not found under {BUILD_DIR}/qcom-sdk/environment-setup-*-qcom-linux
  1  SDK installed, no qimsdk/CMakeLists.txt (at imsdk_path if given, else {BUILD_DIR}/qimsdk)
  2  Repo cloned, no qimsdk/gstreamer/build/Makefile (cmake not run)
  3  cmake configured, binary not yet built
  4  gstreamer/build/gst-sample-apps/{binary}/{binary} exists

Mode D states (Linux/WSL workstation host build of a standalone IMSDK C++ SDK app):
  0  Yocto SDK env script not found under {BUILD_DIR}/qcom-sdk/environment-setup-*-qcom-linux
  1  SDK installed, per-app source not yet pushed to {BUILD_DIR}/qimsdk-cpp-apps/{target}/CMakeLists.txt
  2  App source pushed, no build/CMakeCache.txt (cmake not configured)
  3  cmake configured, binary not yet built
  4  {BUILD_DIR}/qimsdk-cpp-apps/{target}/build/{target} exists
Unlike Mode C there is no git clone and no SDK-from-source build: libqimsdk-app-builder.so
ships inside the Yocto SDK target sysroot, and each app is built out-of-tree as a standalone
SDK consumer using the artifact's own CMakeLists.txt as-is (target_link_libraries resolves
qimsdk-app-builder via the sysroot's standard lib search path — no find_library() needed).

All functions take a connected SSH client object with a .run(cmd, timeout) method
that returns (stdout, stderr, exit_code). The _ssh_blocking helper wraps a
paramiko client for callers that pass a raw paramiko.SSHClient.
"""

import shlex
import posixpath


# ── SSH helper ────────────────────────────────────────────────────────────────

def _run(ssh, cmd, timeout=10):
    """Run cmd on ssh. Accepts either _SSH instance (deploy scripts) or raw paramiko client."""
    if hasattr(ssh, 'run'):
        out, _, _ = ssh.run(cmd, timeout=timeout)
        return out.strip()
    # Use get_pty=False + channel.recv_exit_status() so the wall-clock timeout governs
    # total command duration rather than socket inactivity. exec_command(timeout=) sets a
    # read inactivity timeout which kills long-running silent commands (e.g. wget of 3.5 GB).
    import time
    _, stdout, _ = ssh.exec_command(cmd)
    channel = stdout.channel
    deadline = time.monotonic() + timeout
    while not channel.exit_status_ready():
        if time.monotonic() > deadline:
            channel.close()
            return ''
        time.sleep(0.5)
    return stdout.read().decode('utf-8', errors='replace').strip()


def _exists(ssh, path, is_file=False, timeout=10):
    """Return True if path exists on remote. is_file=True checks -f, else -d.
    Path is single-quoted to handle spaces in directory names."""
    flag = '-f' if is_file else '-d'
    out = _run(ssh, f"test {flag} '{path}' && echo YES || echo NO", timeout=timeout)
    return 'YES' in out  # substring check — robust against stderr noise in combined streams


def _probe(ssh, script, timeout=10):
    """Run a `bash -c` probe script that emits KEY=VALUE lines and return them as a dict.

    Used by the detect_mode_*_state helpers to gather every filesystem probe for a
    workspace in a SINGLE SSH round-trip (was one `test`/`ls` round-trip per path,
    re-run up to 4x per deploy). Shell variables let a glob result feed later tests
    within the same round-trip. Only KEY=VALUE lines are parsed, so any shell noise
    in the combined stream is ignored.
    """
    out = _run(ssh, 'bash -c ' + shlex.quote(script), timeout=timeout)
    kv = {}
    for line in out.splitlines():
        line = line.strip()
        if '=' in line:
            k, _, v = line.partition('=')
            kv[k.strip()] = v.strip()
    return kv


# ── Mode B ────────────────────────────────────────────────────────────────────

_SOURCE_ROOT_PATTERN = '/home/ubuntu/Downloads/qimsdk_samples/gst-plugins-qti-oss-*'
_SAMPLE_APPS_SUBDIR  = 'gst-sample-apps'
_BUILD_SUBDIR        = 'build'


def detect_mode_b_state(ssh, source_root_hint=None, binary_name=None):
    """
    Detect Mode B workspace state on an Ubuntu device.

    Args:
        ssh            : connected SSH object (paramiko client or _SSH instance)
        source_root_hint: explicit path; if None, discovered by glob
        binary_name    : optional binary name to check states 3 and 4

    Returns dict:
        {
          'state':       int 0-4,
          'source_root': str or None,
          'detail':      str,
        }
    """
    # Resolve SOURCE_ROOT (hint or newest-version glob) and probe every state marker
    # in ONE round-trip. $SRC carries the glob result into the dependent tests.
    if source_root_hint:
        src_expr = f'SRC={shlex.quote(source_root_hint.rstrip("/"))}'
    else:
        src_expr = f'SRC=$(ls -d {_SOURCE_ROOT_PATTERN} 2>/dev/null | sort -V | tail -1)'
    bn = _SAMPLE_APPS_SUBDIR
    script = (
        f'{src_expr}; echo "SRC=$SRC"; '
        f'if [ -n "$SRC" ] && [ -d "$SRC" ]; then echo SRCOK=YES; else echo SRCOK=NO; fi; '
        f'test -f "$SRC/{_BUILD_SUBDIR}/Makefile" && echo BUILDMK=YES || echo BUILDMK=NO'
    )
    if binary_name:
        script += (
            f'; test -f "$SRC/{_BUILD_SUBDIR}/{bn}/{binary_name}/Makefile" && echo APPMK=YES || echo APPMK=NO'
            f'; test -f "$SRC/{_BUILD_SUBDIR}/{bn}/{binary_name}/{binary_name}" && echo BIN=YES || echo BIN=NO'
        )
    kv = _probe(ssh, script)
    src = kv.get('SRC', '').strip() or None

    if not src or kv.get('SRCOK') != 'YES':
        return {'state': 0, 'source_root': None,
                'detail': 'SOURCE_ROOT not found — workspace not set up'}

    if kv.get('BUILDMK') != 'YES':
        return {'state': 1, 'source_root': src,
                'detail': f'{src} exists, but build/Makefile not found — cmake not run'}

    if not binary_name:
        return {'state': 2, 'source_root': src,
                'detail': f'cmake configured at {src}/build — no binary_name provided for further check'}

    if kv.get('APPMK') != 'YES':
        return {'state': 2, 'source_root': src,
                'detail': f'cmake configured, but {binary_name} not registered (no build/gst-sample-apps/{binary_name}/Makefile)'}

    binary_path = f'{src}/{_BUILD_SUBDIR}/{_SAMPLE_APPS_SUBDIR}/{binary_name}/{binary_name}'
    if kv.get('BIN') != 'YES':
        return {'state': 3, 'source_root': src,
                'detail': f'{binary_name} registered in cmake but binary not yet compiled'}

    return {'state': 4, 'source_root': src,
            'detail': f'Binary ready at {binary_path}',
            'binary_path': binary_path}


# ── Mode C ────────────────────────────────────────────────────────────────────

_SDK_ENV_RELPATH    = 'qcom-sdk'  # Yocto SDK install dir; env script name is version-specific, discovered by glob
_IMSDK_REPO_SUBDIR  = 'qimsdk'  # https://github.com/qualcomm/qimsdk.git — top-level repo with gstreamer/ subdir
_IMSDK_BUILD_SUBDIR = 'build'
_GST_SUBDIR         = 'gstreamer'  # gst-sample-apps and gst-plugin-* all live under this in the new repo layout


def detect_mode_c_state(ssh_dc, build_dir, binary_name=None, imsdk_path=None):
    """
    Detect Mode C workspace state on a Linux workstation Linux x86_64 host.

    Args:
        ssh_dc      : connected SSH object (paramiko client or _SSH instance)
        build_dir   : absolute path to LINUX_WORKSTATION_BUILD_DIR
        binary_name : optional binary name to check states 3 and 4
        imsdk_path  : optional absolute path to an existing qimsdk clone
                      on the workstation. When set, used as imsdk_dir instead of
                      deriving it as {build_dir}/qimsdk. State 1 checks
                      for CMakeLists.txt at this path; states 2-4 use it for all
                      build sub-paths.

    Returns dict:
        {
          'state':       int 0-4,
          'env_script':  str or None,
          'imsdk_dir':   str or None,
          'detail':      str,
        }
    """
    bd = build_dir.rstrip('/')
    sdk_install_dir = f'{bd}/{_SDK_ENV_RELPATH}'
    # imsdk_dir: caller-supplied path wins over the default derived location.
    imsdk_dir = imsdk_path.rstrip('/') if imsdk_path else f'{bd}/{_IMSDK_REPO_SUBDIR}'
    binary_path = posixpath.join(imsdk_dir, _GST_SUBDIR, _IMSDK_BUILD_SUBDIR, 'gst-sample-apps',
                                 binary_name, binary_name) if binary_name else ''

    # One round-trip: SDK env-script glob + repo/build/binary markers.
    script = (
        f'ENV=$(ls {sdk_install_dir}/environment-setup-*-qcom-linux 2>/dev/null | head -1); echo "ENV=$ENV"; '
        f'test -f {shlex.quote(imsdk_dir + "/CMakeLists.txt")} && echo CM=YES || echo CM=NO; '
        f'test -f {shlex.quote(imsdk_dir + "/" + _GST_SUBDIR + "/" + _IMSDK_BUILD_SUBDIR + "/Makefile")} && echo BMK=YES || echo BMK=NO'
    )
    if binary_name:
        script += f'; test -f {shlex.quote(binary_path)} && echo BIN=YES || echo BIN=NO'
    kv = _probe(ssh_dc, script)
    env_script = kv.get('ENV', '').strip()
    env_script = env_script if env_script.startswith('/') else None

    if not env_script:
        return {'state': 0, 'env_script': None, 'imsdk_dir': None,
                'detail': f'Yocto SDK env script not found under {sdk_install_dir}'}

    if kv.get('CM') != 'YES':
        return {'state': 1, 'env_script': env_script, 'imsdk_dir': None,
                'detail': f'SDK installed but qimsdk repo not found at {imsdk_dir}'}

    if kv.get('BMK') != 'YES':
        return {'state': 2, 'env_script': env_script, 'imsdk_dir': imsdk_dir,
                'detail': f'Repo cloned but build/Makefile not found — cmake not run'}

    if not binary_name:
        return {'state': 3, 'env_script': env_script, 'imsdk_dir': imsdk_dir,
                'detail': f'cmake configured at {imsdk_dir}/{_GST_SUBDIR}/build — no binary_name provided for further check'}

    if kv.get('BIN') != 'YES':
        return {'state': 3, 'env_script': env_script, 'imsdk_dir': imsdk_dir,
                'detail': f'cmake configured but {binary_name} not yet compiled'}

    return {'state': 4, 'env_script': env_script, 'imsdk_dir': imsdk_dir,
            'detail': f'Binary ready at {binary_path}',
            'binary_path': binary_path}


# ── Mode D ────────────────────────────────────────────────────────────────────
# Standalone IMSDK C++ SDK app, cross-built against the Yocto standard SDK.
# The SDK is installed under {BUILD_DIR}/qcom-sdk and its environment-setup script
# has a version-specific name (e.g. environment-setup-armv8-2a-qcom-linux), so we
# discover it by glob rather than hardcoding. Each app is built out-of-tree in its
# own dir under {BUILD_DIR}/qimsdk-cpp-apps/{target}/ — no shared source tree is
# mutated (contrast Mode C, which registers apps inside qimsdk).

_SDK_INSTALL_SUBDIR = 'qcom-sdk'
_CPP_APPS_SUBDIR    = 'qimsdk-cpp-apps'


def _find_sdk_env_script(ssh_dc, sdk_install_dir):
    """Return the path to the Yocto SDK environment-setup script under sdk_install_dir,
    or None if not found. The script name embeds the machine tuple (e.g.
    environment-setup-armv8-2a-qcom-linux), so it is discovered by glob.

    Wrapped in bash -c so it works regardless of the remote login shell (e.g. tcsh
    rejects '2>/dev/null' as 'Ambiguous output redirect' without bash).
    """
    out = _run(
        ssh_dc,
        f"bash -c 'ls {sdk_install_dir}/environment-setup-*-qcom-linux 2>/dev/null | head -1'",
    )
    path = out.strip().splitlines()[0].strip() if out.strip() else ''
    # Guard against shell-error text coming back as a path (e.g. "Ambiguous output redirect.")
    if path and path.startswith('/'):
        return path
    return None


def detect_mode_d_state(ssh_dc, build_dir, target_name=None):
    """
    Detect Mode D workspace state on a Linux/WSL workstation (x86_64 or
    aarch64 — arch is auto-detected, same as Mode C).

    Args:
        ssh_dc      : connected SSH object (paramiko client or _SSH instance)
        build_dir   : absolute path to LINUX_WORKSTATION_BUILD_DIR
        target_name : optional CMake TEST_TARGET name to check states 2-4

    Returns dict:
        {
          'state':       int 0-4,
          'env_script':  str or None,
          'sdk_dir':     str or None,   # SDK install dir ({build_dir}/qcom-sdk)
          'app_dir':     str or None,   # per-app build dir (state >= 1, if target given)
          'detail':      str,
          'binary_path': str,           # only at state 4
        }
    """
    bd = build_dir.rstrip('/')
    sdk_dir = f'{bd}/{_SDK_INSTALL_SUBDIR}'
    app_dir = f'{bd}/{_CPP_APPS_SUBDIR}/{target_name}' if target_name else None

    # One round-trip: SDK env-script glob + (if target) app source / configure / binary markers.
    script = f'ENV=$(ls {sdk_dir}/environment-setup-*-qcom-linux 2>/dev/null | head -1); echo "ENV=$ENV"'
    if target_name:
        script += (
            f'; test -f {shlex.quote(app_dir + "/CMakeLists.txt")} && echo CM=YES || echo CM=NO'
            f'; test -f {shlex.quote(app_dir + "/build/CMakeCache.txt")} && echo CACHE=YES || echo CACHE=NO'
            f'; test -f {shlex.quote(app_dir + "/build/Makefile")} && echo MK=YES || echo MK=NO'
            f'; test -f {shlex.quote(app_dir + "/build/" + target_name)} && echo BIN=YES || echo BIN=NO'
        )
    kv = _probe(ssh_dc, script)
    env_script = kv.get('ENV', '').strip()
    env_script = env_script if env_script.startswith('/') else None

    if not env_script:
        return {'state': 0, 'env_script': None, 'sdk_dir': None, 'app_dir': None,
                'detail': f'Yocto SDK env script not found under {sdk_dir} — SDK not installed'}

    if not target_name:
        return {'state': 1, 'env_script': env_script, 'sdk_dir': sdk_dir, 'app_dir': None,
                'detail': f'SDK installed at {sdk_dir} — no target_name provided for further check'}

    if kv.get('CM') != 'YES':
        return {'state': 1, 'env_script': env_script, 'sdk_dir': sdk_dir, 'app_dir': app_dir,
                'detail': f'SDK installed but app source not pushed to {app_dir}'}

    # Require BOTH CMakeCache.txt and Makefile — a configure that errored out
    # partway (e.g. a failed find_library()) can leave CMakeCache.txt behind
    # with no Makefile ever generated. Treating that broken half-state as
    # "configured" would skip to a doomed cmake --build with no Makefile.
    if not (kv.get('CACHE') == 'YES' and kv.get('MK') == 'YES'):
        return {'state': 2, 'env_script': env_script, 'sdk_dir': sdk_dir, 'app_dir': app_dir,
                'detail': f'App source pushed but build/ not configured (no CMakeCache.txt/Makefile)'}

    binary_path = f'{app_dir}/build/{target_name}'
    if kv.get('BIN') != 'YES':
        return {'state': 3, 'env_script': env_script, 'sdk_dir': sdk_dir, 'app_dir': app_dir,
                'detail': f'cmake configured but {target_name} not yet compiled'}

    return {'state': 4, 'env_script': env_script, 'sdk_dir': sdk_dir, 'app_dir': app_dir,
            'detail': f'Binary ready at {binary_path}',
            'binary_path': binary_path}
