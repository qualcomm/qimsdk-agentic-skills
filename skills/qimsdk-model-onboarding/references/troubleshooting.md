# Troubleshooting

Symptom-first index. Each entry names the symptom, the root cause, and the fix.

## Module Loading

### Issue 1: `module=<name>` is not a valid property value

**Symptom:** `gst-launch` fails with an invalid enum value for `module`, or
`gst-inspect-1.0 qtimlpostprocess` does not list the module.

**Cause:** The engine enumerates the modules directory at class-init and drops any
library that fails to `dlopen`, lacks the `NewModule` symbol, or whose `Caps()`
does not parse. A dropped module never reaches the property enum, so the error
surfaces as "invalid value" rather than "load failed".

**Fix, in order:**

1. Confirm the path. The engine loads exactly
   `/usr/lib/imsdk/qtimlpostprocess/modules/libml-postprocess-<name>.so`. A CMake
   target named other than `ml-postprocess-<name>` produces a filename the engine
   will never look for.
2. `nm -D --defined-only lib….so | grep NewModule` — the symbol must be present and
   `extern "C"` (unmangled).
3. `ldd lib….so` — an unresolved dependency fails `RTLD_NOW`.
4. Validate the caps JSON: `python3 -c "import json,sys; json.load(sys.stdin)"`.
5. Run with `GST_DEBUG=qtimlpostprocess:5` and read the load-time errors.

### Issue 2: Architecture mismatch

**Symptom:** `dlopen` fails with "wrong ELF class" or "cannot open shared object
file" despite the file existing.

**Cause:** A host x86-64 build was copied to an aarch64 device.

**Fix:** Cross-compile for aarch64 — route through `qimsdk-deploy` Mode M, whose first
gate is exactly this check. Confirm with `file lib….so`, which must report
`ARM aarch64`. Host builds are for verification tiers 1–3 only.

### Issue 3: "Failed to extract ML engine type from its capabilities"

**Cause:** The `Caps()` JSON parsed, but `"type"` is missing or is not one of the
eight recognized strings.

**Fix:** Use exactly one of `object-detection`, `pose-estimation`,
`image-classification`, `audio-classification`, `image-segmentation`,
`depth-estimation`, `super-resolution`, `tensor`. Typos and plurals fail —
`"object_detection"` and `"detections"` are both wrong.

## Caps Negotiation

### Issue 4: Pipeline fails to link at the postprocess element

**Symptom:** "could not link" or a negotiation failure between the inference element
and `qtimlpostprocess`, with no module-side log.

**Cause:** The module's declared `"dimensions"` do not cover the tensors the
inference element actually produces. Common specifics: a range too narrow for the
model's `N`; the wrong tensor count in an alternative; a `"format"` of `"FLOAT32"`
when the element emits `UINT8`, or vice versa.

**Fix:** Compare the measured signature against the caps entry element by element.
Widen ranges to cover the real values. Remember `"tensors"` is a list of
*alternatives*, and each alternative's `"dimensions"` list must have exactly the
number of tensors that alternative accepts, in order.

### Issue 5: Module works for one model but not its other precision variant

**Cause:** The `float` and `w8a8` exports differ in output dtype, and sometimes in
shape. Caps declaring only `"FLOAT32"` reject the quantized variant.

**Fix:** Measure both variants. Add an alternative to `"tensors"`, or declare both
formats in one alternative's `"format"` array, and handle dequantization when the
data arrives as `UINT8`.

## Runtime Behaviour

### Issue 6: Pipeline runs, overlay is empty

The most-reported symptom, with the most causes. Work down this list:

1. **Threshold.** `settings='{"confidence": 50.0}'` on the 0–100 scale — a module
   comparing a 0..1 model score against a 0–100 threshold rejects everything. Log
   the raw max score for one frame to see which scale you have.
2. **Double activation.** Applying sigmoid/softmax to already-activated scores
   compresses everything toward the middle and below threshold.
3. **Wrong tensor index.** Reading the class tensor as scores yields near-zero
   values. Verify indices against the caps order.
4. **Return value.** A `Process()` that returns `false` produces no metadata. Check
   it does not fail out on a missing optional `mlparams` key.
5. **Metadata not muxed.** With discrete elements, postprocess metadata must reach
   `qtivoverlay` through `qtimetamux`. This is a pipeline-topology bug, not a module
   bug — see `qimsdk-gstreamer-app-builder`.
6. **Synthetic input.** A gradient or solid-color test frame legitimately yields no
   detections.

### Issue 7: Detections are garbage, saturated, or NaN even though the decode math is verified correct

