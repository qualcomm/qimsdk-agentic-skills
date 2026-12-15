# Model Inspection

Read the model's **real** input/output signature. This is the step the rest of the
skill depends on; everything downstream is only as correct as this measurement.

## The One Command

```bash
python3 scripts/inspect_model.py <model_path> --json model-io.json
```

Prints and persists, for every input and output tensor:

- index and name
- shape (as the runtime reports it, after allocation)
- dtype
- quantization scale and zero-point (0.0 / 0 when not quantized)
- element count

`model-io.json` is the machine-readable artifact the classifier consumes and the
artifact README's Measured Signature section is built from. Keep it next to the
model.

## What Each Format Needs

| Format | Reader | Available on a bare x86 Linux workstation |
|---|---|---|
| `.tflite` | `ai_edge_litert.interpreter.Interpreter` (falls back to `tensorflow.lite`) | Yes, with `ai-edge-litert` or `tensorflow` installed |
| `.onnx` | `onnxruntime.InferenceSession` + `onnx` for initializer/opset detail | Yes, with `onnxruntime` |
| `.dlc` | QAIRT SDK: `snpe-dlc-info`, or the SDK's Python `qairt`/`snpe` bindings | **Requires the QAIRT SDK** |
| QNN context `.bin` | QAIRT SDK: `qnn-context-binary-utility --context_binary <f> --json_file out.json` | **Requires the QAIRT SDK** |
| `.pt` / `.pth` / SavedModel | Not directly usable by IMSDK | Out of scope — needs export/conversion first |

## Installing Missing Tooling

Don't silently auto-install, and don't just report "missing" and stop. When
a reader isn't available, ask the user one question: install it now (run the
matching script below), or they'd rather run it themselves. Either way the
install goes through these scripts, never a one-off hand-typed `pip install`
— that way it's reproducible and the user can re-run it later outside this
session.

| Need | Script |
|---|---|
| `.tflite` reader | `scripts/install_tflite_tools.sh` |
| `.onnx` reader | `scripts/install_onnx_tools.sh` |
| Real-image loading for `dump_reference_output.py` | `scripts/install_dump_tools.sh` |
| QAIRT/SNPE SDK for `.dlc` / QNN context `.bin` | `scripts/install_qairt_sdk.sh` |
| Everything this skill can need | `scripts/install_all.sh` |

QAIRT has no pip package and no public anonymous direct-download URL for the
archive — `install_qairt_sdk.sh` detects an existing install (via
`QNN_SDK_ROOT` / `SNPE_ROOT` / `QAIRT_SDK_ROOT` / the conventional install
roots) and, if missing, prints Qualcomm's public developer download page
(free Qualcomm ID signup, never an internal/gated tool such as QPM) rather
than fabricating a download flow it can't verify.

### TFLite

The authoritative read, after `allocate_tensors()`:

```python
from ai_edge_litert.interpreter import Interpreter

it = Interpreter(model_path=path)
it.allocate_tensors()
for d in it.get_output_details():
    print(d["index"], d["name"], d["shape"].tolist(),
          d["dtype"].__name__, d["quantization"])
```

`d["quantization"]` is `(scale, zero_point)`. For a `float` model it is `(0.0, 0)`
— that is "not quantized", not "scale is zero". For per-axis quantized tensors
consult `d["quantization_parameters"]`, which carries the full `scales` /
`zero_points` arrays.

Dynamic dimensions appear as `1` after allocation even when the model declares them
flexible. If the app will run a different batch size, check
`d["shape_signature"]`, where `-1` marks a genuinely dynamic axis.

### ONNX

```python
import onnxruntime as ort

sess = ort.InferenceSession(path, providers=["CPUExecutionProvider"])
for o in sess.get_outputs():
    print(o.name, o.shape, o.type)
```

ONNX shapes can contain symbolic strings (`"batch"`, `"num_dets"`) instead of
integers. A symbolic dimension is not a measurement — resolve it by running one
inference with a concrete input (`scripts/dump_reference_output.py` does this) and
reading the actual output array shapes.

Remember ONNX image models are usually NCHW while the IMSDK TFLite path is NHWC.

### DLC and QNN Context Binary

These need the QAIRT SDK. Locate it, in order: the `QNN_SDK_ROOT` or
`SNPE_ROOT` environment variable → the path the user gave → a **non-recursive**
check of the conventional install roots (`/opt/qcom/aistack/`, `~/qairt/`). Do not
search the filesystem for it.

```bash
# DLC
$QNN_SDK_ROOT/bin/x86_64-linux-clang/snpe-dlc-info -i model.dlc

# QNN context binary
$QNN_SDK_ROOT/bin/x86_64-linux-clang/qnn-context-binary-utility \
    --context_binary model.bin --json_file model-context.json
```

