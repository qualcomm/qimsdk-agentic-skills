#!/usr/bin/env bash
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause-Clear
#
# Installs everything qimsdk-model-onboarding can need: .tflite / .onnx
# readers, real-image dump tooling, and QAIRT/SNPE SDK setup -- all into one
# dedicated venv. Prefer the per-format scripts (install_tflite_tools.sh,
# install_onnx_tools.sh, install_dump_tools.sh, install_qairt_sdk.sh) when a
# task only needs one of these; this is the "everything" convenience wrapper.
#
# QAIRT has no pip package and no scriptable anonymous download (see
# install_qairt_sdk.sh) -- if it's not already installed, this still
# completes the rest and reports what's left for QAIRT specifically rather
# than failing the whole run.
#
# Usage: ./install_all.sh [workdir]   (default: ./qimsdk-onboarding-work)
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKDIR="${1:-./qimsdk-onboarding-work}"

"$SCRIPT_DIR/install_tflite_tools.sh" "$WORKDIR"
"$SCRIPT_DIR/install_onnx_tools.sh" "$WORKDIR"
"$SCRIPT_DIR/install_dump_tools.sh" "$WORKDIR"

echo
echo "=== QAIRT/SNPE SDK (only needed for .dlc / QNN context .bin models) ==="
if ! "$SCRIPT_DIR/install_qairt_sdk.sh" "$WORKDIR"; then
  echo "QAIRT not installed yet -- see the message above. Everything else is"
  echo "ready; re-run install_qairt_sdk.sh once you have it, if you need it."
fi

echo
echo "=== Done. Python deps are isolated in: $WORKDIR/.venv ==="
echo "Activate later with: source $WORKDIR/.venv/bin/activate"
