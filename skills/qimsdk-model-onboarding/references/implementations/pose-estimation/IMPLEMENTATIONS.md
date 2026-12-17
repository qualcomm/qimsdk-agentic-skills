# Pose-Estimation Implementations

This category covers pose/landmark estimation models — anything whose output is a
set of 2D/3D keypoints (optionally linked into a skeleton), rather than boxes,
classes, or pixel masks. The five modules below are copied verbatim from the
shipped IMSDK `gst-plugin-mlpostprocess` sources for retrieval grounding: every
claim in this file is read directly from the `.cc`/`.h` pair named in each
section, not inferred from the model family's reputation. See `../README.md` for
the exact/similar/no-match/uncertain decision procedure this file feeds into, and
`../../module-catalog.md` / `../../decode-recipes.md` for the cross-category
catalog and confirmed decode math this file sits alongside.

Modules documented here:

- `ml-postprocess-hrnet` — single heatmap tensor, per-channel argmax
- `ml-postprocess-posenet` — multi-tensor heatmap+offset+displacement grid decode
- `ml-postprocess-hlandmark` — direct-regression hand landmarks (MediaPipe Hand)
- `ml-postprocess-lite-3dmm` — 3D morphable-model face parameter decode
- `ml-postprocess-mediapipe-pose-landmark` — direct-regression body landmarks (MediaPipe BlazePose landmark stage)

All five implement `IModule` from `../shared/qti-ml-post-process.h`: `Caps()`
returns the JSON capability string below, `Configure(labels_file, json_settings)`
loads an optional `LabelsParser` (`../shared/qti-labels-parser.h`) and
module-specific JSON settings (parsed with `../shared/qti-json-parser.h`'s
`JsonValue`), and `Process()` fills a `PoseEstimations` (vector of
`PoseEstimation{name, confidence, keypoints, links, xtraparams}`) passed in via
`std::any& output`. `Keypoint.x`/`.y` must end up in `0.0..1.0` relative
coordinates — every module gets there via a `KeypointTransformCoordinates`
helper that does `(value - region.x_or_y) / region.width_or_height` against the
`input-tensor-region` entry of `mlparams`.

## `module=hrnet`

**Files:** `ml-postprocess-hrnet.cc`, `ml-postprocess-hrnet.h`

### Tensor contract (from `Caps()`)
- type: `pose-estimation`
- Alternative 1: format=`["FLOAT32"]`, dimensions=`[1, [1,256], [1,256], [1,17]]` — a single NHWC per-keypoint heatmap tensor: batch=1, height in `1..256`, width in `1..256`, `K` (keypoint channels) in `1..17`.

Only one tensor, one alternative — matches the confirmed `decode-recipes.md`
"Heatmap Pose (HRNet-Style)" entry (`OUT 0 [1, H, W, K]`).

### Decode semantics
- Per-channel decode is a **full-tensor argmax**, not a local-window search: for
  each of the `K` channels, `Process()` scans every `(x,y)` position with stride
  `n_keypoints` (`for (num = idx+n_keypoints; num < n_blocks; num += n_keypoints)`)
  and keeps the position with the highest raw heatmap value via
  `TensorCompareValues`.
- A quarter-pixel sub-pixel refinement is applied unconditionally (not gated by
  any setting): the x/y neighbor on each side of the argmax position is compared,
  and `kp.x`/`kp.y` get an extra `±0.25` nudge toward whichever neighbor is
  higher. This is the "optional, model-specific" refinement decode-recipes.md
  mentions — here it is simply always on.
- Coordinate scale: `kp.x = ((x + dx*0.25) / width) * resolution.width` — first
  normalized 0..1 against the heatmap's own `width`/`height`, then scaled up to
  `input-tensor-dimensions` pixels, then passed through
  `KeypointTransformCoordinates` (subtract `region.x/y`, divide by
  `region.width/height`) to land in the final `0.0..1.0` relative space. Result
  is clamped to `[0,1]`.
- Keypoint count: `n_keypoints = tensors[0].dimensions[3]`, read from the tensor
  shape itself. Keypoint **order/name** comes from `labels_parser_.GetLabel(idx)`
  — not resolvable from the tensor alone, requires the labels file.
