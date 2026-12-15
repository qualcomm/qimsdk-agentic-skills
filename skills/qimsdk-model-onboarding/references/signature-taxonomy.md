# Output Signature Taxonomy

Map a **measured** output signature to an IMSDK post-process type. The type
determines the module's `Caps()` `"type"` field, which `std::any` output payload
`Process()` must fill, and which engine processing path runs.

## The Eight Types

These are the only valid `"type"` values in `Caps()`. They are matched by the
engine when the module is loaded; an unrecognized string makes module creation
fail with "Failed to extract ML engine type".

| `"type"` | `Process()` casts `output` to | Rendered as |
|---|---|---|
| `object-detection` | `ObjectDetections` (`vector<ObjectDetection>`) | Bounding boxes, optional landmarks |
| `pose-estimation` | `PoseEstimations` (`vector<PoseEstimation>`) | Keypoints and skeleton links |
| `image-classification` | `ImageClassifications` (`vector<ImageClassification>`) | Top-k labels |
| `audio-classification` | `AudioClassifications` (`vector<AudioClassification>`) | Labels from an audio window |
| `image-segmentation` | `Segmentations` (`vector<Segmentation>`) | Per-pixel class mask |
| `depth-estimation` | `DepthMaps` (`vector<DepthMap>`) | Per-pixel depth values |
| `super-resolution` | `VideoFrame` | An upscaled image |
| `tensor` | `Tensors` (`vector<Tensor>`) | Raw tensors passed downstream |

`qti-ml-post-process.h` also defines `DetectionPrediction`, `PosePrediction`,
`ImageClassPrediction`, `AudioClassPrediction` — doubly-nested `vector<X>` aliases
for a batch of frames at the pipeline level. **`Process()` never casts `output` to
these.** Confirmed by reading every shipped module's `Process()`
(`ml-postprocess-yolov8.cc`, `-hrnet.cc`, `-mobilenet.cc`, `-yamnet.cc`, …): each
call receives/fills the single inner container directly. Casting to a
`*Prediction` type makes `output.type()` mismatch and silently drops every
result. See `references/module-contract.md`'s Output section for the full
per-type fill pattern and the two types (`super-resolution`, `tensor`) that fill a
pre-allocated buffer instead of appending to an empty vector.

## Classification by Signature

Run `scripts/classify_signature.py model-io.json` first, then confirm against these
tables. The script is a heuristic advisor; these tables plus the model's documented
task are the decision.

### Object detection

| Measured signature | Reading |
|---|---|
| 3 tensors: `[1, N, 4]` + `[1, N]` + `[1, N]` | Split layout: boxes, scores, class indices. The most common AI Hub detector export. `N` is typically 8400 (640×640, 3 strides) or 25200. |
| 2 tensors: `[1, 4, N]` + `[1, C, N]` | Dual-block: transposed boxes and per-class scores. `C` = class count (+1 if background). |
| 1 tensor: `[1, 4+C, N]` or `[1, N, 4+C]` | Fused block. Channel-major vs box-major changes indexing — check which axis holds 4+C. |
| 4 tensors: boxes + classes + scores + count | TFLite SSD detection postprocess op already ran; count tensor gives valid detections. |
| `[1, N, 6]` | Already-NMS'd `[x1,y1,x2,y2,score,class]` rows. |
| Boxes plus a `[1, N, K, 2or3]` tensor | Detection with landmarks — fill `ObjectDetection::landmarks`. |

`N` in the thousands with a small trailing dimension is the strongest detector
signal. Feature-map-shaped outputs (`[1, 80, 80, 255]`) mean raw anchor grids that
still need anchor decoding — confirm strides and anchors from the reference
implementation before writing anything.

### Pose estimation

| Measured signature | Reading |
|---|---|
| `[1, K, 3]` or `[1, K, 2]` | K keypoints as coordinates (+confidence). Direct regression. |
| `[1, H, W, K]` | Heatmap per keypoint — argmax per channel, optionally sub-pixel refined. HRNet-style. |
| `[1, K*3]` flat | Flattened keypoints; K must come from the model's docs, not from dividing and hoping. |
| Detection tensors + `[1, N, K, 3]` | Multi-person pose: boxes plus per-box keypoints. |

The keypoint **order** and the skeleton **link list** are model-specific and never
derivable from shapes. They come from the recipes, the reference implementation, or
the user.

### Image / audio classification

| Measured signature | Reading |
|---|---|
| `[1, C]` with C matching a label set | Logits or probabilities. Sum≈1.0 over a real input means softmax already applied; otherwise apply it. |
| `[1, 1, 1, C]` | Same, with kept spatial dims — squeeze. |
| `[1, T, C]` | Per-timestep logits, audio: CTC-style. Needs collapse/decoding logic. |

`image-classification` vs `audio-classification` is decided by the input tensor, not
the output: an audio model's input is `[1, samples]` or `[1, frames, mels]`. The
distinction matters because it selects the engine's processing path.

### Segmentation

| Measured signature | Reading |
|---|---|
| `[1, H, W, C]`, C = class count | Per-pixel logits; argmax over C gives the mask. |
| `[1, H, W, 1]` or `[1, H, W]` int | Argmax already applied — mask indices directly. |
| `[1, H, W, 1]` float, values 0..1 | Binary mask; threshold it. |
| Detection tensors + `[1, h, w, M]` masks | Instance segmentation (YOLO-seg): M mask prototypes combined per detection by coefficients. |

Fill `Segmentation::n_rows` / `n_columns` from the **mask** dimensions, not the
input image dimensions.

### Depth and super-resolution

| Measured signature | Reading |
|---|---|
| `[1, H, W, 1]` or `[1, H, W]` float | Depth or disparity map → `depth-estimation`. Values are usually relative, not metric. |
| `[1, H*s, W*s, 3]` where s > 1 | Upscaled image → `super-resolution`, written into a `VideoFrame`. |

Depth and single-channel segmentation have the same shape. The difference is
semantic: continuous values → depth, class indices → segmentation. Resolve it from
the model's task, and note the dtype — an int output is almost never depth.

### Tensor pass-through

Use `tensor` when the model's output should reach the app undigested, or as a
staging step while decode logic is still being developed. It is also the right
type for a model whose result feeds another model rather than a renderer.

## Ambiguity Resolution

When two types remain plausible after the tables:

1. Check the model's documented task from its source page — AI Hub and Hugging Face
   state it explicitly.
2. Check the input tensor: audio vs image resolves several ambiguities.
3. Run `scripts/dump_reference_output.py` on a real input and look at the actual
   values. Detection scores cluster near 0 with a few high peaks; classification
   logits spread; depth maps are smooth; masks are piecewise constant. Value
   distribution settles most cases the shapes cannot.
4. Ask the user.

Do not resolve ambiguity by picking the more common type. A depth model classified
as segmentation produces a plausible-looking but meaningless overlay, which is
worse than an honest question.

## What the Signature Cannot Tell You

The measurement gives shapes, dtypes, and quantization. It does **not** give:

- box coordinate convention — `xywh` (centre) vs `xyxy` (corners) vs `ltwh`
- coordinate scale — normalized 0..1 vs input-pixel vs stride-relative
- whether NMS already ran inside the graph
- class index base — 0-based vs 1-based with background at 0
- keypoint order and skeleton links
- label file order and class count agreement
- whether scores are logits, sigmoid, or softmax outputs
- anchor tables and strides for grid-based detectors

Every one of these changes the generated code and none is measurable from the
signature alone. Get them from `references/decode-recipes.md`, the model's
reference implementation, or the user — or leave a documented TODO.
