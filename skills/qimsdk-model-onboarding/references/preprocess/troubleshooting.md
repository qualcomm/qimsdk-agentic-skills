# Troubleshooting

Symptom-first index. Each entry names the symptom, the root cause, and the
fix. Cross-referenced from `references/preprocess/api-surface.md`,
`references/preprocess/conversion-recipes.md`, and `references/preprocess/host-harness.md` — this
file is the canonical home for each numbered issue; other files point here
rather than restating the fix.

## Signal Activation

### Issue 1: Callback never fires, pipeline runs "normally"

**Symptom:** No crash, no error log, but the custom conversion visibly never
ran — output tensors look like the built-in normalize path produced them
(or the pipeline runs fine but inference quality is as if raw/default
conversion were used).

**Cause:** The `"process"` signal only fires when **both**
`engine == none` **and** a handler is connected
(`gst_ml_video_converter_is_signal_process()`,
`references/preprocess/mlvconverter-element.md`'s Activation Gate). `engine`'s default
is **platform-dependent and almost never `none`**. In C++, nothing sets this
for you — `MLVConverter::set_handler`/`MLPreprocessBase::set_handler` only
connects the signal, never touches the property
(`qimsdk-preprocess-base.cc:409-413`). On a fused bin, the property is
`preprocess-engine`, not `engine` — setting the wrong name either is rejected
outright or silently misses the right internal child.

**Fix:**
1. C++ standalone element: call `.set("engine", "none")` before (or any time
   before PLAYING, but before is simplest) `.set_handler(...)`.
2. C++ fused bin (`MLVideoTFLiteBin` etc.): call
   `.set("preprocess-engine", "none")`, not `.set("engine", "none")`.
3. Python: `MLVConverter.set_handler()` already does this for you
   (`_mlvconverter.py:183`) — if you're debugging a Python app and suspect
   this issue, confirm `set_handler()` is actually being called (not, e.g.,
   skipped by a conditional) rather than looking for a missing explicit
   `engine` set.
4. Confirm with `gst-inspect-1.0`-style property introspection or a log line
   printing the element's `engine` property value right before PLAYING.

### Issue 2: Handler connected but caps negotiation fails on an UNKNOWN-layout tensor

**Symptom:** "could not link" or a negotiation failure specifically where
`qtimlvconverter` meets the next element, for a multi-tensor or
non-image-shaped output (e.g. a CLIP-style image+text model).

**Cause:** `UNKNOWN` tensor layout (anything the 5-D/4-D/3-D auto-detector
can't classify as a standard image layout) is only accepted during caps
negotiation if a `"process"` handler is **already connected at negotiation
time** (`mlvconverter.c:2396-2401`). Connecting the handler after the
pipeline has already started negotiating (e.g. after `play()`/`PLAYING`, or
after some other element's negotiation has already propagated here) is too
late.

**Fix:** Always call `.set_handler(...)` (and, for C++, the `engine=none`/
`preprocess-engine=none` property set) immediately after constructing the
element, before linking and before the pipeline reaches PLAYING. See
`references/preprocess/mlvconverter-element.md`'s "Ordering matters" note.

### Issue 3: Fused bin throws at setup / `std::runtime_error`

**Symptom:** The app crashes immediately on construction with a
`std::runtime_error` mentioning a missing named element, before the pipeline
even starts.

**Cause:** `MLPreprocessBase`'s bin resolution requires the wrapped bin's
internal preprocessing element to be named exactly `"mlpreprocess"`
(`gst_bin_get_by_name(bin, "mlpreprocess")`,
`qimsdk-preprocess-base.cc:316-335`). This is one of the few failure modes in
this API that is loud rather than silent — treat the crash message as
accurate, not as an unrelated internal error.

**Fix:** This is a property of the specific `MLVideo*Bin` wrapper class
being used, not something the app author controls per-instance — confirm
you're using the SDK's own bin wrapper (which already names its internal
child correctly) rather than hand-assembling a bin from scratch. If
hand-assembling a bin for some other reason, name the internal converter
element `"mlpreprocess"` explicitly.

## Mean/Sigma Interaction

### Issue 4: `mean`/`sigma` set but seemingly ignored

**Symptom:** Setting `mean`/`sigma` properties has no visible effect on the
output tensor values.

**Cause:** Once a `"process"` handler is connected, the element never
applies `mean`/`sigma` itself (`mlvconverter.c:2700-2720`) — the handler
fully owns pixel-to-tensor conversion. This is not a bug; `mean`/`sigma` and
a custom handler are mutually exclusive in effect by design.

**Fix:** If you need `mean`/`sigma`-equivalent normalization alongside a
custom handler, apply it **inside the callback itself** — there is no way to
have the element apply it automatically once a handler is connected. If
`mean`/`sigma` alone is sufficient, don't connect a handler at all — that's
Mode pre-B, not Mode pre-C/pre-P (see `SKILL.md`'s Mode Selection table).

### Issue 5: `sigma` saturates a FLOAT model's output (Mode pre-B only)

**Symptom:** Every output value is pinned at the min or max of the float
tensor's range; no error anywhere in the log.

**Cause:** For a FLOAT destination type, the built-in normalize path first
maps the raw `uint8` sample onto `[0,1]` (multiply by `1/255`), **then**
applies `sigma` as a **multiplier**, not a divisor on the raw 0-255 value.
Setting `sigma=255` (reading the property blurb's "divisor" wording too
literally and trying to undo an assumed `/255`) multiplies an already-`[0,1]`
value by 255, saturating it. The `qimsdk-debug` skill documents the same bug
for the built-in path generally, as Possibility 5 of its `qtimlvconverter`
triage.

**Fix:** Derive `mean`/`sigma` from the model's **measured** `value_range`
(via `inspect_model.py`), never from the property blurb's wording in
isolation. See `references/preprocess/mlvconverter-element.md`'s Normalization Math
section for the exact two-stage formula.

## Tensor Size and Shape

### Issue 6: Byte-size check passes but the write loop overflows (or under-fills)

**Symptom:** A validation check like `if (tensor.size < needed)` passes, but
the callback either crashes writing past the buffer or leaves part of it
unwritten/garbage.

**Cause:** `MLTensor.size` (C++) is a **byte** count, not an element count.
For an `int8`/`uint8` tensor these coincide (`h * w * channels` bytes =
`h * w * channels` elements), which is why this bug hides in an int8-only
test and only appears once a float32 model is onboarded — see
`references/preprocess/conversion-recipes.md` pattern 2. Forgetting `* sizeof(float)`
(or the dtype's actual width) in the `needed` computation passes validation
on a tensor 4x (float32) or 2x (int16/float16) too small.

**Fix:** Always multiply the element count by the destination dtype's
`sizeof(...)` when computing a byte budget in C++. On the Python side,
`ndarray.nbytes` already accounts for dtype width correctly — this specific
mistake is C++-only, because Python's `output.get_tensor(i)` returns an
already-typed NumPy view where shape-based indexing is in elements, not raw
bytes, by construction.

### Issue 7: In-place validation rejects a `true` return

**Symptom:** The callback returns `true`/`True`, appears to run without
throwing, but the pipeline still reports a processing failure at this
element.

**Cause:** The SDK calls `validate_inplace_mlframe_output()`
(`qimsdk-preprocess-base.cc:180-210`) after the callback returns, checking
tensor count, size, **and pointer identity**. Reassigning
`output.tensors[i].data = my_own_buffer` instead of writing through the
existing pointer (e.g. `memcpy`, `static_cast<T*>(tensor.data)[j] = ...`)
fails the pointer-identity check and silently flips a `true` return into a
`false` at the signal-call site. This has no equivalent on the Python side —
`output.get_tensor(i)` returns a NumPy view onto the real buffer, so writing
into it (`t[:] = ...`) can't accidentally repoint anything; only an explicit
`output.get_tensor(i) = new_array`-style rebind (which Python doesn't even
allow syntactically on an indexing expression) could analogously break it.

**Fix:** In C++, never assign to `tensor.data`. Always write bytes through
the pointer that's already there. If you need a staging buffer for
intermediate computation, compute into a local `std::vector`/array first,
then copy the final bytes into `tensor.data` as the last step.

## Exception/Error Handling Asymmetry

### Issue 8: C++ callback exception produces a generic failure with no message

**Symptom:** The callback throws (e.g. an unchecked `std::out_of_range` from
a bad index), and the only visible symptom is the same generic "processing
failed" the pipeline reports for any `return false`.

**Cause:** `on_process_tensors_preprocess`'s `catch (...) { return FALSE; }`
(`qimsdk-preprocess-base.cc:242-244`) swallows every exception type and
returns `FALSE` with no `GST_ERROR` log line. A thrown exception and an
explicit `return false` are indistinguishable at the GStreamer level.

**Fix:** Wrap risky conversion math in your own `try`/`catch` inside the
callback body, and log (via whatever logging the app already uses) before
returning `false`, so the real cause is visible instead of swallowed.

### Issue 9: Python callback exception crashes the GLib main loop (not a bug — expected)

**Symptom:** An exception inside a Python preprocess callback surfaces as a
full Python traceback, potentially aborting the app, instead of a clean
pipeline-level "processing failed".

**Cause:** Unlike C++, `_wrap_handler`'s inner function has **no**
try/except around the `handler(...)` call itself — only a `finally:
unmap()` (`_mlvconverter.py:162-166`). This is the opposite asymmetry from
Issue 8: Python does not swallow exceptions.

**Fix:** This is expected behavior, not a bug to work around in the SDK —
but if a clean `False` return (rather than a crash) is desired for a
specific, anticipated failure mode (e.g. an occasionally-malformed frame),
wrap that specific risky operation in your own `try`/`except` inside the
callback and return `False` explicitly.

## Non-Existent API

### Issue 10: `AttributeError` / `NameError` on `add_buffer_probe` or `ProbeHandle`

**Symptom:** A generated or copied Python app fails with an error naming
`add_buffer_probe` or `ProbeHandle`.

**Cause:** This method/class **does not exist anywhere in the `qimsdk`
Python package** — confirmed by a direct, full read of `_element.py` (the
`Element`/`Port` classes have no such method). The
`qimsdk_ref_external_preprocess_postprocess_clip_vqa.py` reference app calls
`q1.output().add_buffer_probe(...)`; this call is itself broken/hallucinated
in that reference app, not a real, differently-named API this skill failed
to document.

**Fix:** Do not generate a call to this method. If frame-skip/probe
functionality is genuinely needed, this skill does not have a verified
pattern for it in the current SDK snapshot — treat it as a No-Guess Rules
case (`references/preprocess/generation-rules.md`): ask the user, or check whether a
newer SDK revision adds a real probe API, rather than copying the broken
reference-app call.

## Color/Conversion Correctness

### Issue 11: Converted image has subtly wrong colors (not garbage, just off)

**Symptom:** The conversion runs, produces a plausible-looking image/tensor,
but inference accuracy is degraded, or a visual dump of the tensor looks
slightly tinted/off compared to the source frame.

**Cause:** Most likely a swapped coefficient between the BT.601 and BT.709
matrices (easy to transpose when copying — see
`references/preprocess/conversion-recipes.md`'s Color Matrix Choice section), or using
the wrong matrix for the model's own training-time assumption. A second
common cause: the odd-width UV-clamp (`std::min(uv_x + 1, src_w - 1)`) was
dropped, which only manifests on odd-width sources and otherwise looks fine.

**Fix:** Re-check which matrix the model's own reference preprocessing
actually used (don't assume BT.601 by default); diff the coefficients
against `references/preprocess/conversion-recipes.md`'s two matrix blocks line by line.
