# Preprocess Implementations

This file covers the custom-preprocess (`qtimlvconverter` `"process"` signal)
side of the SDK — the mirror image of `qimsdk-model-onboarding`'s postprocess
`IMPLEMENTATIONS.md`. The ten files below are copied **verbatim** (trimmed to
the preprocess-relevant subset — see "What was excluded" in each file's header
comment) from the shipped IMSDK `qimsdk_ref_external_preprocess_*` reference
apps, for retrieval grounding — every claim in this file is read directly off
that code, not recalled from general ML knowledge. See `../conversion-recipes.md`
for the cross-app recipe summary this file supports, and
`../generation-rules.md` for the Mode B/C/P decision procedure that routes a
new request to one of these five conversion families.

Modules documented here (one C++ + one Python pair each, under `cpp/` and
`python/`): `detection-yolov8`, `detection-mlbin-yolov8`, `palm-detect`,
`lightweight-face-detect`, `clip-vqa`.

`detection-yolov8` and `detection-mlbin-yolov8` share **byte-identical**
conversion math in both languages — documented once under `detection-yolov8`,
with `detection-mlbin-yolov8`'s section limited to what actually differs
(registration only).

---

## `detection-yolov8`

**Files:** `cpp/detection-yolov8.cc` (from
`qimsdk_ref_external_preprocess_detection_yolov8/main.cc`), `python/detection-yolov8.py`
(from `qimsdk_ref_external_preprocess_detection_yolov8.py`)