- Confidence: the raw heatmap value at the argmax position is used directly as
  `kp.confidence` — **no sigmoid/softmax applied**. Pose-level `confidence` is
  the mean of all per-keypoint confidences; if that mean is below `threshold_`
  the pose is silently dropped (`Process()` still returns `true`, just doesn't
  append an entry).
- `Configure()` reads from `json_settings` (optional — if empty, labels still
  load but no connections/threshold override happen): `"confidence"` (percent,
  divided by 100, default `0.70`) and a `"connections"` array of
  `{"id":, "connection":}` pairs defining skeleton links for rendering.
- Labels file: **mandatory** — `Configure()` returns `false` if
  `labels_parser_.LoadFromFile()` fails. Used for both keypoint name and color.

### Runtime assumptions
- `Process()` reads `tensors[0].data` as `const float*`, matching the declared
  `FLOAT32` Caps — no dtype mismatch.
- No external library dependency beyond the shared headers.
- Assumes exactly one tensor, NHWC layout `[1, H, W, K]`. No tensor-count branch;
  indexing `tensors[0]` directly.

### Reuse criteria
- **Exact match:** single `FLOAT32` NHWC heatmap tensor `[1, H, W, K]` with `H,W`
  in `1..256` and `K` in `1..17`, where the model's own confidence score is a
  raw (non-sigmoided) heatmap peak value, and keypoint order/skeleton come from a
  labels file + settings JSON rather than being baked into the graph.
- **Similar match:** same single-heatmap family but `K` or `H`/`W` outside the
  declared ranges (edit the `kModuleCaps` ranges only — decode loop already
  generalizes via tensor dims), or a model whose heatmap values need a sigmoid
  before thresholding (would need a one-line code change, since this module
  applies none).
- **No match:** any multi-tensor pose output (offset/displacement fields as in
  `hrnet`'s sibling `posenet`), direct coordinate-regression tensors (see
  `hlandmark`/`mediapipe-pose-landmark` below), or a SimCC-style per-axis
  classification-bin pair — `decode-recipes.md`'s RTMPose/SimCC entry explicitly
  states no shipped pose module covers that layout.

## `module=posenet`

**Files:** `ml-postprocess-posenet.cc`, `ml-postprocess-posenet.h`

### Tensor contract (from `Caps()`)
- type: `pose-estimation`
- Alternative 1 (3-tensor, NHWC): format=`["FLOAT32"]`, dimensions=`[1,[5,251],[5,251],[1,17]]` + `[1,[5,251],[5,251],[2,34]]` + `[1,[5,251],[5,251],[4,64]]` — heatmap `[1,H,W,K]` (`K` keypoint channels, 1..17), offsets `[1,H,W,2K]`, and a combined forward+backward displacement field `[1,H,W,4E]` (`E` skeleton edges), all sharing the same `H,W` grid in `5..251`.
- Alternative 2 (5-tensor, channel-first): format=`["FLOAT32"]`, dimensions=`[1,17,33,17]` + `[1,34,33,17]` + `[1,32,33,17]` + `[1,32,33,17]` + `[1,17,33,17]` — fixed-shape (not ranged) heatmap `[1,K,33,17]`, offsets `[1,2K,33,17]`, forward-displacement `[1,4E,33,17]` (here `32 = 4*8`, i.e. `E=8`), backward-displacement `[1,4E,33,17]`, and a fifth `[1,17,33,17]` tensor matching the heatmap's shape.

### Decode semantics
- This is a grid + offset-regression + mid-range displacement-field decode (the
  PersonLab/multi-person PoseNet scheme), confirmed directly in
  `ExtractRootpoints`/`TraverseSkeletonLinks`:
  1. **Root keypoints**: for each keypoint channel and each grid cell, keep the
     cell if its heatmap value is the local maximum within a
     `kLocalMaximumRadius=1` window and above a logit-space threshold
     (`log(threshold_/(1-threshold_))`). Convert grid position to pixel space via
     `paxelsize = (source_dim-1)/(grid_dim-1)`, then add the regressed x/y
     offset from the offsets tensor. Apply **sigmoid** to the heatmap value for
     the reported confidence (`confidence*100`).
  2. **Skeleton traversal**: starting from each root keypoint, walk the skeleton
     link tree (`links_`, loaded recursively from JSON — see below) both
     backward and forward via `TraverseSkeletonLinks`. Each step reads a
     displacement vector from the grid cell nearest the source keypoint, adds it
     to get a first estimate of the destination keypoint, then refines that
     estimate `kNumRefinementSteps=2` times by re-reading the offsets tensor at
     the (possibly updated) nearest grid cell. Final per-keypoint confidence is
     again `sigmoid(heatmap value)*100` at the resolved grid cell.
  3. **Pose-level NMS**: `NonMaxSuppression` compares a new pose's keypoints
     against every previously accepted pose by squared Euclidean distance
     (`kNMSTresholdRadius=20px` squared threshold); if at least half the
     keypoints are within that radius of another pose, keep only the
     higher-confidence one.
