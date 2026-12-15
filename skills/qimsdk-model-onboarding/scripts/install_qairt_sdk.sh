#!/usr/bin/env bash
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause-Clear
#
# Detect an existing QAIRT/SNPE SDK, or guide acquiring one from Qualcomm's
# public developer download page -- never an internal/gated tool such as
# QPM. There is no pip package and no public anonymous direct-download URL
# for the SDK archive itself, so a real credential-gated browser download
# cannot be scripted honestly; this script automates everything on the
# non-interactive side: detection, env setup, and installing the SDK's own
# missing Python dependencies into this skill's venv once a root is known.
#
# Usage: ./install_qairt_sdk.sh [--qairt-root <path>] [workdir]
#   (default workdir: ./qimsdk-onboarding-work)
set -euo pipefail

QAIRT_URL="https://www.qualcomm.com/developer/software/qualcomm-ai-engine-direct-sdk"
WORKDIR="./qimsdk-onboarding-work"
QAIRT_ROOT_ARG=""

while [ $# -gt 0 ]; do
  case "$1" in
    --qairt-root) QAIRT_ROOT_ARG="$2"; shift 2 ;;
    *) WORKDIR="$1"; shift ;;
  esac
done

VENV="$WORKDIR/.venv"
mkdir -p "$WORKDIR"
[ -d "$VENV" ] || python3 -m venv "$VENV"
# shellcheck disable=SC1091
source "$VENV/bin/activate"

find_existing_root() {
  for candidate in "$QAIRT_ROOT_ARG" "${QNN_SDK_ROOT:-}" "${SNPE_ROOT:-}" "${QAIRT_SDK_ROOT:-}"; do
    if [ -n "$candidate" ] && [ -d "$candidate" ]; then
      echo "$candidate"
      return 0
    fi
  done
  # Conventional install roots -- non-recursive check only, per
  # references/model-inspection.md. Never search the filesystem broadly.
  # Some installs nest the versioned SDK one level deeper than the glob
  # expects, e.g. ~/qairt/qairt/<version>/ instead of ~/qairt/<version>/
  # (the installer created an extra "qairt" container directory) -- a
  # directory match alone isn't proof it's the real root, so verify it
  # actually has the tool under bin/*/, and if not, check one bounded
  # level deeper before giving up on that candidate.
  has_sdk_tool() {
    [ -d "$1/bin" ] || return 1
    for f in "$1"/bin/*/snpe-dlc-info "$1"/bin/*/qairt-dlc-info; do
      [ -e "$f" ] && return 0
    done
    return 1
  }
  for pattern in /opt/qcom/aistack/qairt/* "$HOME/qairt"/*; do
    [ -d "$pattern" ] || continue
    if has_sdk_tool "$pattern"; then
      echo "$pattern"
      return 0
    fi
    for nested in "$pattern"/*; do
      [ -d "$nested" ] && has_sdk_tool "$nested" && echo "$nested" && return 0
    done
  done
  return 1
}

ROOT="$(find_existing_root || true)"

if [ -n "$ROOT" ]; then
  echo "Found an existing QAIRT/SNPE SDK at: $ROOT"
else
  echo "No QAIRT/SNPE SDK found (checked --qairt-root, QNN_SDK_ROOT, SNPE_ROOT,"
  echo "QAIRT_SDK_ROOT, /opt/qcom/aistack/qairt/*, ~/qairt/*)."
  echo
  echo "QAIRT is proprietary: not on PyPI, and there is no public anonymous"
  echo "direct-download URL for the archive that this script could fetch for"
  echo "you without inventing one. Get it from Qualcomm's public developer"
  echo "page instead (free Qualcomm ID signup, no internal/employee access,"
  echo "and explicitly NOT QPM or any other internal tool):"
  echo
  echo "    $QAIRT_URL"
  echo
  echo "That page's own download/license-acceptance steps vary by SDK"
  echo "release, so follow them as shown rather than a hardcoded flow here."
  echo "After extracting the archive, re-run this script so it can finish"
  echo "setting it up:"
  echo
  echo "    ./install_qairt_sdk.sh --qairt-root /path/to/extracted/qairt $WORKDIR"
  echo
  exit 1
fi

export QNN_SDK_ROOT="$ROOT"
echo
echo "export QNN_SDK_ROOT=$ROOT"
echo "(add that line to your shell profile, or pass --qairt-root $ROOT to"
echo "inspect_model.py yourself each time)"
echo

# snpe-dlc-info and friends are thin wrappers around the SDK's own Python
# package (qti/snpe/qairt under lib/python) -- without this on PYTHONPATH
# they fail immediately with "No module named 'qti'", which looks like a
# missing pip package but isn't: that package ships inside the SDK, not on
# PyPI, so no pip install fixes it.
if [ -d "$ROOT/lib/python" ]; then
  export PYTHONPATH="$ROOT/lib/python${PYTHONPATH:+:$PYTHONPATH}"
  echo "export PYTHONPATH=$ROOT/lib/python:\$PYTHONPATH"
  echo "(add that line too -- snpe-dlc-info imports its own 'qti' package from"
  echo "there, not from pip)"
  echo
fi

TOOL="$ROOT/bin/x86_64-linux-clang/snpe-dlc-info"
if [ ! -x "$TOOL" ]; then
  TOOL="$(command -v snpe-dlc-info || true)"
fi

if [ -z "$TOOL" ]; then
  echo "snpe-dlc-info not found under $ROOT -- double check this is a QAIRT"
  echo "SDK root (not e.g. a bare NDK or a different SDK)."
  exit 1
fi

# snpe-dlc-info's shebang is `#!/usr/bin/env python3`, which resolves to
# this venv's python3 once activated above -- so it needs base third-party
# packages (numpy, ...) installed in THIS venv too, not just on the system
# python3 that happened to have them already. Probe and self-heal those,
# bounded, the same way install_aihub_tools.sh catches undeclared deps.
READY=0
for attempt in 1 2 3 4 5; do
  if "$TOOL" --version >/dev/null 2>&1 || "$TOOL" -h >/dev/null 2>&1; then
    READY=1
    break
  fi
  ERR="$("$TOOL" -h 2>&1 || true)"
  MISSING="$(echo "$ERR" | sed -n "s/.*No module named '\([^']*\)'.*/\1/p" | head -1)"
  case "$MISSING" in
    ""|qti|qti.*|snpe|snpe.*|qairt|qairt.*|common_utils|common_utils.*)
      break
      ;;
  esac
  echo "snpe-dlc-info is missing third-party package '$MISSING' in this venv -- installing"
  pip install --quiet "$MISSING"
done

if [ "$READY" = "1" ]; then
  echo "snpe-dlc-info runs cleanly -- QAIRT tooling is ready."
else
  echo "snpe-dlc-info found but still failed to run even with \$ROOT/lib/python"
  echo "on PYTHONPATH and base packages installed into this venv. Read the"
  echo "actual error to see what's still missing:"
  echo
  echo "    PYTHONPATH=$ROOT/lib/python $TOOL -h"
  echo
  echo "If it names a third-party module, 'pip install' it into this venv"
  echo "($VENV) and retry. If it names an SDK-internal module (qti.*,"
  echo "snpe.*, qairt.*, common_utils.*), the SDK install itself is"
  echo "incomplete -- that is not fixable with pip."
  echo
  echo "A first-run failure is not the same as 'SDK not installed' -- only"
  echo "treat it that way once this truly cannot be made to work."
fi
