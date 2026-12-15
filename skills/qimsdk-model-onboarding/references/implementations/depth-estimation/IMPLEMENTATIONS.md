# Depth Estimation — Proven Implementations

Task: single-image relative (disparity-style) depth estimation, rendered as a
per-pixel color-mapped depth map. One shipped module in this category:
`module=midas-v2` (MiDaS v2). Source copied verbatim from the shipped IMSDK
`gst-plugin-mlpostprocess` for retrieval grounding — see `../README.md` for
the exact/similar/no-match/uncertain match procedure.

## `module=midas-v2`

**Files:** `ml-postprocess-midas-v2.cc`, `ml-postprocess-midas-v2.h`

### Tensor contract (from `Caps()`)
- type: `depth-estimation`
- Alternative 1: format=`FLOAT32`, dimensions=`[1, [128,2048], [128,2048], 1]` — per-pixel depth map, NHWC with an explicit trailing channel of 1.
- Alternative 2: format=`FLOAT32`, dimensions=`[1, [128,2048], [128,2048]]` — the same per-pixel depth map with no explicit channel dimension.

Only one input tensor is declared/consumed either way; `Process()` reads
`tensors.front()` and treats `dimensions[1]` as height and `dimensions[2]` as
width for both alternatives, so both are read identically.

### Decode semantics
- `Process()` (lines ~57-110 of the `.cc`) does **not** apply any model-specific
  depth formula — it treats the raw tensor values as already being relative
  inverse depth (higher = nearer), per the confirmed "MiDaS-Style Depth" recipe
  in `decode-recipes.md`.
- It maps `mlparams["input-tensor-region"]` (a `Region`) and
  `mlparams["input-tensor-dimensions"]` (a `Resolution`) from input-frame space
  into tensor space via `wscale`/`hscale`, then scans only that rectangular
  region (not necessarily the whole tensor) to find `mindepth`/`maxdepth` of
  the **raw** values in-region.
- Every pixel in the region is then normalized to a byte index:
  `id = 255 * (depth - mindepth) / (maxdepth - mindepth)`, and that index is
  looked up via `labels_parser_.GetColor(id)` to produce a display color. This
  is a per-region (per-call) min/max normalization, not a model-calibrated
  absolute depth scale — consistent with "no absolute scale to preserve" in
  `decode-recipes.md`.
- `Configure()` does not read `json_settings` at all — no settings are
  consumed by this module.
- **Labels file: mandatory**, but repurposed. `Configure()` fails
  (`return false`) if `labels_parser_.LoadFromFile(labels_file)` fails. The
  "labels" are not semantic class names here — they are used purely as a
  256-entry color-lookup table indexed by the normalized depth byte
  (`GetColor(id)`, `id` in `0..255`). The file must therefore supply at least
  256 color entries; `GetLabel()` is never called.

### Runtime assumptions
- Caps declares `FLOAT32`; `Process()` reads via
  `reinterpret_cast<const float*>` — dtype is consistent with `Caps()`.
- No external library dependency beyond `<climits>`, `<cmath>`, `<algorithm>`.
- Assumes exactly one input tensor (`tensors.front()`, no `tensors.size()`
  check).
- Assumes `mlparams` always carries `"input-tensor-region"` and
  `"input-tensor-dimensions"` — note the shared header's `Process()` doc
  comment (`qti-ml-post-process.h`) only lists those two keys as required for
  **Super Resolution**; this module relies on them too even though that's not
  documented at the interface level.

### Reuse criteria
- **Exact match:** a single `FLOAT32` tensor of `[1, H, W, 1]` or `[1, H, W]`
  with `H`/`W` each in `128..2048`, holding genuine relative/inverse depth
  (higher = nearer, no absolute metric scale) with no other output tensor, and
  a labels/color-palette file with at least 256 entries is available.
- **Similar match:** same shape/dtype but the model emits absolute metric
  depth rather than relative disparity — the per-region min/max normalization
  will still render a usable color map (it re-normalizes every call), but
  callers that need true metric values must not rely on this module's output
  as calibrated distance. Also similar if `H`/`W` fall outside the capped
  range — the `Caps()` bounds need adjusting, decode logic is unchanged.
- **No match:** the model emits more than one channel per pixel (e.g. a
  disparity map plus a confidence/uncertainty channel), multiple output
  tensors, or a non-dense/sparse depth representation.
