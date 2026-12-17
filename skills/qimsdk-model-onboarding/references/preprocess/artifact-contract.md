# Artifact Contract

What every deliverable contains, and the template that carries knowledge
forward. Mirrors the postprocess `../artifact-contract.md`'s
structure, adapted for preprocess: there is no Mode M (no module catalog to
reuse from — see `references/preprocess/mlvconverter-element.md`'s opening note), so
the three outcomes are Mode pre-B (built-in properties suffice, no code), Mode pre-C
(C++ callback), Mode pre-P (Python callback).

## Mode pre-B — Built-in Properties Artifact

Folder name: `qimsdk-model-preprocess-adapter-<model>` — see Model ID
Convention below.

```
qimsdk-model-preprocess-adapter-<model>/
├── preprocess-manifest.json        # structured decision for downstream app-generation
├── model-io.json                   # measured input signature from inspect_model.py
└── README.md
```

Required, always: all three files. This is the deliverable whenever the Mode
Selection procedure in `SKILL.md` finds that `mean`/`sigma`/`image-disposition`/
`subpixel-layout` alone already satisfy the model's measured input signature —
a structured artifact, not just a chat-only report, so an application-generation
workflow has something it can consume programmatically.

### `preprocess-manifest.json` schema

```json
{
  "model_id": "<model>",
  "source": {
    "path": "<local model file path>",
    "sha256": "<hash, if known from the model's source>"
  },
  "decision": "built-in",
  "properties": {
    "mode": "image-batch-non-cumulative",
    "engine": "<platform-default or explicit value — only \"none\" if a signal handler is ALSO connected elsewhere, which mode B by definition does not do>",
    "image-disposition": "<top-left | centre | centre-crop>",
    "subpixel-layout": "<regular | reverse>",
    "mean": [0.0, 0.0, 0.0],
    "sigma": [1.0, 1.0, 1.0]
  },
  "mean_sigma_source": "<model's measured value_range, reference implementation, or user statement — never invented>",
  "validation": {
    "host_tier": "<1-4>",
    "device_validation": "pending | verified | not-applicable"
  }
}
```

Every field must trace to the measured signature and a real mean/sigma
source (see `references/preprocess/generation-rules.md`'s Evidence Discipline) — never
leave `mean`/`sigma` at the schema default without confirming the model
actually expects `[0,1]`/no-shift input; a quantized int8 model with
`mean=0,sigma=1` is usually wrong, not merely conservative. `device_validation`
defaults to `"pending"`.

## Modes pre-C and pre-P — Callback Artifact

This skill produces its own standalone adapter folder first; the sibling app
builder then integrates it into the generated app (see `SKILL.md`'s Sibling
Skill Handoff).

Mode pre-C folder name: `qimsdk-cpp-preprocess-adapter-<model>`

```
qimsdk-cpp-preprocess-adapter-<model>/
├── preprocess.hpp
├── preprocess.cpp
├── model-io.json
└── README.md
```

Mode pre-P folder name: `qimsdk-python-preprocess-adapter-<model>`

```
qimsdk-python-preprocess-adapter-<model>/
├── preprocess.py
├── model-io.json
└── README.md
```

Required, always: every file shown above. Each delivers:

- the callback function/lambda (`preprocess.cpp`/`.hpp`) or module
  (`preprocess.py`), matching the exact signature in
  `references/preprocess/api-surface.md`, with the measured-input-signature header
  comment
- `model-io.json`
- the registration snippet showing `engine=none` (or `preprocess-engine=none`
  for a fused bin) sequencing, in the README's "Use" section
- README content covering the signature, conversion-math source, and
  verification tier

Hand this folder to `qimsdk-cpp-app-builder` / `qimsdk-python-app-builder` for
integration into the app. The sibling skill owns where the callback ends up
inside the final app's source tree; it does not own this folder's naming or
contents — that is fixed by this skill, not by the sibling's convention.

## README Template

Every artifact README covers these sections, in this order:

```markdown
# <adapter or callback name>

<One line: which model, which Mode (pre-B/pre-C/pre-P), and why.>

## Model

- File: <filename> (sha256 <hash>)
- Source: <URL or "user-supplied local file">
- Version: <release/version string, or "unknown">
- Runtime / precision: <tflite | dlc | qnn-bin | onnx> / <float | w8a8 | w8a16>

## Measured Input Signature

<The inspect_model.py table: index, name, shape, dtype, quantization.>
Measured with: scripts/inspect_model.py (<reader and version> — see SKILL.md's Workflow)
Status: measured | declared-from-metadata

## Mode Decision

- Mode: B | C | P
- Why: <e.g. "int8 zero-point rebase needed — mean/sigma can't express the
  model's letterbox padding value, so Mode pre-B was rejected in favor of Mode pre-C">
- If Mode pre-B was considered and rejected, name the specific gap (quantization
  scheme, multi-tensor input, non-standard color matrix, custom letterbox fill)

## Conversion Assumptions

| Fact | Value | Source |
|---|---|---|
| Color matrix | BT.601 limited-range | conversion-recipes.md pattern 1 |
| Normalization | zero-point rebase, -128 | measured quantization on real input |
| Resize kernel | nearest-neighbor | conversion-recipes.md pattern 1 |
| Letterbox fill | -128 (quantized zero for RGB=0) | conversion-recipes.md pattern 1 |
| Multi-tensor index mapping | n/a (single tensor) | model-io.json |

<Each row must name a source. "Assumed" is not a source — if it is truly
assumed, mark it as an open risk below. For Mode pre-B artifacts, this table
instead lists the property values and their sources (mean/sigma/disposition),
not conversion code facts.>

## Verification

- Host tier reached: <1-4> (see references/preprocess/host-harness.md)
- What was run: <commands>
- What was blocked and why: <e.g. no device available for tier 4>
- Device validation: <pending | verified | not-applicable> — pending unless
  `qimsdk-deploy` has returned a registered/running pipeline for this exact
  artifact; never report "verified" on the strength of a host tier alone.
- Known-unverified: <open risks>

## Build

<Exact configure/build commands for Mode pre-C; "no build — pure Python module"
for Mode pre-P; "no build — property values only" for Mode pre-B.>

## Use

<The qtimlvconverter property wiring (Mode pre-B), or the callback registration
snippet showing engine=none/preprocess-engine=none sequencing (Mode pre-C/pre-P).>

## Open TODOs

<Any remaining minor/optional gap and exactly what the user must supply. This
is not a place to list unresolved core conversion math: per
references/preprocess/generation-rules.md's No-Guess Rules, an artifact whose color
matrix, normalization constants, or tensor-index mapping is unconfirmed
should have been rejected or asked about before generation, not shipped with
it as a TODO.>
```

The `Verification` and `Open TODOs` sections are not optional. Any residual
gap listed here must say so in the README, not only in the chat response —
the chat scrolls away, the README does not.

## Model ID Convention

`<model_id>` matches the AI Hub model id when the model came from there
(`yolov8_det`, `palm_detection_full`), lowercase with underscores. For a
user-supplied model, use a lowercase underscored form of its filename stem.
Same convention as `qimsdk-model-onboarding/references/artifact-contract.md`
— keep the two skills' model IDs consistent when the same model appears in
both a preprocess and a postprocess adapter folder.
