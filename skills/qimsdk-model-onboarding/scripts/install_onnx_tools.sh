#!/usr/bin/env bash
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause-Clear
#
# Installs the .onnx reader needed by inspect_model.py / dump_reference_output.py,
# into a dedicated venv -- never the system Python.
#
# Usage: ./install_onnx_tools.sh [workdir]   (default: ./qimsdk-onboarding-work)
set -euo pipefail

WORKDIR="${1:-./qimsdk-onboarding-work}"
VENV="$WORKDIR/.venv"

mkdir -p "$WORKDIR"
[ -d "$VENV" ] || python3 -m venv "$VENV"
# shellcheck disable=SC1091
source "$VENV/bin/activate"
pip install --upgrade pip >/dev/null

echo "=== Installing .onnx inspection tooling into $VENV ==="
pip install onnxruntime onnx
