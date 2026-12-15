# Decode Recipes

Decode math for model families whose layout is confirmed by a shipped IMSDK module
or by the model's own reference implementation.

> **Scope rule.** A family is in this file only if its decode is confirmed. If the
> model in front of you is not here, you may **not** infer its convention from a
> similar-looking entry. Get it from the model's reference implementation or the
> user, or write a documented TODO. A wrong box convention produces boxes in
> plausible-but-wrong places — the hardest class of bug to attribute.

## What a Recipe Must Pin Down

Before writing decode code, all of these must be known:

| Fact | Why it matters |
|---|---|
| Box convention: `xyxy` / `xywh`-centre / `ltwh` | Wrong choice mislocates and misscales every box |
| Coordinate scale: normalized 0..1 / input pixels / stride units | Off by a factor of the input size |
| Score activation: raw logits / sigmoid / softmax already applied | Double-activation compresses all scores |
| NMS: already in the graph, or needed | Duplicate boxes, or over-suppressed detections |
| Class index base: 0-based, or 1-based with background at 0 | Every label shifted by one |
| Anchors and strides, for grid outputs | Boxes land at wrong scales |
| Keypoint order and skeleton links, for pose | Skeleton drawn as a tangle |

## YOLO Split Layout (3 tensors) — confirmed

The layout AI Hub exports for YOLOv5/v6/v7/v8/v10/v11/26, YOLOX, and RTMDet.
Verified by inspecting five AI Hub TFLite exports (`yolov5_float`, `yolov6_w8a8`,
`yolov10_det_w8a8`, `rtmdet_float`, `yolo26_det_float`), all identical in
structure:

```
OUT 0  boxes      [1, N, 4]   float32
OUT 1  scores     [1, N]      float32
OUT 2  class_idx  [1, N]      float32   (name varies: class_idx / classes)
```

with `N = 8400` for 640×640 input.

Properties of this export:

- Boxes are `xyxy` corners in **input-tensor pixel** coordinates. Confirmed
  empirically: a real inference of `rtmdet_float.tflite` produced box values in
  the range −103…719 for a 640×640 input. Normalized output would sit in 0…1.
- `scores` are 0..1 probabilities, already activated (measured max 0.689 on a
  real image). Do not apply sigmoid or softmax again.
- The class tensor holds a class index. Its dtype varies by export — `float32`
  in some, `int8` in others (`rtmdet_float` uses `int8`) — so read it at the
  measured dtype and bound-check before mapping to a label. Measured range
  0…79 confirms 80 COCO classes, 0-based, with no background class.
- **NMS presence varies per export — always check.** This layout is often
  described as "NMS already applied", and for some exports it is, but that is not
  a property you may assume. The same rtmdet split export returned 31 raw
  candidates above a 50% threshold that cluster into 3 real objects, i.e. NMS had
  *not* run. See "Checking whether NMS already ran" below.
- `yolo26_det_float` (AI Hub `yolo26_det`, tflite/float) independently confirmed
  every property above on its own real-image dump: `class_idx` ships as `uint8`
  on disk (always dequantized/read-through as the measured integer range 0..79,
  not re-scaled — see the `module-catalog.md` FLOAT32-Caps() note for the
  general version of this gotcha), boxes are `xyxy` pixel corners (visually
  confirmed by rendering both axis-order hypotheses over the real input and
  comparing to recognizable objects), scores already activated 0..1, and NMS had
  **not** run (raw output clustered into near-duplicate boxes per real object,
  same signature as the rtmdet_float case below).
- Handled by `module=yolov8`, triple-block alternative. **No new module needed for
  this layout** — verify against `references/module-catalog.md` before generating.

Decode:

```cpp
const float *boxes   = static_cast<const float*>(tensors[0].data);
const float *scores  = static_cast<const float*>(tensors[1].data);
const float *classes = static_cast<const float*>(tensors[2].data);
const uint32_t n = tensors[1].dimensions[1];

for (uint32_t i = 0; i < n; i++) {
  float confidence = scores[i] * 100.0F;
  if (confidence < threshold_)
    continue;

  ObjectDetection box{};
  box.confidence = confidence;
  box.left   = boxes[i * 4 + 0];
  box.top    = boxes[i * 4 + 1];
  box.right  = boxes[i * 4 + 2];
  box.bottom = boxes[i * 4 + 3];

  uint32_t class_id = static_cast<uint32_t>(std::lround(classes[i]));
  // map class_id through labels_parser_ (bound-check first)

  TransformDimensions(box, region);   // pixels -> 0.0-1.0 relative
  entries.push_back(box);
}
```

