---
id: qimsdk.model_onboarding
version: 1.2
status: draft
tech_area: [qimsdk, model_onboarding, pre_process, post_process]
skill_category: model_integration
confidence_level: advisory
output_type: procedure
depends_on: []
related_skills:
  - qimsdk.cpp.app_builder
  - qimsdk.python.app_builder
  - qimsdk.gstreamer.app_builder
  - qimsdk.deploy
  - qimsdk.debug
applicable_products:
  - Qualcomm Linux platforms running IMSDK (qtimlpostprocess, qtimlvconverter, ML-bin elements)
applicable_releases:
  - "1"
region: global
required_inputs:
  - model_identity_or_source
  - measured_io_signature
  - target_mode
  - existing_module_check
document_references:
  - id: skills/prod/qimsdk-model-onboarding/SKILL.md
    revision: 1
    title: IMSDK Model Onboarding Skill
    section: Full skill router
    relationship: informational
  - id: skills/prod/qimsdk-model-onboarding/references
    revision: 1
    title: IMSDK Model Onboarding References
    section: model inspection, module catalog and implementation library, decode recipes, custom postprocess handoff, preprocess element/API/conversion references and implementations, full onboarding, generation rules, host harness, artifact contract
    relationship: informational
known_gaps:
  - Does not acquire or fetch models (local path resolution, URL/AI Hub/Hugging Face download, provenance recording); consumes a model already at a known local path.
  - Does not convert or quantize models; assumes the model is already in a runnable format (TFLite, DLC, QNN bin, ONNX).
  - Does not build application pipelines by itself; hands off Mode C/P and Mode pre-C/pre-P artifacts to qimsdk.cpp.app_builder / qimsdk.python.app_builder.
  - Does not invent decode math, conversion math (pixel format, resize, normalization, quantization constants), or labels; unmeasured facts cause generation to be rejected pending the missing input, never fabricated.
  - Does not deploy or run artifacts on device by itself; hands off Mode M host-verified artifacts to qimsdk.deploy.
  - Preprocess callbacks are ordinary app source: no separate cross-compile/deploy step; built by the app builder and deployed via qimsdk.deploy. Mode pre-B (built-in properties) produces a manifest only.
---

# IMSDK Model Onboarding Metadata

## Purpose & Scope

This skill takes an AI model already acquired on local disk to working IMSDK
integration: it identifies the model's task, measures its real output
input and output tensor signature with the actual runtime, and generates the
corresponding artifacts for both sides of the model: custom input
preprocessing (`qtimlvconverter`) and output post-processing
(`qtimlpostprocess`). A bare "onboard this model" request runs both; a request
naming one side runs only that side.

**In scope:**
- Measuring the model's real input and output signature (names, shapes, dtypes,
  quantization) with the actual runtime — never guessed from documentation alone.
- Classifying output signatures into IMSDK post-process types.
- Generating a native `qtimlpostprocess` C++ module (Mode M) or a custom C++
  or Python postprocess callback (Modes C/P).
- Checking the built-in module catalog and implementation library before
  generating postprocess code.
- Deciding whether `qtimlvconverter` built-in properties cover the measured
  input (Mode pre-B, manifest only) or a custom `"process"` signal callback is
  needed (pre-C/pre-P).
- Host-side verification of generated code, with verification tier and
  device-validation status reported separately.

**Out of scope:**
- Model acquisition (resolving a name/URL/AI Hub/Hugging Face id to a local
  file, downloading, provenance recording).
- Model conversion or quantization.
- Full application pipeline construction (handed to the app-builder skills).
- Device deployment or execution (handed to `qimsdk.deploy`).
- Inventing decode or conversion math, labels, or any signature fact that was
  not measured or sourced from a cited document.

## When to Use This Skill

**Invoke this skill when:**
- A model needs a post-process implementation for IMSDK (a native module or a
  custom callback that decodes its output tensors).
- A model needs custom input preprocessing for `qtimlvconverter`.
- The user wants a model fully onboarded (preprocess and postprocess).
- The user wants to know a model's real I/O signature before wiring it into a
  pipeline.

