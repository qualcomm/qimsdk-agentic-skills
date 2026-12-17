# Built-In Module Catalog

**Check this before generating anything — reuse first.** These modules ship with
IMSDK today, and a reused module needs no build, no cross-compile, no deployment,
and no maintenance. If a module's caps and decode semantics cover the measured
signature, that is the default outcome: generate the reuse manifest artifact
(`qimsdk-model-adapter-<model>/`, see `references/artifact-contract.md`'s
Existing Module Reuse section) recording `module=<name>` instead of generating
anything new. Build a new module or callback only when no existing module covers
the signature, or the user explicitly asked for a new build despite the match —
state the match and the override explicitly in that case.

Verified against the installed module set at
`/usr/lib/imsdk/qtimlpostprocess/modules/` and the `Caps()` `"type"` declared in
each module's source.

## Modules by Type

| `module=` | Type | Family / intended models |
|---|---|---|
| `yolov8` | `object-detection` | YOLOv5/v6/v7/v8/v10/v11/X, RTMDet, DETR variants — the general-purpose box detector |
| `yolov5` | `object-detection` | YOLOv5-specific layout |
| `yolo-nas` | `object-detection` | YOLO-NAS layout |
| `ssd-mobilenet` | `object-detection` | SSD-MobileNet with anchor decoding |
| `qfd` | `object-detection` | Qualcomm face detection |
| `qpd` | `object-detection` | Qualcomm person/foot detection (`foot_track_net`) |
| `palmd` | `object-detection` | MediaPipe palm detection |
| `east-textdt` | `object-detection` | EAST text detection |
| `easy-ocr-detector` | `object-detection` | EasyOCR text-region detection (links OpenCV) |
| `mediapipe-pose` | `object-detection` | MediaPipe pose **detector** stage (boxes, not keypoints) |
| `hrnet` | `pose-estimation` | HRNet heatmap pose |
| `posenet` | `pose-estimation` | PoseNet |
| `hlandmark` | `pose-estimation` | Hand landmarks |
| `lite-3dmm` | `pose-estimation` | 3D face morphable-model landmarks |
| `mediapipe-pose-landmark` | `pose-estimation` | MediaPipe pose **landmark** stage |
| `mobilenet` | `image-classification` | Classifier whose output is already normalized |
| `mobilenet-softmax` | `image-classification` | Classifier needing softmax applied |
| `qfr` / `qfr-softmax` | `image-classification` | Qualcomm face recognition, without / with softmax |
| `ocr` | `image-classification` | OCR classification stage |
| `ocr-recognizer` | `image-classification` | OCR character recognition |
| `deeplab-argmax` | `image-segmentation` | DeepLab-style per-pixel logits with argmax |
| `yolov8-seg` | `image-segmentation` | YOLOv8 instance segmentation |
| `midas-v2` | `depth-estimation` | MiDaS v2 relative depth |
| `srnet` | `super-resolution` | Super-resolution upscaler |
| `yamnet` | `audio-classification` | YAMNet audio events |
| `wave2vec` | `audio-classification` | Wav2Vec speech |
| `tensor` | `tensor` | Raw tensor pass-through to the app |

## Reuse Decision Procedure

A built-in module is reusable when **both** hold:

1. **Caps accept the measured signature.** Read the candidate's `kModuleCaps` in
   its source and check every dimension of your measured shapes against its
   `"dimensions"` alternatives, including whether the ranges cover your `N` and
   class count.
2. **Decode semantics match the model family.** Same box convention, same score
   activation, same class-index base, same NMS expectation. Matching shapes with
   different semantics gives boxes in the wrong places — worse than no module.

If (1) holds but (2) is uncertain, the cheapest resolution is empirical: run the
model in a pipeline with the candidate module on a real image and look at the
overlay. A correct match is unmistakable; a mismatch is too.