**Symptom:** The postprocess callback/module itself is correct (verified against a
host CPU reference run on real tensors — see `references/host-harness.md`), but
on-device results are still wrong in one of these ways: scores pinned at an
activation's max (e.g. exactly `1.0`) for hundreds of entries every frame, scores
all NaN (sometimes only during an early warm-up window), or the same byte-identical
tensor served across many consecutive frames (a stale/cached buffer, not fresh
inference output).

**Cause:** This is an *input*-side bug, not a decode bug — `qtimlvconverter`'s
`mean`/`sigma` do not match the model's measured `value_range`. In particular,
`sigma` is documented by `gst-inspect-1.0` as a divisor but empirically behaves as
a **multiplier** on pixels `qtimlvconverter` has already pre-scaled to `[0.0, 1.0]`
— setting `sigma=255` (the standard "normalize 0-255 to 0-1" idiom) on such an
element re-multiplies an already-correct `[0,1]` pixel back up toward `[0,255]`,
saturating the model. Sustained saturation under load can cascade into buffer-pool
staleness, so a stale/duplicate-tensor symptom can share this same root cause. See
`references/model-inspection.md`'s "Input preprocessing: deriving `qtimlvconverter`
`mean`/`sigma` from `value_range`" for the full finding and the correct values to
derive.

**Fix:** Recompute `mean`/`sigma` from the model's measured `value_range`
(`metadata.json` / the model's own reference implementation / a reference-dump
comparison), not from the property doc's "divisor" wording or a generic
`sigma=255` habit. Verify by comparing the callback's raw tensor stats against a
host CPU reference-inference run on the same input — a healthy, sparse
distribution confirms the fix. This is a pipeline-construction parameter owned by
whichever app-builder skill wrote the `qtimlvconverter` element
(`qimsdk-python-app-builder`, `qimsdk-cpp-app-builder`, or
`qimsdk-gstreamer-app-builder`), not by this skill's generated postprocess
artifact — but it is diagnosed from exactly the same raw-tensor logging this
skill's callbacks/modules already produce.

### Issue 8: Boxes clustered small in the top-left corner

**Cause:** The coordinate transform to the 0.0–1.0 relative system was skipped, so
pixel values (0..640) are being interpreted as relative values (0..1) and clamp near
zero.

**Fix:** Apply the `input-tensor-region` transform from
`references/module-contract.md`. Every detection and keypoint coordinate must end up
in 0.0–1.0.

### Issue 9: Boxes at the wrong aspect ratio or offset by a constant

**Cause:** Letterbox padding not accounted for. The model input is square; the frame
is not; the converter padded it.

**Fix:** `input-tensor-region` already describes the content area inside the padded
input — transforming against it removes the padding. If a hand-rolled letterbox
correction was also applied, the correction is applied twice; remove one.

### Issue 10: Boxes transposed (x/y swapped)

**Cause:** The box tensor is `[y1, x1, y2, x2]` (TensorFlow convention) but was read
as `[x1, y1, x2, y2]`.

**Fix:** Swap. Confirm on a real image with a distinctly non-square object — a
transposed box is unmistakable.

### Issue 11: Every label off by one

**Cause:** Class index base mismatch. Models trained with a background class emit
1-based indices against a label file that starts at the first real class.

**Fix:** Compare the model's class count to the label file's entry count. A 1001 vs
1000 or 91 vs 90 difference is the signature of a background class at index 0.

### Issue 12: Duplicate stacked boxes, or over-merged detections

**Cause:** NMS applied twice, or not at all. Whether the graph already ran NMS is a
property of the export, not the family — an AI Hub 3-tensor split export has NMS
baked in; a raw fused-block export does not.

**Fix:** Establish which from `references/decode-recipes.md` or by inspecting the
output for the padding pattern typical of post-NMS tensors (a few valid rows
followed by zeros).

### Issue 13: Crash or garbage after a model update

**Cause:** A new release changed the output signature. The module's hardcoded
indices and shapes now address the wrong data.

**Fix:** Re-run `inspect_model.py` and diff against the `model-io.json` in the
artifact. Record both versions with hashes in the artifact's README. This is why
`model-io.json` ships inside the artifact.

## Quantization

### Issue 14: Dequantized values are absurd or NaN

**Cause A:** A scale/zero-point constant copied from a different asset. These are
per-export.
**Fix:** Read `qscale`/`qoffset` from the tensor at runtime.

**Cause B (QNN):** With native output dtype, QNN can wrap a quantized `uint16` in a
float16 container and report a float-ish type while the bits are integer.
**Fix:** If the signature shows a float16-ish type *with* quantization parameters
present and values look nonsensical, reinterpret the bits as `uint16`, then
dequantize with the metadata's scale and offset.

