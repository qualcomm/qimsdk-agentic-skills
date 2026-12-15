# `qtimlvconverter` Element Reference

The authoritative, source-grounded reference for the GStreamer element every
QIMSDK preprocess path goes through — `qtimlvconverter`
(`/home/c_nhrist/tmp/qimsdk/gstreamer/gst-plugin-mlvconverter/mlvconverter.c`,
`.h`). The C++ `qti::MLVConverter` and Python `MLVConverter` wrappers, and the
`MLVideo*Bin` combined elements' internal `"mlpreprocess"` child, are all this
same element — nothing here is specific to one language.

There is **no plugin/module catalog for preprocess** (unlike `qtimlpostprocess`'s
`module=` catalog). This element has exactly one customization point: the
`"process"` GSignal (see "The `process` Signal" below). Do not look for or
invent a `preprocess=<name>` style property — it does not exist.

## Element identity

- Base class: `GstBaseTransform` (`GST_DEFINE_TYPE(GstMLVideoConverter,
  gst_ml_video_converter, GST_TYPE_BASE_TRANSFORM)`, mlvconverter.c:67-68).
- GAP-aware (`gst_base_transform_set_gap_aware(..., TRUE)`) — it handles
  `GST_BUFFER_FLAG_GAP` buffers itself (e.g. emits GAP output when ROI mode has
  no ROI metas).
- Registered as `"qtimlvconverter"` with `GST_RANK_NONE` (mlvconverter.c:3019-3024)
  — **it is never autoplugged**. Any pipeline (`gst-launch` string, C++/Python
  fluent construction) must name it explicitly.
- Plugin metadata: `"Machine Learning Video Converter"`, klass
  `"Filter/Video/Scaler"`, description `"Parse an video streams into a ML
  stream"`, vendor `"QTI"` (mlvconverter.c:2944-2946).

## Properties

All properties are `G_PARAM_READWRITE | G_PARAM_STATIC_STRINGS` (class_init at
mlvconverter.c:2902-2936). There is no `value-range` property on this element —
`value_range` is a model-measurement concept consumed elsewhere
(`qtimlpostprocess` / the postprocess side of this skill); don't conflate them.

| Property | Type | Default | Blurb (verbatim) |
|---|---|---|---|
| `mode` | `GstMLVideoConversionMode` enum | `image-batch-non-cumulative` | "Conversion mode" |
| `engine` | `GstVideoConverterBackend` enum | platform default (see below) | "Engine backend used for the conversion operations" |
| `image-disposition` | `GstMLVideoDisposition` enum | `top-left` | "Aspect Ratio and placement of the image inside the output tensor" |
| `subpixel-layout` | `GstMLVideoPixelLayout` enum | `regular` | "Arrangement of the image pixels insize the output tensor" (sic, verbatim typo in the plugin) |
| `mean` | array of double | `0.0` per channel | "Channels mean subtraction values for FLOAT tensors ('<R, G, B>', '<R, G, B, A>', '<G>')" |
| `sigma` | array of double | `1.0` per channel | "Channel divisor values for FLOAT tensors ('<R, G, B>', '<R, G, B, A>', '<G>')" |

### `mode` enum nicks

- `image-batch-non-cumulative` (default)
- `image-batch-cumulative`
- `roi-batch-non-cumulative`
- `roi-batch-cumulative`

ROI modes (`roi-batch-*`) reject tensors with depth — 5-D `NDHWC`/`NDCHW`
batches: `"Tensors with depth are not allowed in ROI!"` (mlvconverter.c:2403-2407).
Batch size > 1 is also not supported in ROI conversion mode.

### `engine` enum nicks

Comes from `GstVideoConverterBackend`
(`/home/c_nhrist/tmp/qimsdk/gstreamer/gst-plugin-base/gst/video/video-converter-engine.c:126-141`):
`none`, and conditionally `c2d` (Adreno C2D), `gles` (OpenGL ES), `fcv`
(FastCV), `ocv` (OpenCV) — whichever backends were compiled in on the target.
The default resolves via `gst_video_converter_default_backend()` and is
**platform-dependent — almost never `none` by default**. Setting `engine=none`
explicitly is a precondition for the `"process"` signal path (see below); do
not assume leaving `engine` unset is equivalent.

### `image-disposition` enum nicks

- `top-left` (default)
- `centre`
- `stretch` — **"DEPRECATED. Do not use!"** (mlvconverter.c:313-317); also
  emits a runtime `g_warning` (mlvconverter.c:1093). Never generate this value.
- `centre-crop`

### `subpixel-layout` enum nicks

- `regular` — "RGB, RGBA, RGBx, etc."
- `reverse` — "BGR, BGRA, BGRx, etc."

## Caps

