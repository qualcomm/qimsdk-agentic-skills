#!/usr/bin/env bash
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause-Clear
#
# Build an IMSDK post-process module for the HOST and exercise it with the
# standalone harness. Reaches verification tier 1-3 depending on inputs.
#
# A host build proves the code compiles and behaves. It is NOT deployable --
# the device needs an aarch64 build; route that through qimsdk-deploy Mode M.
#
# Usage:
#   verify_module.sh <artifact_dir> [options]
#     --imsdk-include <dir>   directory holding qti-ml-post-process.h
#                             (default: the artifact's own include/)
#     --labels <path>         passed to the module's Configure()
#     --settings <json>       passed to the module's Configure()
#     --tensor-dump <dir>     dump_reference_output.py output -> tier 3
#     --shape <d0xd1xd2>      synthetic tensor shape, repeatable -> tier 2d
#     --input-width <n>       input-tensor-dimensions width  (default 640)
#     --input-height <n>      input-tensor-dimensions height (default 640)
#     --region <x,y,w,h>      input-tensor-region
#     --keep                  keep the build directory for inspection

set -o errexit
set -o nounset
set -o pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HARNESS_SRC="${SCRIPT_DIR}/harness"

die() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }
note() { printf '%s\n' "$*"; }
rule() { printf '%s\n' "========================================================================"; }

[ $# -ge 1 ] || die "usage: $(basename "$0") <artifact_dir> [options]"

ARTIFACT="$(cd "$1" 2>/dev/null && pwd)" || die "no such directory: $1"
shift

IMSDK_INCLUDE=""
LABELS=""
SETTINGS=""
TENSOR_DUMP=""
INPUT_WIDTH="640"
INPUT_HEIGHT="640"
REGION=""
KEEP="no"
SHAPES=()

while [ $# -gt 0 ]; do
  case "$1" in
    --imsdk-include) IMSDK_INCLUDE="${2:?--imsdk-include needs a value}"; shift 2 ;;
    --labels)        LABELS="${2:?--labels needs a value}"; shift 2 ;;
    --settings)      SETTINGS="${2:?--settings needs a value}"; shift 2 ;;
    --tensor-dump)   TENSOR_DUMP="${2:?--tensor-dump needs a value}"; shift 2 ;;
    --shape)         SHAPES+=("${2:?--shape needs a value}"); shift 2 ;;
    --input-width)   INPUT_WIDTH="${2:?--input-width needs a value}"; shift 2 ;;
    --input-height)  INPUT_HEIGHT="${2:?--input-height needs a value}"; shift 2 ;;
    --region)        REGION="${2:?--region needs a value}"; shift 2 ;;
    --keep)          KEEP="yes"; shift ;;
    *)               die "unknown option: $1" ;;
  esac
done

[ -f "${ARTIFACT}/CMakeLists.txt" ] ||
  die "no CMakeLists.txt in ${ARTIFACT} -- not a module artifact"

# Resolve the header directory: explicit flag, else the artifact's vendored copy.
if [ -z "${IMSDK_INCLUDE}" ]; then
  if [ -f "${ARTIFACT}/include/qti-ml-post-process.h" ]; then
    IMSDK_INCLUDE="${ARTIFACT}/include"
  elif [ -f "${ARTIFACT}/qti-ml-post-process.h" ]; then
    IMSDK_INCLUDE="${ARTIFACT}"
  else
    die "qti-ml-post-process.h not found in the artifact.
Pass --imsdk-include <imsdk>/gstreamer/gst-plugin-mlpostprocess/modules
or vendor the header into ${ARTIFACT}/include/."
  fi
fi

[ -f "${IMSDK_INCLUDE}/qti-ml-post-process.h" ] ||
  die "qti-ml-post-process.h not found in ${IMSDK_INCLUDE}"

IMSDK_INCLUDE="$(cd "${IMSDK_INCLUDE}" && pwd)"

BUILD_DIR="$(mktemp -d "${TMPDIR:-/tmp}/imsdk-verify-XXXXXX")"
cleanup() {
  if [ "${KEEP}" = "yes" ]; then
    note ""
    note "Build directory kept: ${BUILD_DIR}"
  else
    rm -rf "${BUILD_DIR}"
  fi
}
trap cleanup EXIT

rule
note "Artifact:       ${ARTIFACT}"
note "IMSDK headers:  ${IMSDK_INCLUDE}"
note "Build dir:      ${BUILD_DIR}"
rule

# ---------------------------------------------------------------- tier 1 -----
note ""
note "=== tier 1: build the module (host) ==="

cmake -S "${ARTIFACT}" -B "${BUILD_DIR}/module" \
      -DIMSDK_MODULES_INCLUDE_DIR="${IMSDK_INCLUDE}" \
      -DCMAKE_BUILD_TYPE=Debug > "${BUILD_DIR}/module-configure.log" 2>&1 || {
  tail -30 "${BUILD_DIR}/module-configure.log" >&2
  die "tier 1: cmake configure failed (full log: ${BUILD_DIR}/module-configure.log)"
}

cmake --build "${BUILD_DIR}/module" > "${BUILD_DIR}/module-build.log" 2>&1 || {
  tail -40 "${BUILD_DIR}/module-build.log" >&2
  die "tier 1: build failed (full log: ${BUILD_DIR}/module-build.log)"
}

