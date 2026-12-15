# Image Segmentation — Proven Implementations

This category covers semantic and instance segmentation models. The source files in
this directory are copied verbatim from the shipped IMSDK
`gst-plugin-mlpostprocess` modules, for retrieval grounding during model
onboarding — see `../README.md` for the exact / similar / no-match / uncertain
match procedure these entries feed into. Two modules are documented here:

- `module=deeplab-argmax` (`ml-postprocess-deeplab-argmax.cc/h`) — DeepLab-style
  per-pixel class-logit argmax.
- `module=yolov8-seg` (`ml-postprocess-yolov8-seg.cc/h`) — YOLOv8/YOLOE-style
  instance segmentation (box + mask-coefficient/prototype decode).

Both implement `IModule` from `../shared/qti-ml-post-process.h`: `Caps()` returns
the `kModuleCaps` JSON shown below, `Configure()` loads a labels file (and, for
`yolov8-seg`, an optional JSON settings string) via `LabelsParser`
(`../shared/qti-labels-parser.h`), and `Process()` fills a
`std::vector<Segmentation>` (`labels`, `colors`, `n_rows`, `n_columns` per
`qti-ml-post-process.h`'s `Segmentation` struct) using the `input-tensor-region`
(`Region`) and `input-tensor-dimensions` (`Resolution`) entries of `mlparams`.

---

## `module=deeplab-argmax`

**Files:** `ml-postprocess-deeplab-argmax.cc`, `ml-postprocess-deeplab-argmax.h`

### Tensor contract (from `Caps()`)
- type: `"image-segmentation"`
- Alternative 1: format=`["FLOAT32"]`, dimensions=`[1, [32,2048], [32,2048]]` —
  a 3-D tensor `[1, H, W]` where each paxel is already an integer class ID
  (post-argmax).
- Alternative 2: format=`["FLOAT32"]`, dimensions=`[1, [32,2048], [32,2048], [1,150]]`
  — a 4-D tensor `[1, H, W, C]` (`C` 1..150) of per-pixel class logits/scores
  that `Process()` must argmax itself.

### Decode semantics
- Only `tensors.front()` is read; `indata` is cast to `const float*`
  (`ml-postprocess-deeplab-argmax.cc:93`).
- `mlwidth`/`mlheight` come from `tensors.front().dimensions[2]`/`[1]`.
  `n_scores` = `tensors.front().dimensions[3]` if the tensor has a 4th
  dimension, else `1` (lines 95-99).
- Region-to-tensor-resolution scaling: `wscale = mlwidth / resolution.width`,
  `hscale = mlheight / resolution.height`, then `left/top/right/bottom` are the
  `input-tensor-region` rectangle rounded into tensor-pixel coordinates
  (lines 102-109) — this is the standard `Region`/`Resolution` ROI remap, not a
  letterbox-specific correction.
- Per-pixel decode (lines 116-134): `inidx = (row * mlwidth * n_scores) + column`.
  If `n_scores > 1`, a linear scan `for (num = inidx+1; num < inidx+n_scores; num++)`
  picks the index of the maximum score — i.e. **argmax over the last
  (class) dimension**, with `id - inidx` giving the 0-based class index. If
  `n_scores == 1`, the paxel's own float value (`indata[id]`) is cast straight
  to the class ID — i.e. the "already-argmaxed single-channel" case.
- No NMS (not applicable to dense per-pixel segmentation).
- `Configure()` reads no `json_settings` at all — the parameter exists in the
  signature but is unused in the body (lines 75-84).
- Labels file: **mandatory**. `labels_parser_.LoadFromFile(labels_file)` must
  succeed or `Configure()` returns `false`. Each pixel's class ID is mapped
  through `labels_parser_.GetLabel(id)` / `GetColor(id)` to populate
  `segmentation.labels`/`colors` per pixel (lines 131-132) — i.e. per-class
  name/color lookup, not raw IDs output.

### Runtime assumptions
- `Process()` reads the tensor strictly as `float*` regardless of which
  `Caps()` alternative matched; there is no dtype branch in the source. A
  model whose on-disk/measured dtype is integer (e.g. `uint8`/`int32` argmax
  output) must arrive already as `FLOAT32` by the time this module sees it, the
  same gotcha `module-catalog.md`'s `yolov8` entry documents for its own
  FLOAT32-declared alternatives — verify against a float32 reference dump, not
  the raw on-disk dump.
- No external library dependency beyond the shared headers (`<climits>`,
  `<cmath>`, `<algorithm>`) and `qti-labels-parser.h`.
- No known bug noted in `decode-recipes.md`'s "DeepLab-Style Segmentation"
  section; that entry's math (argmax over `C`, or direct index read when
  already-argmaxed) matches this source exactly.