Confirm the actual axis order of `boxes` for the specific export — some exports
carry `[y1, x1, y2, x2]` (TensorFlow's convention) rather than `[x1, y1, x2, y2]`.
The tell is running it once on a real image: transposed boxes are obvious in the
overlay.

### Checking whether NMS already ran

Decide this from evidence, not from the family name. Run the module (or the decode
in Python) on a real image at a moderate threshold and look at the surviving boxes:

| Observation | Conclusion |
|---|---|
| Many boxes tightly clustered around each real object, with near-identical coordinates and similar scores | NMS has **not** run — add a greedy NMS pass |
| One box per object, and the tensor's tail rows are zero-filled padding | NMS **has** run — do not suppress again |

The clustered case is unmistakable: dozens of detections whose coordinates agree to
three decimals are one object reported many times, not many objects.

Worked example, `rtmdet_float.tflite` on a real photo, threshold 50:

```
31 detections above threshold, collapsing into 3 objects:
  class_58  conf 52.8-69.0   l~0.544 t~0.388 r~0.748 b~0.716    (11 boxes)
  class_16  conf 51.0-60.0   l~0.828 t~0.470 r~0.999 b~0.673    (10 boxes)
  class_41  conf 53.5-65.2   l~0.283 t~0.572 r~0.527 b~0.741    (10 boxes)
```

Verdict: NMS had not run in this export, so the module needs a suppression pass.
Copy `IntersectionScore` / `NonMaxSuppression` from the shipped
`ml-postprocess-yolov8.cc` rather than writing new ones.

## YOLO Fused Block (1 tensor) — confirmed

```
OUT 0  [1, 4+C, N]   (channel-major)   or   [1, N, 4+C]   (box-major)
```

Properties:

- Boxes are `xywh` with **centre** x/y, in input-tensor pixels.
- The `C` channels are per-class scores; the class is `argmax` over them and the
  confidence is that max. There is no separate objectness channel in v8-style
  exports (v5-style adds one — check the channel count against `4 + C` vs
  `5 + C`).
- **NMS has not run.** Greedy NMS is required.
- Handled by `module=yolov8` mono-block alternative.

Convert centre-form to corners before the relative transform:

```cpp
float cx = raw_x, cy = raw_y, w = raw_w, h = raw_h;
box.left   = cx - w / 2.0F;
box.top    = cy - h / 2.0F;
box.right  = cx + w / 2.0F;
box.bottom = cy + h / 2.0F;
```

Check which axis holds `4+C` before indexing: for `[1, 4+C, N]` the stride between
channels is `N`, for `[1, N, 4+C]` it is `1`. Getting this backwards reads garbage
without crashing.

## YOLO Dual Block (2 tensors) — confirmed

```
OUT 0  boxes   [1, 4, N]
OUT 1  scores  [1, C, N]
```

Same conventions as the fused block — `xywh` centre in pixels, argmax over `C`, NMS
required. Handled by `module=yolov8` dual-block alternative.

## Post-NMS Row Layout — confirmed

```
OUT 0  [1, N, 6]   rows of [x1, y1, x2, y2, score, class]
```

Already thresholded and NMS'd. Rows beyond the valid count are zero-filled — stop
at the first all-zero row or use the model's count output if it has one. Coordinate
scale varies by exporter; confirm pixels vs normalized before transforming.

## TFLite SSD Detection Postprocess — confirmed

The `TFLite_Detection_PostProcess` op emits four tensors:

```
OUT 0  boxes    [1, M, 4]   normalized [ymin, xmin, ymax, xmax]
OUT 1  classes  [1, M]
OUT 2  scores   [1, M]
OUT 3  count    [1]         number of valid detections
```

Properties:

- Boxes are **already normalized** 0..1 against the *padded input*, and the axis
  order is `y` first. Do not multiply by input size before the ROI transform;
  instead scale to pixels first if using the standard `TransformDimensions`, or
  transform the normalized values directly against the region expressed in the same
  units. Be explicit in a comment about which you did.
- Iterate only to `count[0]`, not to `M`.
- Class indices are typically 1-based with 0 as background for COCO-trained SSD
  models — verify against the label file's length.
- Handled by `module=ssd-mobilenet`.

## DeepLab-Style Segmentation — confirmed

```
OUT 0  [1, H, W, C]   per-pixel class logits
```

Argmax over `C` per pixel gives the mask index. `n_rows = H`, `n_columns = W` from
the mask tensor. When the model instead emits `[1, H, W]` or `[1, H, W, 1]` integer
values, argmax already ran — read indices directly. Handled by
`module=deeplab-argmax`.

## MiDaS-Style Depth — confirmed

```
OUT 0  [1, H, W, 1]   float
```

Relative inverse depth (disparity), not metres. Higher means nearer. For display,
normalize per frame across the frame's own min/max; there is no absolute scale to
preserve. Handled by `module=midas-v2`.

## Softmax Classification — confirmed

```
OUT 0  [1, C]   float
```

Two variants, and choosing wrong is a silent error:

- values already sum to ~1.0 over `C` → probabilities → `module=mobilenet`
- values are unbounded logits → apply softmax → `module=mobilenet-softmax`

Distinguish empirically, by summing the output of one real inference. Do not
distinguish by model name; both variants ship under the same family names.

Class count must match the label file length. A 1001-class output against a
1000-entry label file means an ImageNet background class at index 0 and every label
shifted — check before mapping.

## Heatmap Pose (HRNet-Style) — confirmed

```
OUT 0  [1, H, W, K]   per-keypoint heatmaps
```

For each of the `K` channels, take the argmax pixel; its value is the keypoint
confidence and its position, divided by `(W, H)`, is the normalized keypoint. Sub-pixel
refinement (a quarter-offset toward the second-highest neighbour) is optional and
model-specific. Keypoint order and links come from the model, never from the shape.
Handled by `module=hrnet`.

## MobileSAM / SAM-Style Point-Promptable Segmentation — confirmed

Two chained TFLite models, not one:

```
encoder.tflite:
  IN  0  image              [1, 1024, 1024, 3]  float32  value range [0,1]
  OUT 0  image_embeddings   [1, 64, 64, 256]     float32

decoder.tflite:
  IN  0  image_embeddings   [1, 64, 64, 256]  float32
  IN  1  point_coords       [1, 1, 2]         float32
  IN  2  point_labels       [1, 1]            float32
  OUT 0  masks              [1, 256, 256, 1]  float32  (raw logits, NOT sigmoid)
  OUT 1  scores             [1, 1]            float32  (mask IoU/quality prediction)
```

Confirmed against `qai_hub_models.models.mobilesam.{model,demo}` and
`qai_hub_models.models.templates.sam.{app,model_patches}` (Qualcomm's own MobileSAM
export/demo code), which in turn is explicitly adapted from Meta's
`segment_anything.utils.onnx.SamOnnxModel` and `segment_anything.utils.transforms`
(upstream reference confirmed via the public `facebookresearch/segment-anything`
repo for the two formulas that Qualcomm's code calls into but does not re-embed:
`ResizeLongestSide.apply_coords`/`apply_image` and the `mask_threshold = 0.0` class
default).

**Preprocessing (per frame, before `encoder.tflite`):**

1. `scale = 1024 / max(H, W)`; `new_h = round(H*scale)`, `new_w = round(W*scale)`
   (`ResizeLongestSide.get_preprocess_shape`: `int(x*scale + 0.5)`).
2. Resize the frame to `(new_h, new_w)` (bilinear).
3. Normalize to `[0,1]` (`/255.0`). Do **not** apply ImageNet mean/std here — that
   normalization is already baked into `encoder.tflite`'s own graph
   (`MobileSAMEncoder.forward` does `(image - pixel_mean) * (1/pixel_std)`
   internally before the real encoder body).
4. Pad bottom/right to exactly `1024x1024`. Fill the padded region with
   `pixel_mean` in `[0,1]` space — `[0.48502, 0.45608, 0.40588]` RGB (ImageNet
   `[123.675, 116.28, 103.53]/255`, confirmed from upstream `build_sam.py`) — not
   zero. This makes the encoder's internal `(x - pixel_mean)/pixel_std` evaluate to
   exactly 0 over the padding, matching the original SAM padding behavior. (In
   practice this fill value is cosmetic for the final result: step 3 of mask
   postprocessing below crops the padded region out before it ever reaches the
   displayed mask.)

**Point prompt (fixed-prompt / no-user-interaction deployments):** feed
`point_coords = [[new_w/2, new_h/2]]`, `point_labels = [[1.0]]` — the center of the
*resized, unpadded* frame region, foreground label. This is a documented default
substituting for SAM's normal interactive click/box prompt, not a measured model
property — state it explicitly in any artifact that uses it. No further coordinate
transform is needed: `decoder.tflite` internally does `(coord + 0.5) / 1024`
(`MobileSAMDecoder._embed_points`), so raw pixel coordinates in the padded
1024-canvas space (which the resized-frame coordinates already are, since padding
only extends the canvas to the bottom/right) are what it expects.

**Mask postprocessing (after `decoder.tflite`, per
`qai_hub_models...sam.model_patches.mask_postprocessing`):**

1. Bilinear-upscale `masks` `[256,256]` → `[1024,1024]` (`encoder_input_img_size`).
2. Crop to `(new_h, new_w)` from step 1 of preprocessing (top-left corner — this
   discards the padded region).
3. Bilinear-resize the crop to the original frame's `(H, W)`.
4. Threshold: `mask_bool = upscaled > 0.0` (confirmed `Sam.mask_threshold = 0.0`
   class default upstream — the raw mask output is a logit, not a probability;
   `> 0.0` is equivalent to `sigmoid(logit) > 0.5`). `scores` is the mask-quality
   prediction, not a per-pixel value — compare it to a confidence floor if the app
   wants to suppress low-quality masks on a given frame, not used in the per-pixel
   threshold itself.

**Architecture note:** this is not a single-inference-element flow. Running it
inside IMSDK requires two chained inference stages (encoder, then decoder) plus
injecting the fixed `point_coords`/`point_labels` constant tensors as extra inputs
to the second stage — a pipeline-architecture concern for whichever app builder
skill wires up the GStreamer graph, not something this skill's postprocess-callback
investigation resolves on its own. See `qimsdk-python-adapter-mobilesam/README.md`
for the open question this leaves for app integration.

## RT-DETR (Query-Based, NMS-Free Detection) — confirmed

```
OUT 0  logits      [batch_size, num_queries, num_classes]  float32  raw (unsigmoided)
OUT 1  pred_boxes  [batch_size, num_queries, 4]             float32  cx,cy,w,h, 0..1
```

Confirmed against `rtdetr_r18vd` (PekingU/rtdetr_r18vd, ONNX export via
onnx-community/rtdetr_r18vd): measured `logits [1,300,80]`, `pred_boxes [1,300,4]`.
Decode source: HuggingFace `transformers`
`RTDetrImageProcessor.post_process_object_detection` — the model family's own
reference postprocess, read directly from the `transformers` source, not
inferred from the name or from any YOLO-family entry above.

Properties, all confirmed from that reference implementation:

- **Score activation is sigmoid, not softmax.** RT-DETR trains with focal loss
  and treats each (query, class) pair as an independent binary score — the
  reference applies `torch.sigmoid(logits)`, never a per-query softmax over
  classes.
- **Selection is a global top-k over the flattened (query × class) grid, not a
  per-query argmax.** `num_top_queries = logits.shape[1]` (i.e. `num_queries`,
  300 here) candidates are kept, chosen by score across all
  `num_queries * num_classes` pairs. For a selected flat index `i`:
  `query_idx = i / num_classes`, `label = i % num_classes` (0-based, no
  background class — confirmed by `config.json`'s `id2label` spanning exactly
  `0..num_classes-1`).
- **The confidence threshold is applied strictly after the top-k selection**,
  never before — thresholding first would change which candidates compete for
  the top-k slots.
- **Boxes are `(cx, cy, w, h)`, normalized 0..1 against the full input
  tensor**, not letterboxed — RT-DETR's own preprocessing
  (`RTDetrImageProcessor`) resizes directly to a fixed square (`do_pad: false`)
  rather than preserving aspect ratio with padding bars, so the whole
  input-tensor rectangle is real image content. Convert to corners
  (`center_to_corners_format`) in this same normalized space before scaling to
  pixels for the IMSDK relative-coordinate transform.
- **No NMS anywhere in this method.** RT-DETR is NMS-free by design — DETR-family
  one-to-one query-to-object matching during training means duplicate
  detections for the same object should not occur, and the reference
  implementation has no suppression step.
- **Preprocessing**: resize to the model's fixed square input (640×640 for
  `rtdetr_r18vd`, from `preprocessor_config.json`'s `size` field and
  `config.json`'s `anchor_image_size`), rescale `/255.0`
  (`rescale_factor: 0.00392156862745098`). Critically,
  `preprocessor_config.json` carries `image_mean`/`image_std` but also
  `"do_normalize": false` — those mean/std values are present in the file but
  **must not be applied**. Verify this flag explicitly for any RT-DETR variant
  before assuming ImageNet normalization; a model with `do_normalize: true`
  would need the subtraction/division applied.
- Empirically verified on a real image (`bus.jpg`): produced `bus` (conf 0.954)
  and four `person` detections (conf 0.947, 0.921, 0.878, 0.755) at box
  locations matching the known scene, independently reproduced by both a
  standalone Python re-implementation of this recipe and the compiled IMSDK
  module's harness output on the same real tensor dump (coordinates agreed to
  3-4 decimal places).
