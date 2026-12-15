Onboard the YOLOv9 detection model (quantized TFLite variant from https://aihub.qualcomm.com/iot/models/yolov9_det) for the Qualcomm RB3 platform using the qimsdk-model-onboarding skill: handle both input preprocessing and output post-processing, and deliver the post-processing as an IMSDK post-processing module.

## Onboarding Behavior
- Onboard both sides of the model with qimsdk-model-onboarding: inspect the model once, then handle input preprocessing and output post-processing
- Preprocessing: measure the model's real input tensor (shape, dtype, quantization) and report whether the qtimlvconverter built-in properties are enough or a custom "process" callback is needed; build the callback if one is needed
- Use only conversion and decode constants that come from the skill's recipes, the model's reference code, or the user; ask when one cannot be confirmed
- Report the verification tier reached for each side
- Post-processing: report whether a built-in qtimlpostprocess module already covers the measured outputs; build the requested post-processing module and state if it was built past an available match
- Implement and compile the module, deploy it to the target device, and verify via inference
- Provide a reference GStreamer pipeline for testing

## Configuration
- Model:   quantized TFLite variant of YOLOv9 detection, fetched from https://aihub.qualcomm.com/iot/models/yolov9_det
- Platform: Qualcomm RB3
- Target device IP: 192.168.1.123
