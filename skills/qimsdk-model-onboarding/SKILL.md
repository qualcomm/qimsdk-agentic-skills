---
name: qimsdk-model-onboarding
description: "Onboard any AI model into IMSDK autonomously, on both sides of the model: custom INPUT preprocessing (qtimlvconverter) and OUTPUT post-processing (qtimlpostprocess). Use when a model needs a preprocess and/or post-process implementation: given a model already on local disk, load it with the QAIRT SDK / TFLite / ONNX runtime to read its real input and output signature (names, shapes, dtypes, quantization). Postprocess side: map the outputs to an IMSDK post-process type, then generate a native qtimlpostprocess C++ module (.so), a custom C++ postprocess callback, or a custom Python postprocess callback. Preprocess side: decide whether qtimlvconverter's built-in mean/sigma/image-disposition properties cover the input (manifest, no code) or a custom 'process' signal callback is needed, then generate a C++ or Python preprocess callback. By default a bare 'onboard <model>' request covers both sides. Triggers: 'onboard <model> to IMSDK', 'add postprocess for <model>', 'add custom preprocessing for <model>', 'write a postprocess module', 'write a preprocess callback', 'qtimlvconverter process signal', 'convert NV12 to tensors for <model>', 'what are this model's inputs/outputs', 'decode this model's tensors', 'my model has no postprocess module', 'my model needs non-standard preprocessing'."
---

# IMSDK Model Onboarding Skill

> ## 🚨 READ THIS ENTIRE FILE BEFORE TAKING ANY ACTION
>
> This skill writes code on both sides of a neural network. Postprocess code
> decodes raw output tensors: inventing a decode layout produces a pipeline
> that runs, shows nothing, and looks like a hardware bug. Preprocess code
> converts raw camera pixels into the exact byte layout the input tensor
> expects: inventing a color matrix, normalization constant, or quantization
> offset produces a pipeline that runs, shows degraded results, and looks like
> a model-accuracy problem. The whole point of this skill is to **measure the
> model's real input and output signature first** and only then generate code.

## Purpose

Take a model already on local disk to "IMSDK feeds it correctly and renders its
results", autonomously:

1. **Identify** the model and its task family at the local path given. If no
   local artifact exists yet, ask the user for a path — acquisition is not
   this skill's job.
2. **Inspect** it once — load with the real runtime (QAIRT / TFLite / ONNX) and
   read actual **input and output** tensor names, shapes, dtypes, and
   quantization params into a single `model-io.json`. Both sides consume it.
3. **Preprocess side** — decide whether `qtimlvconverter`'s built-in
   `mean`/`sigma`/`image-disposition`/`subpixel-layout` properties already
   cover the measured input (Mode pre-B, no code), or a custom `"process"`
   signal callback is required (Mode pre-C/pre-P); generate the matching
   artifact.
4. **Postprocess side** — classify the output signature into one of the eight
   IMSDK post-process types, check `references/module-catalog.md` and
   `references/implementations/` for reuse or a grounded prior implementation,
   then generate a reuse manifest or build a module/callback (Mode M/C/P).
5. **Verify** each side — build it, run it against synthetic then real data,
   prove sane results, and report the tier reached **per side**.

## Scope: Sides and Mode Names

By default ("onboard `<model>`") this skill covers **both sides**: Steps 1–2
run once, then the preprocess and postprocess tracks each run their own
decision, generation and verification. A request that names only one side
("add postprocess for X", "custom preprocess for X") runs Steps 1–2 and that
side's track only — do not generate the other side unprompted.

| Side | Modes | Detail lives in |
|---|---|---|
| Postprocess (output) | **M** native module, **C** C++ callback, **P** Python callback — written `Mode M` / `Mode C` / `Mode P` | `references/*.md` (this level) |
| Preprocess (input) | **pre-B** built-in properties, **pre-C** C++ callback, **pre-P** Python callback | `references/preprocess/` |

The preprocess modes are always written with the `pre-` prefix so they are
never confused with postprocess Mode C/P. Inside `references/preprocess/`,
"Mode pre-B/pre-C/pre-P" is used throughout.