- No existing built-in module's `Caps()`/semantics cover this signature (the
  closest, `yolov8`, expects pre-reduced per-box scores/class-index tensors,
  not raw per-class logits with no NMS) — handled by a dedicated
  `module=rtdetr` build, not a reuse.

Decode:

```cpp
const float *logits = static_cast<const float*>(tensors[0].data);  // [1,Q,C]
const float *boxes  = static_cast<const float*>(tensors[1].data);  // [1,Q,4]
const uint32_t num_queries = tensors[0].dimensions[1];
const uint32_t num_classes = tensors[0].dimensions[2];
const size_t total = static_cast<size_t>(num_queries) * num_classes;

std::vector<size_t> order(total);
for (size_t i = 0; i < total; i++) order[i] = i;
std::partial_sort(order.begin(), order.begin() + num_queries, order.end(),
                   [&](size_t a, size_t b) { return logits[a] > logits[b]; });

for (size_t rank = 0; rank < num_queries; rank++) {
  size_t flat_idx = order[rank];
  float score = Sigmoid(logits[flat_idx]);          // sigmoid, not softmax
  float confidence = score * 100.0F;
  if (confidence < threshold_) continue;             // threshold AFTER top-k

  uint32_t query_idx = flat_idx / num_classes;
  uint32_t class_id  = flat_idx % num_classes;        // 0-based

  float cx = boxes[query_idx*4+0] * input_width;      // normalized -> pixels
  float cy = boxes[query_idx*4+1] * input_height;
  float w  = boxes[query_idx*4+2] * input_width;
  float h  = boxes[query_idx*4+3] * input_height;

  box.left = cx - w/2; box.top = cy - h/2;
  box.right = cx + w/2; box.bottom = cy + h/2;        // center_to_corners
  // no NMS -- RT-DETR is NMS-free by design
}
```

