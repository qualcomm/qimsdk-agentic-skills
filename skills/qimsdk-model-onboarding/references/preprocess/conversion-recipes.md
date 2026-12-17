# NV12 → Tensor Conversion Recipes

Concrete conversion patterns distilled from all 10 reference apps (5 C++ +
5 Python), to copy from and adapt — never invent new conversion math from
scratch when one of these patterns already covers the shape. All patterns
read NV12 (the universal upstream format across every reference app — see
`references/preprocess/mlvconverter-element.md`'s Caps section) and write into the
exact output tensor type described in the generation-rules Mode decision.

The snippets below are excerpts for quick recognition. For the full,
copy-pasteable source each excerpt was taken from — complete helper
functions, the whole conversion routine, and a commented registration
snippet, trimmed only of pipeline construction/`main()`/argparse — see
`references/preprocess/implementations/` (`IMPLEMENTATIONS.md` plus `cpp/*.cc` and
`python/*.py`, one pair per pattern below).

Every recipe below follows the same skeleton:
1. Validate the input/output contract (tensor dtype, dims, plane count) —
   `return false`/`False` with a logged reason on mismatch, never guess a fix.
2. Read NV12 planes with stride awareness (never assume `stride == width`).
3. Resize (nearest-neighbor unless the model's training-time resize is known
   to be bilinear — see CLIP below).
4. Convert YUV → RGB with the color matrix matching the content's range.
5. Apply the model's own normalization (rebase/scale/quantize).
6. Write through the existing output pointer/view — never reassign it.
7. Handle `destination` for letterboxing — fill padding before writing data.

## 1. int8 NHWC, asymmetric quantization (YOLOv8 detection)

Model: `yolov8_det_quantized.tflite`, input `[1, H, W, 3]` `int8`,
zero-point 128. **Rebase, don't divide**: each `[0,255]` RGB sample becomes
`sample - 128`, landing in `[-128, 127]` — no [0,1] float step at all.

```cpp
// C++ — see qimsdk_ref_external_preprocess_detection_yolov8/main.cc
dst_i8[idx + 0] = static_cast<int8_t>(static_cast<int>(r) - 128);
```
```python
# Python — see qimsdk_ref_external_preprocess_detection_yolov8.py
dst[:, :, 0] = r - 128   # r already uint8-range after BT.601 conversion + clip
```

Letterbox padding (when `destination.w/h` < output tensor w/h) must be
filled with the **quantized zero-point for RGB=0**, i.e. `-128`, not `0`.
Filling with `0` silently biases every padded pixel toward mid-gray instead
of black once the model dequantizes it.

Byte-vs-element gotcha: for `int8`/`uint8` tensors, `tensor.size` (bytes) and
element count coincide, so `needed = h * w * 3` works for both the shape
check and the byte-size check. This coincidence does **not** hold for the
other dtypes below — see pattern 2.

Full source: `references/preprocess/implementations/{cpp,python}/detection-yolov8.{cc,py}`
— the fused-bin variant (`MLVideoTFLiteBin` instead of a standalone
`MLVConverter`, otherwise byte-identical conversion math) is
`detection-mlbin-yolov8.{cc,py}` in the same directories.

## 2. float32 [0,1], symmetric normalization (palm detection)

Model: `palm_detection_full.tflite`, input `[1, H, W, 3]` `float32`, range
`[0.0, 1.0]`. Same BT.601 YUV→RGB math as pattern 1, but the final RGB
byte is divided by 255 instead of rebased:

```cpp
r = static_cast<float>(clamp_u8((c_scaled + 409 * e + 128) >> 8)) / 255.0f;
```

**Byte-vs-element check must account for `sizeof(float)`**:
```cpp
const size_t n_elements = static_cast<size_t>(out_h) * out_w * 3;
const size_t needed = n_elements * sizeof(float);   // NOT just n_elements
if (tensor.size < needed) { ... }
```
Forgetting the `sizeof(float)` multiplier here would pass validation on a
tensor 4x too small and then overflow it during the write loop — exactly the
mistake `references/preprocess/troubleshooting.md` Issue 5 documents. Letterbox padding
for a float tensor fills with `0.0f` (true black, no quantization to work
around).

Full source: `references/preprocess/implementations/{cpp,python}/palm-detect.{cc,py}`

## 3. uint8 grayscale, luma-only passthrough (lightweight face detect)

Model: `face_det_lite_w8a8.tflite`, input `[1, H, W, 1]` `uint8`. No color
conversion, no normalization — the Y (luma) plane's raw samples are resized
and copied through as-is. **The UV plane is never read**; only
`image.planes[0]` is required, and the plane-count/channel-count check must
reflect that (`tensor.dimensions[3] != 1`, not `!= 3`).

Performance note for large-resolution sources: reading the Y plane directly
with random (strided, nearest-neighbor) access is slow on DMA-buf-backed
memory. The reference implementation caches one full source row into a local
`std::vector<uint8_t>` per distinct `src_y`, then samples columns from that
local (fast) buffer instead of re-touching DMA memory per pixel:

```cpp
if (src_y != cached_src_y) {
  std::copy(y_plane + src_y * y_stride, y_plane + src_y * y_stride + src_w,
            row_buf.begin());
  cached_src_y = src_y;
}
```
Apply this pattern (or the NumPy equivalent — gather all needed rows once
via fancy indexing) whenever per-pixel access patterns would otherwise touch
strided device memory column-by-column.

Full source: `references/preprocess/implementations/{cpp,python}/lightweight-face-detect.{cc,py}`

## 4. Dual-tensor image + token input (CLIP VQA)

Model: `openai_clip.dlc`, **two** input tensors with no fixed enumeration
order — detect by rank, not by index:
- 4-D `[1, 224, 224, 3]` `float32` → image tensor.
- 3-D `[1, N_CAPTIONS, 77]` `int32` → tokenized-text tensor.

```python
for i in (0, 1):
    dims = output.info.n_dimensions[i]
    if dims == 4:
        state.image_block = i
    elif dims == 3:
        state.text_block = i
```
Cache the detected indices (module-level dict or an object held across
calls) — the model's own tensor order is fixed for the pipeline's lifetime,
so re-detecting every frame is wasted work, not a correctness requirement.

**Image side** uses BT.709 (not BT.601) full-range YUV→RGB — the CLIP
reference implementation's own conversion is BT.709, so this one recipe
deliberately differs from patterns 1-3's BT.601. Never default to BT.601 for
a new model without checking which matrix its own reference preprocessing
used; see "Color matrix choice" below.

**Bilinear resize + center-crop**, not nearest-neighbor — CLIP's own
preprocessing is a centered-square-crop followed by bilinear resize to
224x224, and accuracy is sensitive to this; nearest-neighbor is the exception
used by the other three recipes specifically *because* dependency-free
simplicity mattered more than accuracy there. The center-crop-then-bilinear
index math (`_clip_scale_indices`, both `s0`/`s1` neighbor indices and the
`w` interpolation weight, precomputed and cached per `(width, height)` pair)
is the reference pattern to reuse verbatim for any other bilinear-resize
model — don't rederive it.

**Normalization**: CLIP mean/std (not generic 0.5/0.5), per-channel:
```python
CLIP_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
CLIP_STD  = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
normalized = (rgb / 255.0 - CLIP_MEAN) / CLIP_STD
```
These constants are specific to CLIP's published training normalization —
never reuse them for a different model; they must come from that model's own
documented preprocessing, same rule as mean/sigma derivation in
`references/preprocess/mlvconverter-element.md`.

**Text side**: no image-pixel math at all — the preprocess callback runs a
BPE tokenizer (ported from the model's reference tokenizer) over fixed
caption strings and writes `int32` token IDs directly into the text tensor's
rows. This is the pattern for any multi-tensor model with a non-image input
(text, fixed embeddings, side-channel metadata): the callback owns producing
*every* input tensor the model needs, not just the one derived from `blits`.

Full source: `references/preprocess/implementations/{cpp,python}/clip-vqa.{cc,py}` —
includes the full BPE tokenizer port; excludes the postprocess half and the
confirmed-non-existent `add_buffer_probe`/`ProbeHandle` API the full
reference app also calls (see `references/preprocess/troubleshooting.md` Issue 10).

## Color matrix choice: BT.601 vs BT.709

Both matrices appear across the reference apps — **this is not a universal
constant**, it depends on how the model's own training-time preprocessing
decoded YUV, which is rarely stated explicitly and must be confirmed (ask the
user, check the model's reference implementation, or default to BT.601 for
general camera/video content and flag the uncertainty) rather than assumed:

**BT.601 limited-range** (patterns 1-3, fixed-point, 8-bit shift):
```
c = Y - 16; c_scaled = max(0, c) * 298
R = clamp((c_scaled + 409*(V-128) + 128) >> 8)
G = clamp((c_scaled - 100*(U-128) - 208*(V-128) + 128) >> 8)
B = clamp((c_scaled + 516*(U-128) + 128) >> 8)
```

**BT.709 full-range** (CLIP, floating point):
```
c = Y - 16; d = U - 128; e = V - 128; c_scaled = c * 298
R = clamp((c_scaled + 459*e + 128) >> 8)
G = clamp((c_scaled - 55*d - 136*e + 128) >> 8)
B = clamp((c_scaled + 541*d + 128) >> 8)
```
Note the coefficient differences (409/-100/-208/516 vs 459/-55/-136/541) are
easy to transpose by accident when copying — if a conversion looks
subtly wrong (slightly off hues, not outright broken), re-check which
constant set was actually used against which one was intended.

## Stride-aware plane indexing (applies to every recipe above)

**Never assume `stride == width`** — DMA/GBM-backed memory is frequently
padded to an alignment boundary. Always index through the real stride:

```cpp
const uint8_t yv = y_plane[src_y * y_stride + src_x];     // not src_y * width
```
```python
y_plane = np.frombuffer(planes[0], dtype=np.uint8).reshape(-1, y_stride)[:height, :width]
```
The NumPy pattern above reshapes to the *strided* row length first, then
slices down to the *visible* width — reshaping directly to `(height, width)`
would corrupt every row after the first whenever `stride != width`.

NV12 chroma indexing: the UV plane is half-resolution in both dimensions and
interleaved (`U0 V0 U1 V1 ...`), so a chroma sample pair for luma column `x`
starts at the **even** column `(x // 2) * 2`:
```cpp
const int uv_x = (src_x / 2) * 2;
const uint8_t u = uv_plane[uv_y * uv_stride + uv_x];
const uint8_t v = uv_plane[uv_y * uv_stride + std::min(uv_x + 1, src_w - 1)];
```
The `std::min(uv_x + 1, src_w - 1)` clamp on the V read exists because an
**odd-width** frame's last luma column maps to a UV pair whose second byte
(`uv_x + 1`) would read one byte past the plane's visible width without it.
Always carry this clamp when porting the pattern to a new model — it is easy
to drop and only manifests on odd-width sources.

## int32 upcast to avoid wraparound

Every YUV→RGB conversion above does its arithmetic in `int32`
(C++: `static_cast<int>`/`int32_t`; NumPy: `.astype(np.int32)`), never
`int16` or smaller. The unclamped intermediate sums (e.g. `409 * e` with
`e` in `[-128, 127]`) exceed `int16`'s range and silently wrap around in
fixed-point arithmetic if left at 16 bits — a real, previously-hit class of
bug, not a hypothetical one. Always upcast before the multiply-accumulate,
clamp only at the very end.

## Perf notes (Python specifically)

- **Avoid `np.ix_()`** for a 2D nearest-neighbor/bilinear gather — it
  materializes the full outer-product index grid, which measured as the
  dominant cost (~20ms of a ~27ms callback, 1920x1080 → 640x640) in the
  YOLOv8 Python example. Use row-select-then-column-select instead:
  `plane[row_idx, :][:, col_idx]` — same result, no full grid materialized.
- **Cache per-geometry index arrays** (`_scale_idx_cache` / `_clip_scale_idx_cache`
  dicts keyed by `(src_w, src_h, dst_w, dst_h)`) across calls — frame
  geometry is constant for the pipeline's lifetime, so rebuilding the gather
  indices every frame is pure waste.
- **In-place NumPy ops** (`np.subtract(x, 16, out=x)`, `np.clip(r, 0, 255, out=r)`)
  avoid intermediate array allocations in the per-frame hot path; prefer them
  over the more readable but allocating `x = x - 16` form once a recipe is
  past the "get it correct" stage.

## Defaults, not open questions: channel order and letterbox disposition

Two facts that look like they belong in the list below are **not** ask-or-
defer items: final channel order (always default RGB — every recipe above
outputs RGB, none outputs BGR) and resize/letterbox disposition (always
default letterbox resize-and-pad when unstated). Both get a standing default
instead of blocking generation; see
`references/preprocess/generation-rules.md`'s "Defaults — do not block on these" for
the full rule and the rare confirm-first exceptions (an explicit non-RGB
statement from the model's own reference implementation or the user; an
explicit crop/stretch request). The "unusual non-RGB channel order" mentioned
below is exactly that rare, must-confirm exception — not the starting
assumption.

## Not covered here — ask or defer to the model's own source

- Any resize kernel beyond nearest-neighbor/bilinear (e.g. Lanczos).
- Any color matrix beyond BT.601/BT.709 (e.g. a model trained on raw sensor
  data, or an unusual non-RGB channel order).
- Per-channel mean/std for a model not already named above — CLIP's
  constants are CLIP-specific; a different model needs its own, sourced the
  same way the postprocess side sources postprocess decode constants
  (model's own repo/paper/export script, or asked of the user — never
  invented). See `references/preprocess/generation-rules.md`'s No-Guess Rules.
