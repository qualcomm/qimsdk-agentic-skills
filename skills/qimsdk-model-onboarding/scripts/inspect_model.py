#!/usr/bin/env python3
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause-Clear
"""Read a model's real input/output signature.

Supports .tflite, .onnx, .dlc, and QNN context .bin. Prints a human-readable
table and optionally writes a machine-readable JSON used by the rest of the
IMSDK model-onboarding workflow.

The output of this script is the single source of truth for tensor shapes,
dtypes, and quantization parameters. Never substitute a guess for it.

Usage:
    python3 inspect_model.py model.tflite
    python3 inspect_model.py model.onnx --json model-io.json
    python3 inspect_model.py model.dlc --qairt-root /opt/qcom/aistack/qairt/2.x
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys

# Quiet the TF/LiteRT import banner before any heavy import happens.
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")
os.environ.setdefault("GLOG_minloglevel", "3")


def sha256_of(path, chunk=1 << 20):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


# --------------------------------------------------------------------------
# TFLite
# --------------------------------------------------------------------------

def load_tflite_interpreter(path):
    """Return (interpreter, reader_name) or raise ImportError."""
    try:
        from ai_edge_litert.interpreter import Interpreter  # noqa: WPS433
        import ai_edge_litert  # noqa: WPS433

        version = getattr(ai_edge_litert, "__version__", "unknown")
        return Interpreter(model_path=path), "ai_edge_litert %s" % version
    except ImportError:
        pass

    try:
        import tensorflow as tf  # noqa: WPS433

        return (tf.lite.Interpreter(model_path=path),
                "tensorflow.lite %s" % tf.__version__)
    except ImportError as exc:
        raise ImportError(
            "No TFLite reader available. Install one, inside a dedicated "
            "virtualenv (never the system Python):\n"
            "    pip install ai-edge-litert\n"
            "Original error: %s" % exc)


def inspect_tflite(path):
    interpreter, reader = load_tflite_interpreter(path)
    interpreter.allocate_tensors()

    def describe(details, direction):
        out = []
        for ordinal, detail in enumerate(details):
            scale, zero_point = detail.get("quantization", (0.0, 0))
            params = detail.get("quantization_parameters", {}) or {}
            scales = params.get("scales")
            per_axis = bool(scales is not None and len(scales) > 1)
            shape = [int(dim) for dim in detail["shape"]]
            signature = detail.get("shape_signature")
            entry = {
                "direction": direction,
                # Position within this direction's list. THIS is the index the
                # postprocess module uses to address tensors.
                "ordinal": ordinal,
                # TFLite's internal graph tensor id -- for debugging only, it is
                # NOT the index the module sees.
                "graph_index": int(detail["index"]),
                "name": detail["name"],
                "shape": shape,
                "dtype": detail["dtype"].__name__,
                "quant_scale": float(scale),
                "quant_zero_point": int(zero_point),
                "per_axis_quant": per_axis,
                "elements": int(_product(shape)),
            }
            if signature is not None:
                sig = [int(dim) for dim in signature]
                if any(dim == -1 for dim in sig):
                    entry["dynamic_shape_signature"] = sig
            out.append(entry)
        return out

    tensors = (describe(interpreter.get_input_details(), "input") +
               describe(interpreter.get_output_details(), "output"))
    return {
        "format": "tflite",
        "reader": reader,
        "signature_status": "measured",
        "layout_hint": "NHWC",
        "tensors": tensors,
    }


# --------------------------------------------------------------------------
# ONNX
# --------------------------------------------------------------------------

def inspect_onnx(path):
    try:
        import onnxruntime as ort  # noqa: WPS433
    except ImportError as exc:
        raise ImportError(
            "onnxruntime is required to inspect .onnx models. Install it "
            "inside a dedicated virtualenv, never the system Python "
            "(pip install onnxruntime). Original error: %s" % exc)

    session = ort.InferenceSession(path, providers=["CPUExecutionProvider"])

    def describe(metas, direction):
        out = []
        for ordinal, meta in enumerate(metas):
            shape = [dim if isinstance(dim, int) else str(dim)
                     for dim in meta.shape]
            symbolic = [dim for dim in shape if not isinstance(dim, int)]
            entry = {
                "direction": direction,
                "ordinal": ordinal,
                "name": meta.name,
                "shape": shape,
                "dtype": meta.type,
                "quant_scale": 0.0,
                "quant_zero_point": 0,
                "per_axis_quant": False,
                "elements": (int(_product([d for d in shape
                                           if isinstance(d, int)]))
                             if not symbolic else None),
            }
            if symbolic:
                entry["symbolic_dims"] = symbolic
            out.append(entry)
        return out

    tensors = (describe(session.get_inputs(), "input") +
               describe(session.get_outputs(), "output"))

    result = {
        "format": "onnx",
        "reader": "onnxruntime %s" % ort.__version__,
        "signature_status": "measured",
        "layout_hint": "NCHW (typical for ONNX; verify against the shape)",
        "tensors": tensors,
    }
    if any("symbolic_dims" in t for t in tensors):
        result["warnings"] = [
            "Symbolic dimensions present. Run dump_reference_output.py with a "
            "concrete input to resolve real output shapes before generating code."
        ]
    return result


# --------------------------------------------------------------------------
# QAIRT: .dlc and QNN context .bin
# --------------------------------------------------------------------------

def find_qairt_tool(tool, qairt_root=None):
    """Locate a QAIRT tool without ever searching the filesystem broadly."""
    roots = []
    if qairt_root:
        roots.append(qairt_root)
    for env in ("QNN_SDK_ROOT", "SNPE_ROOT", "QAIRT_SDK_ROOT"):
        if os.environ.get(env):
            roots.append(os.environ[env])

    for root in roots:
        for subdir in ("bin/x86_64-linux-clang", "bin"):
            candidate = os.path.join(root, subdir, tool)
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate

    return shutil.which(tool)


def inspect_dlc(path, qairt_root=None):
    tool = find_qairt_tool("snpe-dlc-info", qairt_root)
    if not tool:
        raise RuntimeError(
            "snpe-dlc-info not found. A .dlc cannot be read without the QAIRT "
            "SDK.\nSet QNN_SDK_ROOT/SNPE_ROOT or pass --qairt-root.\n"
            "Fallbacks: inspect a sibling .tflite/.onnx asset of the same "
            "model, or read the package metadata.json and mark the signature "
            "'declared, not measured'. Do not proceed on guessed shapes.")

    proc = subprocess.run([tool, "-i", path], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError("snpe-dlc-info failed: %s" % proc.stderr.strip())

    return {
        "format": "dlc",
        "reader": "snpe-dlc-info (%s)" % tool,
        "signature_status": "measured",
        "layout_hint": "NHWC (typical for QNN/DLC)",
        "tensors": [],
        "raw_tool_output": proc.stdout,
        "warnings": [
            "Tensor table not auto-parsed for .dlc. Read raw_tool_output: the "
            "output tensor names, dimensions, and encodings (scale/offset) are "
            "in the final layers' rows. Fill the tensors list by hand into "
            "model-io.json before generating code."
        ],
    }


def inspect_qnn_context(path, qairt_root=None):
    tool = find_qairt_tool("qnn-context-binary-utility", qairt_root)
    if not tool:
        raise RuntimeError(
            "qnn-context-binary-utility not found. A QNN context .bin cannot "
            "be read without the QAIRT SDK.\nSet QNN_SDK_ROOT or pass "
            "--qairt-root. See references/model-inspection.md for fallbacks.")

    out_json = os.path.splitext(path)[0] + "-context.json"
    proc = subprocess.run(
        [tool, "--context_binary", path, "--json_file", out_json],
        capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(
            "qnn-context-binary-utility failed: %s" % proc.stderr.strip())

    tensors = []
    warnings = []
    try:
        with open(out_json) as handle:
            payload = json.load(handle)
        tensors = parse_qnn_context_json(payload)
    except Exception as exc:  # noqa: BLE001 - report, never guess
        warnings.append(
            "Could not auto-parse %s (%s). Read it directly; graph tensors are "
            "under graphs[].tensors[] with dimensions, dataType, and "
            "quantizeParams." % (out_json, exc))

    result = {
        "format": "qnn-context-binary",
        "reader": "qnn-context-binary-utility (%s)" % tool,
        "signature_status": "measured",
        "layout_hint": "NHWC (typical for QNN)",
        "tensors": tensors,
        "context_json": out_json,
    }
    if warnings:
        result["warnings"] = warnings
    return result


def parse_qnn_context_json(payload):
    """Best-effort extraction of graph I/O tensors from context-binary JSON.

    The schema varies across QAIRT versions, so this only reports what it can
    positively identify and stays silent otherwise -- the caller surfaces a
    warning telling the user to read the JSON directly.
    """
    tensors = []
    graphs = payload.get("info", {}).get("graphs") or payload.get("graphs") or []
    for graph in graphs:
        info = graph.get("info", graph)
        for key, direction in (("graphInputs", "input"),
                               ("graphOutputs", "output")):
            for ordinal, item in enumerate(info.get(key, []) or []):
                spec = item.get("info", item)
                quant = spec.get("quantizeParams", {}) or {}
                scale_offset = quant.get("scaleOffset", {}) or {}
                tensors.append({
                    "direction": direction,
                    "ordinal": ordinal,
                    "name": spec.get("name", "unknown"),
                    "shape": spec.get("dimensions", []),
                    "dtype": str(spec.get("dataType", "unknown")),
                    "quant_scale": float(scale_offset.get("scale", 0.0)),
                    "quant_zero_point": int(scale_offset.get("offset", 0)),
                    "per_axis_quant": "axisScaleOffset" in quant,
                    "elements": int(_product(spec.get("dimensions", []) or [0])),
                })
    return tensors


# --------------------------------------------------------------------------

def _product(values):
    total = 1
    for value in values:
        total *= int(value)
    return total


DISPATCH = {
    ".tflite": lambda path, args: inspect_tflite(path),
    ".onnx": lambda path, args: inspect_onnx(path),
    ".dlc": lambda path, args: inspect_dlc(path, args.qairt_root),
    ".bin": lambda path, args: inspect_qnn_context(path, args.qairt_root),
}


def print_report(report, path):
    print("=" * 72)
    print("Model:     %s" % os.path.basename(path))
    print("Path:      %s" % os.path.abspath(path))
    print("SHA-256:   %s" % report["sha256"])
    print("Size:      %d bytes" % report["size_bytes"])
    print("Format:    %s" % report["format"])
    print("Reader:    %s" % report["reader"])
    print("Signature: %s" % report["signature_status"])
    print("Layout:    %s" % report.get("layout_hint", "unknown"))
    print("=" * 72)

    if not report["tensors"]:
        print("\nNo tensor table available -- see warnings below.")
    else:
        header = "%-4s %-4s %-26s %-22s %-9s %-13s %s" % (
            "DIR", "ORD", "NAME", "SHAPE", "DTYPE", "SCALE", "ZP")
        print("\n" + header)
        print("-" * len(header))
        for tensor in report["tensors"]:
            shape = "[" + ", ".join(str(dim) for dim in tensor["shape"]) + "]"
            print("%-4s %-4s %-26s %-22s %-9s %-13s %s" % (
                "in" if tensor["direction"] == "input" else "out",
                tensor["ordinal"],
                tensor["name"][:26],
                shape[:22],
                tensor["dtype"],
                "%.8g" % tensor["quant_scale"],
                tensor["quant_zero_point"],
            ))
        print("\nORD is the position within its direction group -- this is the "
              "index a\npostprocess module uses to address tensors. Tensor "
              "names are for humans\nand can change between exports; never key "
              "code on them.")

    integer_dtypes = ("int8", "uint8", "int16", "uint16",
                      "int32", "uint32", "int64", "uint64")
    quantized = [t for t in report["tensors"]
                 if t["quant_scale"] != 0.0]
    if quantized:
        print("\nQuantized tensors present. Dequantize with each tensor's own "
              "scale/zero-point:\n    real = (raw - zero_point) * scale\n"
              "Never copy a scale constant from another export of the same "
              "model.")

    raw_integer = [t for t in report["tensors"]
                   if t["quant_scale"] == 0.0
                   and str(t["dtype"]).lower() in integer_dtypes]
    if raw_integer:
        print("\n[NOTE] Integer tensors with scale 0.0: %s"
              % ", ".join("%s(ord %d)" % (t["name"], t["ordinal"])
                          for t in raw_integer))
        print("       Scale 0.0 means NOT quantized -- these carry raw values "
              "(typically\n       class indices or counts). Read them "
              "directly; dequantizing by 0.0\n       would zero them out.")

    per_axis = [t for t in report["tensors"] if t.get("per_axis_quant")]
    if per_axis:
        print("\n[NOTE] Per-axis quantization on: %s"
              % ", ".join(t["name"] for t in per_axis))
        print("       Use the full scales/zero_points arrays from "
              "quantization_parameters,\n       not the single scalar shown "
              "above.")

    for warning in report.get("warnings", []):
        print("\n[WARN] %s" % warning)

    print("\nNext: python3 classify_signature.py <this json> "
          "(see references/signature-taxonomy.md)")


def main():
    parser = argparse.ArgumentParser(
        description="Read a model's real input/output signature.")
    parser.add_argument("model", help="path to .tflite/.onnx/.dlc/.bin")
    parser.add_argument("--json", dest="json_out",
                        help="write machine-readable signature to this path")
    parser.add_argument("--qairt-root",
                        help="QAIRT SDK root, for .dlc / QNN .bin inspection")
    args = parser.parse_args()

    path = args.model
    if not os.path.isfile(path):
        print("error: no such file: %s" % path, file=sys.stderr)
        return 2

    extension = os.path.splitext(path)[1].lower()
    handler = DISPATCH.get(extension)
    if handler is None:
        print("error: unsupported extension %r.\n"
              "Supported: %s\n"
              "A .pt/.pth/SavedModel must be exported before IMSDK can use it "
              "-- that is a conversion task, out of scope for this skill."
              % (extension, ", ".join(sorted(DISPATCH))), file=sys.stderr)
        return 2

    try:
        report = handler(path, args)
    except (ImportError, RuntimeError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 3

    report["model_path"] = os.path.abspath(path)
    report["model_filename"] = os.path.basename(path)
    report["sha256"] = sha256_of(path)
    report["size_bytes"] = os.path.getsize(path)

    print_report(report, path)

    if args.json_out:
        with open(args.json_out, "w") as handle:
            json.dump(report, handle, indent=2)
        print("\nWrote %s" % args.json_out)

    return 0


if __name__ == "__main__":
    sys.exit(main())