A box can legitimately land slightly outside 0..1 after the relative-coordinate
transform (e.g. `left = -0.0002`) when the real object is partially cut off at
the frame edge — this is a correct decode of a real boundary case, not a bug;
clamp for display if the overlay renderer requires it, but do not treat it as
evidence of a transform error on its own.

## YOLOv8/YOLOE-Style Instance Segmentation (5-tensor split) — confirmed

```
OUT 0  boxes        [1, N, 4]        xyxy corners, input-tensor PIXEL space (NOT normalized)
OUT 1  scores       [1, N]           per-anchor max-class score, already sigmoid-activated (0..1)
OUT 2  mask_coeffs  [1, N, K]        per-anchor mask coefficients (K=32 typical)
OUT 3  class_idx    [1, N]           pre-argmaxed, 0-based class index (plain float value,
                                      quant_scale==0 on disk if quantized -- not affine data)
OUT 4  mask_protos  [1, Hm, Wm, K]   shared prototype masks, NHWC
```

Confirmed on `yoloe_seg` (Qualcomm AI Hub export) against its own reference
implementation, `qai_hub_models.models.yoloe_seg`:
- `qai_hub_models/models/templates/ultralytics/segmentation_model.py`
  (`UltralyticsMulticlassSegmentor.forward`): boxes = `box_xywh_to_xyxy(...)`, no
  further normalization -> xyxy corners in input-tensor pixel space (confirmed
  empirically: box range -54.7..698.4 on a real 640x640 input, i.e. not 0..1).
