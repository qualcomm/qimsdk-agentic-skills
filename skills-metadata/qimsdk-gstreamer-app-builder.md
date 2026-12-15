---
id: qimsdk.gstreamer.app_builder
version: 1.2
status: draft
tech_area: [qimsdk, gstreamer, application_generation]
skill_category: app_generation
confidence_level: advisory
output_type: procedure
depends_on: []
related_skills:
  - qimsdk.cpp.app_builder
  - qimsdk.python.app_builder
  - qimsdk.deploy
  - qimsdk.model_onboarding
  - qimsdk.debug
applicable_products:
  - Qualcomm Linux platforms with QIM SDK GStreamer plugins
  - Downstream LE/Yocto products with a complete existing project and target evidence
applicable_releases:
  - "1"
region: global
required_inputs:
  - software_product_family
  - requested_artifact_type
  - pipeline_intent
  - input_source
  - output_target
  - runtime_values
document_references:
  - id: skills/prod/qimsdk-gstreamer-app-builder/SKILL.md
    revision: 1
    title: QIM SDK GStreamer App Builder Skill
    section: Full skill router
    relationship: informational
  - id: skills/prod/qimsdk-gstreamer-app-builder/references
    revision: 1
    title: QIM SDK GStreamer App Builder References
    section: generation rules, plugin catalog, source/sink patterns, AI and multimedia patterns, C app development, artifact contract
    relationship: informational
known_gaps:
  - Does not generate Python qimsdk applications.
  - Does not generate C++ qimsdk SDK applications.
  - Does not deploy or run artifacts on device by itself.
  - Does not invent missing model paths, labels, settings, plugins, pads, caps, runtimes, or modules.
---

# QIM SDK GStreamer App Builder Metadata

## Purpose & Scope

This skill generates, debugs, validates, and packages QIM SDK GStreamer artifacts for Qualcomm Linux platforms.

**In scope:**
- `gst-launch-1.0` pipeline artifacts.
- GStreamer C sample app artifacts.
- Multimedia, AI, LiteRT/TFLite, QNN, SNPE, ONNX, ML-bin, daisy-chain, batching, multistream, composition, metadata, zero-copy, and runtime-management patterns covered by this skill bundle.
- Artifact folders with `pipeline.sh` or `main.c`/`CMakeLists.txt` plus `README.md`.
- Independently installable upstream QLI and downstream LE/Yocto guidance,
  including skill-local plugin facts, command rules and inventory snapshots.
- Native LE C examples for Codec2 recording, transform/Appsink, on-demand
  JPEG and worker-driven interval JPEG/YUV/Bayer capture. An explicit
  `le-gstreamer` profile uses public C APIs and the existing Yocto recipe;
  the upstream `sample-utils` contract remains unchanged.
- Explicit LE video-pad role contracts, validated independently of generated
  README text; the interval-burst cache includes registered-enum readback,
  raw-image layout evidence and worker completion logging.

**Out of scope:**
- Python `qimsdk` app generation.
- C++ `qti::Pipeline` SDK app generation.
- Device deployment or execution.
- Invention of undocumented plugin names, properties, pads, caps, runtimes, modules, or model paths.

## When to Use This Skill

**Invoke this skill when:**
- The user asks for a QIM SDK GStreamer pipeline, `gst-launch-1.0` command, or GStreamer C sample app.
- The task is about GStreamer plugin/property lookup, pipeline wiring, caps, queues, mux/demux, display, encode/decode, AI inference, postprocess modules, or C app generation.
- The user wants generated GStreamer artifacts that can be built or run later.

**Example queries:**
- "Create a QIM SDK gst-launch pipeline for YOLOv8 object detection from MP4 to Wayland display."
- "Generate a GStreamer C app for multistream inference with qtivcomposer."
- "What properties should I use for qtimltflite and qtimlpostprocess in this pipeline?"

**Do not invoke this skill when:**
- The requested artifact is a Python `qimsdk` app.
- The requested artifact is a C++ SDK app.
- The task is only to deploy an existing artifact.

## Required Inputs

