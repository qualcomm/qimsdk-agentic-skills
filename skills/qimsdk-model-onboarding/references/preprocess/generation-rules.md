# Generation Rules

Common rules for every artifact this skill produces, in any mode. Mirrors
the postprocess `../generation-rules.md`'s structure; adapted
for the preprocess side, which has no module catalog and only three possible
outcomes (Mode pre-B / pre-C / pre-P — see `SKILL.md`'s Mode Selection table).

## Evidence Discipline

Every concrete value in generated code must have a traceable source. Before
you write a number, matrix, or tensor index, know which of these it came from:

| Source | Trust | Example |
|---|---|---|
| `inspect_model.py` output for this exact file | Authoritative | input tensor shape, dtype, qscale, qoffset |
| `references/preprocess/mlvconverter-element.md` | Authoritative for the element's own behavior | property defaults, signal gate, layout auto-detection |
| `references/preprocess/api-surface.md` | Authoritative for callback contracts | type shapes, registration sequencing, validation rules |
| `references/preprocess/conversion-recipes.md` | Authoritative for the 4 patterns it documents | int8 zero-point rebase, BT.601 matrix |
| The user's own statement in the prompt | Authoritative | "the model expects BT.709, confirmed against the training repo" |
| The model's own reference implementation/export script | Authoritative | the exact mean/std or color matrix used at training time |
| Model name, paper, or your recollection | **Not a source** | "CLIP always uses these constants" (true for *the* CLIP checkpoint shipped as a reference app; not transferable to an unnamed different model) |

If a value has no source in the top six rows, it is a TODO, not a value.

## No-Guess Rules

When conversion information is missing — which color matrix, which mean/std,
whether resize is nearest-neighbor or bilinear, which tensor index is which in
a multi-tensor model — do not generate a stub callback and present it as
finished. Ask the user a targeted question for the specific missing fact,
after doing everything that does not depend on the answer (measure the real
input/output signature via `inspect_model.py`, decide Mode pre-B vs pre-C vs pre-P from
what's measurable, scaffold the artifact folder, wire the build). See
"Clarification Rules" below.

If the user cannot supply the missing fact and no recipe or reference
implementation covers it either, **reject the generation request**: say
exactly which fact is missing, where it would have to come from (a recipe in
`conversion-recipes.md`, the model's own reference implementation, or the
user), and stop. A callback that compiles and returns `true` while writing
wrong or made-up pixel math is strictly worse than one that honestly returns
`false` — the former produces silently-wrong inference, indistinguishable at
the GStreamer level from a correct conversion, and only shows up as degraded
accuracy far downstream.

Return `false`/`False` from the callback only from a real validation branch —
wrong tensor count, shape mismatch against the measured signature, a null
plane — never as a stand-in for "conversion math not yet confirmed." An
unconfirmed callback should not exist yet; it should be a rejected generation
request instead (see above), not a `return false` shipped as if it were a
real validation check.

Placeholder names used while scaffolding (before a confirm-or-reject decision)
use angle brackets: `<MODEL_PATH>`, `<MEAN_VALUES>`, `<COLOR_MATRIX>`. Never
invent a plausible-looking numeric constant to fill a placeholder — angle
brackets stay until a real source (see Evidence Discipline) supplies the
value.

## Clarification Rules

Ask a targeted question — do not guess — when the missing information changes
the generated callback body:

- Which Mode (B / C / P) when the request does not imply one, or when the
  measured signature could plausibly be satisfied by the built-in
  `mean`/`sigma`/`image-disposition` properties alone (see Mode pre-B's
  qualifying condition in `SKILL.md`) but the user asked for "custom
  preprocessing" by name — confirm whether Mode pre-B genuinely isn't sufficient
  before writing a callback nobody needed.
- Which YUV→RGB matrix (BT.601 vs BT.709, limited vs full range) when the
  model's own reference preprocessing isn't available to check — never assume
  BT.601 by default for a model you haven't confirmed against; say so and ask,
  or flag the assumption explicitly if the user accepts a default.
- Mean/std normalization constants for any model other than the ones named in
  `conversion-recipes.md` (CLIP's constants are CLIP-specific, not generic).
- Resize kernel (nearest-neighbor vs bilinear) when accuracy sensitivity to
  this choice isn't already established by a matching recipe.
- Which tensor index is which, for a multi-tensor model whose shapes don't
  disambiguate by rank the way CLIP's image(4-D)/text(3-D) split does.

Do not ask about things you can measure. Run `inspect_model.py` (shared with the postprocess
side — see `SKILL.md`'s Workflow) instead of
asking the user for input tensor shapes, dtypes, or quantization scale/offset.

Do everything that does not depend on the answer before asking: measure the
signature, decide what Mode-level facts are already settled, scaffold the
artifact folder, wire the build — then ask the one question that unblocks the
conversion math itself.

Letterbox/crop/stretch disposition and RGB-vs-BGR channel order are **not** on
this list — see "Defaults — do not block on these" below. Generation must
never stop or ask for either; apply the stated default and flag the
assumption in the generated report/README instead.

## Defaults — do not block on these

Two facts get a standing default instead of a clarification question or a
rejected generation request. Both defaults are evidence-backed (see Evidence
Discipline), not invention — apply them, note the assumption in the
generation report (and README, for Mode pre-P/pre-B artifacts), and move on. Treat
deviating from either as the rare case that needs its own confirmation, not
the default you reach for first.

- **Channel order: always RGB.** Every pattern in `conversion-recipes.md`
  converts YUV to RGB as its universal, implicit convention — none produces
  BGR. Default every new callback to RGB output. Only deviate when the
  model's own reference implementation/export script, or the user's own
  statement, explicitly says BGR (or another non-RGB order) — that is the
  must-confirm exception, not the default assumption. This default does not
  change the YUV→RGB *matrix* choice (BT.601 vs BT.709, limited vs full
  range), which keeps its own separate default below — channel order and
  color matrix are independent facts.
- **Resize/letterbox disposition: always letterbox (aspect-ratio-preserving
  resize + pad) when the model's own reference preprocessing doesn't state
  one and the user hasn't either.** Letterbox is the safe default because it
  never distorts object aspect ratio the way stretch does and never discards
  content the way crop does — the two properties that matter most for
  detection/pose/classification accuracy. Pad fill value follows the tensor's
  own dtype/quantization rules already documented per-pattern in
  `conversion-recipes.md` (e.g. the int8 zero-point rebase value for
  quantized tensors, `0.0` for float tensors) — do not invent a different
  fill value. Only deviate from letterbox when the user explicitly asks for
  crop or stretch, or the model's own reference implementation specifies one
  of those instead.

Where the "Color matrix choice: BT.601 vs BT.709" default already documented
in `conversion-recipes.md` works the same way — state the default, flag the
assumption, never block — these two defaults follow the identical pattern:
default confidently, document the assumption, keep the generation moving.

## Scope Rules

- Match the requested scope. A request for one model's preprocess callback
  produces one callback/adapter, not a callback plus a full app plus a
  postprocess module — route those to `qimsdk-cpp-app-builder`/
  `qimsdk-python-app-builder`/the postprocess side of this skill respectively
  (see `SKILL.md`'s Sibling Skill Handoff).
- Do not add ROI batching, multi-stream daisy-chaining, or frame-skip/probe
  logic unless the user asked or the model's structure requires it. In
  particular, never generate a call to `add_buffer_probe`/`ProbeHandle` on the
  Python side — this method does not exist anywhere in the `qimsdk` package
  (confirmed by direct read of `_element.py`); one reference app calls it and
  is wrong. See `references/preprocess/troubleshooting.md` Issue 6.
- Do not modify `mlvconverter.c` or any other plugin source. This skill never
  touches the GStreamer plugin itself — it only generates the external
  callback/manifest that plugs into the existing `"process"` signal.
- Do not invent a `preprocess=<name>` property or any other module-selection
  mechanism for `qtimlvconverter` — none exists (see
  `references/preprocess/mlvconverter-element.md`'s opening note). The only customization
  points are the built-in properties (Mode pre-B) and the `"process"` signal
  (Mode pre-C/pre-P).

## Comment Rules

Comment the non-obvious and skip the obvious. Comment-worthy in this domain:

- the measured input tensor signature the callback assumes, as a header block
  (shape, dtype, quantization zero-point/scale if applicable)
- which color matrix (BT.601/BT.709) and why it was chosen for this model
- the zero-point rebase or [0,1] scale and where the quantization parameters
  came from
- the letterbox/crop/stretch disposition and why
- which tensor index is which, for any multi-tensor callback
- every TODO placeholder, naming the missing input
- any deviation from a matching `conversion-recipes.md` pattern, and why

Do not narrate loops or restate what a line does — the stride-aware indexing
pattern, the int32 upcast, the row-cache — are not themselves comment-worthy
once written following `conversion-recipes.md`; the recipe file is the
explanation, not an inline comment repeating it.

## Code Style — Mode pre-C

Match the surrounding reference-app style the C++ app-builder already follows
(the C++ app-builder skill's generation rules hold the full style guide — this
skill does not duplicate it):

- lambda or free-function callback matching `TensorsPreprocessCallback`'s
  signature exactly: `bool(const qti::MLVideoBlits&, qti::MLFrame&)`
- `static_cast`, never C-style casts, when reinterpreting `tensor.data`
- explicit `engine="none"` set before `set_handler(...)` (bare property on a
  standalone `MLVConverter`; `preprocess-engine` on a fused bin — see
  `references/preprocess/api-surface.md`)
- validate shape/dtype/plane-count at the top of the callback and `return
  false` immediately on mismatch, before any conversion math runs

## Code Style — Mode pre-P

- `def preprocess_callback(blits, output) -> bool:` matching the exact shape
  `references/preprocess/api-surface.md` documents — no decorator, no kind annotation
- vectorized NumPy operations over the measured plane/tensor shapes; avoid
  `np.ix_()` for 2D gathers (see `conversion-recipes.md` perf notes)
- validate `output.info.n_tensors`/`n_dimensions[i]` at the top of the
  callback and `return False` immediately on mismatch
- let `MLVConverter.set_handler()` auto-set `engine=none` (don't add a
  redundant explicit `.set("engine", "none")` — harmless but not idiomatic
  for this language's wrapper)

## Naming Rules

| Thing | Convention | Example |
|---|---|---|
| Artifact folder (Mode pre-B) | `qimsdk-model-preprocess-adapter-<model>` | `qimsdk-model-preprocess-adapter-yolov8-det` |
| Artifact folder (Mode pre-C) | `qimsdk-cpp-preprocess-adapter-<model>` | `qimsdk-cpp-preprocess-adapter-yolov8-det` |
| Artifact folder (Mode pre-P) | `qimsdk-python-preprocess-adapter-<model>` | `qimsdk-python-preprocess-adapter-yolov8-det` |
| C++ source files | `preprocess.hpp` / `preprocess.cpp` | — |
| Python source file | `preprocess.py` | — |
| Shared signature file | `model-io.json` | — |

See `references/preprocess/artifact-contract.md` for the full folder layout and README
template per mode.

## Reporting Rules

In the response after generating, state plainly:

1. The measured input signature you built against (tensor shape, dtype,
   quantization params if any) and how it was obtained (`inspect_model.py`
   output, or the user's statement).
2. The Mode decision (pre-B/pre-C/pre-P) and why — in particular, if Mode pre-B was
   considered and rejected, say what the model needs that the built-in
   properties can't provide.
3. Where the conversion math (color matrix, normalization constants, resize
   kernel) came from — a named recipe, the model's own reference
   implementation, or the user — or that generation was rejected pending that
   information, and from whom/where it must come.
4. The verification tier reached (see `references/preprocess/host-harness.md`), and what
   blocked a higher tier.
5. The exact `qtimlvconverter`/bin property sequencing the user needs next
   (`engine=none` or `preprocess-engine=none`, registered before PLAYING).

Do not claim a working conversion without at least a tier-2 run (synthetic
NV12 buffer through the real callback, output tensor inspected).
