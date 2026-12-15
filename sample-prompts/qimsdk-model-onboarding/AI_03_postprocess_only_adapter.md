Create a QIM SDK postprocess adapter for the YOLOv7 object detection model, using the qimsdk-model-onboarding skill.

## Onboarding Behavior
- Postprocessing side only: do not generate preprocess code
- Measure the model's real output tensors (names, shapes, dtypes, quantization) with the skill's inspection script
- Check the built-in qtimlpostprocess modules and the skill's implementation library before building anything, and state which were checked and why each was accepted or rejected
- If a built-in module covers the model, produce the reuse manifest
- Otherwise produce a native postprocess module (Mode M)
- Use only decode math that comes from the skill's recipes, a matching implementation, the model's reference code, or the user; ask when it cannot be confirmed
- Report the host verification tier reached and the device validation status separately

## Configuration
- Model:   /root/Downloads/qimsdk_samples/models/yolov7_w8a8.tflite
- Labels:  /root/Downloads/qimsdk_samples/labels/yolov8.json
- Platform: Qualcomm RB3Gen2