- Coordinate scale: all keypoint x/y are computed in **source (input-tensor)
  pixel space** via the `paxelsize` grid→pixel mapping, then passed through the
  same `KeypointTransformCoordinates` `(v - region)/region.dim` as every other
  module in this file to land in `0.0..1.0`.
- Keypoint count: `n_keypoints` comes from the tensor shape (channel count, 17 in
  both Caps alternatives). Keypoint **name/color** comes from
  `labels_parser_` (mandatory). The **skeleton traversal structure** — which
  keypoint links to which, and in what order — is *not* derivable from the
  tensor shape at all: it comes entirely from a `"posenet"` array in
  `json_settings`, parsed recursively by `LoadLinks` (each node's `"links"`
  array nested arbitrarily deep). The *same* `"posenet"` array is also fed to
  `LoadConnections`, which separately picks out any node carrying a flat
  `"connection"` id — i.e. one JSON array serves double duty as both the
  traversal tree and the display-link list.
- Confidence: sigmoid-activated heatmap value at the resolved location, `*100`,
  for both root and traversed keypoints. Pose confidence accumulates
  `kp.confidence/n_keypoints` per traversed keypoint plus the root's own share.
- `Configure()` settings: `"confidence"` (percent/100, default 0.70) and
  `"posenet"` (the link/connection tree described above). `Configure()` fails if
  the labels file fails to load or if `LoadLinks`/`LoadConnections` fail.
- Labels file: **mandatory**.

### Runtime assumptions
- `Process()` branches on `tensors.size() == 5` vs `== 3`; any other count logs
  an error and returns `false`. Both counts read `FLOAT32` data, matching Caps.
- **The 5th tensor in Alternative 2 is declared in `Caps()` but never read
  anywhere in `Process()`** — only `tensors[0..3]` are indexed in the
  `is_five_tensor` branch. A model that only produces 4 real outputs plus a
  placeholder matching that 5th shape would still work; conversely this module
  cannot be assumed to use whatever semantic that 5th tensor is meant to carry.
- No external library dependency.

### Reuse criteria
- **Exact match:** model emits either the 3-tensor NHWC `{heatmap, offsets,
  fwd+bwd displacement}` layout or the 5-tensor channel-first `{heatmap, offsets,
  fwd displacement, bwd displacement, (unused 5th)}` layout, decoded with a
  grid-offset-displacement scheme (PoseNet / MoveNet-multipose family), and ships
  a `"posenet"`-shaped settings tree describing the skeleton traversal order.
- **Similar match:** same heatmap+offset+displacement family with a different
  keypoint count or grid size in the 3-tensor alternative (Caps already ranges
  `K` 1..17 and grid 5..251) — but the 5-tensor alternative's shapes are **fixed,
  not ranged**, so a different grid resolution there needs a `Caps()` edit.
- **No match:** single heatmap tensor with no offset/displacement regression
  (→ `hrnet`), direct coordinate regression (→ `hlandmark` /
  `mediapipe-pose-landmark`), or a SimCC-style classification-bin pair (not
  covered by any shipped pose module, per `decode-recipes.md`).

## `module=hlandmark`

**Files:** `ml-postprocess-hlandmark.cc`, `ml-postprocess-hlandmark.h`

