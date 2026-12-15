Create a Python SDK application for the DETR ResNet-50 object detection model on the Qualcomm RB3 platform, using the floating-point SNPE variant available at https://aihub.qualcomm.com/models/detr_resnet50, with custom pre-processing and post-processing, using the qimsdk-model-onboarding skill.

## Pipeline Behavior
- Onboard both sides of the model with qimsdk-model-onboarding: inspect the model once, then handle input preprocessing and output post-processing
- Preprocessing: measure the model's real input tensor (shape, dtype, quantization) and report whether the qtimlvconverter built-in properties are enough or a custom "process" callback is needed; build the callback if one is needed
- Use only conversion and decode constants that come from the skill's recipes, the model's reference code, or the user; ask when one cannot be confirmed
- Report the verification tier reached for each side
- Ensure the model's normalization and quantization parameters are properly considered and configured in the preprocessing stage
- Post-processing: report whether a built-in qtimlpostprocess module already covers the measured outputs, then build the requested custom Python callback anyway and state that it was built past an available match
- Render the detection results as overlays on the video stream and encode the output into an MP4 file
- After implementing and building the application, deploy it to the target device and verify its functionality by running it on the device
- Download the generated MP4 file and confirm that the detection overlays are present and rendered correctly in the recorded video

## Configuration
- Model:   floating-point SNPE variant of DETR ResNet-50, fetched from https://aihub.qualcomm.com/models/detr_resnet50
- Platform: Qualcomm RB3
- Output:  MP4 file with detection overlays
- Target device IP: 192.168.1.123
