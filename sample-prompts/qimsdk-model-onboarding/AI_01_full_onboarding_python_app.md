Create a QIM SDK Python app for YOLOv7 object detection with custom pre-processing and post-processing, using the qimsdk-model-onboarding skill.

## Pipeline Behavior
- Onboard both sides of the model with qimsdk-model-onboarding: inspect the model once, then handle input preprocessing and output post-processing
- Preprocessing: measure the model's real input tensor (shape, dtype, quantization) and report whether the qtimlvconverter built-in properties are enough or a custom "process" callback is needed; build the callback if one is needed
- Post-processing: report whether a built-in qtimlpostprocess module already covers the measured outputs, then build the requested custom Python callback anyway and state that it was built past an available match
- Use only conversion and decode constants that come from the skill's recipes, the model's reference code, or the user; ask when one cannot be confirmed
- Report the verification tier reached for each side
- Decode an MP4 file using Qualcomm hardware decoder
- Convert video frames to model input tensors
- Run TFLite inference using external delegate on HTP/NPU
- Decode detections with the post-processing step
- Overlay detections and render to display
- After building the app, deploy all required files to the device using qimsdk-deploy, then run the use-case

## Configuration
- Input:   /root/Downloads/qimsdk_samples/media/Draw_1080p_180s_30FPS.mp4
- Model:   /root/Downloads/qimsdk_samples/models/yolov7_w8a8.tflite (YOLOv7 W8A8)
- Labels:  /root/Downloads/qimsdk_samples/labels/yolov8.json
- Backend: TFLite external delegate, HTP/NPU
- Platform: Qualcomm RB3Gen2
- Output:  Wayland display, fullscreen, sync enabled
