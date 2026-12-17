# Downstream Deploy Modes

Use this file only after resolving `family=downstream`. The authoritative mode
map is `deploy-mode-contract.json`; this file defines how to apply it.

## Reuse Boundary

Reuse the A/B/C/P/D names, artifact meanings, preflight concept, and structured
result shape from `qimsdk-deploy`. Do not reuse its upstream implementation.
Downstream never reads upstream `configs/.env`, opens an SSH connection, invokes
an upstream deploy script, downloads an SDK, runs `apt source`, or clones a
project.

The backend is self-contained in this skill:

- workspace and build evidence come from the caller's complete existing LE
  Yocto project;
- the device transport is ADB;
- target packages may be installed with the project's existing `opkg` flow;
- missing source, recipe, build, or runtime capability blocks the mode instead
  of triggering provisioning.

## Common Preflight

Before every downstream deployment:

1. Verify the complete workspace as required by `workspace-contract.md`.
2. Validate the artifact against the selected mode in
   `deploy-mode-contract.json`.
3. Select `ADB_SERIAL` supplied by the caller, or automatically select only
   when exactly one `adb devices` entry is in `device` state.
4. Confirm required target commands, packages, elements, input files, output
   directories, and runtime libraries without installing or modifying them.
5. Resolve the runtime status:
   - `supported` — every required gate passed;
   - `blocked` — a required local build/runtime contract is absent;
   - `unsupported` — the mode has no downstream meaning.

Proceed only for `supported`. Report the missing gate for `blocked`; do not
substitute an upstream build path. Report Mode B as `unsupported`; do not map it
to Mode C.

## Device File Policy

- Push per-run scripts and Python files under `/tmp/`, keep them non-executable,
  and invoke them with `sh` or `python3`.
- Store generated media and verbose logs under `/data/output/`.
- Use `/usr/bin` or packages only when the proven local install contract calls
  for a resident binary.
- Run camera or other exclusive-hardware cases sequentially.
- Pull logs and output files before another run can overwrite them.

## Mode A — gst-launch

Mode A is directly supported.

1. Validate `pipeline.sh`, all exact element/property usage, device input paths,
   and output paths against downstream evidence.
2. Push it to `/tmp/qimsdk-deploy/<artifact>/pipeline.sh` without executable
   permission.
3. Run it with `adb -s <serial> shell "sh <path>"` in one shell so required
   environment exports remain active.
4. Stop a live pipeline with SIGINT when clean mux finalization is required.
5. Save command output as `device.log` and pull declared files from
   `/data/output/`.

## Mode B — Ubuntu On-device Build

Mode B is unsupported on downstream. It specifically means building inside an
Ubuntu target with an on-device QIMSDK source tree. LE/Yocto host builds belong
to Mode C or D.

## Mode C — GStreamer C App

Mode C is supported only when the current workspace proves every gate in the
JSON contract.

Use the existing local sample-app or recipe integration exactly as provided by
the project. Build through the already-configured Yocto environment, locate the
declared package or binary output, and deploy it through the proven `opkg` or
ADB install contract. Do not invent a generic recipe, copy the artifact into an
unrelated component, or assume the upstream `GST_EXAMPLE_BIN` integration is
valid on LE.

If the workspace does not identify the build target, output artifact, and
install/run contract, return `blocked` and name the missing evidence.

An evidenced ordinary LE GStreamer C app does not need upstream
`gstappsutils`. Honor its recorded C-only dependencies and the actual
parent CMake registration/recipe; do not inject sample-app utility libraries.
On a workspace with `rm_work`, the full recipe build can remove
`image/usr/bin/` after packaging. Resolve its generated IPK output and
extract only the requested new binaries into a unique host directory,
preserving executable permissions. A missing cleaned workdir alone is not a
failed build. Never replace platform libraries just to deploy a new example.

## Mode P — Python qimsdk App

Mode P is supported only when target evidence confirms `python3`, the `qimsdk`
package, and every named GStreamer element.

Push `main.py` or legacy `app.py` below `/tmp/qimsdk-deploy/<artifact>/`, run it
with `python3`, collect stdout/stderr, and pull declared `/data/output/` files.
Do not install Python, the package, models, or plugins during deployment.

## Mode D — QIM SDK C++ App

Mode D is supported only when the current workspace contains the required C++
headers/API, recipe or build integration, output contract, and the target has
the matching runtime library.

Build through the existing Yocto project contract and deploy the resulting
package or binary through its proven `opkg` or ADB path. Do not download or
install an upstream SDK and do not generate an out-of-tree wrapper build as a
fallback. Missing build or runtime evidence returns `blocked`.

## Downstream Caller Boundary

Command construction is separate from deployment. A downstream-only caller may
automatically invoke `qimsdk-gstreamer-app-builder` with `family=downstream` and
then apply its own linting or validation. That does not invoke a deploy mode.

The caller supplies command intent and retains ownership of project-specific
workflow, ATT/PTT semantics, device evidence, and reporting. QIMSDK returns only
the downstream command/artifact facts or performs an explicitly requested
QIMSDK artifact deployment.
