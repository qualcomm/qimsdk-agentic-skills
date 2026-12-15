# Model Input Normalization

Verbatim extract from the `qimsdk-model-onboarding` skill, kept here so this skill does not depend on files in another skill. That skill remains the source of truth for measuring a model's real input signature and generating preprocess code; where this text names a script or reference, it means that skill's copy, which is not bundled here.

## Deriving `mean`/`sigma` from the model's measured `value_range`


A FLOAT (unquantized) model needs its input pixels rescaled from camera/decoder
range into whatever range it was trained on — `metadata.json`'s `value_range`
(e.g. `[0.0, 1.0]`, `[-1.0, 1.0]`) is that target range, and it is also recorded
in the model's own reference implementation (e.g. an AI Hub `model.py`
`forward()` docstring) and in a real reference-inference dump's output stats
(sane, sparse scores vs. everything saturated at an activation's max — see
`scripts/dump_reference_output.py` in the `qimsdk-model-onboarding` skill). Cross-check all three before trusting a
single source; a wrong `value_range` is a silent-corruption bug, not a crash.

**`gst-inspect-1.0 qtimlvconverter`'s own property documentation is misleading
and has caused a real incident.** It describes `mean` as "channel mean
subtraction" and `sigma` as "channel **divisor**" — i.e. the standard
`(pixel - mean) / sigma` idiom, which would make `sigma=255` the obvious choice
to normalize raw 0-255 pixels into `[0.0, 1.0]`. **This is wrong for this
element.** Device-measured behavior (confirmed via host CPU reference inference
on the actual exported model, and via a GPU-vs-CPU `qtimltflite` delegate
isolation test that reproduced the same corruption on both delegates, ruling out
the delegate as the cause): `qtimlvconverter` already delivers pixels
pre-scaled to FLOAT32 `[0.0, 1.0]` internally (its GLES texture pipeline
normalizes 8-bit samples to `[0,1]` floats) **before** `mean`/`sigma` is
applied, and `sigma` acts as a **multiplier** on that already-`[0,1]` value,
not a divisor on a raw 0-255 value.

Consequence: setting `sigma=255` on a model whose `value_range` is `[0.0, 1.0]`
takes the already-correct `[0,1]` pixel and multiplies it back up to roughly
`[0, 255]`. This doesn't error or crash — it silently saturates the model's
output activations (e.g. a detection score head pinned at `1.0` for hundreds of
anchors every frame), which under sustained GPU load can cascade into buffer-pool
staleness (byte-identical tensors served frame after frame). All of these look
like separate bugs (NaN warm-up, saturated garbage, frozen output) but can be
one root cause: wrong `sigma`.

**Correct values, derived from the measured `value_range`, not assumed:**

| Measured `value_range` | `mean`/`sigma` | Why |
|---|---|---|
| `[0.0, 1.0]` (most AI Hub float exports) | **Leave both properties unset** | `qtimlvconverter` already delivers pixels in this range; `mean=[0,0,0]`/`sigma=[1,1,1]` would be a pure no-op arithmetically identical to leaving the properties unset, so there is nothing to add — don't write them into the pipeline just to "be explicit" |
| `[-1.0, 1.0]` | `mean=[0.5,0.5,0.5]`, `sigma=[0.5,0.5,0.5]` | `(x - 0.5) * (1/0.5)` maps `[0,1] -> [-1,1]`; verify empirically, don't assume |
| ImageNet-normalized (per-channel mean/std) | `mean`=per-channel means, `sigma`=per-channel `1/std` | Still multiplicative on a `[0,1]` input, not divisive on `[0,255]` |

Never trust a derived value without verifying it: compare the on-device
postprocess callback's raw tensor stats (min/max/mean of scores, or whatever the
model's output represents) against a host CPU reference-inference run of the
same exported model on the same input. A healthy, sparse distribution that
matches the reference confirms the setting; scores pinned at an activation's
max, or widespread NaN, means preprocessing is still wrong. See
`references/troubleshooting.md` in the `qimsdk-model-onboarding` skill for the matching triage entry.

This is a correctness bug, not a decode-math bug — it belongs to the *input*
side of the pipeline and is independent of whatever postprocess module/callback
this skill generates for the *output* side. It still falls under this skill's
"measure before you generate" invariant: `qtimlvconverter`'s `mean`/`sigma` are
pipeline-construction parameters, so the app-builder skill writing them into a
generated pipeline (`qimsdk-python-app-builder`, `qimsdk-cpp-app-builder`, or
`qimsdk-gstreamer-app-builder`) must get them from this derivation, not from the
property doc's "divisor" description or a generic "divide by 255" habit.
