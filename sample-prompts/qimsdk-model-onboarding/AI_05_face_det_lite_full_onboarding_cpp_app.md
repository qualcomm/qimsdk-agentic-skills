Create a C++ SDK application for the Face Detection Lite model on the Qualcomm RB3 platform, using the quantized TFLite variant available at https://aihub.qualcomm.com/models/face_det_lite, with custom pre-processing and post-processing, using the qimsdk-model-onboarding skill.

## Pipeline Behavior
- Onboard both sides of the model with qimsdk-model-onboarding: inspect the model once, then handle input preprocessing and output post-processing
- Preprocessing: measure the model's real input tensor (shape, dtype, quantization) and report whether the qtimlvconverter built-in properties are enough or a custom "process" callback is needed; build the callback if one is needed
- Use only conversion and decode constants that come from the skill's recipes, the model's reference code, or the user; ask when one cannot be confirmed
- Report the verification tier reached for each side
- Post-processing: report whether a built-in qtimlpostprocess module already covers the measured outputs, then build the requested custom C++ callback anyway and state that it was built past an available match
- Render the detection results as an overlay on the display output
- After implementing and building the application, deploy it to the target device and verify its functionality by running it on the device

## Configuration
- Model:   quantized TFLite variant of Face Detection Lite, fetched from https://aihub.qualcomm.com/models/face_det_lite
- Platform: Qualcomm RB3
- Output:  display overlay
- Target device IP: 192.168.1.123