Sink (video in), `GST_ML_VIDEO_FORMATS` (mlvconverter.c:147-148):
```
{ RGBA, BGRA, ABGR, ARGB, RGBx, BGRx, xRGB, xBGR, BGR, RGB, GRAY8, NV12, NV21, YUY2, UYVY, NV12_Q08C }
```
Plus a GBM-memory-feature variant when `gst_gbm_qcom_backend_is_supported()`.
All 10 reference apps negotiate **NV12** upstream via an explicit
`VideoFilter().format("NV12")`/capsfilter — treat NV12 as the default
assumption unless told otherwise.

Src (tensor out), mlvconverter.c:150-154:
```
neural-network/tensors, type = (string) { INT8, UINT8, INT16, UINT16, INT32, UINT32, INT64, UINT64, FLOAT16, FLOAT32 }
```

## Tensor layout auto-detection

`gst_ml_info_get_layout()` (mlvconverter.c:374-421) infers layout purely from
dimension count and relative sizes of the negotiated `neural-network/tensors`
caps — there is no explicit `layout=` property:

- 5-D → `NDHWC`, reclassified `NDCHW` if `dim[4] > 4 && dim[2] <= 4`.
- 4-D → `NHWC`, reclassified `NCHW` if `dim[3] > 4 && dim[1] <= 4`.
- 3-D → `HWC`, reclassified `CHW` if `dim[2] > 4 && dim[0] <= 4`.
- Otherwise (including width/height < 32, or a non-image tensor shape like a
  text token tensor) → `UNKNOWN`.

**`UNKNOWN` layout is only accepted if a `"process"` signal handler is already
connected** (`mlvconverter.c:2396-2401`):
```c
if (GST_ML_TENSOR_LAYOUT_IS_UNKNOWN (mlconverter->tensorlayout) &&
    !gst_ml_video_converter_is_signal_process (mlconverter)) {
  GST_ERROR_OBJECT (mlconverter, "Unknow tensor format supported only with "
      "externally connected process signal!");
  return FALSE;
}
```
This is the mechanism that makes dual/multi-tensor custom-input models (e.g.
an image+text model) possible at all — without a connected handler, caps
negotiation fails outright for any tensor shape the auto-detector can't
classify as a standard image layout.

## The `process` Signal — the only preprocess customization point

Declared and registered (mlvconverter.c:199-205, 2938-2942):
```c
enum { SIGNAL_PROCESS, LAST_SIGNAL };
...
signals[SIGNAL_PROCESS] =
    g_signal_new ("process", G_TYPE_FROM_CLASS (klass),
        G_SIGNAL_RUN_LAST | G_SIGNAL_NO_RECURSE | G_SIGNAL_NO_HOOKS,
        0, NULL, NULL, NULL, G_TYPE_BOOLEAN, 2, GST_TYPE_VIDEO_BLITS,
        GST_TYPE_ML_BUNDLE);
```
Handler signature: `gboolean handler(GstMLVideoConverter*, GstVideoBlits *blits,
GstMLBundle *bundle, gpointer user_data)`.

**Activation gate** — both conditions must hold, checked by
`gst_ml_video_converter_is_signal_process()` (mlvconverter.c:817-822):
```c
return mlconverter->backend == GST_VIDEO_CONVERTER_BACKEND_NONE &&
    g_signal_has_handler_pending (mlconverter, signals[SIGNAL_PROCESS], 0, FALSE);
```
1. `engine` property is `none`.
2. A handler is connected to `"process"`.

If either is false, the element falls through to its normal engine-backed path
(or the CPU `normalize()` fallback) and **the connected handler, if any, is
silently never invoked** — no error, no log line, just the custom logic never
running. This is the single most common way a custom-preprocess integration
silently does nothing.

**Invocation** (`gst_ml_video_converter_transform()`, mlvconverter.c:2700-2720):
```c
if (gst_ml_video_converter_is_engine_process (mlconverter)) {
  success = gst_video_converter_engine_compose (...);
} else if (gst_ml_video_converter_is_signal_process (mlconverter)) {
  GstMLBundle *bundle = gst_ml_bundle_new (mlconverter->composition.buffer, mlconverter->mlinfo);
  gst_buffer_unref (mlconverter->composition.buffer);
  g_signal_emit (mlconverter, signals[SIGNAL_PROCESS], 0,
      mlconverter->composition.blits, bundle, &success);
  gst_buffer_ref (mlconverter->composition.buffer);
  gst_ml_bundle_unref (bundle);
} else {
  success = gst_ml_video_converter_normalize (mlconverter);
}
```
The handler receives the element's internal `GstVideoBlits` (source frame(s) +
source/destination quads — one blit per batch/ROI position) and a
`GstMLBundle` wrapping the pre-allocated output tensor buffer. **The handler
must fill the output tensor in place** and return `TRUE`/`FALSE`; see
`references/preprocess/api-surface.md` for how the C++/Python SDK wrappers expose this.

**Ordering matters**: connect the handler before the pipeline negotiates caps
/ reaches PLAYING. A handler connected after negotiation may arrive too late
for the `UNKNOWN`-layout caps check above, causing a negotiation failure that
looks unrelated to the handler itself.