**Example queries:**
- "Add postprocess for this YOLOv9 model on RB3."
- "What are this model's outputs and how do I decode them?"
- "My model has no postprocess module — build one."
- "Add custom preprocessing for this model."
- "Onboard this model to IMSDK."

**Do not invoke this skill when:**
- The user only wants an application pipeline around an already-solved model
  (no new signature measurement or decode logic needed) — use an app-builder.
- The user only wants to deploy or run an existing, already-verified artifact —
  use `qimsdk.deploy`.

## Required Inputs

Before applying this skill, the agent must have confirmed:

| Input | Description | Example |
|---|---|---|
| model_identity_or_source | A local path to a model already acquired. | local filesystem path to a `.tflite` / `.onnx` / `.dlc` / QNN `.bin` |
| measured_io_signature | The actual output tensor signature, read with the real runtime — not assumed from docs. | names, shapes, dtypes, quantization scale/zero-point |
| target_mode | Whether the deliverable is a native module (Mode M), a C++ callback (Mode C), or a Python callback (Mode P). | Mode M `.so`, Mode C callback, Mode P callback |
| existing_module_check | Whether a built-in postprocess module covers the measured signature and semantics. | Yes/no, with candidate module name |

If the requested mode is unclear, ask which artifact the user wants. Measure
the signature with `scripts/inspect_model.py` when possible rather than
asking the user to guess it.

## Procedure / Decision Logic

### Measure the Real Signature

Load the model with its real runtime and record the actual input and output
signature. Never proceed on an assumed signature when measurement is possible.

### Select the Track and Check for Reuse

A bare onboarding request runs both preprocessing and postprocessing; a request
naming one side runs only that track. For postprocessing, check
`references/module-catalog.md` for an existing module and check
`references/implementations/` for a grounded prior implementation when the
catalog is not an exact match. For preprocessing, check whether
`qtimlvconverter` built-in properties cover the measured input (Mode pre-B)
before generating a custom callback (pre-C/pre-P).

### Generate and Verify

Generate artifacts per `references/artifact-contract.md`. Source decode math
and preprocessing constants from named recipes, matching reference
implementations, or user-provided facts; never invent them. Verify with the
host harness and report the tier reached for each track. For Mode M, report
device validation as pending until `qimsdk-deploy` confirms
`module_registered: true`.

## Source References

| Document ID | Revision | Title | Section | Relationship |
|---|---|---|---|---|
| `skills/prod/qimsdk-model-onboarding/SKILL.md` | 1 | IMSDK Model Onboarding Skill | Full skill router | Informational |
| `skills/prod/qimsdk-model-onboarding/references` | 1 | IMSDK Model Onboarding References | Model inspection, module catalog and implementations, decode recipes, preprocess references, host harness, artifact contract | Informational |

**Related skill files:**
- `qimsdk.cpp.app_builder` - Builds the C++ application that hosts a Mode C
  postprocess callback and/or Mode pre-C preprocess callback.
- `qimsdk.python.app_builder` - Builds the Python application that hosts a
  Mode P postprocess callback and/or Mode pre-P preprocess callback.
- `qimsdk.gstreamer.app_builder` - Alternative gst-launch/GStreamer C artifact
  target for comparable use cases.
- `qimsdk.deploy` - Cross-compiles and deploys Mode M artifacts to device.

## Known Exceptions / Edge Cases

| Situation | Recommended Handling |
|---|---|
| Decode math or preprocessing constants lack a named recipe, grounded implementation, or user specification | Ask for the missing fact; reject generation if it cannot be confirmed. |
| Existing built-in module exactly matches measured caps and semantics | Reuse it and stop; build only if explicitly requested despite the match. |
| Model input is covered by built-in `qtimlvconverter` properties | Use Mode pre-B and generate a manifest, not a callback, unless a callback was explicitly requested. |
| Mode M host verification succeeds but deployment has not returned `module_registered: true` | Report device validation as pending. |

---
