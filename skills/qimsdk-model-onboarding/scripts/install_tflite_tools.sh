#!/usr/bin/env bash
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause-Clear
#
# Installs the .tflite reader needed by inspect_model.py / dump_reference_output.py,
# into a dedicated venv -- never the system Python.
#
# Usage: ./install_tflite_tools.sh [workdir]   (default: ./qimsdk-onboarding-work)
set -euo pipefail

WORKDIR="${1:-./qimsdk-onboarding-work}"
VENV="$WORKDIR/.venv"

mkdir -p "$WORKDIR"
[ -d "$VENV" ] || python3 -m venv "$VENV"
# shellcheck disable=SC1091
source "$VENV/bin/activate"
pip install --upgrade pip >/dev/null

echo "=== Installing .tflite inspection tooling into $VENV ==="
pip install ai-edge-litert

echo
echo "ai_edge_litert is the preferred reader. If inspect_model.py reports it"
echo "cannot read a particular model, the documented fallback is the much"
echo "heavier tensorflow package -- install only if actually needed:"
echo "    source $VENV/bin/activate && pip install tensorflow"
