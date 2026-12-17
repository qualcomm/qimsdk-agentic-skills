# Object-Detection Implementations

This category covers models that produce bounding boxes (axis-aligned or
rotated-then-flattened-to-AABB), with or without landmarks. The ten source
pairs below are copied **verbatim** from the shipped IMSDK
`gst-plugin-mlpostprocess/modules/object-detection/` tree, for retrieval
grounding — every claim in this file is read directly off that code, not
recalled from general ML knowledge. See `../README.md` for the
exact/similar/no-match/uncertain decision procedure this file feeds into, and
`../../module-catalog.md` / `../../decode-recipes.md` for the cross-model
summary table and confirmed decode recipes this file supports.

Modules documented here: `east-textdt`, `easy-ocr-detector`,
`mediapipe-pose`, `palmd`, `qfd`, `qpd`, `ssd-mobilenet`, `yolo-nas`,
`yolov5`, `yolov8`.

---

## `module=east-textdt`

**Files:** `ml-postprocess-east-textdt.cc`, `ml-postprocess-east-textdt.h`

### Tensor contract (from `Caps()`)
- type: `object-detection`
- Alternative 1 (only alternative): format=`FLOAT32`, dimensions=`[1, [8,480], [8,480], [1,5]]` listed **twice** — exactly 2 tensors, both drawn from the same `[1, H, W, C]` shape family (`H`,`W` in 8-480, `C` in 1-5). `Process()` disambiguates at runtime: whichever of `tensors[0]`/`tensors[1]` has `dimensions[3] == 1` is the **scores** map; the other (expected `C == 5`) is the **geometry** map (EAST RBOX: 4 distances + 1 rotation angle per cell).

