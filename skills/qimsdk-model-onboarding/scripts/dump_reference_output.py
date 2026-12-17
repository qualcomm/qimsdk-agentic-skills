#!/usr/bin/env python3
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause-Clear
"""Run one reference inference and dump the output tensors.

Produces the data needed for verification tiers 3 and 4:
  - out_<ord>_<name>.npy   for Python-side comparison
  - out_<ord>_<name>.raw    little-endian binary, replayed by the host harness
  - manifest.json           ordinal, name, shape, dtype, quantization per tensor
  - stats printed per tensor, which often resolves decode ambiguities on its own

Use a REAL input image. A synthetic gradient makes a detector emit zero boxes --
correct behaviour that reads exactly like broken decode.

For a quantized (w8a8) TFLite model, this dump ALSO gets a float32 sibling
directory (<outdir>_float32/) with each integral output tensor dequantized
(scale==0 tensors -- genuine unquantized indices -- passed through as their
raw value cast to float). Test against this sibling, not the primary dump,
unless the module is specifically declared to handle raw quantized data: the
bare interpreter used here reports the model's on-disk dtype (uint8 for
w8a8), but the real qtimlpostprocess pipeline's qtimltflite element
dequantizes w8a8 outputs to FLOAT32 itself before a postprocess module ever
sees them, in the standard flow. Verifying against the primary (on-disk
dtype) dump alone gives a false pass for a module whose Caps()/Process()
wrongly assume raw quantized bytes -- that module can then crash on-device
with SIGSEGV inside gst_ml_tflite_engine_execute from a caps-negotiated
buffer-size mismatch, a failure this host harness cannot otherwise reproduce.
See references/troubleshooting.md Issue 14 and references/module-contract.md.

Usage:
    python3 dump_reference_output.py model.tflite --input photo.jpg --outdir dump/
    python3 dump_reference_output.py model.onnx --input photo.jpg --outdir dump/
    python3 dump_reference_output.py model.tflite --synthetic --outdir dump/
"""

import argparse
import json
import os
import sys

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")
os.environ.setdefault("GLOG_minloglevel", "3")


def load_image(path, height, width, channels, dtype, scale, zero_point):
    """Resize an image to the model input and apply the declared quantization."""
    try:
        from PIL import Image  # noqa: WPS433
    except ImportError as exc:
        raise RuntimeError(
            "Pillow is required to load an image input. Install it inside a "
            "dedicated virtualenv, never the system Python "
            "(pip install pillow). Original error: %s" % exc)
    import numpy as np  # noqa: WPS433

    mode = "L" if channels == 1 else "RGB"
    image = Image.open(path).convert(mode)
    image = image.resize((width, height), Image.BILINEAR)
    array = np.asarray(image)
    if channels == 1 and array.ndim == 2:
        array = array[:, :, None]

    if np.dtype(dtype).kind == "f":
        # AI Hub image models overwhelmingly expect [0,1]; a model wanting
        # [-1,1] or [0,255] needs its own preprocessing. This affects only the
        # reference dump, not the postprocess code under test.
        data = array.astype(dtype) / 255.0
    elif scale and scale != 0.0:
        # Quantized input: emulate the standard uint8 [0,1] normalization.
        data = np.clip(
            np.round((array.astype("float32") / 255.0) / scale) + zero_point,
            np.iinfo(dtype).min, np.iinfo(dtype).max).astype(dtype)
    else:
        data = array.astype(dtype)

    return data[None, ...]


def synthetic_input(shape, dtype):
    import numpy as np  # noqa: WPS433

    if np.dtype(dtype).kind == "f":
        return np.zeros(shape, dtype=dtype)
    return np.zeros(shape, dtype=dtype)


def describe(array, scale, zero_point):
    import numpy as np  # noqa: WPS433

    flat = array.astype("float64").ravel()
    stats = {
        "min": float(flat.min()) if flat.size else 0.0,
        "max": float(flat.max()) if flat.size else 0.0,
        "mean": float(flat.mean()) if flat.size else 0.0,
    }
    if scale and scale != 0.0:
        dequantized = (flat - zero_point) * scale
        stats["dequantized_min"] = float(dequantized.min())
        stats["dequantized_max"] = float(dequantized.max())
        stats["dequantized_mean"] = float(dequantized.mean())
    return stats


def to_runtime_float32(array, scale, zero_point):
    """Reproduce what qtimltflite hands to postprocess for a quantized output.

    scale != 0: standard affine dequantization, real = (raw - zero_point) * scale.
    scale == 0: a genuine unquantized integer index (e.g. YOLO class_idx) --
    the runtime passes the raw value through as float, not through the affine
    formula (which would collapse it to zero).
    """
    import numpy as np  # noqa: WPS433

    if scale and scale != 0.0:
        return ((array.astype("float32") - zero_point) * scale).astype("float32")
    return array.astype("float32")