### Reuse criteria
- **Exact match:** measured output is a single tensor, FLOAT32 (or guaranteed
  dequantized to FLOAT32 before this module runs), shaped either `[1,H,W]`
  (already-argmaxed class IDs) or `[1,H,W,C]` with `C` in `1..150` (per-pixel
  class logits/scores needing argmax), `H`/`W` each in `32..2048`, and a labels
  file is available covering every class ID that appears.
- **Similar match:** same `[1,H,W(,C)]` shape family but `C` exceeds 150 (needs
  a `Caps()` range edit) or the model's dtype is not float32 on disk (needs
  confirming the dequantization point, not a decode change) — decode logic
  itself (argmax-over-last-dim or direct-read) is otherwise unchanged.
- **No match:** multiple output tensors, any instance-level output (per-object
  boxes/masks), or a mask resolution tied to a mask-coefficient/prototype
  decode (that signature belongs to `yolov8-seg` below, not this module).

---

## `module=yolov8-seg`

**Files:** `ml-postprocess-yolov8-seg.cc`, `ml-postprocess-yolov8-seg.h`

### Tensor contract (from `Caps()`)
- type: `"image-segmentation"`
- Alternative 1 (5 tensors): `[1,[21,42840],4]` boxes, `[1,[21,42840]]` scores,
  `[1,[21,42840],[1,32]]` mask coefficients, `[1,[21,42840]]` class index,
  `[1,[1,32],[32,2048],[32,2048]]` prototype masks in **NCHW** layout
  (`[1, K, Hm, Wm]`).
- Alternative 2 (5 tensors): same first four as Alt 1, but the 5th tensor is
  `[1,[32,2048],[32,2048],[1,32]]` prototype masks in **NHWC** layout
  (`[1, Hm, Wm, K]`).
- Alternative 3 (4 tensors, no class-index tensor): boxes, scores, mask
  coefficients as above, plus `[1,[32,2048],[32,2048],[1,32]]` NHWC prototypes
  — class ID must be derived another way (see below).
- Alternative 4 (4 tensors, no class-index tensor): boxes, scores, mask
  coefficients as above, plus `[1,[1,32],[32,2048],[32,2048]]` NCHW prototypes.
- All four alternatives: format=`["FLOAT32"]`. `N` (anchor count) ranges
  21..42840; `K` (mask-coefficient/prototype channel count) ranges 1..32;
  `Hm`/`Wm` (prototype spatial size) range 32..2048.

### Decode semantics
- Tensor roles are read positionally, not by name (`ml-postprocess-yolov8-seg.cc:169-180`):
  `tensors[0]`=boxes, `tensors[1]`=scores, `tensors[2]`=mask coefficients,
  `tensors[3]`=class index **only when `tensors.size()==5`**, and
  `tensors.back()`=prototypes always (so for the 4-tensor alternatives,
  `tensors.back()` is `tensors[3]`, i.e. the prototype tensor directly follows
  mask coefficients).
- Per-anchor loop (lines 185-212): anchors with `scores[idx] < threshold_` are
  dropped (scores are treated as already-activated 0..1 — no sigmoid applied
  before thresholding). Box is built directly from `mlboxes[idx*4 .. idx*4+3]`
  as `(left, top, right, bottom)` — **xyxy corners, no centre-form
  conversion** in this module, i.e. it expects pre-decoded xyxy boxes already in
  input-tensor pixel space (confirmed by `decode-recipes.md`'s matching
  "YOLOv8/YOLOE-Style Instance Segmentation" recipe).
- Class ID: `classes[idx]` cast to `uint32_t` when the 5-tensor layout is
  present; otherwise falls back to `idx % labels_parser_.Size()` (line 192-193)
  — a label-cycling heuristic for the 4-tensor alternatives, not a real class
  decode.