# The engine resolves modules by filename, so the library must be named
# libml-postprocess-<module>.so -- a differently named target can never be
# loaded by qtimlpostprocess.
MODULE_SO="$(find "${BUILD_DIR}/module" -name 'libml-postprocess-*.so' -type f | head -1)"
if [ -z "${MODULE_SO}" ]; then
  ANY_SO="$(find "${BUILD_DIR}/module" -name '*.so' -type f | head -1)"
  if [ -n "${ANY_SO}" ]; then
    die "tier 1: built $(basename "${ANY_SO}"), but the engine only loads
libml-postprocess-<module>.so. Rename the CMake target to
ml-postprocess-<module>."
  fi
  die "tier 1: build produced no shared library"
fi

note "OK   built $(basename "${MODULE_SO}")"
MODULE_NAME="$(basename "${MODULE_SO}" .so)"
MODULE_NAME="${MODULE_NAME#libml-postprocess-}"
note "OK   module identity: module=${MODULE_NAME}"

if command -v nm > /dev/null 2>&1; then
  # Capture first, then match from a here-string: `nm | grep -q` would let grep
  # exit early, kill nm with SIGPIPE, and trip `pipefail` on a successful match.
  MODULE_SYMBOLS="$(nm -D --defined-only "${MODULE_SO}" 2>/dev/null || true)"
  if grep -q ' NewModule$' <<< "${MODULE_SYMBOLS}"; then
    note "OK   NewModule exported unmangled (extern \"C\")"
  elif grep -q 'NewModule' <<< "${MODULE_SYMBOLS}"; then
    die "tier 1: a NewModule symbol exists but is mangled (C++ linkage).
Declare the factory as: extern \"C\" IModule* NewModule(LogCallback logger)
Found: $(grep 'NewModule' <<< "${MODULE_SYMBOLS}" | head -1)"
  else
    die "tier 1: no NewModule symbol exported.
The engine resolves the factory by the name in ML_POST_PROCESS_MODULE_NEW_FUNC.
Declare it as: extern \"C\" IModule* NewModule(LogCallback logger)"
  fi
fi

# ---------------------------------------------------------------- tier 2 -----
note ""
note "=== tier 2: build the harness ==="

cmake -S "${HARNESS_SRC}" -B "${BUILD_DIR}/harness" \
      -DIMSDK_MODULES_INCLUDE_DIR="${IMSDK_INCLUDE}" \
      > "${BUILD_DIR}/harness-configure.log" 2>&1 || {
  tail -30 "${BUILD_DIR}/harness-configure.log" >&2
  die "tier 2: harness configure failed"
}

cmake --build "${BUILD_DIR}/harness" > "${BUILD_DIR}/harness-build.log" 2>&1 || {
  tail -40 "${BUILD_DIR}/harness-build.log" >&2
  die "tier 2: harness build failed"
}

HARNESS_BIN="${BUILD_DIR}/harness/qti-postproc-harness"
[ -x "${HARNESS_BIN}" ] || die "tier 2: harness binary not produced"
note "OK   harness built"

# Auto-discover companion files the artifact ships, unless overridden.
if [ -z "${LABELS}" ] && [ -f "${ARTIFACT}/labels.json" ]; then
  LABELS="${ARTIFACT}/labels.json"
  note "     using artifact labels: ${LABELS}"
fi
if [ -z "${SETTINGS}" ] && [ -f "${ARTIFACT}/settings.json" ]; then
  SETTINGS="$(cat "${ARTIFACT}/settings.json")"
  note "     using artifact settings: ${SETTINGS}"
fi

ARGS=("${MODULE_SO}" --input-width "${INPUT_WIDTH}" --input-height "${INPUT_HEIGHT}")
[ -n "${LABELS}" ]      && ARGS+=(--labels "${LABELS}")
[ -n "${SETTINGS}" ]    && ARGS+=(--settings "${SETTINGS}")
[ -n "${REGION}" ]      && ARGS+=(--region "${REGION}")
[ -n "${TENSOR_DUMP}" ] && ARGS+=(--tensor-dump "${TENSOR_DUMP}")
for shape in ${SHAPES[@]+"${SHAPES[@]}"}; do
  ARGS+=(--shape "${shape}")
done

note ""
note "=== tier 2-3: run the module ==="
"${HARNESS_BIN}" "${ARGS[@]}" || die "harness run failed (see output above)"

# ---------------------------------------------------------------- summary ----
note ""
rule
if [ -n "${TENSOR_DUMP}" ]; then
  note "VERIFIED to tier 3: builds, loads, and decodes REAL model tensors."
  note ""
  note "Tier 3 shows the decode runs and produces plausible output. It does NOT"
  note "prove correctness -- for tier 4, decode the same dump with the model's"
  note "reference implementation and compare box counts, IoU, and labels."
elif [ ${#SHAPES[@]} -gt 0 ]; then
  note "VERIFIED to tier 2: builds, loads, caps parse, Process() survives"
  note "synthetic tensors."
  note ""
  note "Zero results on zero tensors proves nothing about decode correctness."
  note "For tier 3: python3 ${SCRIPT_DIR}/dump_reference_output.py <model>"
  note "              --input <real_image> --outdir dump/"
  note "            then re-run with --tensor-dump dump/"
else
  note "VERIFIED to tier 2c: builds, loads, caps parse, Configure() accepted."
  note ""
  note "Process() was not exercised. Pass --shape or --tensor-dump to go further."
fi
note ""
note "This is a HOST build. Deploying to a device needs an aarch64 build --"
note "route that through the qimsdk-deploy skill (Mode M)."
rule