- `qai_hub_models/models/templates/ultralytics/segment_patches.py`
  (`patched_yoloe_seg_head_inference`): box decode (DFL + anchors + stride) and
  `cls.sigmoid()` both run inside the model graph -- scores arrive pre-activated.
- `qai_hub_models/models/templates/yolo/utils.py` (`get_most_likely_score`):
  per-anchor max-class score + argmax class index computed in the wrapper, so
  `class_idx` is pre-argmaxed and 0-based.
- Anchors are raw/unsuppressed (`N` == raw anchor count for the input resolution
  at strides 8/16/32, e.g. 8400 for 640x640) -- NMS must run in the post-process
  module, not in-graph.
- Mask decode is the standard YOLACT/YOLOv8-seg scheme: per-anchor mask
  coefficients dotted against the shared NHWC prototype tensor, sigmoid, then
  threshold -- same formula as the shipped `ml-postprocess-yolov8-seg.cc`.

This is the same signature and decode semantics the shipped `module=yolov8-seg`
built-in handles -- check `references/module-catalog.md`'s Reuse Decision
Procedure before building a dedicated module for a new model matching this
layout; a match here is a strong signal to reuse rather than rebuild, unless
the user explicitly asks for a dedicated build anyway.

```cpp
if (scores[idx] < threshold_) continue;             // already sigmoid, do not re-apply

ObjectDetection object(boxes[idx*4+0], boxes[idx*4+1],
                       boxes[idx*4+2], boxes[idx*4+3]);  // xyxy, pixel space already
uint32_t class_id = static_cast<uint32_t>(std::lround(class_idx[idx]));  // direct cast

// after per-class NMS over all anchors above threshold, per surviving object:
for (uint32_t ch = 0; ch < n_channels; ch++)
  confidence += mask_coeffs[mask_row + ch] * mask_protos[(proto_row * n_channels) + ch];
confidence = Sigmoid(confidence);
if (confidence < threshold_) continue;              // per-pixel mask threshold
```