Check the module source, now mirrored inside this skill at
`references/implementations/<category>/ml-postprocess-<name>.cc` (verbatim copy,
kept for retrieval grounding independent of whether an external `qimsdk`
checkout is present) — or at the original location,
`gstreamer/gst-plugin-mlpostprocess/modules/<category>/ml-postprocess-<name>.cc`,
if working from that checkout directly. Each category directory under
`references/implementations/` also has an `IMPLEMENTATIONS.md` documenting that
module's tensor contract, decode semantics, runtime assumptions, and reuse
criteria in more depth than this catalog's one-line summary — see
`references/implementations/README.md` for the exact/similar/no-match/uncertain
match procedure that governs non-binary cases this catalog's binary Reuse
Decision Procedure doesn't resolve.

## `yolov8` — the wide-coverage detector

Worth checking first for any box detector. Its caps accept three alternatives:

| Alternative | Shapes |
|---|---|
| Triple-block (split) | `[1, N, 4]` + `[1, N]` + `[1, N]` |
| Dual-block | `[1, 4, N]` + `[1, C, N]` |
| Mono-block (fused) | `[1, 4+C, N]` |

with `N` ranging 21–42840 and `C` up to ~1001, all `FLOAT32`. This is why the
sibling skills' model catalogs map YOLOv5/v7/v10/v11/X, RTMDet, and the DETR family
all to `module=yolov8` — AI Hub exports them to the same split layout.

**Measured example** (from AI Hub TFLite exports, all four verified identical in
structure):

```
yolov5_float, yolov10_det_w8a8, yolov6_w8a8, rtmdet_float:
  OUT 0  boxes     [1, 8400, 4]
  OUT 1  scores    [1, 8400]
  OUT 2  class_idx [1, 8400]
```

All four match the triple-block alternative — `module=yolov8` covers them, with no
new module needed.

**The `uint8` above is what `inspect_model.py` measures on disk for the w8a8
variants — it is NOT what `Process()` receives.** `qtimltflite`/the QNN delegate
dequantizes these outputs to FLOAT32 themselves before a postprocess module ever
sees them, in the standard flow — this is why `module=yolov8`'s shipped `Caps()`
declares `"FLOAT32"` for this alternative even though two of the four measured
exports are on-disk `uint8`. Declaring `"UINT8"` for a model like this because
`inspect_model.py` reported `uint8` is the exact mistake that crashed a generated
module on-device (see `references/troubleshooting.md` Issue 15) — the module's
own `Caps()` then negotiates a 1-byte-element buffer that `qtimltflite` writes
float32 into, corrupting memory. `scripts/dump_reference_output.py` writes a
`<outdir>_float32/` sibling dump for exactly this reason — verify against it, not
the raw on-disk dump, for a quantized model in the standard flow.

## Model-Name Lookups

The sibling app-builder skills (Python, C++ and GStreamer) each carry a
`model-catalog.md` with per-model tables mapping known AI Hub model names and
`.tflite` filenames to `module=`, `labels=`, `settings=`, and delegate values.

Check those before concluding a model is unsupported — a named model may already be
fully resolved there. Those tables are authoritative for the models they list; this
skill's job starts where they end.

## When a New Module Is Justified

Build a new module or callback when the measured signature falls outside every
existing module's caps, the semantics genuinely differ, or the user explicitly
asked for a new build despite an existing match. Common legitimate cases:

- an output layout no alternative covers (oriented boxes `[1, N, 5]`, 6-column
  post-NMS rows, multi-head outputs)
- a task with no shipped module for that variant (rotated-box detection,
  keypoint+box fused single-stage models, instance segmentation for a non-YOLO
  topology)
- a model needing decode logic no existing module implements (CTC collapse,
  anchor-based grid decoding with custom strides)
- the user explicitly asked to build a new module/callback despite a covering
  match (a named mode, or an explicit "build it anyway" / "don't use the existing
  one" request)

State in the response which existing modules you checked and on what grounds each
was accepted, rejected, or overridden by explicit request. "No module exists"
without that check is the failure mode this catalog exists to prevent.