`snpe-dlc-info` prints the layer table; the output tensor names, dimensions, and
encodings (scale/offset) are in the final layers' rows. The context-binary JSON
carries `graphs[].tensors[]` with `dimensions`, `dataType`, and
`quantizeParams`.

**Always get `snpe-dlc-info` actually running before falling back.** If the SDK
root is found but the tool fails because its own Python-side dependencies are
missing, install them — inside a dedicated virtualenv, never the system Python —
and retry. A first-run failure is not the same as "SDK not installed"; only treat
it that way once the SDK truly cannot be located or made to work.
`scripts/install_qairt_sdk.sh` automates this: it runs the same lookup, and once
a root is known it installs the SDK's own missing dependencies into this
skill's venv.

**If the QAIRT SDK genuinely cannot be made to work**, say so explicitly and take
the best alternative rather than guessing:

1. If the package also shipped an `.onnx` or `.tflite` of the same model, inspect
   that and note that the signature is from the sibling asset. Watch for the
   NCHW/NHWC difference.
2. If the package has a `metadata.json` (AI Hub packages usually do), read its I/O
   section and mark the signature as "declared, not measured".
3. Otherwise stop and tell the user the SDK is required to read this format.

A declared signature is weaker evidence than a measured one. Note the distinction
in the artifact's README, because compiled graphs sometimes reorder or reshape
outputs relative to the source model's metadata.

### AI Hub `metadata.json`

AI Hub packages carry a `metadata.json` with I/O names, shapes, dtypes,
quantization params, and a `value_range` for the input. Read it — it is the fastest
way to learn the expected input normalization, which the *pre*-process side needs
and which tells you whether output coordinates will be normalized.

When `metadata.json` and the loaded model disagree, **trust the loaded model**. The
metadata often describes the pre-conversion source graph; the compiled artifact is
what runs.

### Input preprocessing: deriving `qtimlvconverter` `mean`/`sigma` from `value_range`

A FLOAT (unquantized) model needs its input pixels rescaled from camera/decoder
range into whatever range it was trained on — `metadata.json`'s `value_range`
(e.g. `[0.0, 1.0]`, `[-1.0, 1.0]`) is that target range, and it is also recorded
in the model's own reference implementation (e.g. an AI Hub `model.py`
`forward()` docstring) and in a real reference-inference dump's output stats
(sane, sparse scores vs. everything saturated at an activation's max — see
`scripts/dump_reference_output.py`). Cross-check all three before trusting a
single source; a wrong `value_range` is a silent-corruption bug, not a crash.

**`gst-inspect-1.0 qtimlvconverter`'s own property documentation is misleading
and has caused a real incident.** It describes `mean` as "channel mean
subtraction" and `sigma` as "channel **divisor**" — i.e. the standard
`(pixel - mean) / sigma` idiom, which would make `sigma=255` the obvious choice
to normalize raw 0-255 pixels into `[0.0, 1.0]`. **This is wrong for this
element.** Device-measured behavior (confirmed via host CPU reference inference
on the actual exported model, and via a GPU-vs-CPU `qtimltflite` delegate
isolation test that reproduced the same corruption on both delegates, ruling out
the delegate as the cause): `qtimlvconverter` already delivers pixels
pre-scaled to FLOAT32 `[0.0, 1.0]` internally (its GLES texture pipeline
normalizes 8-bit samples to `[0,1]` floats) **before** `mean`/`sigma` is
applied, and `sigma` acts as a **multiplier** on that already-`[0,1]` value,
not a divisor on a raw 0-255 value.

Consequence: setting `sigma=255` on a model whose `value_range` is `[0.0, 1.0]`
takes the already-correct `[0,1]` pixel and multiplies it back up to roughly
`[0, 255]`. This doesn't error or crash — it silently saturates the model's
output activations (e.g. a detection score head pinned at `1.0` for hundreds of
anchors every frame), which under sustained GPU load can cascade into buffer-pool
staleness (byte-identical tensors served frame after frame). All of these look
like separate bugs (NaN warm-up, saturated garbage, frozen output) but can be
one root cause: wrong `sigma`.

**Correct values, derived from the measured `value_range`, not assumed:**

| Measured `value_range` | `mean`/`sigma` | Why |
|---|---|---|
| `[0.0, 1.0]` (most AI Hub float exports) | **Leave both properties unset** | `qtimlvconverter` already delivers pixels in this range; `mean=[0,0,0]`/`sigma=[1,1,1]` would be a pure no-op arithmetically identical to leaving the properties unset, so there is nothing to add — don't write them into the pipeline just to "be explicit" |
| `[-1.0, 1.0]` | `mean=[0.5,0.5,0.5]`, `sigma=[0.5,0.5,0.5]` | `(x - 0.5) * (1/0.5)` maps `[0,1] -> [-1,1]`; verify empirically, don't assume |
| ImageNet-normalized (per-channel mean/std) | `mean`=per-channel means, `sigma`=per-channel `1/std` | Still multiplicative on a `[0,1]` input, not divisive on `[0,255]` |