### Tensor contract (from `Caps()`)
- type: `pose-estimation`
- Alternative 1: format=`["FLOAT32"]`, dimensions=`[1,63]` + `[1,1]` + `[1,1]` + `[1,63]` — four tensors: direct-regression landmark coordinates (`63 = 21 keypoints * (x,y,z)`), a scalar hand-presence/confidence score, a second unused scalar, and a second `[1,63]` tensor used only for a dimension-equality check.

This 4-tensor shape (63-value landmarks + score + extra scalar + a second
63-value tensor) matches MediaPipe's Hand Landmark model output signature
(landmarks, hand score, handedness, world-landmarks).

### Decode semantics
- **Direct coordinate regression** — no heatmap, no argmax. `n_keypoints =
  tensors[0].dimensions[1] / 3 = 21`; for each keypoint,
  `kp.x = coordinates[3*idx]`, `kp.y = coordinates[3*idx+1]` (the `z` value at
  `+2` is read nowhere).
- Coordinate scale: **no resolution scaling step at all.** Unlike `hrnet`/
  `posenet`, this module never reads `mlparams["input-tensor-dimensions"]` — the
  raw `coordinates[]` values are passed straight into
  `KeypointTransformCoordinates` (`(x - region.x)/region.width`), which only
  makes sense if the model's output is already in **input-tensor pixel space**,
  not normalized `0..1`. If a candidate model instead regresses normalized
  coordinates, reusing this module unmodified would silently misplace every
  keypoint.
