# Sample Prompts

Skill-specific prompt sets:

- `sample-prompts/qimsdk-gstreamer-app-builder/`
- `sample-prompts/qimsdk-cpp-app-builder/`
- `sample-prompts/qimsdk-python-app-builder/`
- `sample-prompts/qimsdk-model-onboarding/`
- `sample-prompts/qimsdk-debug/`

## Current structure

### qimsdk-gstreamer-app-builder

- `gst-launch/` (flat, no subfolders: 8 `AI_NN_*.md` prompts + 2 `MM_NN_*.md` prompts)
- `c-app/` (flat, no subfolders: 9 `AI_NN_*.md` prompts + 1 `MM_NN_*.md` prompt)
- scope note: `qimsdk-gstreamer-app-builder` is `gst-launch + C only`

### qimsdk-cpp-app-builder

- flat, no subfolders: 9 `AI_NN_*.md` prompts covering file/camera detection, ML-bin, daisy-chain, PPE, custom preprocess/postprocess placeholders, tensor callback, and YAML config generated/external modes, plus 1 `MM_NN_*.md` prompt (AppSrc/AppSink bridge)

### qimsdk-python-app-builder

- flat, no subfolders: 9 `AI_NN_*.md` prompts covering file/camera detection, ML-bin, daisy-chain, PPE, custom preprocess/postprocess placeholders, tensor callback, and YAML config generated/external modes, plus 1 `MM_NN_*.md` prompt (AppSrc/AppSink bridge)

### qimsdk-model-onboarding

- flat, no subfolders: 6 `AI_NN_*.md` prompts covering full onboarding (preprocessing and postprocessing), preprocessing only, and postprocessing only, plus full-onboarding prompts for YOLOv9, Face Detection Lite, and DETR ResNet-50

### qimsdk-debug

- flat, no subfolders: 3 `DBG_NN_*.md` prompts covering a pipeline that never reaches PLAYING, an empty overlay after postprocess, and a custom preprocess callback that never fires
