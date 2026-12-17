# Artifact Contract

What every deliverable contains, and the template that carries knowledge forward.

## Existing Module Reuse — Manifest Artifact

Folder name: `qimsdk-model-adapter-<model>` — see Model ID Convention below.

```
qimsdk-model-adapter-<model>/
├── adapter-manifest.json           # structured reuse decision for downstream app-generation
├── model-io.json                   # measured signature from inspect_model.py
└── README.md
```

Required, always: all three files. This is Step 4's deliverable whenever the
Reuse Decision Procedure finds a covering built-in module — a structured
artifact, not just a chat-only report, so an application-generation workflow has
something it can consume programmatically.

### `adapter-manifest.json` schema

```json
{
  "model_id": "<model>",
  "source": {
    "path": "<local model file path>",
    "sha256": "<hash, if known from the model's source>"
  },
  "decision": "reuse",
  "type": "<one of the eight IMSDK types>",
  "module": "<module= value>",
  "existing_modules_checked": [
    {"module": "<name>", "verdict": "accepted | rejected", "reason": "<caps/semantics note>"}
  ],
  "integration": {
    "qtimlpostprocess_wiring": "qtimlpostprocess module=<name> ...",
    "labels": "<labels file path or null>",
    "settings": "<settings json or null>"
  },
  "validation": {
    "host_tier": "<1-4>",
    "device_validation": "pending | verified | not-applicable"
  }
}
```

Every field must trace to Step 1–4's actual findings. `existing_modules_checked`
lists every module the Reuse Decision Procedure actually compared against, not
just the winner — this is the machine-readable form of
`references/module-catalog.md`'s "state which modules were checked" rule.
`device_validation` defaults to `"pending"`; it may only read `"verified"` once
`qimsdk-deploy` Mode M has returned `module_registered: true` for this exact
module/device pair.

## Mode M — Module Artifact

Folder name: `imsdk-postproc-<module>` where `<module>` is the `module=` value.

```
imsdk-postproc-<module>/
├── CMakeLists.txt                  # host + cross build, installs to the modules dir
├── ml-postprocess-<module>.h
├── ml-postprocess-<module>.cc
├── include/                        # only if headers are vendored rather than referenced
│   ├── qti-ml-post-process.h
│   ├── qti-labels-parser.h
│   └── qti-json-parser.h
├── model-io.json                   # measured signature from inspect_model.py
├── labels.json                     # only if generated or supplied; never invented
├── settings.json                   # only if the module needs non-default settings
└── README.md
```

Required, always: `CMakeLists.txt`, the `.cc`/`.h` pair, `model-io.json`, `README.md`.

Do not invent a `labels.json`. If the model needs labels and none were supplied,
say so and reference the expected format — a fabricated label list produces
confidently wrong class names. When a `labels.json` is generated (sourced from the
model's real label set, never invented), it must always use the canonical IMSDK
JSON schema from `references/module-contract.md` (`{"id", "color", "label"}`
objects in an array) — never the plain-text one-label-per-line fallback format.

## Modes C and P — Callback Artifact

This skill produces its own standalone adapter folder first; the sibling app
builder then integrates it into the generated app.

Mode C folder name: `qimsdk-cpp-adapter-<model>`

```
qimsdk-cpp-adapter-<model>/
├── postprocess.hpp
├── postprocess.cpp
├── model-io.json
└── README.md
```

Mode P folder name: `qimsdk-python-adapter-<model>`

```
qimsdk-python-adapter-<model>/
├── postprocess.py
├── model-io.json
└── README.md
```

Required, always: every file shown above. Each delivers:

- the callback function/lambda (`postprocess.cpp`/`.hpp`) or module
  (`postprocess.py`), with the measured-signature header comment
- `model-io.json`
- the wiring snippet showing registration (in the README's "Use" section)
- README content covering the signature, decode source, and verification tier

Hand this folder to `qimsdk-cpp-app-builder` / `qimsdk-python-app-builder` for
integration into the app. The sibling skill owns where the callback ends up
inside the final app source tree; it does not own this folder's naming or
contents — that is fixed by this skill, not by the sibling's convention.

## README Template

Every artifact README covers these sections, in this order:

```markdown
# <module or callback name>

<One line: which model family, which task, which IMSDK type.>

## Model

- File: <filename> (sha256 <hash>)
- Source: <URL or "user-supplied local file">
- Version: <release/version string, or "unknown">
- Runtime / precision: <tflite | dlc | qnn-bin | onnx> / <float | w8a8 | w8a16>

## Measured Signature

<The inspect_model.py table: index, name, shape, dtype, quantization.>
Measured with: scripts/inspect_model.py (<reader and version>)
Status: measured | declared-from-metadata

## Post-Process Type

- IMSDK type: <one of the eight>
- Module identity: `module=<name>`  (Mode M)
- Existing modules checked and rejected: <list with reasons>

## Decode Assumptions

| Fact | Value | Source |
|---|---|---|
| Box convention | xyxy corners, input pixels | decode-recipes.md YOLO split |
| Score activation | already sigmoid, 0..1 | measured on real input |
| NMS | already in graph | decode-recipes.md |
| Class index base | 0-based | labels file length matches |

<Each row must name a source. "Assumed" is not a source -- if it is truly assumed,
mark it as an open risk below.>

## Verification

- Host tier reached: <1-4>
- What was run: <commands>
- What was blocked and why: <e.g. no aarch64 toolchain on this host; no device>
- Device validation: <pending | verified | not-applicable> — pending unless
  `qimsdk-deploy` Mode M has returned `module_registered: true` for this
  artifact; never report "verified" on the strength of a host tier alone.
- Known-unverified: <open risks>

## Build

<Exact configure/build commands, including --imsdk-include if headers are referenced.>

## Install

<The `qimsdk-deploy` Mode M handoff for cross-compiled deployment (Mode M artifacts), or
the install path for a callback deliverable.>

## Use

<The qtimlpostprocess wiring, or the callback registration snippet.>

## Open TODOs

<Any remaining minor/optional gap and exactly what the user must supply — e.g. an
unsupplied labels file, non-default settings not configured. This is not a place
to list unresolved core decode math: per `references/generation-rules.md`'s
No-Guess Rules, an artifact whose box convention, keypoint order, or other
correctness-critical fact is unconfirmed should have been rejected or asked
about before generation, not shipped with it as a TODO.>
```

The `Verification` and `Open TODOs` sections are not optional. Any residual gap
listed here must say so in the README, not only in the chat response — the chat
scrolls away, the README does not.

## Model ID Convention

`<model_id>` matches the AI Hub model id when the model came from there
(`yolov8_det`, `mobilenet_v2`, `midas_v2`) — lowercase with underscores. For a
user-supplied model, use a lowercase underscored form of its filename stem.