Before applying this skill, the agent must have confirmed:

| Input | Description | Example |
|---|---|---|
| software_product_family | Upstream QLI or downstream LE/Yocto, declared by the user or resolved from workspace evidence. | `upstream`, `downstream` |
| requested_artifact_type | Whether the user wants a gst-launch artifact, GStreamer C app, plugin lookup, validation, or edit. | `gst-launch`, `C app`, `plugin lookup` |
| pipeline_intent | The functional goal and major topology requirements. | object detection overlay, AI wall, AV record |
| input_source | Source type and path/device when relevant. | MP4 file, `qtiqmmfsrc camera=0`, RTSP URL |
| output_target | Display, file, metadata sink, network sink, or mixed output. | `waylandsink`, MP4 file, Redis |
| runtime_values | User-provided models, labels, settings, delegate, dimensions, framerate, and output path. | `/root/models/yolov8_det_w8a8.tflite`, `external`, `1920x1080@30` |

If any required input affects topology or element selection and is missing, the agent should ask a targeted clarification before generating.

## Procedure / Decision Logic

### Resolve the Family and Evidence

Resolve `family=upstream` or `family=downstream` before selecting elements.
Use this skill's own `references/sp-profiles.md`. On downstream, read its
local `workspace-contract.md`, `command-rules.md` and LE catalog section;
validate exact plugin/build facts against the existing project and target.
Source-registration inventory is not runtime support evidence. A C app also
requires the project's actual C headers and build/install contract.
Read the skill-local `downstream-c-apps.md` to choose the evidenced C profile;
ordinary LE C need not import upstream sample-app utility headers.

### Classify the Request

Decide whether the task is plugin lookup, gst-launch generation, C app generation, validation/debug, AI, multimedia, or mixed. For generation/edit/review tasks, load `references/generation-rules.md` first.

### Load Relevant References

Use `SKILL.md` routing to load only matching references. Always use `references/plugin-catalog.md` as the plugin/property/module source of truth. Load `references/model-catalog.md` when a model display name or `.tflite` filename is present.

### Ground Generation

For gst-launch and C app generation, load `references/example-retrieval.md` and run `rank_examples.py` to ground the draft in known-good examples. Each result declares the family in which its cached artifact was validated. Keep ranking family-neutral, but use a differently labeled hit only as a topology seed: re-establish every target-family plugin, property, build, and deployment detail from the target references and required evidence. If no verified target-family path exists, state the gap rather than inventing a substitute, switching families, or silently narrowing scope. Retrieval is context, not a shortcut; every element still needs verification against the skill references.

### Generate and Validate Artifacts

Create the required files for the selected artifact type, follow `references/artifact-contract.md`, run the relevant verification script, and report assumptions, placeholders, and user-filled values.

## Source References

| Document ID | Revision | Title | Section | Relationship |
|---|---|---|---|---|
| `skills/prod/qimsdk-gstreamer-app-builder/SKILL.md` | 1 | QIM SDK GStreamer App Builder Skill | Full skill router | Informational |
| `skills/prod/qimsdk-gstreamer-app-builder/references` | 1 | QIM SDK GStreamer App Builder References | generation rules, plugin catalog, source/sink patterns, AI/multimedia patterns, C app development, artifact contract | Informational |

**Related skill files:**
- `qimsdk.cpp.app_builder` - Generates C++ SDK apps for comparable use cases.
- `qimsdk.python.app_builder` - Generates Python qimsdk apps for comparable use cases.
- `qimsdk.deploy` - Deploys and runs generated artifacts.

## Known Exceptions / Edge Cases

| Situation | Recommended Handling |
|---|---|
| Missing input source, output target, inference runtime, or topology-changing detail | Ask a targeted clarification before generating. |
| User provides runtime paths or model/settings values not present in catalogs | Preserve user-provided values exactly unless they conflict with documented syntax. |
| User asks for Python or C++ SDK code | Use the corresponding app-builder skill. |
| Device/runtime failure after generation | Use deploy output, logs, and relevant references; do not guess a fix from generation context alone. |

---