### Issue 15: Module expects float but receives integers — or crashes on-device with the module's own code never running

**Cause:** Caps declare `"FLOAT32"` while the runtime path delivers quantized data,
or the module declared `"UINT8"` and then read the buffer as `float*`. The much
more dangerous direction: the module declared `"UINT8"` because
`inspect_model.py` measured the model's on-disk output dtype as `uint8` (true for
any w8a8 export), without checking what the *runtime* actually delivers to
`Process()`. For the standard `qtimlelement`/`qtimltflite` flow, quantized model
outputs are **always** dequantized to FLOAT32 by that upstream element itself,
before a postprocess module ever runs — regardless of the on-disk dtype. See
`references/module-catalog.md`'s `yolov8` entry and `references/decode-recipes.md`
for measured confirmation across several w8a8 exports.

**Symptom on device (the dangerous case):** SIGSEGV with the crash **inside the
upstream inference element's own code** — e.g. a backtrace rooted in
`gst_ml_tflite_engine_execute` (`libgstqtimltflite.so`), not anywhere in the
generated module. This happens because `Caps()` negotiates the tensor buffer's
element size *before* `Process()` is ever called: declaring `"UINT8"` negotiates
a 1-byte-element buffer, but the upstream element writes its always-float32
dequantized output into it anyway, corrupting memory. The fault surfaces deep in
vendor code, often on a later buffer than the first, which reads exactly like an
unrelated pipeline, delegate, or hardware bug — it is not one; it is a `Caps()`
mismatch in the postprocess module.

**Why host verification (tier 3/4) can pass anyway:** `scripts/verify_module.sh`'s
harness calls `Process()` directly with tensors built from a dump's own recorded
dtype. If the dump was taken with a bare interpreter (which reports the model's
on-disk dtype — `uint8` for w8a8) and the module declares/reads `"UINT8"` to
match, the harness sees internally-consistent uint8 data end to end and passes,
having never exercised the real caps-negotiation/buffer-size step that crashes on
device. `scripts/dump_reference_output.py` now writes a `<outdir>_float32/`
sibling dump for exactly this reason (each integral output tensor dequantized, or
passed through as its raw value cast to float when `quant_scale==0` — a genuine
unquantized index, not affine data). **Verify against that float32 dump, not the
raw one, for any quantized model in the standard flow** — it is what `Process()`
actually receives on device.

**Diagnostic technique if this is suspected after the fact:** if a device swap of
*only* the postprocess module (e.g. `module=yolov8` works, `module=<new>` crashes,
same model/delegate/pipeline otherwise) isolates the fault to the module, and a
live `gdb -p <pid> -batch -ex 'bt' -ex 'thread apply all bt'` on the still-spinning
crashed process (glibc's default SIGSEGV handler spins waiting for a debugger
attach — no core dump needed) shows the fault inside the inference element rather
than the module's own frames, the two findings are **not** contradictory: they are
the exact signature of a `Caps()` format mismatch, not an unrelated environmental
issue. Check `Caps()` before looking anywhere else.

**Fix:** Make the declaration and the read agree with what the runtime actually
delivers, not with the on-disk dtype. Declaring `"FLOAT32"` is the common,
correct case for a standard-flow module — the standard TFLite/QNN flows
dequantize before postprocess. If the module declares `"UINT8"`, it owns the
dequantization, and that declaration must be justified by evidence the specific
pipeline path genuinely delivers raw quantized bytes, not by the model's on-disk
dtype alone.

## Inspection Tooling

### Issue 16: Cannot read a `.dlc` or QNN `.bin`

**Cause:** No QAIRT SDK on the host, or `snpe-dlc-info` isn't set up yet. These
formats have no pure-Python reader.

**Fix:** Run `scripts/install_qairt_sdk.sh` — it locates the SDK via
`QNN_SDK_ROOT` / `SNPE_ROOT` / `QAIRT_SDK_ROOT` / the conventional install
roots the same way `inspect_model.py` does. If found but `snpe-dlc-info`
fails on missing dependencies, install them into the same dedicated
virtualenv (never the system Python) and retry — a failed first run is not
the same as "not installed". If genuinely missing, QAIRT has no pip package
and no scriptable anonymous download; the script prints Qualcomm's public
developer download page (free Qualcomm ID signup, never an internal/gated
tool such as QPM) and asks the user to complete that step. Only once the SDK
truly cannot be located or made to work: inspect a sibling `.tflite`/`.onnx`
asset of the same model and mark the signature as coming from the sibling
asset (watching for NCHW vs NHWC), or read the package's `metadata.json` and
mark the signature "declared, not measured". Never proceed on guessed shapes.

