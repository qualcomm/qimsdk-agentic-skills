# Host Harness and Verification

Build and exercise a Mode M module on the workstation, before any device is
involved. The harness `dlopen`s the module exactly as the engine does, so it catches
interface, caps, and indexing errors in seconds instead of after a cross-compile and
a deploy.

## Verification Tiers

Always state which tier you reached. Never imply a higher one.

| Tier | Proves | Requires |
|---|---|---|
| 1 — Compiles | Interface conformance, `-Werror` clean, caps JSON is valid JSON | A host compiler |
| 2 — Loads and runs | `NewModule` symbol resolves, `Caps()` parses, `Process()` survives synthetic tensors | Harness |
| 3 — Real tensors | Decode produces plausible results on real model output | Harness + `dump_reference_output.py` (the `_float32` sibling dump for a quantized model — see "Feeding Real Tensors" below) |
| 4 — Matches reference | Decode is correct | Tier 3 + the model's reference decode for comparison |

Tier 2 catches the majority of real defects: wrong tensor count assumptions,
out-of-bounds indexing, missing `mlparams` keys, an output type mismatch, a caps
JSON typo. Reaching tier 2 is cheap; skipping it is why modules fail on device with
opaque errors.

## Running the Verifier

```bash
scripts/verify_module.sh <artifact_dir> [--imsdk-include <path/to/modules>]
```

It configures and builds the module for the **host**, then builds and runs the
harness against the produced `.so`. Steps:

1. `cmake` configure + build → tier 1
2. `dlopen` the `.so`, resolve `NewModule`, call `Caps()` → tier 2a
3. Validate the caps JSON parses and its `"type"` is one of the eight → tier 2b
4. Call `Configure()` with the artifact's labels/settings, if present
5. Call `Process()` with zero-filled tensors shaped per the caps → tier 2c
6. If a tensor dump is supplied, replay it and print decoded results → tier 3

Exit code is non-zero on the first failing step, with the failing tier named.

`--imsdk-include` points at
`gstreamer/gst-plugin-mlpostprocess/modules/` in an IMSDK source tree, for
`qti-ml-post-process.h` and friends. If the artifact vendored the headers into its
own `include/`, omit the flag.

**Host build caveat.** A host `.so` proves the code compiles and behaves; it is not
deployable. The device needs an aarch64 build — route that through `qimsdk-deploy`
Mode M (distro cross-compiler, no SDK). Say plainly in the report that host
verification passed and device deployment is a separate step, and record device
validation as **pending** in the artifact's README until that step returns
`module_registered: true`.

## Harness Design

`scripts/harness/main.cc` mirrors the engine's loading sequence:

```cpp
typedef IModule* (*NewIModule)(LogCallback);

void *handle = dlopen(module_path, RTLD_NOW);
NewIModule NewModule =
    reinterpret_cast<NewIModule>(dlsym(handle, ML_POST_PROCESS_MODULE_NEW_FUNC));

IModule *submodule = NewModule(logger);       // inside try/catch
std::string caps = submodule->Caps();
submodule->Configure(labels_file, json_settings);
submodule->Process(tensors, mlparams, output);
```

Deliberate fidelity points:

- `RTLD_NOW`, so unresolved symbols fail at load exactly as in the engine
- symbol name from the `ML_POST_PROCESS_MODULE_NEW_FUNC` macro, not a literal
- `NewModule` called inside `try`/`catch`, as the engine does
- `output` pre-typed by the harness according to the caps `"type"`, as the engine
  does — this is what makes the module's `output.type()` check meaningful
- `mlparams` populated with `input-tensor-dimensions` and `input-tensor-region`, so
  the coordinate transform path is actually exercised

The harness then prints whatever the module produced: box coordinates, keypoints,
class names, mask dimensions. That printout is the tier-3 evidence.

> The older standalone harness under `~/projects/ml-post-process/` targets an
> earlier namespaced API (`postprocess::IModule`, `NewModule()` with no logger). Do
> not copy it. The current interface is non-namespaced with a `LogCallback`
> parameter, per `references/module-contract.md`.

## Feeding Real Tensors

```bash
python3 scripts/dump_reference_output.py <model> --input <real_image> --outdir dump/
scripts/verify_module.sh <artifact_dir> --tensor-dump dump/
```

`dump_reference_output.py` runs one inference and writes each output tensor as
`.npy` (for Python-side comparison) and raw little-endian `.raw` (for the harness),
plus `manifest.json` with each tensor's index, name, shape, dtype, and quantization.
The harness reads the manifest, allocates matching buffers, and hands the module
that data directly.

**This is byte-identical to what the pipeline delivers only for an unquantized
model.** For a quantized (w8a8) TFLite model, this primary dump preserves the
model's on-disk dtype (`uint8`) — but the standard `qtimlelement`/`qtimltflite`
flow dequantizes such outputs to FLOAT32 itself *before* a postprocess module
ever runs, regardless of that on-disk dtype. Verifying a module that declares
`"UINT8"` against this primary dump gives a **false tier-3/4 pass**: the harness
feeds it internally-consistent uint8 data end to end, never exercising the real
caps-negotiation/buffer-size step that crashes on device (`references/troubleshooting.md`
Issue 15). `dump_reference_output.py` writes a `<outdir>_float32/` sibling
dump for exactly this case (each integral output tensor dequantized, or passed
through as its raw value cast to float when `quant_scale==0` — a genuine
unquantized index, not affine data). **For any quantized model in the standard
flow, verify against `<outdir>_float32/`, not the primary dump** —
`scripts/verify_module.sh <artifact_dir> --tensor-dump <outdir>_float32/`.

Use a **real** image. A synthetic gradient makes a detector emit zero boxes, which
is correct behaviour that reads exactly like broken decode.

## Interpreting Tier-3 Output

Sanity checks on the printed results, in order:

| Symptom | Likely cause |
|---|---|
| Zero detections on an image with obvious objects | Threshold too high; score activation applied twice; wrong score tensor index |
| All boxes crammed in the top-left, small | Missing the pixels → relative coordinate transform |
| Boxes correct in shape but transposed | Axis order is `[y1,x1,y2,x2]`, not `[x1,y1,x2,y2]` |
| Boxes far too large or off-screen | Coordinates were already normalized; the transform divided again |
| Every label off by one | Class index base mismatch (background at 0) |
| Duplicate stacked boxes | NMS needed but not applied |
| Too few boxes, adjacent objects merged | NMS applied when the graph already did it |
| Plausible boxes, nonsense labels | Label file class count disagrees with the model's |
| Garbage values, no crash | Wrong axis stride on a fused block, or reading a channel-major tensor as box-major |

Every one of these is a decode-recipe question, not a code-structure question — go
back to `references/decode-recipes.md` and the model's reference implementation.

## Tier 4 — Reference Comparison

Decode the dumped tensors twice: once by the module (harness output) and once in
Python with logic taken from the model's reference implementation. Compare box
counts, then per-box IoU and labels.

Agreement on a real image is the only evidence that the decode is actually correct.
Report it as such — and when you have not done it, report that the decode is
plausible but unverified against a reference.

## On-Device Verification

After host verification and an aarch64 build deployed via `qimsdk-deploy` Mode M:

```bash
gst-inspect-1.0 qtimlpostprocess | grep -A20 "module"      # module appears in the enum
GST_DEBUG=qtimlpostprocess:5,qtimlvconverter:4 gst-launch-1.0 ...
```

A module missing from the enum means the library failed to load or its caps JSON
failed to parse — the engine drops such modules silently from the property enum.
See `references/troubleshooting.md`.