Never trust a derived value without verifying it: compare the on-device
postprocess callback's raw tensor stats (min/max/mean of scores, or whatever the
model's output represents) against a host CPU reference-inference run of the
same exported model on the same input. A healthy, sparse distribution that
matches the reference confirms the setting; scores pinned at an activation's
max, or widespread NaN, means preprocessing is still wrong. See
`references/troubleshooting.md` for the matching triage entry.

This is a correctness bug, not a decode-math bug — it belongs to the *input*
side of the pipeline and is independent of whatever postprocess module/callback
this skill generates for the *output* side. It still falls under this skill's
"measure before you generate" invariant: `qtimlvconverter`'s `mean`/`sigma` are
pipeline-construction parameters, so the app-builder skill writing them into a
generated pipeline (`qimsdk-python-app-builder`, `qimsdk-cpp-app-builder`, or
`qimsdk-gstreamer-app-builder`) must get them from this derivation, not from the
property doc's "divisor" description or a generic "divide by 255" habit.

## Reading the Signature Correctly

**Output order is by index, not by name.** The engine hands `Tensors` to the module
in the runtime's output order. Do not assume a name-based mapping; record the index
of each semantic role and use indices in the module. Names are for humans and can
change between exports.

**Element count reveals structure.** A `[1, 8400, 4]` float32 output is 33 600
floats; a `[1, 84, 8400]` is 705 600. The count disambiguates a split-tensor layout
from a fused block faster than the names do.

**Quantized outputs need dequantization.** For a `w8a8` asset, an output dtype of
`uint8` with `scale=3.55, zero_point=38` means
`real = (raw - zero_point) * scale`. Take both constants from the measured
signature of the exact file you are onboarding — they differ per export, and a
constant copied from another asset produces silently wrong coordinates.

**On-disk dtype is not runtime-delivered dtype — this drives a `Caps()` decision,
not just a dequantization formula.** `inspect_model.py` reports what the model
file itself stores (`uint8` for a w8a8 export). In the standard
`qtimlelement`/`qtimltflite` flow, that is **not** what `Process()` receives:
the upstream element dequantizes quantized outputs to FLOAT32 itself before a
postprocess module ever runs, regardless of on-disk dtype. Declaring `"UINT8"`
in `Caps()` because this tool measured `uint8` — without separately confirming
the runtime path actually delivers raw quantized bytes — negotiates a
buffer sized for the wrong element size and crashes on device inside the
upstream inference element, not the module. See `references/module-contract.md`
(`Caps()` section) and `references/troubleshooting.md` Issue 15.

**A uint16 output reported as float16 is a known QNN trap.** With native output
dtype, QNN can wrap a quantized `uint16` in a float16 container. If values look
absurd or NaN while the signature says a float16-ish type and quantization params
are present, reinterpret the bits as `uint16` before dequantizing. See
`references/troubleshooting.md`.

## Getting Real Tensor Data

Verification tier 3 needs actual output tensors from a real input:

```bash
python3 scripts/dump_reference_output.py <model_path> --input <image> --outdir dump/
```

Writes each output tensor as `dump/out_<index>_<name>.npy` plus a `.raw` binary and
a `dump/manifest.json`. The harness replays the `.raw` files into the module. For
an unquantized model this is byte-identical to what the pipeline would deliver;
for a quantized model it is **not** — see the on-disk-vs-runtime-dtype note above.
`dump_reference_output.py` also writes a `<outdir>_float32/` sibling dump
(dequantized to FLOAT32) for exactly this case — verify a standard-flow module
against that sibling, not the primary dump, when the model is quantized.

This also gives the reference values for tier-4 comparison: decode the dumped
tensors in Python with known-good logic, then check the module produces the same
boxes.

## Report Template

Summarize the measurement like this — it goes into the artifact README's Measured
Signature section verbatim:

```
Model:     yolov10_det_w8a8.tflite  (sha256 9f2c…, AI Hub v0.57.3, w8a8)
Runtime:   TFLite / NHWC
Inputs:
  0  image    [1, 640, 640, 3]  uint8   scale=0.00392157  zp=0
Outputs:
  0  boxes    [1, 8400, 4]      uint8   scale=3.55095     zp=38
  1  scores   [1, 8400]         uint8   scale=0.00390625  zp=0
  2  classes  [1, 8400]         uint8   scale=0.0         zp=0
Measured with: scripts/inspect_model.py (ai_edge_litert 1.x)
```

State the reader and whether the signature is measured or declared. That one line
saves the next session from re-deriving trust in the numbers.