### Decode semantics
- Box convention: **rotated box collapsed to an axis-aligned rectangle.** `Process()` computes `entry.right`/`entry.bottom` from the rotated-box geometry (`x*4 + cos*x1 + sin*x2`, etc., lines ~196-199 of the `.cc`) using `cos_angle`/`sin_angle` from `geometry[idx+4]`, then derives `left = right - w`, `top = bottom - h`. The rotation angle is used only to place the corner, then discarded — `ObjectDetection` has no rotation field, so the true oriented quadrilateral is **not preserved** in the output.
- Coordinate scale: feature-map cell coordinates are multiplied by a fixed `stride = 4` inside the geometry formula (`x * 4`, `y * 4`) to land in input-tensor pixel space, then `TransformDimensions` converts pixels to the 0.0-1.0 region-relative frame.
- Score activation: `confidence = scores[idx]` used directly against `threshold_`, no sigmoid/softmax applied in code — **assumed pre-activated**.
- NMS: present — `IntersectionScore` + `NonMaxSuppression` (same greedy, keep-higher-confidence pattern as the other modules in this directory), IoU threshold `kNMSIntersectionTreshold = 0.5`.
- Class index: always `0` (single "text" class) — `labels_parser_.GetLabel(0)` / `GetColor(0)`.
- `json_settings` in `Configure()`: `confidence` (percent, divided by 100) — default `kDefaultThreshold = 0.70`. No other settings read.
- Labels file: mandatory (`Configure()` fails if it can't load), used only for the single label-0 name/color.

### Runtime assumptions
- `Process()` always does `reinterpret_cast<const float*>(tensors[i].data)` — matches the declared `FLOAT32` format, no mismatch here.
- No external library dependency (pure STL + `<cmath>`).
- Tensor-order independence relies entirely on the `dimensions[3] == 1` heuristic to tell scores from geometry; if an exporter ever emitted a geometry tensor with `C == 1` (impossible for this family, but not structurally prevented by Caps()) this heuristic would mis-assign the two tensors.
- Final output silently drops the oriented-box rotation; a model advertised as "rotated text detection" that needs the actual quadrilateral/angle is not satisfied by this module even though shapes match.

### Reuse criteria
- **Exact match:** model emits exactly 2 `FLOAT32` tensors of shape `[1, H, W, C]` with `H,W` in 8-480, one with `C==1` (scores) and one with `C==5` (4 RBOX distances + angle, EAST-style), and the caller is fine receiving an axis-aligned bounding box (not the true oriented quad).
- **Similar match:** same 2-tensor `[1,H,W,{1,5}]` shape family but a different RBOX encoding (e.g. a different distance convention or no explicit angle channel) — reuse the scores/geometry split and NMS plumbing, rewrite the box-corner formula.
- **No match:** tensor count != 2, channel counts outside `{1,5}`, or the model needs the preserved rotation angle/true quadrilateral in the output rather than an AABB approximation.

---

## `module=easy-ocr-detector`

**Files:** `ml-postprocess-easy-ocr-detector.cc`, `ml-postprocess-easy-ocr-detector.h`

### Tensor contract (from `Caps()`)
- type: `object-detection`
- Alternative 1 (only alternative): format=`FLOAT32`, dimensions=`[1, [8,480], [8,480], [1,5]]` — a **single** tensor, `[1, H, W, C]`. `Process()` unconditionally reads channel index 0 as the CRAFT text-score map and channel index 1 as the link-score map, regardless of the declared `C` range — so in practice `C` must be `>= 2` even though Caps() formally allows `C == 1`.

### Decode semantics
- Box convention: CRAFT-style connected-components + `cv::minAreaRect`, producing a rotated quad internally (`std::array<cv::Point2f,4>`), then **flattened to an axis-aligned box** by `PolygonsToBoxes()` (min/max over the 4 corner points) — same rotation-loss pattern as `east-textdt`, but via OpenCV connected components rather than a direct RBOX head.
- Coordinate scale: feature-map coordinates are multiplied by a fixed `stride = 2.0f` (line ~402) to reach input-tensor pixel space before `TransformDimensions`.
- Score activation: `text_score_map`/`link_score_map` values are read raw and compared via `cv::threshold` against `text_threshold`/`link_threshold`/`low_text` — **assumed pre-activated**, no sigmoid in code.
- NMS: **not** the standard suppress-and-drop pattern used elsewhere in this directory. `MergeOverlappingBoxes()` **unions** (merges bounding extents of) any same-label box pair whose IoU exceeds `kIntersectionTreshold = 0.5`, rather than discarding the lower-confidence one. Any reuse assuming greedy NMS semantics will be wrong here.
- Class index: always `0` (single "text" class), same as `east-textdt`.
- `json_settings` in `Configure()`: `confidence` (percent/100), `text_threshold`, `link_threshold`, `low_text` — all four are read unconditionally with no per-key presence check (`JsonValue::GetNumber` throws if the key is missing), so a `json_settings` object that omits any of the three detector-arg keys will throw at `Configure()` time. Header defaults (`text_threshold=0.70`, `link_threshold=0.40`, `low_text=0.40`) only apply when `json_settings` is empty.
- Labels file: mandatory, used only for label-0 name/color.

### Runtime assumptions
- `Process()` reads `tensors[0].data` as `const float*` — matches declared `FLOAT32`.
- **Hard OpenCV dependency**: `#include <opencv2/opencv.hpp>`, uses `cv::threshold`, `cv::connectedComponentsWithStats`, `cv::minAreaRect`, `cv::dilate`, `cv::findNonZero`, `cv::compare`, `cv::getStructuringElement` — the only module in this set with a required OpenCV runtime link.
- Reading `output_tensor[base_idx + 0]`/`[+1]` unconditionally means a 1-channel export (allowed by Caps()'s `[1,5]` range) would read past the row — a latent out-of-bounds risk if a model is ever matched at the low end of the declared channel range.

### Reuse criteria
- **Exact match:** single `FLOAT32` `[1,H,W,C]` tensor (`H,W` 8-480, `C>=2`) carrying CRAFT-style text/link score maps, OpenCV available at runtime, and merge-style deduplication (not drop-style NMS) is acceptable.
- **Similar match:** same CRAFT-family 2-channel heatmap signature but a different stride (not 2x) or different threshold semantics — reuse the connected-components pipeline, adjust the stride constant and threshold defaults.
- **No match:** tensor count != 1, no OpenCV available in the target deployment, or the model is not a CRAFT/EAST-style dense heatmap detector (e.g. anchor-based box regression) — those map to the other text-adjacent module (`east-textdt`) or a dedicated build.

---

## `module=mediapipe-pose`

**Files:** `ml-postprocess-mediapipe-pose.cc`, `ml-postprocess-mediapipe-pose.h`

> Per `module-catalog.md`: this is MediaPipe's pose **detector** stage (produces a body box + a few auxiliary keypoints used to refine it), not the landmark/skeleton stage.

### Tensor contract (from `Caps()`)
- type: `object-detection`
- Alternative 1 (only alternative): format=`FLOAT32`, dimensions=`[1, 896, 12]` (tensor 0: per-anchor `[cx, cy, w, h]` box regression + 4 auxiliary keypoints × 2 coords = 8 more values = 12 total) and `[1, 896, 1]` (tensor 1: per-anchor raw detection score). `Process()` hard-requires `tensors.size() == 2`, erroring otherwise.

### Decode semantics
- Box convention: anchor-centre regression, **enlarged via auxiliary keypoints**. `cx = anchor.cx + bboxes[num]`, `cy = anchor.cy + bboxes[num+1]`, with raw (non-anchor-scaled) `w`/`h` from `bboxes[num+2]`/`[num+3]`; then the box is **replaced** by the bounding extent of the 4 decoded auxiliary keypoints scaled by `kDetectBoxScale = 1.5` (lines ~201-221) — the raw `w`/`h` channels are only a fallback when the keypoint vectors are empty.
- Anchors: generated once (cached in `anchors_`) from `kAnchorSizes = {8, 16}` and `kAnchorsPerCell = {2, 6}`, by iterating `resolution.width/height` divided by each anchor size — grid-cell-centre anchors, no stored width/height.
- Coordinate scale: anchor + regression arithmetic happens directly in input-tensor pixel space (anchor `cx`/`cy` are already pixel coordinates); `TransformDimensions` is the only normalization step, and uniquely among this directory's modules it **also transforms the landmarks** (`if (!box.landmarks) return;` then per-keypoint `(kp.x - region.x)/region.width`), not just the box.
- Score activation: `confidence = 1/(1+exp(-scores[idx]))` — **sigmoid explicitly applied in code**.
- NMS: present, standard `IntersectionScore`/`NonMaxSuppression` pattern, IoU threshold `kNMSIntersectionThreshold = 0.3` (lower than most other modules' 0.5).
- Class index: always `0` (single "person"/pose class).
- `json_settings` in `Configure()`: `confidence` only (percent/100), default `kDefaultThreshold = 0.75`. No landmark-naming settings are read — the 4 auxiliary keypoints are named generically `"keypoint_0"`.."keypoint_3"` in code (line ~238), not sourced from `json_settings` or the labels file.
- Labels file: mandatory, used only for label-0 name/color.

### Runtime assumptions
- `Process()` reads both tensors as `const float*` — matches declared `FLOAT32`.
- No external library dependency.
- Hard-coded `n_landmarks = (n_layers - 4) / 2` assumes exactly this `[box(4) + keypoints*2]` layout; a 12-channel tensor with a different internal split would silently decode as 4 bogus keypoints.
- Tensor order is fixed by position (`tensors[0]` = boxes, `tensors[1]` = scores) with no runtime disambiguation (unlike `east-textdt`'s channel-count check) — swapping the two breaks silently.

### Reuse criteria
- **Exact match:** model emits exactly 2 `FLOAT32` tensors, `[1, 896, 12]` + `[1, 896, 1]`, is a MediaPipe-family pose/person detector using the same anchor grid (`{8,16}` sizes, `{2,6}` per cell) and the same 4-auxiliary-keypoint box-refinement trick.
- **Similar match:** same 2-tensor `[boxes+aux-kp, scores]` shape family but a different anchor grid, different number of auxiliary keypoints, or a different enlargement factor than `1.5` — reuse the anchor-generation and NMS/landmark-transform scaffolding, recompute anchors and `n_landmarks` for the new layout.
- **No match:** tensor count != 2, anchor count far from 896, or the second output head is per-class scores (`C > 1`) rather than a single detection score — that shape belongs to `yolov8`/`yolo-nas`'s dual-block alternative instead.

---

## `module=palmd`

**Files:** `ml-postprocess-palmd.cc`, `ml-postprocess-palmd.h`

### Tensor contract (from `Caps()`)
- type: `object-detection`
- Alternative 1 (only alternative): format=`FLOAT32`, dimensions=`[1, 2016, 18]` (tensor 0: `[cx, cy, w, h]` + 7 landmarks × 2 = 18 total) and `[1, 2016, 1]` (tensor 1: raw per-anchor score).

### Decode semantics
- Box convention: anchor-centre regression, raw (non-anchor-scaled) `w`/`h`: `cx = bboxes[idx*layers] + anchor.cx`, `cy = bboxes[idx*layers+1] + anchor.cy`, `w = bboxes[...+2]`, `h = bboxes[...+3]`; corners via `top = cy - h/2`, `left = cx - w/2`, `bottom = top + h`, `right = left + w`.
- Anchors: generated once from `kAnchorSizes = {8, 16, 16, 16}` (4 scales, all pixel-grid-centre anchors like `mediapipe-pose`), indexed as `anchors_[idx / 2]` in `Process()` — i.e. **2 anchors share each grid cell** (consistent with 2016 anchors from this 4-scale grid at 2 anchors/cell).
- Coordinate scale: pixel space throughout (anchor coordinates are pixel-grid positions); clamped to the region (`std::max`/`std::min` against `region.x/y/width/height`) before `TransformDimensions`.
- Score activation: `confidence = 1/(1+exp(-scores[idx]))` — **sigmoid explicitly applied**.
- NMS: present, standard pattern, IoU threshold `kNmsIntersectionThreshold = 0.5`.
- Class index: always `0` (single "palm" class).
- `json_settings` in `Configure()`: `confidence` (percent/100, default `kDefaultThreshold = 0.7`), plus a `landmarks` array (`[{id, landmarks_names: [{id, name}, ...]}]`) read **unconditionally** whenever `json_settings` is non-empty — a settings object that supplies `confidence` but omits `landmarks` will throw inside `GetArray("landmarks")`.
- Labels file: mandatory. The 7 decoded landmarks are output as named `Keypoint`s (names from the `landmarks` settings, keyed by `landmarks_.at(0)`), normalized to **box-relative** 0..1 coordinates (`(lmk.x - box.left)/w`, clamped) — unlike `mediapipe-pose`'s landmarks, which stay in frame-relative coordinates.

### Runtime assumptions
- `Process()` reads both tensors as `const float*` — matches declared `FLOAT32`.
- No external library dependency.
- `anchors_[idx / 2]` hard-codes "2 anchors per cell" for every one of the 4 scales in `kAnchorSizes`; a model whose anchor layout isn't uniformly 2-per-cell across all scales would misindex anchors.
- `landmarks_.at(0)` in the landmark-naming loop assumes exactly one landmark-group entry keyed `id == 0` in the settings; a settings file structured for multiple classes (like `qpd`'s per-class landmark groups) would need `class_idx`-based lookup, which this module does not do (it's single-class).

### Reuse criteria
- **Exact match:** model emits exactly 2 `FLOAT32` tensors, `[1, 2016, 18]` + `[1, 2016, 1]`, is a MediaPipe-Palm-family detector with 7 hand landmarks and the same 4-scale/2-per-cell anchor grid.
- **Similar match:** same 2-tensor box+landmarks / score shape family but a different anchor grid or landmark count (e.g. a different MediaPipe hand/palm variant) — reuse the anchor-generation, sigmoid, and box-relative-landmark-normalization scaffolding; recompute `kAnchorSizes` and the per-cell count.
- **No match:** tensor count != 2, or `C` of tensor 0 isn't `4 + 2*landmarks` (e.g. a model with per-class box regression) — that structure belongs to `qpd`/`qfd` instead.

---

## `module=qfd`

**Files:** `ml-postprocess-qfd.cc`, `ml-postprocess-qfd.h`

### Tensor contract (from `Caps()`)
- type: `object-detection`
- format: `["UINT8", "FLOAT32"]` — **the only module in this set that declares a `UINT8` alternative.**
- Alternative 1 (4 tensors): `[1,60,80,1]`, `[1,60,80,1]`, `[1,60,80,10]`, `[1,60,80,4]` — handled by `Process()`'s `tensors.size() == 4` branch: `scores_idx=0`, `hm_pool = tensors[1]` (a heatmap max-pool tensor used to keep only local-maxima detections), `landmarks_idx=2`, `bboxes_idx=3`.
- Alternative 2 (3 tensors): `[1,120,160,1]`, `[1,120,160,10]`, `[1,120,160,4]` — `tensors.size()==3`, sub-branch selected by which tensor has `dimensions[3]==4`.
- Alternative 3 (3 tensors): `[1,60,80,4]`, `[1,60,80,10]`, `[1,60,80,1]` — same `tensors.size()==3` dispatch, different positional ordering.
- Alternative 4 (3 tensors): `[1,60,80,1]`, `[1,60,80,4]`, `[1,60,80,10]` — same dispatch, a third positional ordering.
- Across all 3-tensor alternatives: the "4-channel" tensor is boxes, the "1-channel" tensor is scores, the "10-channel" tensor is landmarks (5 landmarks × 2).

### Decode semantics
- Box convention: CenterNet-style point + ltrb-ish offsets from the grid cell, **but the code has an observed indexing anomaly**: `bbox_y = bboxes[idx*4] + 1;`, `bbox_w = bboxes[idx*4] + 2;`, `bbox_h = bboxes[idx*4] + 3;` (lines ~248-251) read the **same** tensor element `bboxes[idx*4]` three times and add the literals `1`, `2`, `3` to it, instead of reading `bboxes[idx*4+1]`, `[+2]`, `[+3]` as the sibling module `qpd` does. This is a literal defect in the shipped source, not a design choice — document it as such before trusting this module's box geometry on real data; `qpd`'s equivalent code is the correct reference for the intended formula.
- Box corners (as coded, bug included): `entry.left=(cx-bbox_x)*paxelsize`, `entry.top=(cy-bbox_y)*paxelsize`, `entry.right=(cx+bbox_w)*paxelsize`, `entry.bottom=(cy+bbox_h)*paxelsize`, then further recentred using the bounding extent of 5 decoded landmarks (lines ~263-289) and squared off to equalize width/height with a margin (lines ~294-304).
- Coordinate scale: pixel space via `paxelsize = resolution.width / tensors[0].dimensions[2]` (grid-cell-to-pixel stride).
- Score activation: `confidence = scores[idx]` used raw — **assumed pre-activated**, no sigmoid in code. When `hm_pool` (4-tensor alternative) is present, a detection is kept only if `scores[idx] == hm_pool[idx]` (a max-pool-peak filter, i.e. an in-code non-max suppression stage additional to the greedy NMS below).
- NMS: present, standard `IntersectionScore`/`NonMaxSuppression`, IoU threshold `0.5`, plus the heatmap-peak filter above when applicable.
- Class index: `idx % n_classes`; label lookup via `labels_parser_` (no explicit "unknown-skip" check here, unlike `qpd`).
- Minimum box size filter: `kBboxSizeTreshold = 400` (20×20 px), same constant as `qpd`.
- `json_settings` in `Configure()`: `confidence` only (percent/100, default `0.70`). **No `landmarks` settings are read** — despite `qfd.h` declaring a `LandmarksMap landmarks_` member (mirroring `qpd`/`palmd`'s header shape), `Configure()` never populates it and `Process()` never consults it; the 5 decoded landmarks are used only internally to recentre/square the box and are **not** attached to `entry.landmarks` or emitted as output. The `landmarks_` member is dead code in this module.
- Labels file: mandatory, used for class name/color only.

### Runtime assumptions
- **Dtype mismatch risk:** `Process()` unconditionally does `reinterpret_cast<const float*>(tensors[...].data)` for every tensor, regardless of which declared format (`UINT8` or `FLOAT32`) was actually negotiated. If the `UINT8` alternative is the one accepted at runtime, this reinterpret misreads 1-byte-per-element memory as 4-byte floats — the exact FLOAT32-vs-on-disk-dtype hazard called out in `module-catalog.md`. Treat the `UINT8` entry in `Caps()` as aspirational/unverified against this `Process()` body; nothing in the code actually dequantizes.
- No external library dependency.
- Tensor-order dispatch for the 3-tensor case depends on finding which single tensor has `dimensions[3]==4`; two or more tensors sharing that channel count would misassign roles.

### Reuse criteria
- **Exact match:** none recommended without first fixing or re-verifying the `bbox_y`/`bbox_w`/`bbox_h` indexing bug above — even an otherwise-matching signature (one of the 4 declared alternatives, FLOAT32 in practice) will produce distorted boxes as shipped. If the deployment is known to tolerate/compensate for this (or the module is patched), exact match requires 3-4 `FLOAT32` tensors fitting one of the 4 listed shape patterns from a CenterNet-style single/multi-scale face detector with 5 landmarks.
- **Similar match:** same `[scores(1ch), boxes(4ch), landmarks(10ch), optional hm_pool(1ch)]` tensor family at a different grid resolution — reuse the grid/paxel arithmetic and the peak-filter idea, but re-derive the box-corner formula from `qpd`'s correct version rather than copying this file's.
- **No match:** tensor count outside `{3,4}`, no tensor with `dimensions[3]==4`, or the model is not grid/CenterNet-style (e.g. anchor-box regression) — that shape belongs to `qpd`/`palmd`/MediaPipe-anchor-style modules instead.

---

## `module=qpd`

**Files:** `ml-postprocess-qpd.cc`, `ml-postprocess-qpd.h`

### Tensor contract (from `Caps()`)
- type: `object-detection`
- Alternative 1 (only alternative, 4 tensors, all `FLOAT32`): `[1,120,160,3]` (scores, 3 classes), `[1,120,160,12]` (boxes, 3 classes × 4), `[1,120,160,34]` (landmarks, 17 keypoints × 2), `[1,120,160,17]` (per-landmark scores, 17). Fixed positional mapping in `Process()`: `tensors[0]`=scores, `tensors[1]`=bboxes, `tensors[2]`=landmarks, `tensors[3]`=lmkscores.

### Decode semantics
- Box convention: CenterNet-style grid point + per-edge offsets (this is the **correct** version of the formula `qfd` has the indexing bug in): `entry.left=(cx-bbox[0])*paxelwidth`, `entry.top=(cy-bbox[1])*paxelheight`, `entry.right=(cx+bbox[2])*paxelwidth`, `entry.bottom=(cy+bbox[3])*paxelheight`, where `(cx,cy)` is the grid cell position (`idx / n_classes` decomposed by grid width) and `bbox[0..3]` are the 4 regression values read from consecutive tensor elements.
- Coordinate scale: pixel space via `paxelwidth = resolution.width / landmarks_tensor.dimensions[2]`, `paxelheight` similarly from height — i.e. derived from the **landmarks** tensor's grid size, not the scores tensor's.
- Score activation: `confidence = scores[idx]` used raw — **assumed pre-activated**, no sigmoid in code.
- NMS: present, standard `IntersectionScore`/`NonMaxSuppression`, IoU threshold `0.5`.
- Class index: `idx % n_classes` (3 classes); entries whose `labels_parser_.GetLabel(class_idx) == "unknown"` are explicitly skipped (an implicit background/unused-class guard).
- Minimum box size filter: `kBboxSizeTreshold = 400` (20×20 px).
- `json_settings` in `Configure()`: `confidence` (percent/100, default `0.70`), plus a `landmarks` array (`[{id, landmarks_names: [{id, name}]}]`) read **unconditionally** when `json_settings` is non-empty (same fragility as `palmd`: omitting `landmarks` while supplying `confidence` throws).
- Labels file: mandatory. The 17 landmarks are decoded per detected class (`landmarks_.find(class_idx)`), named from settings, converted to **box-relative** 0..1 coordinates and attached as `entry.landmarks` — unlike `qfd`, which decodes similar landmarks but discards them after using them to adjust the box.

### Runtime assumptions
- `Process()` reads all 4 tensors as `const float*` — matches declared `FLOAT32`, no mismatch.
- No external library dependency.
- Tensor roles are fixed by position (`tensors[0..3]` = scores, boxes, landmarks, lmkscores) with no runtime disambiguation by shape — a different tensor order from the exporter breaks silently.
- `paxelwidth`/`paxelheight` are derived from the landmarks tensor's spatial dims, which are assumed to equal the scores/boxes tensors' spatial dims (`120x160`) — not independently verified in code.

### Reuse criteria
- **Exact match:** model emits exactly 4 `FLOAT32` tensors, `[1,120,160,{3,12,34,17}]` in that order, from a `foot_track_net`-style multi-class (e.g. person/foot) CenterNet detector with 17 keypoints.
- **Similar match:** same 4-tensor `[scores, boxes, landmarks, lmkscores]` family at a different grid resolution or class/keypoint count — reuse the grid-to-pixel arithmetic and per-class landmark-name lookup, recompute `n_classes`/`n_landmarks` from the new shapes.
- **No match:** tensor count != 4, no tensor with `C == 4*n_classes` for a plausible small `n_classes`, or the model's landmarks aren't class-scoped — that structure fits `qfd` (single/few-class face) or `palmd` (single-class hand) better.

---

## `module=ssd-mobilenet`

**Files:** `ml-postprocess-ssd-mobilenet.cc`, `ml-postprocess-ssd-mobilenet.h`

### Tensor contract (from `Caps()`)
- type: `object-detection`, format `FLOAT32` throughout.
- Alternative 1 (4 tensors): `[1,10,4]`, `[1,10]`, `[1,10]`, `[1]` — `tensors.size()==4` and `tensors[3].dimensions.size()==1` branch: `bboxes=t0`, `classes=t1`, `scores=t2`, `n_boxes=t3`.
- Alternative 2 (5 tensors): `[1,10]`, `[1,10,4]`, `[1,10]`, `[1]`, `[1,10]` — `tensors.size()==5` branch: `scores=t0`, `bboxes=t1`, `n_boxes=t3`, `classes=t4`; `t2` is declared but **never read** by `Process()`.
- Alternative 3 (4 tensors): `[1,100]`, `[1]`, `[1,100,4]`, `[1,100]` — `tensors.size()==4` and `tensors[3].dimensions.size()==2` branch: `classes=t0`, `n_boxes=t1`, `bboxes=t2`, `scores=t3`.
- Alternative 4 (4 tensors): `[1,25,4]`, `[1,25]`, `[1,25]`, `[1]` — same mapping as Alternative 1, just a different `N` (25 vs 10), confirming `N` is not fixed.

### Decode semantics
- Box convention: `entry.top = bboxes[idx*4]*H`, `entry.left = bboxes[idx*4+1]*W`, `entry.bottom = bboxes[idx*4+2]*H`, `entry.right = bboxes[idx*4+3]*W` — i.e. **`[ymin, xmin, ymax, xmax]` normalized order**, scaled to pixels by `resolution.height`/`width` before `TransformDimensions`. This matches the confirmed `TFLite_Detection_PostProcess` recipe in `../../decode-recipes.md`.
- Score activation: `scores[idx]` used raw against `threshold_` — **assumed pre-activated**, no sigmoid in code.
- NMS: present — `IntersectionScore`/`NonMaxSuppression`, IoU `0.5`. Note per `decode-recipes.md`, `TFLite_Detection_PostProcess` typically already runs NMS in-graph; this module runs a **second, redundant** greedy NMS pass regardless — verify this doesn't over-suppress a model whose in-graph NMS used a different IoU threshold.
- Iteration bound: `n_entries = n_boxes[0]` — correctly iterates only to the valid "count" output, not to `N`, matching the confirmed recipe.
- Class index base: `classes[idx]` cast implicitly to `int32_t` when passed to `labels_parser_.GetLabel`/`GetColor` — base (0 vs 1-based-with-background) is **not determinable from this code alone**; verify against the label file length per `decode-recipes.md`.
- `json_settings` in `Configure()`: `confidence` only (percent/100, default `0.70`).
- Labels file: mandatory, used for per-class name/color lookup.
- Extra guard: entries whose transformed coordinates exceed `1.0` in any direction are discarded (lines ~243-245) — a sanity clamp not present in most sibling modules.

### Runtime assumptions
- `Process()` reads all tensors as `const float*` — matches declared `FLOAT32`.
- No external library dependency.
- **Tensor-order fragility is explicit and severe here**: 3 different `tensors.size()`/shape combinations are hand-disambiguated by checking `tensors[3].dimensions.size()` or raw tensor count; an exporter emitting a 4th alternative not in this list (or the same count/rank in a 5th ordering) silently reads the wrong tensor as boxes/scores/classes.

### Reuse criteria
- **Exact match:** model emits a `TFLite_Detection_PostProcess`-style 4-or-5-tensor output (boxes `[1,N,4]` normalized `ymin,xmin,ymax,xmax` + per-box scores `[1,N]` + per-box classes `[1,N]` + a scalar valid-count `[1]`, optionally a 5th unused tensor) in one of the exact 4 tensor-count/shape/order combinations above, and in-graph NMS already ran (redundant NMS here is tolerable).
- **Similar match:** same conceptual 4-output SSD-anchor-decode signature but a 6th tensor ordering not in the 4 listed, or boxes in `xyxy` rather than `ymin,xmin,ymax,xmax` order — reuse the normalize-then-pixel-scale-then-region-transform pattern and the count-bounded iteration, fix the axis order and tensor-role mapping.
- **No match:** tensor count outside `{4,5}`, no tensor is a rank-1 scalar "count" output, or boxes arrive as per-anchor raw regression deltas needing anchor decoding (that's `yolov5`'s triple-block grid case, not this module).

---

## `module=yolo-nas`

**Files:** `ml-postprocess-yolo-nas.cc`, `ml-postprocess-yolo-nas.h`

### Tensor contract (from `Caps()`)
- type: `object-detection`, format `FLOAT32` throughout, `N` ranges `21`-`42840` across all alternatives.
- Alternative 1 (3 tensors): `[1,N,4]`, `[1,N]`, `[1,N]` — boxes / scores / class-index, the **only** 3-tensor alternative actually handled correctly (see below).
- Alternative 2 (3 tensors): `[1,N,2]`, `[1,N,2]`, `[1,N,81]` — declared in `Caps()` but **not correctly handled**: `Process()` dispatches any `tensors.size()==3` input to `ParseTripleblockFrame`, which reads boxes with a fixed stride-4 (`bboxes[idx*4 .. idx*4+3]`); against a `[1,N,2]` box tensor this reads into the next anchor's data, producing wrong boxes without a crash.
- Alternative 3 (1 tensor): `[1,[5,1005],N]` — declared in `Caps()` but `Process()` has **no branch for `tensors.size()==1`**; it only dispatches `==3` or `==2`, logging `"Ml frame with unsupported post-processing procedure!"` and returning `false` for anything else. This alternative is dead in the current source.
- Alternative 4 (2 tensors): `[1,N,[1,1001]]`, `[1,N,4]` — scores-then-boxes dual-block.
- Alternative 5 (2 tensors): `[1,N,4]`, `[1,N,[1,1001]]` — boxes-then-scores dual-block. `ParseDualblockFrame` disambiguates alternatives 4/5 by checking which tensor has `dimensions[2]==4`.

### Decode semantics
- Box convention (triple-block, alt 1): `entry.left/top/right/bottom = bboxes[idx*4 + {0,1,2,3}]` directly — **`xyxy` corners, no further transform before the region-relative conversion**, i.e. assumed already in input-tensor pixel space.
- Box convention (dual-block, alts 4/5): same direct `xyxy` read, `bboxes[idx*4+{0..3}]`.
- Score activation: both block types use `scores`/the per-class-argmax value **raw**, no sigmoid/softmax — **assumed pre-activated**.
- Dual-block class selection: `TensorCompareValues` linear-scans all `n_classes` entries for anchor `idx` to find the argmax score and its class index — a per-anchor argmax over the score tensor, not a separate class-index tensor.
- Triple-block class index: a dedicated `classes[idx]` tensor, truncating-cast to `uint32_t` (`uint32_t class_idx = classes[idx];`), 0-based.
- NMS: present in both block parsers, standard `IntersectionScore`/`NonMaxSuppression`, IoU `0.5`.
- Out-of-region guard: both parsers discard entries whose transformed coordinates fall outside `[0,1]` (triple-block) — dual-block checks the same bounds.
- `json_settings` in `Configure()`: `confidence` only (percent/100, default `0.70`).
- Labels file: mandatory, used for class name/color.

### Runtime assumptions
- `Process()` reads tensors as `const float*`/`float*` — matches declared `FLOAT32`.
- No external library dependency.
- **Caps()/Process() mismatch is the dominant risk for this module**: 2 of the 5 declared alternatives (the `[1,N,2]+[1,N,2]+[1,N,81]` triple and the single-tensor fused block) are either silently mishandled or entirely unreachable in `Process()`. Only alternatives 1, 4, and 5 are trustworthy as written.
- Dispatch between the 2 handled block types is purely by `tensors.size()` (3 vs 2) with no shape cross-check beyond that.

### Reuse criteria
- **Exact match:** model emits exactly 3 `FLOAT32` tensors shaped `[1,N,4]+[1,N]+[1,N]` (boxes/scores/class-idx, `N` in 21-42840, boxes already `xyxy` pixel corners, scores pre-activated, no in-graph NMS) — or exactly 2 tensors in the `[1,N,4]+[1,N,C]` / `[1,N,C]+[1,N,4]` dual-block shape with `C` in 1-1001.
- **Similar match:** shapes land within the triple-block (alt 1) or dual-block (alts 4/5) ranges but boxes are `xywh`-centre or normalized rather than pixel `xyxy`, or scores are raw logits — reuse the NMS/region-transform scaffolding, rewrite the box-corner and activation lines.
- **No match:** the measured signature only fits alternative 2 (`[1,N,2]+[1,N,2]+[1,N,81]`) or alternative 3 (single fused `[1,C,N]` tensor) — despite being in `Caps()`, this module's `Process()` does not correctly or at all handle those; treat as **no match** and build fresh (or check whether `yolov8`'s mono-block alternative covers the fused-tensor case instead).

---

## `module=yolov5`

**Files:** `ml-postprocess-yolov5.cc`, `ml-postprocess-yolov5.h`

### Tensor contract (from `Caps()`)
- type: `object-detection`, format `FLOAT32` throughout.
- Alternative 1 (3 tensors, 4D grid, "NHWC-ish"): `[1,[1,136],[1,136],[18,3018]]` ×3 — per-scale grid tensors `[1, H, W, 3*(5+C)]` (3 fixed anchors packed into the channel dim); `n_layers = channels / 3` derived at runtime.
- Alternative 2 (3 tensors, 5D with explicit anchor dim): `[1,3,[1,136],[1,136],[6,85]]` ×3 — same per-scale grid, anchor dimension explicit (`dimensions[1]==3`), channel dim is `n_layers` directly (`6`-`85` = `5+C` for `C` in 1-80).
- Alternative 3 (1 tensor, fused/decoded rows): `[1,[21,72828],[6,85]]` — pre-decoded `[cx,cy,w,h,obj,class0..classC-1]` rows, no grid structure.
- `Process()` dispatches `tensors.size()==3` to `ParseTripleblockFrame` (handles both alt 1 and alt 2 via a `dimensions.size()==5` check) and `tensors.size()==1` to `ParseMonoblockFrame` (alt 3). All 3 declared alternatives are reachable and handled, unlike `yolo-nas`.

### Decode semantics
- **Triple-block (grid) decode** — classic YOLOv5 anchor-box formula: sigmoid applied to raw `cx,cy,w,h` (`1/(1+exp(-x))`), then `cx = (sig(x)*2 - 0.5 + grid_x) * stride`, `cy` similarly, `w = (sig(w)*2)^2 * anchor_w`, `h = (sig(h)*2)^2 * anchor_h`, using one of 3 hard-coded `anchors[stride_idx][anchor_idx]` pairs (`{10,13},{16,30},{33,23}` for stride 8; `{30,61},{62,45},{59,119}` for stride 16; `{116,90},{156,198},{373,326}` for stride 32 — matched by `paxelsize == weights[{8,16,32}]`). Box convention: **`xywh` centre, pixel space after decode**. Object score and class confidence both pass through sigmoid and are multiplied together (`confidence = sigmoid(class_conf) * sigmoid(obj_score)`). Minimum-size filter `kBboxSizeTreshold=400` (20×20px) applied before adding.
- **Mono-block (fused) decode** — a **different and lighter-weight** assumption from the triple-block path in the *same module*: `score = data[idx+4]` (object score) and `confidence = data[argmax-class]` are used **raw, with no sigmoid** (`confidence *= score;` only), and the box is treated as **already-normalized `xywh` centre in 0..1**, converted to pixels only by multiplying by `resolution.height`/`width` (`entry.top = (bbox[1]-bbox[3]/2) * resolution.height`). This is a materially different activation/scale assumption than the triple-block path, and also different from the generic "YOLO Fused Block" recipe in `../../decode-recipes.md` (which expects pixel-space boxes, no renormalization) — **do not assume this mono-block path matches a given model without checking empirically whether its single fused output is really 0..1-normalized and pre-activated.**
- NMS: present in both parsers, standard `IntersectionScore`/`NonMaxSuppression`, IoU `0.5`.
- Class index base: 0-based, derived via `TensorCompareValues` argmax starting at channel index `kClassesIdx=5`.
- `json_settings` in `Configure()`: `confidence` only (percent/100, default `0.70`).
- Labels file: mandatory, used for class name/color.

### Runtime assumptions
- `Process()` reads tensors as `const float*` — matches declared `FLOAT32`.
- No external library dependency.
- Triple-block decode hard-codes exactly 3 anchor box pairs per stride and exactly strides `{8,16,32}` (`weights[3]`) — a YOLOv5 variant with a 4th detection head/stride, or different anchor box values, silently falls through the `for (w_idx...) break` loop without matching, leaving `w_idx` at a stale/garbage value from the previous iteration.
- The 2 decode paths (triple vs mono) genuinely disagree on score activation and box normalization — treat them as 2 separate recipes sharing only NMS/region-transform code, not one coherent "yolov5 recipe."

### Reuse criteria
- **Exact match (triple-block):** 3 `FLOAT32` tensors in either 4D (`[1,H,W,3*(5+C)]`) or 5D (`[1,3,H,W,5+C]`) grid form, raw (un-decoded) YOLOv5-anchor-style outputs at strides 8/16/32 with the standard anchor box values hard-coded in this file.
- **Exact match (mono-block):** single `FLOAT32` tensor `[1,N,5+C]` (`N` 21-72828) where boxes are confirmed (empirically) to be **normalized 0..1 `xywh`-centre** and the object/class scores are confirmed **already in 0..1 with no further activation needed** — this is a narrower, less common export than the generic YOLO fused-block recipe, so confirm before trusting.
- **Similar match:** triple-block shapes with different hard-coded anchor values or an additional 4th stride (common for YOLOv5 variants trained with different anchor configs) — reuse the sigmoid/grid-decode scaffolding, replace the `anchors[3][3][2]` table and `weights[3]` stride list.
- **No match:** tensor count outside `{1,3}`, or a fused single tensor that is **pixel-space and pre-activated** (not normalized/raw) — that's the generic "YOLO Fused Block" recipe in `decode-recipes.md`, handled by `yolov8`'s mono-block alternative, not this module's `ParseMonoblockFrame`.

---

## `module=yolov8`

**Files:** `ml-postprocess-yolov8.cc`, `ml-postprocess-yolov8.h`

> The general-purpose box detector — check this first for any new box-detection model. Caps() accept 3 alternatives and all 3 are correctly reachable/handled in `Process()` (unlike `yolo-nas`).

### Tensor contract (from `Caps()`)
- type: `object-detection`, format `FLOAT32` throughout, `N` ranges `21`-`42840`.
- Alternative 1 (triple-block, 3 tensors): `[1,N,4]` (boxes, `xyxy`), `[1,N]` (scores), `[1,N]` (class index) — `tensors.size()==3` → `ParseTripleblockFrame`.
- Alternative 2 (dual-block, 2 tensors): `[1,4,N]` (boxes, channel-major) + `[1,[1,1001],N]` (per-class scores, channel-major) — `tensors.size()==2` → `ParseDualblockFrame`.
- Alternative 3 (mono-block, 1 tensor): `[1,[5,1005],N]` (fused `[4 box channels + C class channels, N]`, channel-major) — `tensors.size()==1` → `ParseMonoblockFrame`.

### Decode semantics
- Triple-block: `entry.left/top/right/bottom = bboxes[idx*4+{0,1,2,3}]` directly — `xyxy` corners, pixel space, no decode math (model has already done box decode in-graph). `confidence = scores[idx]` raw (no sigmoid). `class_idx = classes[idx]` via **truncating** (not rounding) cast to `uint32_t`. Entries outside `[0,1]` after region-transform are discarded.
- Dual-block: boxes read channel-major (`bboxes[idx + k*n_paxels]` for `k` in 0-3) as **`xywh` centre**, pixel space (`entry.top=cy-h/2`, etc. — no sigmoid, no anchor decode). Per-class scores also channel-major; `class_idx`/`confidence` found via `TensorCompareValues` argmax over `n_classes = tensors[1].dimensions[1]` channels, raw (no sigmoid/softmax).
- Mono-block: single tensor split in-place: `bboxes = tensors[0].data`, `scores = &bboxes[4*n_paxels]` — i.e. assumes the first `4*n_paxels` floats are box channels and the remaining `n_classes*n_paxels` are score channels, both channel-major. Same `xywh`-centre, no-decode, no-sigmoid semantics as dual-block; argmax via `TensorCompareValues` over `n_classes = dimensions[1]-4` channels.
- NMS: present in all 3 parsers, standard `IntersectionScore`/`NonMaxSuppression`, IoU `0.5` (`kNMSIntersectionTreshold`).
- Class index base: 0-based throughout, no background class.
- `json_settings` in `Configure()`: `confidence` only (percent/100, default `0.70`).
- Labels file: mandatory, used for class name/color.

### Runtime assumptions
- `Process()` reads tensors as `const float*` — matches declared `FLOAT32`. Per `module-catalog.md`, real-world `w8a8` exports measured as `uint8` on disk are expected to arrive here **already dequantized to float32** by the inference delegate before this module ever sees them — declaring `UINT8` in `Caps()` for this module would be the documented mistake.
- No external library dependency.
- Dual-/mono-block decode assumes box channels precede score channels in memory (`[boxes(4), scores(C)]` layout) and that the tensor is genuinely channel-major (`[1, 4+C, N]`/`[1,4,N]+[1,C,N]`); a box-major `[1,N,4+C]` export of the same total size would misread completely silently (reads garbage, no crash) — this is exactly the "getting the axis order backwards" trap called out in `decode-recipes.md`'s YOLO Fused/Dual Block sections.
- No in-graph-NMS assumption is encoded; this module always runs its own greedy NMS, consistent with `decode-recipes.md`'s confirmed finding that YOLOv8-family split/fused/dual exports typically have **not** had NMS applied upstream.

### Reuse criteria
- **Exact match:** measured signature is one of the 3 declared alternatives — `[1,N,4]+[1,N]+[1,N]` triple (boxes `xyxy` pixel, scores/class pre-reduced and pre-activated), `[1,4,N]+[1,C,N]` dual, or `[1,4+C,N]` mono (both channel-major, `xywh`-centre, pixel space, un-NMS'd, `C` up to 1001) — this is the documented default landing spot for YOLOv5/v6/v7/v8/v10/v11/X, RTMDet, and similar AI Hub exports per `../../decode-recipes.md`'s "YOLO Split/Fused/Dual Layout" entries; verify NMS-already-ran status empirically per that file before skipping the module's own NMS pass (it always runs one regardless).
- **Similar match:** shapes fit one of the 3 alternatives but boxes are confirmed `xywh`-not-`xyxy` (triple-block) or box-major instead of channel-major (dual/mono-block), or scores are raw logits needing sigmoid — reuse the NMS/region-transform scaffolding and the per-block tensor-role split, rewrite the box-corner/activation lines for the correct convention.
- **No match:** tensor count outside `{1,2,3}`, `N` outside 21-42840, per-class channel count `C` far outside 1-1001, or the model needs query-based/NMS-free decoding (RT-DETR-style) or raw per-class logits with a global top-k selection — those are explicitly **not** covered by this module per `../../decode-recipes.md`'s RT-DETR entry, which calls for a dedicated build instead.