**Caution for anyone adapting the shipped `ml-postprocess-yolov8-seg.cc`:** its
final mask-write index (`idx = ((row - x) * mlwidth) + (column - y);`) transposes
the x/y region offsets and uses the full mask width (`mlwidth`) rather than the
output grid's actual width as the row stride -- this misaligns the mask under
asymmetric letterboxing. A corrected form is
`out_idx = (out_row * segmentation.n_columns) + out_column` with `out_row = row -
grid_y` and `out_column = column - grid_x`. Confirmed via `imsdk-postproc-yoloe-seg`
(93.7% of a detection's thresholded mask pixels landing inside its own bounding box
in a tier-4 host verification against real tensors) — this has not been fixed in
the shipped built-in itself.

## RTMPose / SimCC Pose (2-tensor classification-bin layout) — confirmed

```
OUT 0  simcc_x  [1, K, W*split_ratio]   float32   per-keypoint x-axis classification bins
OUT 1  simcc_y  [1, K, H*split_ratio]   float32   per-keypoint y-axis classification bins
```

Confirmed on `rtmpose-s_simcc-body7_pt-body7_420e-256x192` (OpenMMLab mmpose
`projects/rtmpose`, ONNX export, 256x192 input, K=17 COCO body keypoints):
measured `simcc_x [1,17,384]`, `simcc_y [1,17,512]` (`384 = 192*2`,
`512 = 256*2`, i.e. `split_ratio = 2.0`). Decode source: the model's own
`detail.json`/`pipeline.json` deploy config (`component: SimCCLabelDecode`,
`simcc_split_ratio: 2.0`, `normalize: false`), cross-checked against mmpose's
`SimCCLabelDecode`/`get_simcc_maximum` reference implementation
(`mmpose/codecs/utils/post_processing.py`).

Properties, confirmed from that reference plus a real-image inference:

- **Decode is per-axis argmax, independently for x and y — not a 2D heatmap
  argmax.** For each of the `K` keypoints: `x_bin = argmax(simcc_x[k])`,
  `y_bin = argmax(simcc_y[k])`.
- **Divide the bin index by `simcc_split_ratio` to get input-tensor pixel
  coordinates.** `x = x_bin / split_ratio` lands in `0..W` (0..192 here),
  `y = y_bin / split_ratio` lands in `0..H` (0..256 here) — i.e. already in
  the same input-tensor pixel space `TransformDimensions` expects, no further
  scaling needed before the relative-coordinate transform.