**Mean/sigma and the signal are mutually exclusive in effect.** Once the
`"process"` branch runs, the element never applies `mean`/`sigma` itself — the
connected handler fully owns pixel-to-tensor conversion. Setting `mean`/`sigma`
*and* connecting a handler is not an error, but the properties are simply
ignored; don't expect them to compose with custom logic.

## Normalization math (the non-custom / built-in path)

Only applies when `engine=none` and **no** `"process"` handler is connected
(`gst_ml_video_converter_normalize()`, mlvconverter.c:1584-1678) — i.e. Mode pre-B
in this skill's terms. Two-stage conversion per sample
(`gst_ml_convert_uint8_to_mltype`, mlvconverter.c:423-461):

1. The raw `uint8` pixel sample is first mapped onto the destination ML type's
   native range — e.g. `INT8`: subtract 128; `FLOAT16`/`FLOAT32`: multiply by
   `1/255`; `UINT16`: multiply by 257; etc.
2. Then `mean`/`sigma` are applied: `value = (value - mean[channel]) *
   sigma[channel]`.

`mean`/`sigma` default to `0.0`/`1.0` per channel, falling back to the default
for any channel beyond what was supplied. If either `mean` or `sigma` is set
(both non-empty) **and** an `engine` other than `none` is active,
`gst_ml_video_converter_is_engine_process()` (mlvconverter.c:784-815) routes
mean/sigma application through the hardware engine (GLES/FCV/C2D/OpenCV)
instead of this CPU loop — functionally equivalent, just a different code
path.

**Known incident** (see Issue 5 in `troubleshooting.md`, and
`../model-inspection.md`):
for a FLOAT model, `sigma` acts as a **multiplier** on a pixel already
pre-scaled to `[0,1]`, not a divisor on a raw 0-255 value — `sigma=255` on a
model whose measured `value_range` is `[0.0, 1.0]` saturates the output with
no error anywhere in the log. Derive `mean`/`sigma` from the model's measured
`value_range`, never from the property blurb's "divisor" wording.

## Channel-count → video-format mapping (reverse negotiation)

When the converter negotiates backward from tensor caps to candidate video
caps (mlvconverter.c:1738-1757): 1 channel → `GRAY8`; 3 channels → `RGB`/`RGBP`
or `BGR`/`BGRP` depending on `subpixel-layout` and packed/planar; 4 channels →
`RGBA`/`RGBx`/`ARGB`/`xRGB` or `BGRA`/`BGRx`/`ABGR`/`xBGR`.

## Memory

- Output buffers always come from a **DMA**-backed ML tensor pool
  (`gst_ml_buffer_pool_new(GST_ML_BUFFER_POOL_TYPE_DMA)`, mlvconverter.c:1871-1928),
  configured with tensor-meta, keep-mapped, and continuous options.
- `propose_allocation()` offers GBM-backed memory upstream when the negotiated
  caps carry `GST_CAPS_FEATURE_MEMORY_GBM`, otherwise DMA memory via
  `gst_qti_allocator_new(GST_FD_MEMORY_FLAG_KEEP_MAPPED)`.
- Muxed (multiview/`SEPARATED`) input buffers are unwrapped zero-copy via a
  dedicated parent-buffer-pool wrapper (`GstMLVideoConverterParentPool`,
  mlvconverter.c:76-97) rather than copied — one `GstMemory` plus a
  `GstParentBufferMeta` keeps the parent buffer alive until the child wrapper
  is released.
- A custom `"process"` handler reading the source frame still gets
  DMA/GBM-backed, possibly-strided memory — never assume `stride == width *
  bytes_per_pixel`; see `references/preprocess/conversion-recipes.md`.

## Build (for context — this skill never modifies the plugin itself)

`CMakeLists.txt`: target `gstqtimlvconverter`, built from `mlvconverter.c`
only, `-Wall -Wextra -Werror -Wno-unused-parameter`, installed to
`${GST_PLUGINS_QTI_OSS_INSTALL_LIBDIR}/gstreamer-1.0`. Required pkg-config
deps: `gstreamer-1.0`, `gstreamer-base-1.0`, `gstreamer-allocators-1.0`,
`gstreamer-video-1.0`, `gstreamer-qcom-oss-{utils,video,allocators,ml}-1.0`,
`gstreamer-qcom-gfx-1.0`.

## Unrelated mechanism — do not conflate

A separate custom `GstQuery` named `"ml-preprocess-information"`
(mlvconverter.c:2130, and mirrored in `mlaconverter.c`, `mlvdetection.c`,
`mlvpose.c`, `mlvclassification.c`, `mlpostprocess.c`) propagates
stage-id/tensor-dimension information downstream for decryption/correction
purposes. This has nothing to do with the `"process"` signal / external
preprocess callback mechanism described above — don't confuse the two when
reading plugin source or logs.