### Tensor contract
- Input: one NV12 `MLVideoImage`/blit (`image.planes[0]`=Y, `image.planes[1]`=interleaved UV, separate strides).
- Output: a single tensor, `[1, H, W, 3]`, dtype **Int8** (C++ `MLTensorType::Int8` / Python `np.int8`).
- Size check is in **bytes**: C++ computes `needed = out_h*out_w*3` (1 byte/element, so byte count == element count here — this module would need `* sizeof(type)` for any wider dtype, which is exactly the trap `palm-detect`'s float32 tensor exercises); Python checks `tensor.dtype != np.int8` instead of a byte count.

### Conversion semantics
- Color matrix: **BT.601** limited-range YUV → full-range RGB, fixed-point 8-bit-shift form: `c = max(0, Y-16)*298`, `r = clamp((c + 409*e + 128)>>8)`, `g = clamp((c - 100*d - 208*e + 128)>>8)`, `b = clamp((c + 516*d + 128)>>8)`, where `d = U-128`, `e = V-128`.
- Resize: **nearest-neighbor**, `src_idx = min(src_dim-1, (dst_idx * src_dim) / dst_dim)` — no interpolation.
- Chroma addressing: `uv_y = src_y/2`, `uv_x = (src_x/2)*2` (even-aligned), with the V sample clamped via `min(uv_x+1, src_w-1)` to avoid reading one byte past an odd-width UV row.
- Quantization: **zero-point rebase** — RGB is computed in uint8 `[0,255]` space, then every channel has `-128` subtracted to land in the model's int8 `[-128,127]` range (`sample-128`, no scale multiply — i.e. this module assumes a zero-point of 128 and a scale that happens to be absorbed into the `/255` normalization already baked into the BT.601 formula; a model with a *different* measured zero-point/scale needs a different rebase, not this one verbatim).
- Letterbox: output buffer is filled with `-128` (int8's representation of `0` after the same rebase) before the resized region is written, and only when `blit->destination` (C++) / `destination` (Python) doesn't cover the full `[out_w, out_h]` tensor.
- Python-specific: in-place `int32` arithmetic (`np.subtract`/`np.multiply`/`np.maximum` with `out=`) to avoid both new-array allocation and int16 wraparound, plus a module-level `_scale_idx_cache` keyed by `(src_w,src_h,dst_w,dst_h)` and a row-then-column `[idx,:][:, idx]` gather — measured on-device at ~20ms+ of a ~27ms callback for 1920x1080→640x640 when done via `np.ix_()` instead.
- C++-specific: plain nested `for` loops, no caching — the dma-buf plane reads are the bottleneck there, not index computation (contrast with `lightweight-face-detect.cc`'s `thread_local` row-caching, needed for a *different* reason: full-width row reuse under strided reads).

### Runtime assumptions
- Registration: standalone `MLVConverter`. **C++ requires an explicit `.set("engine", "none")` before `.set_handler(...)`** — omitting it means the signal never fires and the built-in engine path runs instead, silently. **Python's `.set_handler()` sets `engine=none` automatically** — this asymmetry is the single most consequential cross-language gotcha in the whole preprocess surface.
- Output must be written **in place** through the existing `tensor.data`/ndarray view; the SDK calls `validate_inplace_mlframe_output()` after the callback returns and rejects a repointed or resized tensor.
- No quantization metadata (zero-point/scale) is ever passed into the callback — the `-128` rebase is hardcoded from this model's *measured* signature, not derived from anything the SDK hands the callback at runtime.

### Reuse criteria
- **Exact match:** target model takes a single `[1,H,W,3]` int8 NHWC tensor with zero-point exactly 128 and no additional scale, expects BT.601 color, and nearest-neighbor resize/letterbox is acceptable (no aspect-ratio-preserving letterbox math beyond "fill the non-covered rect with the zero value" is implemented here — `blit->destination` is trusted as already correctly computed upstream).
- **Similar match:** same `[1,H,W,3]` int8 layout but a different measured zero-point/scale, or BT.709 color (see `clip-vqa` for that matrix) — reuse the resize/letterbox/plane-addressing scaffolding, rewrite only the final rebase line(s).
- **No match:** output is float32/uint8/multi-tensor, or the model needs bilinear resize / center-crop (that's `clip-vqa`'s pattern) rather than nearest-neighbor + destination-rect letterbox.

---

## `detection-mlbin-yolov8`

**Files:** `cpp/detection-mlbin-yolov8.cc` (from
`qimsdk_ref_external_preprocess_detection_mlbin_yolov8/main.cc`),
`python/detection-mlbin-yolov8.py` (from
`qimsdk_ref_external_preprocess_detection_mlbin_yolov8.py`)

### Tensor contract
Identical to `detection-yolov8` — same `[1,H,W,3]` Int8 output tensor, same size-check approach per language.

### Conversion semantics
Byte-identical to `detection-yolov8` (same `nv12_to_rgb`/`convert_nv12_to_nhwc_i8` body in both languages) — see that section. **Nothing in the conversion math differs between the two apps.**

### Runtime assumptions
- Registration differs: this is a fused `MLVideoTFLiteBin`, not a standalone `MLVConverter`, with the preprocess stage reachable only as the bin's internal child named `"mlpreprocess"`.
- **C++**: the bin's engine property is **prefixed** — `.set("preprocess-engine", "none")`, not `.set("engine", "none")` — then `.set_preprocess_handler(...)`. Setting the wrong property name (`"engine"` instead of `"preprocess-engine"`) silently fails to disable the built-in engine on the bin.
- **Python**: `.set_preprocess_handler()` sets the equivalent automatically — same asymmetry as the standalone converter, just under the bin's prefixed property name internally.
- Both apps additionally configure the bin's inference delegate/model/postprocess-module/labels in the same registration call chain — preprocess registration is one property/method among several on the same bin object, not a separate element.

### Reuse criteria
- **Exact match:** same as `detection-yolov8`'s exact-match criteria, **and** the deployment specifically wants a single fused bin element (inference + preprocess + postprocess in one GStreamer element) rather than a standalone converter feeding a separate inference element.
- **Similar match:** same as `detection-yolov8`.
- **No match:** same as `detection-yolov8`, or the deployment has no reason to use the fused bin over a standalone `MLVConverter` + separate inference/postprocess elements.

---

## `palm-detect`

**Files:** `cpp/palm-detect.cc` (from
`qimsdk_ref_external_preprocess_palm_detect/main.cc`), `python/palm-detect.py`
(from `qimsdk_ref_external_preprocess_palm_detect.py`)

### Tensor contract
- Output: single tensor, `[1, H, W, 3]`, dtype **Float32**.
- C++ byte-size check correctly multiplies by `sizeof(float)` (`needed = n_elements * sizeof(float)`) — unlike the int8 modules, where byte count and element count coincide, this one must and does account for the 4-byte width. Python checks `tensor.dtype != np.float32` instead.

### Conversion semantics
- Color matrix: same **BT.601** fixed-point formula as `detection-yolov8` — `c = max(0,Y-16)*298`, same `r`/`g`/`b` expressions.
- Resize: nearest-neighbor, same index formula as `detection-yolov8`; Python uses the same `_scale_idx_cache` pattern (separate module-level dict from `detection-yolov8`'s, since it's a different file).
- Normalization: **no zero-point rebase** — instead each clamped `[0,255]` channel value is divided by `255.0` to land in float `[0,1]`. This is a materially different output convention from the int8 modules (`/255.0` vs `-128`), despite sharing the same upstream BT.601 math.
- Letterbox: fill value is `0.0f`/`0.0` (float zero), not `-128` — the "zero" representation changes with the dtype/normalization convention, it is not a fixed constant across modules.

### Runtime assumptions
- Standalone `MLVConverter`, same `engine=none` C++/Python asymmetry as `detection-yolov8`.
- Same in-place-output contract.
- Python's `_scale_indices` here additionally returns `uv_y_idx`/`uv_x_idx` pre-computed (shared helper shape with `detection-yolov8.py`, but a separate cache instance) — not a meaningful behavioral difference, just repeated-but-independent code across the two files, consistent with each reference app being a standalone, copy-pasteable example rather than sharing a library.

### Reuse criteria
- **Exact match:** target model takes `[1,H,W,3]` float32 NHWC normalized to `[0,1]`, BT.601 color, nearest-neighbor resize/letterbox acceptable.
- **Similar match:** same float32 `[0,1]` NHWC shape but a different normalization range (e.g. `[-1,1]`, or a per-channel mean/std like `clip-vqa`'s) — reuse the resize/letterbox/BT.601 scaffolding, rewrite only the final normalize line(s). If the needed normalization is a per-channel mean/std subtract-then-divide (not a flat `/255`), `clip-vqa`'s `ConvertNv12ToClipTensor`/`convert_nv12_to_clip_tensor` is the closer template for that specific arithmetic, even though its resize is bilinear, not nearest-neighbor.
- **No match:** output is int8/uint8/multi-tensor, or BT.709 color is required (see `clip-vqa`).

---

## `lightweight-face-detect`

**Files:** `cpp/lightweight-face-detect.cc` (from
`qimsdk_ref_external_preprocess_lightweight_face_detect/main.cc`),
`python/lightweight-face-detect.py` (from
`qimsdk_ref_external_preprocess_lightweight_face_detect.py`)

### Tensor contract
- Output: single tensor, `[1, H, W, 1]`, dtype **UInt8** — the only one-channel (grayscale) output tensor in this set.

### Conversion semantics
- **No color conversion at all** — the Y (luma) plane is sampled and written directly as the single output channel; the UV plane is never read. This is the simplest conversion in the set, included specifically as the "passthrough, no YUV math" reference point against the five color-converting modules.
- Resize: nearest-neighbor, same index formula family as the others.
- Letterbox fill: `0` (plain uint8 zero — no rebase, since there's no quantization zero-point convention in play for a raw grayscale passthrough).
- **Performance pattern unique to this module (C++ only)**: `thread_local std::vector<int> src_x_table` (precomputed per-row x-index table) + `thread_local std::vector<uint8_t> row_buf` (caches one decoded source row, refilled only when `src_y` changes between output rows) — a row-reuse optimization that matters here because nearest-neighbor downscale revisits the same source row for multiple consecutive output rows, and dma-buf/decoder memory reads are slow and strided on real hardware. `detection-yolov8.cc`/`palm-detect.cc` do **not** use this pattern (they read fresh per-pixel each time) — don't assume it's required for every C++ preprocess callback, it's specific to this module's measured hot path.
- Python's equivalent (`lightweight-face-detect.py`) does **not** replicate the `thread_local` row-cache; it relies on numpy's own vectorized `[idx,:][:, idx]` gather instead, consistent with every other Python module in this set.

### Runtime assumptions
- Standalone `MLVConverter`, same `engine=none` asymmetry.
- Same in-place-output contract — note the output channel count is 1, so a careless "treat tensor as RGB" assumption (hardcoded `*3` stride math from one of the other modules) would corrupt memory if copy-pasted here without adjusting for `C=1`.

### Reuse criteria
- **Exact match:** target model takes a `[1,H,W,1]` uint8 grayscale tensor, luma-only, no further normalization, nearest-neighbor resize/letterbox acceptable.
- **Similar match:** same single-channel grayscale shape but a different dtype (e.g. float32 `[0,1]` luma) — reuse the Y-only sampling/resize scaffolding, change the output write and letterbox-fill value to match the new dtype/range (follow `palm-detect`'s `/255.0` pattern for the float case).
- **No match:** output has more than 1 channel (needs real color conversion — see `detection-yolov8`/`palm-detect`/`clip-vqa` depending on dtype/color-matrix needs).

---

## `clip-vqa`

**Files:** `cpp/clip-vqa.cc` (from
`qimsdk_ref_external_preprocess_postprocess_clip_vqa/main.cc`, preprocess-only
extract), `python/clip-vqa.py` (from
`qimsdk_ref_external_preprocess_postprocess_clip_vqa.py`, preprocess-only
extract)

> By far the most complex module in this set — the only one with a
> multi-tensor input, bilinear resize, center-crop, a non-flat normalization,
> and a full embedded BPE tokenizer. Treat it as the template for "CLIP-style
> dual image+text input" models specifically, not as a general template for
> anything more complex than `detection-yolov8`/`palm-detect`.

### Tensor contract
- **Two** input tensors, not one — the model's own input enumeration order is **not guaranteed**, so both apps detect roles by shape at first invocation and cache the result (C++ `ClipState::image_block()`/`text_block()`, Python `ClipState.image_block`/`text_block`): a tensor with `ndim==4` is the image block, `ndim==3` is the text block.
- Image tensor: `[1, 224, 224, 3]`, Float32.
- Text tensor: `[1, CLIP_CAPTION_COUNT=5, 77]`, Int32 — `CLIP_CONTEXT_LENGTH=77` matches OpenAI CLIP's fixed context length; `CLIP_CAPTION_COUNT=5` is this app's own choice (3 subjects × 2 captions each, except the last subject which only gets a positive caption).
- The callback requires exactly 2 output tensors (`output.tensors.size() != 2` / `output.info.n_tensors != 2` is an immediate failure) — this module will not degrade gracefully to a single-tensor model.

### Conversion semantics
- **Image side** (`ConvertNv12ToClipTensor` / `convert_nv12_to_clip_tensor`):
  - Color matrix: **BT.709**, not BT.601 — `r = clamp((c + 459*e + 128)>>8)`, `g = clamp((c - 55*d - 136*e + 128)>>8)`, `b = clamp((c + 541*d + 128)>>8)`. This is the only module in the set using BT.709; every detection/palm module uses BT.601. Copying this module's coefficients into a BT.601-expecting model (or vice versa) produces a plausible-looking but wrong image.
  - Crop: **centered square crop** — `side = min(width, height)`, `crop_x = (width-side)/2`, `crop_y = (height-side)/2` — before any resize. No other module in this set crops; the rest letterbox into the full destination rect instead.
  - Resize: **bilinear**, not nearest-neighbor — `scale = side / 224`, half-pixel-center sample position `fs = (dst+0.5)*scale - 0.5`, 4-neighbor weighted blend. This is the only module using interpolation; implementing a bilinear resize is the main extra complexity over the nearest-neighbor modules.
  - Normalization: **per-channel mean/std**, not a flat `/255` or zero-point rebase — `(rgb/255.0 - CLIP_MEAN[c]) / CLIP_STD[c]` with `CLIP_MEAN=[0.48145466,0.4578275,0.40821073]`, `CLIP_STD=[0.26862954,0.26130258,0.27577711]` (the standard OpenAI CLIP ImageNet-derived constants — recognizable on sight, worth matching verbatim rather than re-deriving if a future model's signature calls for the same convention).
  - No letterbox branch at all — the destination/blit rect is not consulted for the image tensor; the entire tensor is always fully covered by the crop+resize output (consistent with CLIP always wanting a full square center crop, never a partial region).
- **Text side** — not a pixel-data conversion, but still genuinely "preprocess": the callback builds `CLIP_CAPTION_COUNT` caption strings from `CLIP_SUBJECTS=("car","person","animal")` via `build_caption(idx)` (positive caption `idx` even, negative `idx` odd, last subject positive-only), tokenizes each with `ClipTokenizer.tokenize()`/`Tokenize()` (byte-level BPE, `<|startoftext|>`=49406 / `<|endoftext|>`=49407, 48894 merge pairs loaded from a vocab file), and writes one row per caption into the int32 text tensor. The tokenizer regex is a **deliberate ASCII-only simplification** of OpenAI's real Unicode-property-escape pattern (`std::regex`/Python stdlib `re` can't express `\p{L}`/`\p{N}`) — correct only for ASCII input, which is what this app's stdin-typed English questions are; a model needing true Unicode tokenization needs the `regex` package (Python) or ICU (C++), not this tokenizer verbatim.
- `build_caption`/`BuildCaption` is intentionally shared logic with the (excluded) postprocess side, so printed captions match what was actually tokenized — reproduce that sharing if adapting this module, don't fork two copies that can drift.

### Runtime assumptions
- Standalone `MLVConverter`, same `engine=none` C++/Python asymmetry as every other module here.
- `ClipState` (C++ class / Python class) must outlive the pipeline and is **shared** with the postprocess callback (which also writes `out_image_block`/`out_text_block`, not used by the preprocess side) — a fresh `ClipState` per callback invocation would re-run (harmlessly, but wastefully) the shape-detection branch every frame instead of caching it after frame 1.
- **Confirmed non-existent API** in both languages: the full reference apps additionally call `MakeFrameSkipProbe`/`make_frame_skip_probe`, registered via `q1.output(0).add_buffer_probe(...)` returning a `ProbeHandle`. Neither `add_buffer_probe` nor a `ProbeHandle` type exist in either SDK snapshot read for this skill — this was excluded entirely from both extracted files and must not be reused or taught as a real pattern elsewhere.
- The vocab file path (`bpe_simple_vocab_16e6.txt`) is an external asset the tokenizer constructor reads at startup and throws/raises on if missing or truncated (merge-line count must equal exactly 48894) — a hard runtime dependency beyond the usual model/labels files.

### Reuse criteria
- **Exact match:** target model is specifically CLIP (or a CLIP-architecture variant) taking a `[1,224,224,3]` float32 center-cropped/bilinear-resized BT.709 image tensor with the standard CLIP mean/std, plus a `[1,N,77]` int32 BPE-tokenized text tensor, and ASCII-only questions are an acceptable tokenizer limitation.
- **Similar match:** same dual image+text input family but a different number of caption rows (`N != 5`), different subject set, or a different fixed context length — reuse the shape-detection/`ClipState`/tokenizer scaffolding, change `CLIP_SUBJECTS`/`CLIP_CAPTION_COUNT`/caption-building logic. A single-tensor model needing only the image-side bilinear+crop+mean/std recipe (no text/tokenizer) can also reuse `ConvertNv12ToClipTensor`/`convert_nv12_to_clip_tensor` standalone.
- **No match:** the model needs true Unicode-aware tokenization (non-ASCII input expected), a different tokenizer algorithm entirely (not byte-level BPE), or the image side needs BT.601 (reuse the resize/crop structure but swap in `detection-yolov8`'s or `palm-detect`'s matrix, not this one).

---

## Cross-module notes

- **Color matrix choice is the one silent correctness trap across this whole set**: four of five modules (`detection-yolov8`, `detection-mlbin-yolov8`, `palm-detect`, and implicitly `lightweight-face-detect` which skips color entirely) use **BT.601**; only `clip-vqa` uses **BT.709**. There is no signal in the tensor shape/dtype that tells you which matrix a new model expects — it must come from the model's documented preprocessing spec, same as any other "don't invent it" fact per `generation-rules.md`.
- **Letterbox fill value tracks the output convention, not a universal constant**: `-128` (int8, zero-point-rebased), `0.0`/`0.0f` (float32, `[0,1]`), `0` (uint8 grayscale, no rebase). `clip-vqa` has no letterbox branch at all (always full-coverage crop+resize). Pick the fill value from the target tensor's dtype/normalization convention, never copy `-128` into a float32 module or vice versa.
- **The C++/Python `engine=none` asymmetry is universal across all five modules** (and both registration surfaces — standalone `MLVConverter` and the `MLVideoTFLiteBin` bin, modulo the bin's prefixed `preprocess-engine` property name): every C++ registration snippet above sets it explicitly; every Python one relies on `.set_handler()`/`.set_preprocess_handler()` to set it automatically. This is the single highest-value fact to apply when generating a new C++ callback that an app-builder might otherwise omit.
- **In-place output is universal**: every module above writes through the existing tensor view/pointer, never reassigns it — consistent with `validate_inplace_mlframe_output()` running after every callback return regardless of which module generated the output.