- **Keypoint score is `min(max(simcc_x[k]), max(simcc_y[k]))`** — confirmed by
  `get_simcc_maximum`'s `mask = max_val_x > max_val_y; max_val_x[mask] =
  max_val_y[mask]` (an elementwise minimum written in-place), not an average
  or product of the two axis maxima.
- **No softmax/sigmoid is applied to these values at any point** — `normalize:
  false` in the deploy config means `SimCCLabelDecode` uses the raw head
  output directly as the score. Empirically, on a real image, every
  per-keypoint score (`min(max_x, max_y)`) fell in `0.52..0.85`, and the full
  raw tensors ranged `-0.55..0.97` — consistent with a bounded, probability-like
  value in practice (the training target is a Gaussian peak reaching ~1.0),
  even though nothing in the graph mathematically guarantees `<= 1.0` for an
  unusual input. Treat it as a `0..1`-ish score and scale `x100` for IMSDK's
  confidence convention, per `module-contract.md`'s "Model scores are 0..1"
  rule — do not apply an extra sigmoid/softmax.
- **Keypoint order is COCO-17**, confirmed by `K=17` and the model's own
  `body7`/COCO training config (mmpose `configs/_base_/datasets/coco.py`):
  `nose, left_eye, right_eye, left_ear, right_ear, left_shoulder,
  right_shoulder, left_elbow, right_elbow, left_wrist, right_wrist, left_hip,
  right_hip, left_knee, right_knee, left_ankle, right_ankle` (0-based).
- No existing built-in module's `Caps()`/semantics cover this signature — the
  only shipped pose module, `hrnet`, expects a single `[1,H,W,K]` 2D heatmap
  tensor, not two independent 1D per-axis classification-bin tensors. Confirmed
  via `references/module-catalog.md`.

Decode:

```cpp
const float *simcc_x = static_cast<const float*>(tensors[0].data);  // [1,K,Wx]
const float *simcc_y = static_cast<const float*>(tensors[1].data);  // [1,K,Hy]
const uint32_t num_kpts = tensors[0].dimensions[1];
const uint32_t x_bins    = tensors[0].dimensions[2];
const uint32_t y_bins    = tensors[1].dimensions[2];
const float split_ratio  = 2.0F;  // from the model's own deploy config

for (uint32_t k = 0; k < num_kpts; k++) {
  const float *row_x = simcc_x + static_cast<size_t>(k) * x_bins;
  const float *row_y = simcc_y + static_cast<size_t>(k) * y_bins;

  uint32_t x_bin = 0, y_bin = 0;
  float max_x = row_x[0], max_y = row_y[0];
  for (uint32_t i = 1; i < x_bins; i++)
    if (row_x[i] > max_x) { max_x = row_x[i]; x_bin = i; }
  for (uint32_t i = 1; i < y_bins; i++)
    if (row_y[i] > max_y) { max_y = row_y[i]; y_bin = i; }

  Keypoint kp{};
  kp.name = kKeypointNames[k];                 // COCO-17 order, sourced above
  kp.x = static_cast<float>(x_bin) / split_ratio;  // input-tensor pixels (0..W)
  kp.y = static_cast<float>(y_bin) / split_ratio;  // input-tensor pixels (0..H)
  kp.confidence = std::min(max_x, max_y) * 100.0F; // 0..1-ish -> 0..100
  // kp.x, kp.y still need TransformDimensions-style ROI transform to 0.0-1.0
}
```

`x`/`y` here are in input-tensor pixel space exactly like a box's corners, so
the same ROI transform logic as `TransformDimensions` applies — divide by the
tensor's own `W`/`H` and remap through `input-tensor-region`, not a bespoke
pose-specific formula.

## Recipe Not Listed

Stop and get the convention from a real source. In order of preference:

1. **The model's reference implementation.** The official repo's postprocess
   function is definitive. Read it; do not skim its README.
2. **AI Hub's `qai_hub_models` source** for that model — its
   `app.py` / `model.py` contains the exact decode used to produce the demo output.
3. **The user.** Ask specifically: box convention, coordinate scale, activation, NMS
   presence, class base.
4. **Empirical probe.** Run `scripts/dump_reference_output.py` on a real image and
   examine values: coordinates in 0..1 vs 0..640 distinguishes scale immediately;
   scores outside 0..1 mean raw logits; box columns where column 2 < column 0 for
   most rows means centre-form rather than corner-form.

Then add the confirmed recipe to this file, so the next model in the same family
does not repeat the investigation.
