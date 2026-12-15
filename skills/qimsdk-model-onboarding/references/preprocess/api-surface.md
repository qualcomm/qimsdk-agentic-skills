# Callback API Surface — C++ and Python

The C++ and Python SDK wrappers around `qtimlvconverter`'s `"process"` signal
(see `references/preprocess/mlvconverter-element.md`). Unlike postprocess, there is only
**one callback shape per language** — no kind dispatch, no annotation-based
signal selection. Facts here are grounded directly in
`/home/c_nhrist/tmp/qimsdk/cpp/include/qti/qimsdk-{preprocess-base,ml-types,mlvconverter}.h`,
`qimsdk-preprocess-base.cc`, and
`/home/c_nhrist/tmp/qimsdk/python/qimsdk/_mlvconverter.py`.

## Mode pre-C — C++

### Types (`qti/qimsdk-ml-types.h`)

```cpp
enum class MLTensorType { Unknown, Int8, UInt8, Int16, UInt16, Int32, UInt32,
                           Int64, UInt64, Float16, Float32 };

struct MLTensor {
  MLTensorType type = MLTensorType::Unknown;
  std::vector<uint32_t> dimensions;
  void* data = nullptr;
  size_t size = 0;             // BYTE count, not element count
};

struct MLFrame { std::vector<MLTensor> tensors; };

struct MLVideoPoint { double x = 0.0; double y = 0.0; };
struct MLVideoQuadrilateral { MLVideoPoint a, b, c, d; };
struct MLVideoRectangle { int x = 0, y = 0, w = 0, h = 0; };

struct MLVideoPlane { const void* data = nullptr; int stride = 0; uint32_t height = 0; };
struct MLVideoImage {
  uint32_t width = 0, height = 0;
  std::string format;                 // e.g. "NV12"
  std::vector<MLVideoPlane> planes;
};

struct MLVideoBlit {
  uint32_t mask = 0;
  MLVideoQuadrilateral source;        // source quad, in source pixel coords
  MLVideoRectangle destination;       // placement rect inside the output tensor
  uint8_t alpha = 0;
  int rotate = 0;
  MLVideoImage image;                 // the mapped source frame for this blit
};

struct MLVideoBlits { std::vector<MLVideoBlit> entries; };
```

`MLTensor`/`MLFrame` here are the **preprocess** types — distinct from the
postprocess module API's tensor struct even though the name overlaps; this
one has no `qscale`/`qoffset`/`name` fields (`../custom-postprocess-handoff.md`
documents the postprocess-side struct separately — don't mix the two up when
generating code, they are not interchangeable even though both are called
`MLTensor`/`MLFrame`).

### Callback typedef (`qimsdk-preprocess-base.h`)

```cpp
using TensorsPreprocessCallback =
    std::function<bool(const MLVideoBlits& blits, MLFrame& output)>;
```

One shape, always. There is no detection/pose/segmentation variant on the
preprocess side — the model's *output* kind is irrelevant here; this callback
only ever produces input tensors.

### Registration

```cpp
qti::MLVConverter preprocessing("preprocessing");
preprocessing.set("engine", "none");      // REQUIRED — C++ does NOT set this for you
preprocessing.set_handler(
    [](const qti::MLVideoBlits& blits, qti::MLFrame& output) -> bool {
      ...
    });
```

`MLVConverter::set_handler` forwards to `MLPreprocessBase::set_handler`
(`qimsdk-preprocess-base.cc:409-413`), which only connects the `"process"`
signal — it never touches the `engine` property. **The C++ wrapper requires
the caller to set `engine="none"` explicitly before (or after, but before
PLAYING) calling `set_handler`.** Omitting this compiles and runs with no
error; the handler is simply never invoked (element falls through to its
normal engine-backed path) — see `references/preprocess/troubleshooting.md` Issue 1.

For a fused ML-bin (`MLVideoTFLiteBin`, etc.), the same call resolves to the
bin's internal child named `"mlpreprocess"`
(`qimsdk-preprocess-base.cc:316-335`, `Impl` constructor): if the wrapped
element's factory is `qtimlvconverter` itself, that element is used directly;
otherwise (any other factory, e.g. a bin), it does `gst_bin_get_by_name(bin,
"mlpreprocess")` and throws `std::runtime_error` if no such named child
exists. **If a bin's internal converter isn't named exactly `"mlpreprocess"`,
registration throws at setup, not silently — this is one of the few failure
modes in this API that *is* loud.**

On the bin itself, the gating property is exposed under a **prefixed** name,
not the bare `engine` of the underlying `qtimlvconverter` — confirmed from
`qimsdk_ref_external_preprocess_detection_mlbin_yolov8/main.cc`:

```cpp
qti::MLVideoTFLiteBin mlbin("mlbin");
mlbin.set("preprocess-engine", "none");   // NOT "engine" — the bin prefixes it
mlbin.set_preprocess_handler(
    [](const qti::MLVideoBlits& blits, qti::MLFrame& output) -> bool { ... });
```

The bin forwards `preprocess-engine` to its internal `mlpreprocess` child's
`engine` property. Setting `engine=none` directly on the bin (instead of
`preprocess-engine=none`) is a no-op — GObject will reject an unknown
property name outright (or, if the bin happens to also define an unrelated
`engine` property for another internal child, silently set the wrong thing).
Always use the `preprocess-` prefix on bin wrappers; use the bare property
name only when talking to a standalone `MLVConverter`.

### In-place output contract

`output.tensors` arrives **pre-populated** with one `MLTensor` per output
tensor, already pointing at the live GstMLFrame block
(`build_mlframe()`/`on_process_tensors_preprocess`,
`qimsdk-preprocess-base.cc:59-85, 214-245`): `tensor.data` already equals the
destination buffer's address, `tensor.size` is already its real byte count.
**The callback's only job is to write bytes through the existing
`tensor.data` pointer** — reading `dimensions`/`type` to know the shape,
`size` to know the byte budget, and writing in place via `static_cast<T*>`.

After the callback returns `true`, the SDK calls
`validate_inplace_mlframe_output()` (`qimsdk-preprocess-base.cc:180-210`),
which rejects the result if:
- `output.tensors.size()` != the element's actual tensor count,
- any `tensor.size` no longer matches the destination block's real size,
- any `tensor.data` no longer equals the destination block's real address
  (i.e. the callback reassigned the pointer instead of writing through it).

Any of these turns a `true` return into a `false` at the signal-call site —
**reassigning `output.tensors[i].data = my_buffer` instead of `memcpy`-ing
into the existing pointer is a real, easy-to-write bug** that looks like a
return-value mismatch rather than a pointer-identity check.

- `return false` on a genuine validation failure (wrong tensor count, wrong
  dtype, empty planes, zero-size output, etc.).
- `return true` once a confirmed conversion has filled every tensor it owns.
- If the callback throws, `on_process_tensors_preprocess`'s `catch (...)`
  swallows the exception and returns `FALSE` (`qimsdk-preprocess-base.cc:242-244`)
  — no exception ever reaches `main()`, no `GST_ERROR` log line is emitted
  from this path either. A thrown exception and a validation `return false`
  are **indistinguishable from the GStreamer-level symptom** (the pipeline
  just reports a processing failure); if debugging, add your own `try/catch`
  with logging inside the callback body rather than trusting the SDK to
  surface the exception's message.

### Multi-tensor models (e.g. CLIP image+text)

`output.tensors` has one entry per model input tensor, in the model's own
enumeration order — **not guaranteed to be image-first**. Reference apps
detect which index is which by shape (4-D NHWC → image tensor, 3-D/2-D →
text/token tensor) on first invocation and cache the mapping, since the
model's tensor order is fixed for the pipeline's lifetime but not
otherwise documented anywhere the callback can read at call time.

## Mode pre-P — Python

### Required import block (when working with the result side)

The preprocess path itself needs only the pure `qimsdk` package —
`MLVConverter`, `Pipeline`, `Element`, `VideoFilter`. The `GstQtiML` typelib
import block from `../custom-postprocess-handoff.md` is only needed
if the app *also* has a custom postprocess callback (`MLPostprocess`) in the
same pipeline; the preprocess callback's `output` object is handed to you
already wrapped — you never construct a `GstQtiML` type yourself to use it.

### Registration

```python
from qimsdk import MLVConverter

preprocessing = (
    MLVConverter("preprocessing")
    .set_handler(preprocess_callback)
)
```

`MLVConverter.set_handler()` (`_mlvconverter.py:170-194`) calls
`self.set(engine="none")` **itself**, before connecting the `"process"`
signal (line 183). This is the one asymmetry with C++: **Python's
`set_handler` sets `engine=none` automatically; C++'s does not.** An explicit
`.set("engine", "none")` before `.set_handler(...)` in Python is harmless
(idempotent) but never required — don't teach it as required for Python, and
never omit it for C++.

Same named-child resolution rule applies for fused bins
(`mlbin.set_preprocess_handler(callback)` on `MLVideoTFLiteBin`, etc.) — the
internal element must be named `"mlpreprocess"`.

### Callback signature

```python
def preprocess_callback(blits: list[MLVideoBlit], output) -> bool:
    ...
```

Always exactly `(blits, output) -> bool`. No kind dispatch, no decorator, no
annotation — `MLVConverter` always connects the same `"process"` signal
regardless of what `output` ends up containing.

### `MLVideoBlit` (`_mlvconverter.py:12-100`)

Read-only Python wrapper per blit entry:

| Member | Returns |
|---|---|
| `.destination` | `GstVideo.VideoRectangle` — `.x`, `.y`, `.w`, `.h` placement in the output tensor |
| `.alpha` | `int`, 0-255 |
| `.info` | `GstVideo.VideoInfo` — `.width`, `.height`, `.stride[i]`, `.offset[i]`, `.finfo.n_planes`; `None` if the blit carries no buffer |
| `.planes()` | `List[memoryview]`, one per video plane, sliced by `info.offset[i]`/`info.stride[i]`; empty list if no buffer/info. **Lazily maps the buffer on first call and caches the mapping** — do not call `.planes()` more than once expecting separate maps, and do not hold the returned memoryviews past the callback's return |
| `.unmap()` | Releases the mapping; the SDK's internal wrapper (`_on_process`'s `finally` block, `_mlvconverter.py:164-166`) already calls this on every blit after your callback returns — you do not need to call it yourself unless you mapped something extra |

`.planes()`'s height formula (`_mlvconverter.py:86`): plane 0 uses `info.height`,
every other plane (chroma) uses `(info.height + 1) // 2` — i.e. it assumes
4:2:0 subsampling (NV12/NV21/I420-family). This is correct for the NV12
assumption throughout this skill but would be wrong if a caps negotiation
ever produced a 4:2:2/4:4:4 format here; check `info.finfo` if supporting
anything beyond NV12/NV21.

### `output` object

**Not a plain Python object** — it comes from `outmlsample.get_frame(WRITE)`
on the `GstQtiML` typelib (`_mlvconverter.py:156-157`), the same runtime
dependency as the postprocess "Tensors" kind
(`../custom-postprocess-handoff.md`). Confirmed members used across
every Python reference app:

| Member | Returns |
|---|---|
| `.info.n_tensors` | `int` — number of output tensors |
| `.info.n_dimensions[i]` | `int` — rank of tensor `i`, used to disambiguate multi-tensor models by shape |
| `.get_tensor(i)` | a **writable NumPy array view, zero-copy, already shaped and dtyped** to the tensor's real dimensions/type — this is the in-place output buffer; write into it (`tensor[...] = ...`, `np.copyto`, in-place `np.subtract`/`np.multiply`, etc.), never reassign `output.get_tensor(i)`'s return value to a new array and expect it to propagate |

Because the app never imports `GstQtiML` directly for the preprocess path
(the typelib object is handed in already resolved), you do not need the
`gi.require_version("GstQtiML", "1.0")` block unless the same file also
registers a `MLPostprocess` "Tensors"-kind callback.

### Return value rules

- `True` only once every tensor the callback owns has been fully written.
- `False` for a genuine validation failure (wrong tensor count/shape/dtype,
  missing planes, etc.) — never a bare `return` (defaults to `None`, which
  `bool(handler(...))` at `_mlvconverter.py:163` coerces to `False`, so it
  happens to work, but write it explicitly).
- An exception raised inside the callback propagates up through
  `_wrap_handler`'s inner function with **no try/except** around the
  `handler(...)` call itself (only the `finally: unmap()` wraps it,
  `_mlvconverter.py:162-166`) — so in Python, unlike C++, an exception is
  **not swallowed silently**; it surfaces as a Python traceback from the
  GLib main loop. Still wrap risky conversion math in your own `try/except`
  if you want a clean `False` return instead of a crash.

## Side-by-side summary

| | C++ | Python |
|---|---|---|
| Callback type | `TensorsPreprocessCallback` = `std::function<bool(const MLVideoBlits&, MLFrame&)>` | `(blits: list[MLVideoBlit], output) -> bool` |
| `engine=none` | caller must set explicitly | set automatically by `set_handler()` |
| Source frame access | `MLVideoBlit.image.planes[i].data` (`const void*`) + `.stride` | `MLVideoBlit.planes()` → `List[memoryview]`, + `.info.stride[i]` |
| Output tensor access | `MLFrame.tensors[i]` pre-populated, write through `.data` | `output.get_tensor(i)` → writable NumPy view |
| Output validation | `validate_inplace_mlframe_output()` checks size+pointer identity | implicit — writing into the NumPy view *is* writing into the buffer; no separate validation step observed |
| Exception in callback | swallowed, signal handler returns `FALSE`, no log | propagates as a Python traceback |
| Bin's internal element name | must be `"mlpreprocess"` (throws at setup if absent) | same requirement, same name |
| Tensor size units | `MLTensor.size` = **bytes** | `ndarray.nbytes` = bytes, but `tensor.shape`/indexing is already in **elements** — less error-prone than C++ here |

See `references/preprocess/conversion-recipes.md` for the actual NV12→tensor math built
on top of this API, and `references/preprocess/troubleshooting.md` for the failure
modes implied by the asymmetries above.
