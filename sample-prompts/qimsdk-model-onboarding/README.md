# qimsdk-model-onboarding Sample Prompts

Prompts that exercise `skills/qimsdk-model-onboarding/`, which covers both
input preprocessing (`qtimlvconverter`) and output post-processing
(`qtimlpostprocess`) for a model already on local disk.

- `AI_01_full_onboarding_python_app.md` - both sides in one run, then a Python app, deploy, and run
- `AI_02_preprocess_only_adapter.md` - preprocessing side only (built-in properties or a callback)
- `AI_03_postprocess_only_adapter.md` - postprocessing side only (reuse manifest or native module)
- `AI_04_yolov9_full_onboarding_module.md` - YOLOv9 detection: both sides, post-processing delivered as a native module
- `AI_05_face_det_lite_full_onboarding_cpp_app.md` - Face Detection Lite: both sides, C++ app with custom callbacks
- `AI_06_detr_resnet50_full_onboarding_python_app.md` - DETR ResNet-50 (float SNPE): both sides, Python app with MP4 output

A request that names no side (for example "onboard this model") covers both.

These prompts use `## Onboarding Behavior` instead of `## Pipeline Behavior`
where they do not describe a pipeline (`AI_02`, `AI_03`). `AI_01` also builds an
app, so it keeps the pipeline stages under `## Pipeline Behavior`.

Model, label, and media paths are placeholders; replace them with local paths.
