# Host Harness and Verification

Exercise a custom preprocess callback (Mode pre-C/pre-P) or a built-in-properties
decision (Mode pre-B) on the workstation before trusting it on device. Unlike
the postprocess side's Mode M (see `../host-harness.md`), there is no `.so` to `dlopen` here — a
preprocess callback is a signal handler linked directly into the app binary
(C++) or a plain Python function (Python), so "the harness" is the actual
app/pipeline construction code, run against a synthetic buffer first and a
real frame second. There is no separate verifier script to invoke; these are
the commands and checks to run by hand (or script ad hoc) for a given
artifact.

## Verification Tiers

Always state which tier you reached. Never imply a higher one.

| Tier | Proves | Requires |
|---|---|---|
| 1 — Compiles / imports | C++: builds `-Wall -Wextra -Werror` clean, links against `qti::MLVConverter`. Python: module imports, no syntax/API-misuse errors (e.g. no `add_buffer_probe` call — see `references/preprocess/troubleshooting.md` Issue 6) | A host compiler (C++) or the `qimsdk` Python package installed |
| 2 — Runs on a synthetic NV12 buffer | The callback is actually invoked (confirms `engine=none`/signal-connection sequencing is correct — see Issue 1), survives a minimal shaped input, returns `True`/`true`, and the output tensor's byte pattern matches a hand-computed expectation for at least one pixel | A minimal pipeline (`videotestsrc` → `capsfilter(NV12)` → `qtimlvconverter` with the callback wired) |
| 3 — Real frame | The callback produces a visually/numerically plausible tensor from a real camera frame or decoded video file, not just a synthetic pattern | Tier 2 pipeline + a real NV12 source (`filesrc`+`decodebin`, or a camera element) |
| 4 — Matches reference conversion | The conversion is actually correct, not merely plausible | Tier 3 + an independent reference conversion (NumPy/PIL computed outside the pipeline) run on the *same* source frame, compared tensor-to-tensor |

Tier 2 catches the majority of real defects for this domain: `engine` left
at its platform default (handler silently never fires — Issue 1), wrong
tensor count/shape assumptions, an off-by-one in stride-aware indexing, a
letterbox fill value that doesn't match the quantization zero-point. Reaching
tier 2 is cheap (one `videotestsrc` pipeline, no camera or real model needed)
and should always be reached before claiming the callback works.

## Tier 1 — Compiles / Imports

**C++**: build the adapter folder's `preprocess.cpp`/`.hpp` against the real
QIMSDK headers, exactly as `qimsdk-cpp-app-builder` would in the final app:
```bash
g++ -std=c++17 -Wall -Wextra -Werror -c preprocess.cpp \
    $(pkg-config --cflags qimsdk) -o preprocess.o
```
A clean compile here does not prove the callback is ever called — only that
its signature matches `TensorsPreprocessCallback` and the type usage
(`MLVideoBlits`, `MLFrame`, `MLTensor`) is valid.

**Python**: import the module standalone and confirm the function signature:
```bash
python3 -c "import preprocess; import inspect; \
  print(inspect.signature(preprocess.preprocess_callback))"
```
Expect exactly `(blits, output) -> bool`. If the module also imports
`GstQtiML` at module scope for an unrelated reason, confirm that import
succeeds in the actual deployment environment, not just the dev host — the
typelib may be camera/target-specific.

## Tier 2 — Synthetic NV12 Buffer