- NMS: a greedy per-label `NonMaxSuppression`/`IntersectionScore` pair (lines
  96-160) using IoU with `kNMSIntersectionTreshold = 0.5` — same box convention
  as the box decode (xyxy). Only runs across boxes sharing the same label name.
- Mask coefficient / prototype dot-product (lines 217-275): detects NCHW vs
  NHWC prototype layout by checking whether the smallest of
  `tensors.back().dimensions[1..]` is at index 1 (`is_nchw`). For each surviving
  object's bounding box, iterates every pixel in the box (scaled into
  prototype-tensor resolution) and computes
  `confidence = sum_over_channels(masks[m_idx+ch] * protos[idx + ch*n_blocks])`,
  then applies `sigmoid` (`1/(1+exp(-confidence))`) and thresholds again at
  `threshold_` — i.e. the standard YOLACT/YOLOv8-seg mask-coefficient ×
  prototype decode.
- `Configure()` (lines 72-94) reads `json_settings` as JSON via `JsonValue::Parse`
  and sets `threshold_ = root->GetNumber("confidence") / 100.0` if a
  `"confidence"` key is present; empty `json_settings` is accepted (keeps the
  default `kDefaultThreshold = 0.70`).
- Labels file: **mandatory** (`Configure()` fails if `LoadFromFile` fails).
  Used both for per-class name/color (`GetLabel`/`GetColor`) and, in the
  4-tensor alternatives, as the modulus for the `idx % labels_parser_.Size()`
  class-cycling fallback — meaning label-file length directly changes which
  class a 4-tensor-layout detection is assigned to.

### Runtime assumptions
- All five possible tensors are read as `float*` unconditionally
  (`reinterpret_cast<const float*>`) — no dtype branch; same FLOAT32-only
  assumption as `deeplab-argmax`.
- No external library dependency beyond `<climits>`, `<cmath>`, `<algorithm>`,
  `qti-json-parser.h` (via the header's `qti-labels-parser.h` include), and
  `qti-labels-parser.h`.
- **Known bug (confirmed in `decode-recipes.md`'s "YOLOv8/YOLOE-Style Instance
  Segmentation" section — must be stated before anyone adapts this module):**
  the final mask-write index at line 269,
  `idx = ((row - x) * mlwidth) + (column - y);`, transposes the x/y region
  offsets and uses the full prototype-tensor width (`mlwidth`) rather than the
  output grid's own width (`segmentation.n_columns`) as the row stride. This
  misaligns the written mask under asymmetric letterboxing. `decode-recipes.md`
  gives the corrected form: `out_idx = (out_row * segmentation.n_columns) +
  out_column` with `out_row = row - grid_y`, `out_column = column - grid_x`,
  confirmed by a tier-4 host verification (93.7% of a detection's thresholded
  mask pixels landing inside its own box) against a fixed implementation
  (`imsdk-postproc-yoloe-seg`). **This bug has not been fixed in the shipped
  built-in itself** — the source in this directory still has it.

### Reuse criteria
- **Exact match:** measured output is the 5-tensor split (boxes/scores/mask
  coeffs/class-idx/protos, either NCHW or NHWC prototype layout) with boxes
  already xyxy in input-tensor pixel space, scores already sigmoid-activated,
  class index pre-argmaxed and 0-based, mask coefficients `K` in 1..32,
  prototype spatial dims in 32..2048, anchor count `N` in 21..42840 — **and**
  the known mask-write-index bug above is acceptable as-is (e.g. no asymmetric
  letterboxing in the deployment, or the misalignment is tolerable for the
  use case).
- **Similar match:** same tensor layout and decode semantics but either (a)
  only 4 tensors are present (no class-index tensor — relies on the
  label-cycling fallback, which is only correct if anchors are naturally
  grouped by class in that exact cyclic order, a fragile assumption to verify
  empirically) or (b) asymmetric letterboxing is in play, requiring the
  documented mask-write-index fix from `decode-recipes.md` before reuse is
  safe.
- **No match:** boxes are centre-form (`xywh`) rather than xyxy, scores are
  raw logits needing sigmoid before thresholding, class index is not
  pre-argmaxed (e.g. per-class score vector needing its own argmax), or there
  is no shared-prototype mask representation at all (e.g. per-instance full-
  resolution masks) — none of these are handled by this module's decode path.
