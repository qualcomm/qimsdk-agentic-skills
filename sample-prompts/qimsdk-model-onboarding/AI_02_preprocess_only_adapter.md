Create a QIM SDK preprocess adapter for the YOLOv7 object detection model, using the qimsdk-model-onboarding skill.

## Onboarding Behavior
- Preprocessing side only: do not generate postprocess code
- Measure the model's real input tensor (shape, dtype, quantization) with the skill's inspection script
- Report whether the qtimlvconverter built-in properties (mean, sigma, image-disposition, subpixel-layout) are enough
- If they are enough, produce the built-in-properties manifest and no callback
- If they are not, produce a Python preprocess callback adapter registered on the "process" signal
- Use only conversion constants (color matrix, mean/std, letterbox fill) that come from the skill's recipes, the model's reference code, or the user; ask when one cannot be confirmed
- Report the verification tier reached

## Configuration
- Model:   /root/Downloads/qimsdk_samples/models/yolov7_w8a8.tflite
- Language for a callback, if one is needed: Python
- Platform: Qualcomm RB3Gen2
