# Super Resolution — Proven Implementations

Task: writing a model's upscaled-image float output tensor into a packed RGBA
`VideoFrame` buffer for display. One shipped module in this category:
`module=srnet`. Source copied verbatim from the shipped IMSDK
`gst-plugin-mlpostprocess` for retrieval grounding — see `../README.md` for
the exact/similar/no-match/uncertain match procedure.

## `module=srnet`

**Files:** `ml-postprocess-srnet.cc`, `ml-postprocess-srnet.h`

### Tensor contract (from `Caps()`)
- type: `super-resolution`
- Alternative 1: format=`FLOAT32`, dimensions=`[1, [32,4096], [32,4096]]` — upscaled image tensor with no explicit channel dimension.
- Alternative 2: format=`FLOAT32`, dimensions=`[1, [32,4096], [32,4096], 3]` — upscaled image tensor, NHWC, 3 channels (RGB).

### Decode semantics
- `Process()` performs no super-resolution math itself — the upscaling is
  assumed to already be done by the model graph. This module only converts
  the model's float pixel buffer into a packed 8-bit `VideoFrame`: for each
  pixel in the mapped region it does
  `outdata[c] = std::clamp(indata[c], 0.0f, 1.0f) * 255.0f` for the R, G, B
  channels, and always writes `0xFF` for alpha — a clamp-and-rescale pixel
  passthrough / format conversion, not a learned/interpolated upscale.
- It validates `frame.width`/`frame.height` against the tensor's own
  `mlwidth`/`mlheight` (`dimensions[2]`/`dimensions[1]`) and requires
  `frame.format` to be `kRGBA8888` or `kRGBX8888`; any other combination fails
  `Process()`. **As written**, the resolution check is
  `if ((frame.width != mlwidth) && (frame.height != mlheight))` — an `&&`,
  not `||` — so it only errors out when **both** width and height mismatch;
  a single-dimension mismatch (e.g. width matches but height doesn't) is not
  caught by this check. This is the behavior as coded, not an inferred bug fix.
- Like `midas-v2`, it uses `mlparams["input-tensor-region"]` and
  `mlparams["input-tensor-dimensions"]` to map the active ROI from frame space
  into tensor space before scanning/writing pixels.
- `Configure()` reads neither `labels_file` nor `json_settings` — it always
  returns `true` unconditionally. No settings are consumed.
- Labels file: **not used**. `Configure()` never touches `labels_file`.

### Runtime assumptions
- Caps declares `FLOAT32`; `Process()` reads via
  `static_cast<const float*>` — dtype is consistent with `Caps()`.
- **Caps/Process mismatch:** `Process()` always indexes 3 interleaved floats
  per pixel (`inidx += 3`, reading `indata[inidx]`, `[inidx+1]`, `[inidx+2]`),
  regardless of which `Caps()` alternative actually matched. If the real
  tensor matches Alternative 1 (no channel dimension, i.e. a true `H*W`
  single-value-per-pixel buffer), this fixed stride-3 read would read past/
  misalign the buffer. In practice only Alternative 2 (`[1,H,W,3]`) is safe to
  feed through this module's `Process()` as written.
- No bounds-check on `tensors.size()`; uses `tensors.front()` only.
- No external library dependency beyond `<climits>`, `<cmath>`, `<algorithm>`.

### Reuse criteria
- **Exact match:** a single `FLOAT32` tensor shaped `[1, H, W, 3]` (Alternative
  2), `H`/`W` each in `32..4096`, values already scaled to `0..1` per channel,
  representing RGB, consumed into an `RGBA8888`/`RGBX8888` `VideoFrame` whose
  width/height match the tensor.
- **Similar match:** same `[1,H,W,3]` shape/dtype but a different value range
  (e.g. already `0..255`, or signed/normalized differently) — the clamp/scale
  constants need adapting; or the desired output `VideoFormat` isn't
  `RGBA8888`/`RGBX8888` — the format check and plane-write stride need
  adapting.
- **No match:** the tensor has no channel dimension and the real per-pixel
  element count is genuinely `H*W` (true single-channel/Alternative-1 data) —
  this module's fixed 3-channel stride would misread it; or the model emits
  something other than a dense RGB image (e.g. YUV planes, or a residual to
  add to an upsampled input rather than the final pixel values).