def run_tflite(path, args):
    import numpy as np  # noqa: WPS433

    try:
        from ai_edge_litert.interpreter import Interpreter  # noqa: WPS433
    except ImportError:
        try:
            import tensorflow as tf  # noqa: WPS433

            Interpreter = tf.lite.Interpreter
        except ImportError as exc:
            raise RuntimeError(
                "No TFLite reader available. Install one inside a dedicated "
                "virtualenv, never the system Python (pip install "
                "ai-edge-litert). Original error: %s" % exc)

    interpreter = Interpreter(model_path=path)
    interpreter.allocate_tensors()

    inputs = interpreter.get_input_details()
    if len(inputs) != 1:
        raise RuntimeError(
            "this script handles single-input models; found %d inputs. Feed a "
            "multi-input model by hand and record the input order." % len(inputs))

    detail = inputs[0]
    shape = [int(dim) for dim in detail["shape"]]
    scale, zero_point = detail.get("quantization", (0.0, 0))

    if args.synthetic or not args.input:
        data = synthetic_input(shape, detail["dtype"])
        input_kind = "synthetic-zeros"
    else:
        if len(shape) != 4:
            raise RuntimeError(
                "image input expected as [1,H,W,C]; got %s. Use --synthetic or "
                "supply the tensor by hand." % shape)
        data = load_image(args.input, shape[1], shape[2], shape[3],
                          detail["dtype"], scale, zero_point)
        input_kind = os.path.abspath(args.input)

    interpreter.set_tensor(detail["index"], data)
    interpreter.invoke()

    tensors = []
    for ordinal, out in enumerate(interpreter.get_output_details()):
        array = interpreter.get_tensor(out["index"])
        out_scale, out_zp = out.get("quantization", (0.0, 0))
        tensors.append({
            "ordinal": ordinal,
            "name": out["name"],
            "shape": [int(dim) for dim in array.shape],
            "dtype": array.dtype.name,
            "quant_scale": float(out_scale),
            "quant_zero_point": int(out_zp),
            "array": array,
        })

    return tensors, input_kind, "tflite"


def run_onnx(path, args):
    import numpy as np  # noqa: WPS433

    try:
        import onnxruntime as ort  # noqa: WPS433
    except ImportError as exc:
        raise RuntimeError(
            "onnxruntime is required. Install it inside a dedicated "
            "virtualenv, never the system Python (pip install onnxruntime). "
            "Original error: %s" % exc)

    session = ort.InferenceSession(path, providers=["CPUExecutionProvider"])
    inputs = session.get_inputs()
    if len(inputs) != 1:
        raise RuntimeError("this script handles single-input models; found %d."
                           % len(inputs))

    meta = inputs[0]
    shape = [dim if isinstance(dim, int) else 1 for dim in meta.shape]
    dtype = "float32" if "float" in meta.type else "uint8"

    if args.synthetic or not args.input:
        data = synthetic_input(shape, dtype)
        input_kind = "synthetic-zeros"
    else:
        if len(shape) != 4:
            raise RuntimeError("image input expected as 4-D; got %s." % shape)
        # ONNX image models are usually NCHW.
        if shape[1] in (1, 3, 4):
            nhwc = load_image(args.input, shape[2], shape[3], shape[1],
                              dtype, 0.0, 0)
            data = nhwc.transpose(0, 3, 1, 2)
        else:
            data = load_image(args.input, shape[1], shape[2], shape[3],
                              dtype, 0.0, 0)
        input_kind = os.path.abspath(args.input)

    results = session.run(None, {meta.name: data})

    tensors = []
    for ordinal, (out, array) in enumerate(zip(session.get_outputs(), results)):
        tensors.append({
            "ordinal": ordinal,
            "name": out.name,
            "shape": list(array.shape),
            "dtype": array.dtype.name,
            "quant_scale": 0.0,
            "quant_zero_point": 0,
            "array": array,
        })

    return tensors, input_kind, "onnx"