- Keypoint count fixed at 21 by `dimensions[1]/3`, derived from the tensor shape.
  Name/color come from `labels_parser_` (mandatory — `Configure()` fails if the
  labels file can't be loaded).
- Confidence: `scores[0]` (`tensors[1]`, a single global scalar) is used
  **unmodified** (no sigmoid) both as the gatekeeping check against `threshold_`
  (default 0.70) and, scaled `*100`, as **every** keypoint's individual
  confidence and the pose's overall confidence — i.e. one score broadcast to all
  21 keypoints, not a per-keypoint value.
- `Configure()` settings: if `json_settings` is empty, `Configure()` logs a
  warning and still returns `true` (labels still required). Otherwise reads
  `"confidence"` (percent/100) and an optional `"connections"` array
  (`{"id":, "connection":}` pairs, same schema as `hrnet`).
- `tensors[2]` (the second `[1,1]` scalar — handedness, by MediaPipe's own
  signature) is **never read** anywhere in `Process()`. `tensors[3]` is read
  only for `tensors[3].dimensions[1]` to assert it equals
  `tensors[0].dimensions[1]`; its `.data` is never dereferenced.
- Labels file: **mandatory**.

### Runtime assumptions
- Reads `tensors[0]`/`tensors[1]` as `const float*`, matching declared
  `FLOAT32` — no dtype mismatch.
- No external library dependency.
- Requires at least 4 tensors present (indexes up to `tensors[3]`) even though
  only `tensors[0]` and `tensors[1]` are actually dereferenced for data.

### Reuse criteria
- **Exact match:** 4-tensor direct-regression landmark output shaped exactly
  like MediaPipe Hand Landmark — `[1,63]` landmarks (`21*(x,y,z)`), `[1,1]`
  presence score, `[1,1]` unused second scalar, `[1,63]` unused second landmark
  tensor (dimension-check only) — **and** the landmark coordinates are already
  in input-tensor pixel space (verify this empirically; nothing in this module
  checks it).
- **Similar match:** same 4-tensor direct-regression family with a different
  landmark count (`63` scales linearly, divide-by-3 logic already generalizes)
  — Caps' `[1,63]` is a fixed shape, so a different count needs a `Caps()` edit;
  or coordinates that are normalized `0..1` instead of pixel space, which would
  require adding the resolution-scaling step this module lacks.
- **No match:** heatmap-based keypoint output, or any model that produces
  per-keypoint (rather than one global) confidence values — this module has no
  code path to consume per-keypoint scores.

## `module=lite-3dmm`

**Files:** `ml-postprocess-lite-3dmm.cc`, `ml-postprocess-lite-3dmm.h`

### Tensor contract (from `Caps()`)
- type: `pose-estimation`
- Alternative 1 (2 tensors): format=`["FLOAT32"]`, dimensions=`[1,512]` + `[1,265]` — a `[1,512]` tensor that `Process()` never reads, plus the `[1,265]` packed 3DMM parameter vector that is actually used.
- Alternative 2 (1 tensor): format=`["FLOAT32"]`, dimensions=`[1,265]` — the same 265-value packed parameter vector on its own.

### Decode semantics
- This is a literal **3D morphable-model (3DMM) parameter decode**, not a
  heatmap or direct keypoint regression. The 265-value vector packs, in order:
  219 identity/shape blendshape coefficients (`kAlphaIDSize`), 39 expression
  blendshape coefficients (`kAlphaExpSize`), then 7 trailing pose values read
  from the *end* of the vector: `tf` (scale, `v[n-2]*150+450`), `ty`
  (`v[n-3]*60`), `tx` (`v[n-4]*60`), `roll` (`v[n-5]*pi/2`), `yaw`
  (`v[n-6]*pi/2`), `pitch` (`v[n-7]*pi/2 + pi`), and a final confidence value at
  `v[n-1]`. `219+39+7 = 265`, confirming the packing.
- For each of `kLandmarkIds.size()/2 = 51` output landmarks (indices taken in
  pairs from a hardcoded 102-entry mesh-vertex index table), the module computes
  `position = mean_face + shape_basis·identity_coeffs + blend_shape·expr_coeffs`,
  rotates by a combined roll/pitch/yaw rotation matrix, translates by
  `tx`/`ty`, and projects to 2D via `x*tf/500 + resolution.width/2` (and same for
  y) — i.e. a simple perspective-like scale-and-center, using
  `input-tensor-dimensions` directly (not just the region).
- `vertices_idx = (tensors.size()==2) ? 1 : 0` — **the `[1,512]` tensor in the
  2-tensor alternative is never read**; only the `[1,265]` tensor is ever used,
  regardless of which Caps alternative matched.
- Keypoint count: fixed at 51, **hardcoded in source** (`kLandmarkIds`), entirely
  independent of the tensor shape or labels file.
- Confidence: `vertices[n_vertices-1]` used **directly, unmodified** as both the
  threshold gate and the single confidence value broadcast to every keypoint and
  to the pose entry.
- `Configure()` requires non-empty `json_settings` (fails otherwise), reading
  `"confidence"` and a `"databases"` array of `{"name":, "location":}` pairs that
  must supply exactly 3 entries keyed `"mean-face"`, `"shape-basis"`,
  `"blend-shape"` — each a path to a **raw binary float32 file on disk**, loaded
  via `LoadBinaryDatabase`. This is a hard external-file dependency distinct from
  both the tensors and the labels file.
- Labels file: **declared in the `Configure()` signature but never loaded** —
  the method body never calls `labels_parser_.LoadFromFile(labels_file)`.
  `LoadDatabases` does call `labels_parser_.GetLabel(idx)` for `idx` in
  `[0, settings.size())`, but since the parser was never populated this always
  returns the "unknown" default, and the result (`label_entries`) is discarded
  without further use. Every keypoint's `name` is hardcoded to `"unknown"` and
  `color` to `0xFF0000FF` directly in `Process()`. **The labels file plays no
  functional role in this module**, unlike every other module in this category.

### Runtime assumptions
- Reads tensor data as `const float*`, matching declared `FLOAT32` — no dtype
  mismatch.
- **External dependency beyond the IModule contract:** three binary
  mean-face/shape-basis/blend-shape database files must exist on disk at the
  paths given in `json_settings`'s `"databases"` array; `Configure()` fails if
  any is missing or malformed.
- Assumes the `[1,265]` tensor packing described above exactly; no tensor-count
  branch beyond selecting which single tensor index holds it.

### Reuse criteria
- **Exact match:** model outputs a single 265-value (or `[512]`+`[265]`,
  using only the 265 one) packed 3DMM parameter vector with this *exact*
  packing — 219 identity + 39 expression coefficients followed by the 7 pose
  values in this order and these specific scale/offset constants (`150`, `450`,
  `60`, `500`, `pi/2`) — decoded against mean-face/shape-basis/blend-shape binary
  files in this module's format and the same 102-entry `kLandmarkIds` mesh
  mapping. This is Qualcomm's own "lite-3DMM" face model family; it is unlikely
  any third-party model matches this packing exactly.
- **Similar match:** another 3DMM-style parametric face model with a
  differently-sized or differently-ordered coefficient vector — the
  rotation/translation/projection math pattern is reusable, but every magic
  constant (`kAlphaIDSize`, `kAlphaExpSize`, the 7 trailing-value offsets and
  scale factors, `kLandmarkIds`) and the three database files would need to be
  re-derived for the new model, not assumed from this one.
- **No match:** any model that isn't a 3DMM-parametric face model — e.g. direct
  per-landmark regression or heatmap pose; none of this module's decode math
  applies, and it has no code path that treats keypoints as independent values
  rather than reconstructed mesh positions.

## `module=mediapipe-pose-landmark`

**Files:** `ml-postprocess-mediapipe-pose-landmark.cc`, `ml-postprocess-mediapipe-pose-landmark.h`

### Tensor contract (from `Caps()`)
- type: `pose-estimation`
- Alternative 1: format=`["FLOAT32"]`, dimensions=`[1]` + `[1,25,4]` — a scalar pose-presence/confidence score, plus 25 landmarks each carrying 4 values (`x, y, z, visibility`).

### Decode semantics
- **Direct coordinate regression**, like `hlandmark`, but normalized rather than
  pixel-space: `scores[0]` gates the whole pose against `threshold_` (default
  `0.50`) with **no activation applied**. For each of the 25 keypoints (stride
  `n_dimensions=4`): `kp.x = landmarks[num] * resolution.width`,
  `kp.y = landmarks[num+1] * resolution.height` — i.e. the model's `x`/`y` are
  assumed **normalized 0..1** and are explicitly scaled up by
  `input-tensor-dimensions` before the region transform (the opposite
  assumption from `hlandmark`, which assumes pixel-space already). The `z`
  value at `num+2` is never read.
- Coordinate scale: normalized `0..1` → pixels (via `resolution.width/height`) →
  final `0.0..1.0` relative (via `KeypointTransformCoordinates` against
  `region`), clamped to `[0,1]`.
- Keypoint count: `n_keypoints = tensors[1].dimensions[1] = 25`, read from the
  tensor shape (Caps declares this as a fixed `25`, not a range). Name/color
  from `labels_parser_` (mandatory).
- Confidence: pose-level confidence is `scores[0]*100` (the scalar tensor,
  unmodified); per-keypoint confidence is `landmarks[idx*4+3]*100` — the 4th
  ("visibility") channel of that keypoint's own 4-tuple, also unmodified.
- `Configure()` is **stricter than the other modules in this category**: it
  requires both a loadable labels file *and* a non-empty, well-formed
  `json_settings` object containing a `"connections"` array — `Configure()`
  returns `false` if `json_settings` is empty, unparseable, not an object, or
  missing `"connections"`. `"confidence"` is the only optional key (overrides
  the `0.50` default only if present).
- Labels file: **mandatory**.

### Runtime assumptions
- Reads both tensors as `const float*`, matching declared `FLOAT32` — no dtype
  mismatch.
- No external library dependency.
- Assumes exactly 2 tensors in a fixed order: `tensors[0]` = scalar score,
  `tensors[1]` = `[1,25,4]` landmarks. No tensor-count branch.

### Reuse criteria
- **Exact match:** 2-tensor MediaPipe BlazePose "pose landmark" stage output —
  scalar presence/confidence `[1]` plus `[1,25,4]` normalized `(x,y,z,visibility)`
  landmarks with the visibility channel at index 3 — typically fed by a separate
  box-detector stage (`module-catalog.md` lists the companion detector stage as
  `module=mediapipe-pose`, an `object-detection` module).
- **Similar match:** same stride-4 `(x,y,z,vis)` normalized-landmark layout but a
  different keypoint count (e.g. BlazePose's 33-landmark full-body variant) —
  Caps' `[1,25,4]` is a fixed shape, so this needs a `Caps()` edit; the decode
  loop itself already generalizes via `tensors[1].dimensions[1]`.
- **No match:** landmark values already in pixel space rather than normalized
  `0..1` (would double-scale against `resolution`), a model without a separate
  scalar presence tensor, or a heatmap-based pose output — none fit this
  module's fixed 2-tensor, normalized-coordinate contract.
