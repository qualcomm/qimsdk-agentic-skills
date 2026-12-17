#!/usr/bin/env bash
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause-Clear
#
# Installs Pillow, needed by dump_reference_output.py to load a real image
# for tier-3/tier-4 verification. Does not install a model runtime -- run
# install_tflite_tools.sh and/or install_onnx_tools.sh first, matching the
# model's actual format.
#
# Usage: ./install_dump_tools.sh [workdir]   (default: ./qimsdk-onboarding-work)
set -euo pipefail

WORKDIR="${1:-./qimsdk-onboarding-work}"
VENV="$WORKDIR/.venv"

mkdir -p "$WORKDIR"
[ -d "$VENV" ] || python3 -m venv "$VENV"
# shellcheck disable=SC1091
source "$VENV/bin/activate"
pip install --upgrade pip >/dev/null

echo "=== Installing dump_reference_output.py tooling into $VENV ==="
pip install Pillow