Wire the callback into the smallest possible real pipeline so the signal
activation gate (`engine=none` **and** a connected handler — see
`references/preprocess/mlvconverter-element.md`'s Activation Gate) is genuinely
exercised, not assumed:

```python
# Python — minimal tier-2 harness
from qimsdk import Pipeline, VideoFilter, MLVConverter

def preprocess_callback(blits, output):
    print(f"called: {len(blits)} blits, {output.info.n_tensors} tensor(s)")
    t = output.get_tensor(0)
    t[:] = 0            # trivial fill, just to prove write-through works
    return True

p = Pipeline("tier2")
src = p.add("videotestsrc", pattern="smpte", num_buffers=1)
flt = VideoFilter().format("NV12").width(640).height(480)
conv = MLVConverter("preprocessing").set_handler(preprocess_callback)
src.output().link(flt).link(conv.input())
p.run()
```
```cpp
// C++ — equivalent minimal tier-2 harness
qti::Pipeline p("tier2");
auto src = p.add("videotestsrc", {{"pattern", "smpte"}, {"num-buffers", 1}});
qti::MLVConverter preprocessing("preprocessing");
preprocessing.set("engine", "none");
preprocessing.set_handler([](const qti::MLVideoBlits& blits, qti::MLFrame& output) {
  std::cerr << "called: " << blits.entries.size() << " blits\n";
  std::memset(output.tensors[0].data, 0, output.tensors[0].size);
  return true;
});
// ... link src -> capsfilter(NV12) -> preprocessing, p.run() ...
```

If the `print`/`std::cerr` line never appears, the callback is not being
invoked — go straight to `references/preprocess/troubleshooting.md` Issue 1 (`engine`
not `none`) or Issue 2 (handler connected after negotiation) rather than
debugging the conversion math, since the math never ran at all.

Once invocation is confirmed, replace the trivial fill with the real
conversion and check the output tensor's actual values against a hand
computation for a few known pixels of the `smpte` test pattern (whose colors
are well-known reference values) — this is what makes tier 2 a correctness
check, not just an invocation check.

## Tier 3 — Real Frame

Swap `videotestsrc` for a real decoded file or camera source and re-run the
same pipeline, inspecting the output tensor's statistics (min/max/mean per
channel) for plausibility — e.g. an int8 NHWC tensor from a normally-lit
scene should not be pinned at `-128` (all-black/padding) or saturated at
`127` across the whole frame; either strongly suggests a zero-point or scale
error rather than real image content.

## Tier 4 — Reference Comparison

Capture the exact same source frame's raw NV12 bytes (dump them from the
pipeline, or use a frame already available as a file), then convert it twice:
once through the callback itself (by calling the conversion function
directly, outside the pipeline, with the dumped bytes) and once via an
independent reference conversion (plain NumPy/PIL, using the same color
matrix/normalization documented in `references/preprocess/conversion-recipes.md`).
Diff the two output tensors element-wise; they should match exactly (integer
tensors) or within float rounding tolerance (float tensors). A mismatch here,
after tier 2/3 already passed, usually points at a stride or odd-width
chroma-clamp bug that a hand-checked single pixel in tier 2 happened not to
exercise — see `references/preprocess/conversion-recipes.md`'s stride-aware indexing
section.

## Mode pre-B Verification

There is no callback to run — verification is: build the same minimal
pipeline with only the property values set (`mean`/`sigma`/`image-disposition`/
`subpixel-layout`, `engine` left at platform default, **no** `"process"`
handler connected), run it on a real frame, and inspect the output tensor's
statistics the same way as tier 3 above. Tier 4 for Mode pre-B means comparing
against the model's own documented preprocessing (same approach, no custom
code to diff against).

## On-Device Verification

After host tiers pass, the same pipeline construction code runs unchanged on
target (no separate cross-compile step exists for a callback the way there is
for a Mode M `.so` — the callback is part of the app binary itself, built by
`qimsdk-deploy`/the app builder's normal build path). Confirm on device with:
```bash
GST_DEBUG=qtimlvconverter:4 gst-launch-1.0 ...   # or run the built app directly
```
A `qtimlvconverter` debug log showing `"Unknow tensor format supported only
with externally connected process signal!"` means the handler was not
connected before negotiation reached this element — the same Issue 1/2
root causes as host tier 2, just surfacing on-device instead. See
`references/preprocess/troubleshooting.md`.