def main():
    parser = argparse.ArgumentParser(
        description="Run one reference inference and dump output tensors.")
    parser.add_argument("model", help="path to .tflite or .onnx")
    parser.add_argument("--input", help="real input image (strongly preferred)")
    parser.add_argument("--synthetic", action="store_true",
                        help="use a zero tensor instead of an image")
    parser.add_argument("--outdir", default="dump",
                        help="output directory (default: dump)")
    args = parser.parse_args()

    if not os.path.isfile(args.model):
        print("error: no such file: %s" % args.model, file=sys.stderr)
        return 2

    extension = os.path.splitext(args.model)[1].lower()
    if extension == ".tflite":
        runner = run_tflite
    elif extension == ".onnx":
        runner = run_onnx
    else:
        print("error: reference inference supports .tflite and .onnx here.\n"
              "For .dlc / QNN .bin, run the model with the QAIRT SDK "
              "(qnn-net-run) and\nsave its raw outputs, then write manifest.json "
              "by hand -- see\nreferences/host-harness.md.", file=sys.stderr)
        return 2

    try:
        import numpy as np  # noqa: WPS433
    except ImportError:
        print("error: numpy is required.", file=sys.stderr)
        return 3

    try:
        tensors, input_kind, fmt = runner(args.model, args)
    except RuntimeError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 3

    os.makedirs(args.outdir, exist_ok=True)

    manifest = {
        "model": os.path.abspath(args.model),
        "format": fmt,
        "input": input_kind,
        "tensors": [],
    }

    float32_outdir = args.outdir.rstrip("/\\") + "_float32"
    float32_manifest = {
        "model": os.path.abspath(args.model),
        "format": fmt,
        "input": input_kind,
        "note": ("Each integral output tensor dequantized (or, for a scale==0 "
                 "genuine index tensor, passed through as its raw value cast "
                 "to float) -- this is what qtimltflite hands to "
                 "qtimlpostprocess for a quantized model in the standard "
                 "flow, NOT the on-disk dtype in ../%s/manifest.json. Verify "
                 "against this dump unless the module is specifically "
                 "declared to handle raw quantized data. See "
                 "references/troubleshooting.md Issue 14."
                 % os.path.basename(args.outdir.rstrip("/\\"))),
        "tensors": [],
    }
    wrote_float32 = False

    print("=" * 72)
    print("Reference inference: %s" % os.path.basename(args.model))
    print("Input: %s" % input_kind)
    print("=" * 72)

    for tensor in tensors:
        array = tensor.pop("array")
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_"
                       for ch in tensor["name"])[:40]
        stem = "out_%d_%s" % (tensor["ordinal"], safe)

        npy_path = os.path.join(args.outdir, stem + ".npy")
        raw_path = os.path.join(args.outdir, stem + ".raw")
        np.save(npy_path, array)
        array.tofile(raw_path)

        tensor["npy"] = os.path.basename(npy_path)
        tensor["raw"] = os.path.basename(raw_path)
        tensor["stats"] = describe(array, tensor["quant_scale"],
                                   tensor["quant_zero_point"])
        manifest["tensors"].append(tensor)

        stats = tensor["stats"]
        print("\nord %d  %s  %s  %s"
              % (tensor["ordinal"], tensor["name"], tensor["shape"],
                 tensor["dtype"]))
        print("  raw   min=%.6g max=%.6g mean=%.6g"
              % (stats["min"], stats["max"], stats["mean"]))
        if "dequantized_min" in stats:
            print("  deq   min=%.6g max=%.6g mean=%.6g"
                  % (stats["dequantized_min"], stats["dequantized_max"],
                     stats["dequantized_mean"]))

        if fmt == "tflite" and np.dtype(array.dtype).kind != "f":
            if not wrote_float32:
                os.makedirs(float32_outdir, exist_ok=True)
                wrote_float32 = True
            f32_array = to_runtime_float32(array, tensor["quant_scale"],
                                           tensor["quant_zero_point"])
            f32_npy_path = os.path.join(float32_outdir, stem + "_f32.npy")
            f32_raw_path = os.path.join(float32_outdir, stem + "_f32.raw")
            np.save(f32_npy_path, f32_array)
            f32_array.tofile(f32_raw_path)
            float32_manifest["tensors"].append({
                "ordinal": tensor["ordinal"],
                "name": tensor["name"],
                "shape": tensor["shape"],
                "dtype": "float32",
                "quant_scale": 0.0,
                "quant_zero_point": 0,
                "npy": os.path.basename(f32_npy_path),
                "raw": os.path.basename(f32_raw_path),
                "stats": describe(f32_array, 0.0, 0),
            })

    with open(os.path.join(args.outdir, "manifest.json"), "w") as handle:
        json.dump(manifest, handle, indent=2)

    print("\nWrote %d tensors + manifest.json to %s"
          % (len(manifest["tensors"]), os.path.abspath(args.outdir)))

    if wrote_float32:
        with open(os.path.join(float32_outdir, "manifest.json"), "w") as handle:
            json.dump(float32_manifest, handle, indent=2)
        print("\nAlso wrote a FLOAT32 sibling dump to %s -- this model has "
              "quantized/integral outputs, and the standard qtimltflite flow "
              "dequantizes them to FLOAT32 before a postprocess module ever "
              "sees them. Verify against THIS dump "
              "(--tensor-dump %s), not the one above, unless the module is "
              "specifically declared to handle raw quantized data. See "
              "references/troubleshooting.md Issue 14."
              % (os.path.abspath(float32_outdir), float32_outdir))

    print("\nRead the value ranges above -- they answer questions shapes cannot:")
    print("  coordinates in 0..1 vs 0..<input size>  -> coordinate scale")
    print("  scores outside 0..1                     -> raw logits, not activated")
    print("  a class-index tensor with integral values -> index base and range")
    print("  mostly-zero tail rows                   -> NMS already ran, padded")
    print("\nNext: replay into a module with "
          "scripts/verify_module.sh <artifact> --tensor-dump %s"
          % (float32_outdir if wrote_float32 else args.outdir))

    return 0


if __name__ == "__main__":
    sys.exit(main())