### Issue 17: ONNX shapes contain symbolic names

**Cause:** Dynamic axes are declared as strings (`"batch"`, `"num_dets"`).

**Fix:** Run one inference with a concrete input and read the actual output array
shapes. `scripts/dump_reference_output.py` does this.

### Issue 18: TFLite shapes all show 1 in the batch axis

**Cause:** `get_output_details()` reports the allocated shape. Flexible axes appear
resolved.

**Fix:** Check `shape_signature`, where `-1` marks a genuinely dynamic axis.

### Issue 19: `ai_edge_litert` / `tensorflow` not installed

**Fix:** Run `scripts/install_tflite_tools.sh` (or ask the user whether they'd
rather run it themselves) — installs `ai-edge-litert` inside a dedicated
virtualenv, never the system Python. `inspect_model.py` tries `ai_edge_litert`
first, then `tensorflow.lite`, and reports which reader it used. If neither is
available it says so rather than falling back to a guess.

## Process Discipline

### Issue 20: Full-disk search hangs the session

**Symptom:** A `find` over `/`, `$HOME`, or a Yocto build tree runs for tens of
minutes.

**Cause:** Searching for a model, label file, or SDK instead of using a fixed path.
Cost scales with files traversed, not files matched; suppressing errors does not
help.

**Fix:** Fixed-path, already-acquired input only — this skill never searches the
filesystem for a model; a name/URL/AI Hub/Hugging Face id that isn't on disk yet
needs the user to download it and supply a path. Ask the user for a path rather than
scanning. When dispatching a sub-agent, ensure its prompt contains no "search for"
instruction against a large root — a fresh sub-agent will execute it literally.

### Issue 21: Generated module encodes an invented layout

**Symptom:** Code compiles and runs; results are confidently wrong.

**Cause:** The pre-flight gate was skipped and shapes came from the model's name or
from a similar family rather than from measurement.

**Fix:** Re-run the gate. Every shape, index, and constant must trace to
`inspect_model.py`, the user, or a confirmed recipe. This is the failure
mode the whole skill is arranged to prevent.

## Metadata Serialization

### Issue 22: SIGSEGV / `GStreamer-CRITICAL` `gst_structure_validate_name` assertions, with no error inside the callback or module itself

**Symptom:** The callback/module runs, decodes detections, and returns success (or
`true`) with no exception, no bad index, no obviously wrong math — but the process
later crashes with `SIGSEGV`, preceded by a burst of
`gst_structure_new_valist: assertion 'gst_structure_validate_name (name)' failed`
and/or `structure_serialize: assertion 'structure != NULL' failed` messages. The
crash appears to come from `qtimetamux` or another downstream metadata stage, which
makes it look unrelated to the postprocess code that actually caused it.

**Cause:** A per-keypoint `name` field was left unset. `qti::MLKeypoint` (Mode C/P
custom callbacks, see `custom-postprocess-handoff.md`) and the Mode M native
`Keypoint` type (used in `PoseEstimation.keypoints`, see `module-templates.md`'s
Pose Estimation section) both declare `name` as a plain `std::string` with **no
non-empty default** — it defaults to `""`. An empty or otherwise invalid name is
accepted silently by the struct itself, but fails GStreamer's internal
`gst_structure_validate_name` assertion the moment that detection's metadata is
serialized/muxed downstream (in `qtimetamux` or equivalent), well after the
callback/module has already returned. This applies to **every** keypoint/landmark
pushed — a `PoseEstimation` result's `keypoints` vector, or an `ObjectDetection`
result's `landmarks` vector (e.g. face landmarks) — not just pose models.

**Fix:** Give every keypoint a non-empty, reference-sourced name before pushing it
— never leave `kp.name` unset or default-constructed. Source the names from the
model's own reference implementation or documented landmark/keypoint order (e.g.
"left eye, right eye, nose, left mouth corner, right mouth corner" for
`face_det_lite`, traced to `qai_hub_models.models.face_det_lite`), the same way
box/score decode math must be sourced — never invent an order, but always assign
*something* traceable rather than leaving the field empty. Verify by running the
callback/module against real tensors end-to-end through the actual metadata
pipeline stage (Tier 3/4 verification), not just by unit-testing the decode
math in isolation — a host harness that only calls the callback/module directly
and inspects its return value will not catch this, since the callback/module
itself never errors; the crash only manifests once GStreamer tries to serialize
the result.