This skill consumes a model already at a known local path
(acquiring it is the user's responsibility), does not convert or quantize
models, and does not build application pipelines — it hands off to sibling
skills for that.

## ✋ Pre-Flight Self-Check (MANDATORY GATE — answer all before writing any code)

Gates 1–5 apply to the **postprocess** track; gates pre-1–pre-5 apply to the **preprocess** track. A full onboarding answers both sets. Gate 1 and pre-1 are the same measurement (`inspect_model.py` reports inputs and outputs together).

| # | Must answer | How |
|---|---|---|
| 1 | Do I have the model's **measured** output signature? | `scripts/inspect_model.py` output. Never a guess from the model's name, never a shape recalled from a paper. |
| 2 | Did I check whether a built-in module already covers it — and if so, am I generating the reuse manifest instead of building? | `references/module-catalog.md`'s Reuse Decision Procedure. A covering match means **generate the `qimsdk-model-adapter-<model>/` manifest artifact** (`references/artifact-contract.md`) — build a new module/callback only when no match exists, or the user explicitly asked for a new build despite the match. |
| 3 | If this isn't a clean catalog reuse, did I check `references/implementations/` for a grounded prior implementation — and classify the result as exact / similar / no match / uncertain? | `references/implementations/README.md`'s Match Procedure. A similar match must be built as an adaptation of that implementation's actual code, not a from-scratch rewrite; an uncertain match must be asked about or rejected, never guessed into either direction. |
| 4 | Do I know the target mode (M / C / P)? | Ask if the user did not say. See Mode Selection below. |
| 5 | Do I know where the decode math comes from? | `references/decode-recipes.md` for a known family, a matching entry in `references/implementations/` (exact or similar match), the user, or the model's own reference implementation. If none of those, **you may not invent it** — ask the user for the missing fact; if it still cannot be confirmed, **reject the build** and say exactly what is missing instead of delivering a non-functional artifact. |
| pre-1 | Do I have the model's **measured** input signature? | `scripts/inspect_model.py` output. Never a guess from the model's name or a shape recalled from a paper. |
| pre-2 | Have I checked whether the built-in properties alone cover it, before reaching for a callback? | `references/preprocess/mlvconverter-element.md`'s Properties/Normalization Math sections. Mode pre-B needs no code — don't write a callback the model doesn't need. |
| pre-3 | Do I know the target mode (pre-B / pre-C / pre-P)? | Ask if the user did not say and the measured signature doesn't make it obvious. See Preprocess Mode Selection below. |
| pre-4 | Do I know where every conversion constant comes from (color matrix, mean/std, letterbox fill, quantization offset)? | A named pattern in `references/preprocess/conversion-recipes.md`, the model's own reference implementation, or the user. If none of those, **you may not invent it** — ask; if it still cannot be confirmed, **reject the build** and say exactly what is missing. |
| pre-5 | If writing a callback, do I know the exact in-place output contract? | `references/preprocess/api-surface.md` — write through the existing tensor pointer/view, never reassign it; the SDK validates pointer identity (C++) after the callback returns. |

> Gate 1 is the one that gets skipped and the one that causes every "pipeline runs,
> overlay is empty" report. A model named `yolov8_something.tflite` can have a
> 3-tensor split output, a 1-tensor `[1, 84, 8400]` block, or a transposed
> `[1, 8400, 84]` block. These need different code. Measure, don't assume.
>
> Gate pre-1 is the preprocess equivalent: a model's input tensor can be int8
> NHWC with a 128 zero-point, float32 [0,1], or grayscale-only — these need
> entirely different callback bodies. Gate pre-2 is skipped in the other
> direction: writing a whole custom callback for a model fully expressible as
> `mean`/`sigma`/`image-disposition` is unnecessary code to maintain and
> forfeits hardware-accelerated conversion (GLES/FCV/C2D/OpenCV).

## Mode Selection — Postprocess

Ask which artifact the user wants unless the request already says. The three modes
produce different deliverables from the same investigation.

| Mode | Deliverable | Use when | Runs where |
|---|---|---|---|
| **M** — Native module | `libml-postprocess-<name>.so` implementing `IModule`, loaded by `qtimlpostprocess module=<name>` | The model should be reusable by any IMSDK app, `gst-launch` included. The production path. | On device, inside the GStreamer plugin |
| **C** — C++ callback | `qti::MLPostprocess` / ML-bin `set_handler` lambda for a C++ app | Decode logic belongs to one C++ app, or the user is already building with `qimsdk-cpp-app-builder` | In the app process |
| **P** — Python callback | `MLPostprocess(...).set_handler(cb)` callback for a Python app | Rapid iteration, or the user is already building with `qimsdk-python-app-builder` | In the app process |

Mode M is the default when the user says "post-process module", "postprocess
module for IMSDK", or names `qtimlpostprocess`. Modes C and P are for "custom
postprocess" in an app. When the user is ambiguous but is clearly building an app,
propose the app's language mode and say why.

Naming a mode, or otherwise asking outright to build/generate a module or
callback, counts as the explicit request that overrides Step 4's reuse-first
default — but the catalog check and the reported match still happen first; only
the decision to proceed past a match changes.

Deliverables can be combined — a Mode M module plus a Mode P callback that mirrors
it is a legitimate request. Do not generate extra modes unprompted.

## Mode Selection — Preprocess

There is no "Mode M" analog on the input side — `qtimlvconverter` has no
plugin/module catalog to reuse from (see
`references/preprocess/mlvconverter-element.md`'s opening note). The real
decision is binary (custom code needed or not), split by language once it is:

| Mode | Deliverable | Use when | Runs where |
|---|---|---|---|
| **pre-B** — Built-in properties | `qimsdk-model-preprocess-adapter-<model>/` manifest (no code) | The input is a standard image tensor (NHWC/NCHW/HWC/CHW, uint8/float/int8 with a uniform per-channel mean/scale) that `mean`/`sigma`/`image-disposition`/`subpixel-layout` alone can express | Inside `qtimlvconverter` itself, optionally hardware-accelerated |
| **pre-C** — C++ callback | `qimsdk-cpp-preprocess-adapter-<model>/` callback for a C++ app | Non-uniform conversion (multi-tensor, non-standard color matrix, custom letterbox fill, token/text input) with `qimsdk-cpp-app-builder` | In the app process, via the `"process"` signal |
| **pre-P** — Python callback | `qimsdk-python-preprocess-adapter-<model>/` callback for a Python app | Same triggers as pre-C, with `qimsdk-python-app-builder` | In the app process, via the `"process"` signal |

Mode pre-B is the default whenever the measured signature is a single standard
image tensor and the only needed transform is a per-channel affine map —
always check it before proposing a callback. Naming a mode, or asking outright
to build a callback, overrides that default, but the pre-B feasibility check
and its reported verdict still happen first.

## Workflow

Run these in order. Steps 1–2 are shared by both sides. Steps 3–6 are the
**postprocess track**; the **preprocess track** (Steps P1–P4) follows them. In
a full onboarding run both tracks; for a one-side request run only that one.

### Step 1 — Identify

Resolve the model's task family and confirm it is at a known local path. If the
user gave a name, URL, Hugging Face id, or AI Hub id instead of a local file,
ask them to download it and supply the local path — this skill does not fetch
models itself and never searches the filesystem for one.

Record the local path and, if the user supplied one, the model's
provenance (source URL, version, SHA-256) — the artifact's README needs it, and a re-fetch of a
different version silently changes the output signature.

### Step 2 — Inspect the real input and output signature (shared)

Load `references/model-inspection.md`. Run:

```bash
python3 scripts/inspect_model.py <model_path> --json model-io.json
```

This handles `.tflite`, `.onnx`, `.dlc`, and QNN context `.bin`, and prints plus
persists every input/output tensor's name, shape, dtype, and quantization scale /
zero-point. Treat its output as the single source of truth for the rest of the
task — the preprocess track reads the input tensors from it, the postprocess
track the output tensors. Run it once per model, not once per side. If the tool cannot read the format on this host (for example a `.dlc` with no
QAIRT SDK installed), say so explicitly and fall back per that reference — do not
proceed on assumed shapes.

### Step 3 — Classify the output signature (postprocess)

Load `references/signature-taxonomy.md`. Run:

```bash
python3 scripts/classify_signature.py model-io.json
```

This maps the measured signature to a candidate IMSDK post-process `type`, a
candidate built-in module, and a confidence. It is an advisor, not an oracle:
confirm its verdict against the taxonomy tables and the model's documented task
before acting. Two models with identical shapes can need different decode math
(box format `xywh` vs `xyxy`, absolute vs normalized coordinates) — the tensor
signature cannot distinguish these, so this must come from `decode-recipes.md`,
the model's reference implementation, or the user.

### Step 4 — Check the built-in module catalog (postprocess) and the implementation library, and decide whether to build at all

Load `references/module-catalog.md` and run its Reuse Decision Procedure: check
the candidate against the shipped modules' declared `Caps()` **and** whether its
decode semantics match the model family (same box convention, score activation,
class-index base, NMS expectation).

**Reuse first.** If a built-in module's caps accept the measured signature and its
decode semantics match, that module is the answer — no build, no cross-compile, no
deployment. Generate the reuse manifest artifact (`qimsdk-model-adapter-<model>/` —
`adapter-manifest.json`, `model-io.json`, `README.md`, per
`references/artifact-contract.md`'s Existing Module Reuse section) recording the
matching `module=<name>` and how to invoke it via `qtimlpostprocess`, then **stop
here**; do not proceed to Step 5.

If the catalog check is not a clean exact match (shapes partially overlap, or
semantics are uncertain), do not jump straight to "no module exists." Load
`references/implementations/README.md` and check the model's classified category
directory (`references/implementations/<category>/IMPLEMENTATIONS.md`) using its
Match Procedure — this is the retrieval-grounding check, finer-grained than the
catalog's binary reuse/no-reuse verdict:

| Outcome | What it means here |
|---|---|
| **Exact match** | Resolves to the same outcome as the catalog check above — generate the reuse manifest, stop. |
| **Similar match** | Proceed to Step 5, but build the artifact as a documented adaptation of that implementation's actual code — change only the specific facts that differ (box convention, activation, NMS, class count, etc.), and name every change in the artifact's README, citing the source implementation file. This is still a build, not a reuse, but it is grounded, not invented. |
| **No match** | Proceed to Step 5 and generate new, per `references/module-contract.md` / `references/module-templates.md` / `references/decode-recipes.md`. State explicitly that no implementation in the library covers this signature. |
| **Uncertain match** | Do not guess either direction. Ask the user a targeted question about the specific missing fact, or reject the generation request and say exactly what is missing — the same No-Guessing invariant that governs decode math applies here. |

Build a new module or callback (as opposed to stopping at a reuse manifest) only
when either holds:
- No built-in module's caps/semantics cover the measured signature — see
  `references/module-catalog.md`'s "When a New Module Is Justified" — and the
  implementation-library check above resolved to similar match or no match.
- The user explicitly asked to build a new one anyway (a named mode M/C/P, or an
  explicit "build it from scratch" / "don't use the existing module" request)
  despite the match. State the match and that generation is proceeding past it
  because it was explicitly requested.

State in the response which existing modules **and** which implementation-library
entries were checked, and on what grounds each was accepted, rejected, or
overridden by an explicit request. "No module exists" without that check is the
failure mode this catalog and this library both exist to prevent.

### Step 5 — Generate (postprocess)

| Mode | Load |
|---|---|
| M | `references/module-contract.md`, `references/module-templates.md`, `references/decode-recipes.md`, `references/implementations/` (if Step 4 found a similar match), `references/artifact-contract.md` |
| C | `references/custom-postprocess-handoff.md` (C++ section), `references/decode-recipes.md`, `references/implementations/` (if Step 4 found a similar match), `references/artifact-contract.md` |
| P | `references/custom-postprocess-handoff.md` (Python section), `references/decode-recipes.md`, `references/implementations/` (if Step 4 found a similar match), `references/artifact-contract.md` |

Modes C and P each produce their own standalone adapter folder first —
`qimsdk-cpp-adapter-<model>/` or `qimsdk-python-adapter-<model>/`, per
`references/artifact-contract.md` — containing the callback source,
`model-io.json`, and `README.md`. Hand that folder to `qimsdk-cpp-app-builder` /
`qimsdk-python-app-builder` for integration into the app rather than
reimplementing their app conventions here — this skill owns the callback body
and its adapter package, they own the app.

### Step 6 — Verify (postprocess)

Load `references/host-harness.md`. Verification is graded; do the strongest tier
available and **state which tier you reached**:

| Tier | What it proves | How |
|---|---|---|
| 1 — Compiles | Syntax, interface conformance, caps parse | `scripts/verify_module.sh` (Mode M); compiler / `python3 -m py_compile` (C / P) |
| 2 — Runs on synthetic tensors | No crash, no bad indexing, caps negotiation | Host harness with zero/random tensors |
| 3 — Runs on real tensors | Decode math produces plausible results | Host harness fed a real tensor dump from `scripts/dump_reference_output.py` |
| 4 — Matches reference | Decode math is correct | Compare tier-3 results against the model's reference implementation output |

Never report a tier you did not run. "It compiles" is a real result; claiming it
detects objects when you only compiled is not. If a tier is impossible on this host
(no cross-compiler, no device), say which tier was blocked and why.

Tiers 1–4 above are all **host validation**. Report it separately from **device
validation**: unless `qimsdk-deploy` Mode M has returned `module_registered: true`
for this artifact, state device validation as **pending** in both the response and
the artifact's README — never let a passing host tier imply the device step also
passed.

## Preprocess Track (input side)

Runs after Steps 1–2. Uses the input tensors in `model-io.json`. Load
`references/preprocess/generation-rules.md` for any generation or edit.

### Step P1 — Decide Mode pre-B vs custom (pre-C/pre-P)

Load `references/preprocess/mlvconverter-element.md`'s Properties section.
Check whether the measured input signature is:
- a single tensor,
- with a standard image layout (the auto-detector in
  `mlvconverter-element.md`'s Tensor Layout Auto-Detection section classifies
  it as `NHWC`/`NCHW`/`HWC`/`CHW`, not `UNKNOWN`),
- and a uniform per-channel affine transform (one `mean`/`sigma` pair per
  channel, derived from the model's measured `value_range`) is sufficient.

If all three hold, this is Mode pre-B — generate the manifest, no callback. If
the model has multiple input tensors, an `UNKNOWN`-layout tensor (which
*requires* a connected handler just to negotiate caps at all), or a conversion
that isn't a uniform per-channel affine map, this is Mode pre-C/pre-P — ask
which language if the user hasn't said and it isn't obvious from an existing
app. State the verdict and the reason in the response.

### Step P2 — Generate

| Mode | Load |
|---|---|
| pre-B | `references/preprocess/mlvconverter-element.md` (Properties + Normalization Math), `references/preprocess/artifact-contract.md` |
| pre-C | `references/preprocess/api-surface.md` (Mode pre-C section), `conversion-recipes.md`, `references/preprocess/implementations/cpp/` (full verbatim source for the matched pattern), `generation-rules.md`, `artifact-contract.md` |
| pre-P | `references/preprocess/api-surface.md` (Mode pre-P section), `conversion-recipes.md`, `references/preprocess/implementations/python/`, `generation-rules.md`, `artifact-contract.md` |

Modes pre-C and pre-P each produce their own standalone adapter folder first —
`qimsdk-cpp-preprocess-adapter-<model>/` or
`qimsdk-python-preprocess-adapter-<model>/`, per
`references/preprocess/artifact-contract.md` — containing the callback source,
`model-io.json`, and `README.md`. Hand that folder to `qimsdk-cpp-app-builder` /
`qimsdk-python-app-builder` for integration; this skill owns the callback body
and its adapter package, they own the app.

### Step P3 — Verify

Load `references/preprocess/host-harness.md`. Do the strongest tier available
and **state which tier you reached** (never one you did not run):

| Tier | What it proves |
|---|---|
| 1 — Compiles / imports | Interface conformance, no non-existent API calls |
| 2 — Runs on a synthetic NV12 buffer | The callback actually fires (proves `engine`/signal sequencing is correct); output tensor matches a hand-computed expectation |
| 3 — Real frame | Plausible output statistics from real content |
| 4 — Matches reference conversion | The conversion is actually correct, not merely plausible |

A preprocess callback has no separate cross-compile/deploy step the way Mode M
does — it is part of the app binary, built by the app builder's normal path and
deployed via `qimsdk-deploy`'s ordinary app flow. Only pre-B (a property-only
manifest) has nothing to compile or deploy at all.

### Step P4 — Full onboarding wrap-up

When both tracks ran, load `references/full-onboarding.md`: generate both
artifact folders from the same `model-io.json`, and report host-validation tier
per side plus device-validation status separately.

## Preprocess Guardrails

- **The `"process"` signal is the only customization point.** There is no
  `preprocess=<name>` property or module catalog — never invent one.
- **`engine=none` is required and language-asymmetric.** C++ requires an
  explicit `.set("engine", "none")` (bare on a standalone element,
  `preprocess-engine` on a fused bin); Python's `set_handler()` sets it for
  you at both levels. Getting this wrong is the single most common "callback
  silently never fires" bug — `references/preprocess/troubleshooting.md` Issue 1.
- **Write in place, never reassign the output pointer/view.** C++ validates
  pointer identity after the callback returns —
  `references/preprocess/api-surface.md`, `troubleshooting.md` Issue 7.
- **`mean`/`sigma` and a connected handler don't compose.** Once a handler is
  connected the element never applies them — `troubleshooting.md` Issue 4.
- **Never generate a call to `add_buffer_probe`/`ProbeHandle`.** Confirmed not
  to exist anywhere in the `qimsdk` Python package — `troubleshooting.md` Issue 10.
- **Never invent a color matrix or normalization constant.** BT.601 vs BT.709,
  and any mean/std beyond what `conversion-recipes.md` names, must come from the
  model's own reference preprocessing or the user.
- **Mode pre-B before pre-C/pre-P.** Don't generate unnecessary custom code.
- Generate preprocess artifact folders with the
  `qimsdk-model-preprocess-adapter-` (pre-B), `qimsdk-cpp-preprocess-adapter-`
  (pre-C) or `qimsdk-python-preprocess-adapter-` (pre-P) prefix; every one gets
  a `README.md` with the measured input signature, the property/conversion
  assumptions and their sources, and the verification tier reached.

## Non-Negotiable Invariants

The invariants below govern the postprocess track and the shared steps; the preprocess track's own guardrails are in "Preprocess Guardrails" above. "Measure before you generate", "never invent", "no guessing", "report the tier reached", "fixed-path input only", "ask before auto-installing" and "virtualenv via the install scripts" apply to **both** sides.

- **Measure before you generate.** Every shape, dtype, tensor index, and
  quantization constant in generated code must trace to `inspect_model.py` output
  or an explicit user statement.
- **Never invent decode math.** No box layouts, anchor tables, strides, keypoint
  orders, mask layouts, label orders, normalization constants, or NMS thresholds
  from memory. Known families are in `references/decode-recipes.md`; anything else
  comes from the user or the model's reference implementation, or becomes a
  documented TODO.
- **Reuse first — build only when needed or explicitly asked.** Check
  `references/module-catalog.md`'s Reuse Decision Procedure. If a built-in
  module's caps and decode semantics cover the measured signature, generate the
  reuse manifest artifact (`qimsdk-model-adapter-<model>/`, recording
  `module=<name>`) instead of generating a module or callback. Build a new
  module or callback only when no built-in module covers the signature, or the
  user explicitly asked for a new build despite an existing match.
- **Ground every build in the implementation library before writing from
  scratch.** Check `references/implementations/` (`README.md`'s Match
  Procedure) for every build that isn't a clean catalog reuse. A similar match
  means adapting that implementation's actual code and naming every change in
  the artifact's README, not re-deriving the decode independently; an uncertain
  match means asking the user or rejecting, never guessing a verdict in either
  direction. Add a genuinely new, verified implementation back into this
  library so the next model in the same family does not repeat the
  investigation.
- **Relative coordinates.** Detection boxes and keypoints must be emitted in the
  0.0–1.0 relative coordinate system, transformed out of the ROI via the
  `input-tensor-region` / `input-tensor-dimensions` `mlparams`. This is the single
  most common correctness bug — see `references/module-contract.md`.
- **`Caps()` format follows runtime-delivered dtype, never on-disk dtype.** For a
  model in the standard `qtimlelement`/`qtimltflite` flow, quantized (w8a8)
  outputs are **always** dequantized to FLOAT32 by that upstream element before a
  postprocess module ever runs, regardless of what `inspect_model.py` measures on
  disk (`uint8`). Declaring `"UINT8"` in `Caps()` on the strength of the on-disk
  measurement alone negotiates a buffer sized for the wrong element size and
  **crashes the device inside the upstream inference element**, not just
  misdecodes — a real incident this skill hit and fixed. Default to `"FLOAT32"`;
  verify against `dump_reference_output.py`'s `<outdir>_float32/` sibling dump,
  not the primary dump, for any quantized model. See `references/module-contract.md`
  and `references/troubleshooting.md` Issue 15.
- **No guessing — reject or ask.** When decode math is unavailable, do not
  generate a stub artifact and present it as finished. Ask the user a targeted
  question for the specific missing fact (box convention, keypoint order, label
  set, normalization constant, …) — everything that does not depend on the
  answer (fetch, inspect, classify, catalog check, build scaffolding) still
  happens first. If the user cannot supply it and no recipe or reference
  implementation covers it either, **reject the generation request**: say
  exactly what fact is missing and where it would have to come from, instead of
  delivering a compiling but non-functional artifact.
- **Report the verification tier reached**, never a higher one. Report host and
  device validation separately — device validation is **pending** until
  `qimsdk-deploy` Mode M confirms `module_registered: true`.
- **Do not invent** IMSDK plugin names, properties, module names, `Caps()` fields,
  callback signatures, or qimsdk APIs. Facts live in this skill's references and
  the sibling skills' catalogs.
- **Fixed-path, already-acquired input only.** This skill consumes a model at a
  known local path; it never searches the filesystem (`find` / `-r` over `/`,
  `$HOME`, or a source tree) to locate a model or an SDK, and it does not fetch
  models itself.
- **Ask before auto-installing.** If a required tool or package is missing,
  ask the user whether to run the matching `scripts/install_*.sh` now, or
  whether they'd rather run it themselves — don't install silently and don't
  just stop.
- **Virtualenv for every package install, via the install scripts.** Any
  package this skill needs — `ai-edge-litert`, `onnxruntime`, Pillow, or a
  QAIRT/SNPE SDK's own Python dependencies — installs into a dedicated
  virtual environment for the onboarding work, never the system or global
  Python. Use `scripts/install_tflite_tools.sh` /
  `scripts/install_onnx_tools.sh` / `scripts/install_dump_tools.sh` /
  `scripts/install_qairt_sdk.sh` / `scripts/install_all.sh` rather than a
  one-off `pip install`, so setup is reproducible outside this session.
- **Get SNPE/QAIRT tooling working, don't just report it missing.** For a `.dlc` or
  QNN context `.bin`, locate the SDK per `references/model-inspection.md`
  (`scripts/install_qairt_sdk.sh` automates the lookup) and make
  `snpe-dlc-info` actually runnable — installing its own missing dependencies into
  the same virtualenv — before falling back to a sibling asset or a
  declared-not-measured signature. QAIRT only comes from Qualcomm's public
  developer download page (free Qualcomm ID signup — never an internal/gated
  tool such as QPM); the script detects an existing install or guides
  acquiring one from there rather than fabricating a direct download link.
  Only fall back once the SDK truly cannot be located or made to work.
- Generate artifact folders with the `imsdk-postproc-` prefix (Mode M), the
  `qimsdk-cpp-adapter-` prefix (Mode C), the `qimsdk-python-adapter-` prefix
  (Mode P), or the `qimsdk-model-adapter-` prefix (reuse) — see
  `references/artifact-contract.md`.
- Every generated artifact gets a `README.md` documenting the measured signature,
  the decode assumptions, the host verification tier, the device validation
  status (`pending` / `verified` / `not-applicable`), and how to
  build/install/run.

## Reference Routing

| Task | Load these references |
|---|---|
| Any postprocess generation or edit | `references/generation-rules.md` |
| Any preprocess generation or edit | `references/preprocess/generation-rules.md` |
| Both sides in one run | `references/full-onboarding.md` |
| `qtimlvconverter` properties, signal contract, caps/layout auto-detection | `references/preprocess/mlvconverter-element.md` |
| Preprocess C++/Python callback type contracts, registration, in-place validation | `references/preprocess/api-surface.md` |
| NV12→tensor conversion math for a known pattern | `references/preprocess/conversion-recipes.md` |
| Full verbatim reference source for a conversion pattern | `references/preprocess/implementations/` (`IMPLEMENTATIONS.md` + `cpp/*.cc` + `python/*.py`) |
| Preprocess deliverables, README template | `references/preprocess/artifact-contract.md` |
| Preprocess build/test on host | `references/preprocess/host-harness.md` |
| Preprocess something failed | `references/preprocess/troubleshooting.md` |
| Reading I/O, quantization, QAIRT/TFLite/ONNX tooling | `references/model-inspection.md` |
| Signature → type/module mapping | `references/signature-taxonomy.md` |
| Reuse check, built-in module facts | `references/module-catalog.md` |
| Retrieval grounding — proven implementations by category, exact/similar/no-match/uncertain procedure | `references/implementations/README.md` |
| Mode M: `IModule`, `Caps()`, build, install, naming | `references/module-contract.md` |
| Mode M: per-type code skeletons | `references/module-templates.md` |
| Decode math for known model families | `references/decode-recipes.md` |
| Modes C and P: callback APIs and app handoff | `references/custom-postprocess-handoff.md` |
| Build and test on host without a device | `references/host-harness.md` |
| Cross-compile the module for aarch64 and install it | `qimsdk-deploy` Mode M (sibling skill) |
| Deliverables, README template | `references/artifact-contract.md` |
| Something failed | `references/troubleshooting.md` |

## Common Load Sets

- **"What are this model's outputs?"** — `model-inspection.md`, `signature-taxonomy.md`. No generation.
- **"Do I need a new module for X?"** — `model-inspection.md`, `signature-taxonomy.md`, `module-catalog.md`, `implementations/README.md`.
- **Mode M module** — `generation-rules.md`, `module-contract.md`, `module-templates.md`, `decode-recipes.md`, `implementations/README.md`, `host-harness.md`, `artifact-contract.md`.
- **Mode C / P callback** — `generation-rules.md`, `custom-postprocess-handoff.md`, `decode-recipes.md`, `implementations/README.md`, `artifact-contract.md`.
- **Mode pre-B manifest** — `preprocess/mlvconverter-element.md`, `preprocess/generation-rules.md`, `preprocess/artifact-contract.md`.
- **Mode pre-C / pre-P callback** — `preprocess/api-surface.md`, `preprocess/conversion-recipes.md`, `preprocess/implementations/`, `preprocess/generation-rules.md`, `preprocess/artifact-contract.md`, `preprocess/host-harness.md`.
- **"What does this model's input need?" / "Will the built-in properties cover this?"** — `preprocess/mlvconverter-element.md`, `preprocess/generation-rules.md`. No generation, or ends at a pre-B manifest.
- **Full onboarding from a bare model name** — `full-onboarding.md` plus all of the above, in workflow order.

## Scripts

| Script | Purpose |
|---|---|
| `scripts/inspect_model.py` | Read real I/O signature from `.tflite` / `.onnx` / `.dlc` / `.bin` → `model-io.json` |
| `scripts/classify_signature.py` | Map a measured signature to a candidate IMSDK type + built-in module |
| `scripts/dump_reference_output.py` | Run reference inference, save input/output tensors as `.npy` + `.raw` for harness replay |
| `scripts/harness/` | Standalone host harness: `dlopen` a module, feed tensors, print decoded results |
| `scripts/verify_module.sh` | Build a Mode M module and run the harness smoke test |
| `scripts/install_tflite_tools.sh` | Install `ai-edge-litert` (the `.tflite` reader) into a dedicated venv |
| `scripts/install_onnx_tools.sh` | Install `onnxruntime` + `onnx` (the `.onnx` reader) into a dedicated venv |
| `scripts/install_dump_tools.sh` | Install `Pillow`, for `dump_reference_output.py`'s real-image loading |
| `scripts/install_qairt_sdk.sh` | Detect an existing QAIRT/SNPE SDK, or guide acquiring one from Qualcomm's public developer page; set up its Python deps |
| `scripts/install_all.sh` | Run all of the above |

Run scripts from the skill directory. They degrade gracefully when an optional
runtime is missing and report what they could not read rather than guessing.

## Sibling Skill Handoff

| Need | Skill |
|---|---|
| Build the app that uses the pre/postprocess callback (C++) | `qimsdk-cpp-app-builder` |
| Build the app that uses the pre/postprocess callback (Python) | `qimsdk-python-app-builder` |
| Build a `gst-launch` pipeline or C sample app using `module=` | `qimsdk-gstreamer-app-builder` |
| **Cross-compile a Mode M module to an aarch64 `.so`, install it, and prove it registered** | **`qimsdk-deploy` Mode M** |
| Cross-compile, push, and run an **app** on a QLI device | `qimsdk-deploy` |
| Diagnose runtime failures from GStreamer logs | `qimsdk-debug` (see `qtimlvpostprocess-cot.md` for postprocess, `qtimlvconverter-cot.md` for the preprocess `"process"` signal never firing) |
| Convert or quantize the model itself | Out of scope — this skill consumes an already-deployable model |

Mode M's build **and** install are one skill, `qimsdk-deploy` Mode M — a single command that
cross-compiles, gates, installs and verifies. There is no separate post-process build skill
and no separate post-process deploy skill.

### Mode M does not end at Step 6 — hand off to deploy

A Mode M artifact verified by `scripts/verify_module.sh` is an **x86-64 host build**. It
proves the decode math and it is *not deployable*. A Mode M request is finished only after
the remaining link in the chain:

```bash
# aarch64 cross-compile + gates, install on the device, prove registration
python3 <qimsdk-deploy>/references/preflight_check.py --mode M --artifact-path <artifact_dir>
python3 <qimsdk-deploy>/references/deploy_mode_m.py   --artifact-path <artifact_dir>
```

Mode M gates on target architecture, library filename identity, an unmangled `NewModule`
export, and glibc/libstdc++ symbol versions. It then installs the library into the module
directory it reads off the device's own plugin, pushes the model and labels, and confirms the
module appears in `gst-inspect-1.0 qtimlpostprocess`'s `module=` enum — which is the real
definition of done, since a successful copy proves nothing about whether the plugin accepted
the library. The verdict is `module_registered: true` in its `result.json`; nothing else
counts. Until that verdict is obtained, state device validation as **pending** in the
artifact's README (and `adapter-manifest.json`, for a reuse artifact) — never upgrade it on
the strength of a host tier alone.

If there is no device to hand, `<qimsdk-deploy>/references/workspace_setup_m.py <artifact_dir>`
runs the cross-compile and the four gates on their own — but that is a build, not a deploy,
and must be reported as such.

Do not hand-roll a cross toolchain here, do not `scp` to the device by hand, and do not
stop at the host build while calling the module done. Report the tier reached and the stage
reached, separately and accurately.

Installing the `.so` on a device is owned by `qimsdk-deploy` Mode M, which refuses to
overwrite a module that ships in the OS image without `--force` and treats the
`gst-inspect-1.0` enum as the only proof of success. Report the built `.so` path *and* the
registration result.

When dispatching a sub-agent to a sibling skill, read that skill's `SKILL.md`
first and instruct the sub-agent to read it too. A sub-agent inherits none of this
context, and a prompt written from a half-remembered summary sends it down paths
this skill explicitly forbids.
