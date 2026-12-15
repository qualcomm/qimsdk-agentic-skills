Create a QIM SDK Python app for a file-based ONNX Runtime (onnxruntime) validation wall that compares CPU and QNN inference results and writes a composed MP4 output.

## Pipeline Behavior
- Read one MP4 video and decode it to NV12
- Split the decoded video into five display tiles:
  - Original input video
  - YOLOX object detection using ONNX Runtime (onnxruntime) with the CPU execution provider
  - YOLOX object detection using ONNX Runtime (onnxruntime) with the QNN HTP execution provider
  - DeepLab semantic segmentation using ONNX Runtime (onnxruntime) with the QNN HTP execution provider
  - QuickSRNet Large super resolution using ONNX Runtime (onnxruntime) with the QNN HTP execution provider and burst performance mode
- Render detection, segmentation, and super-resolution results in separate tiles
- Compose the five-tile validation wall and write it as an MP4 file

## Configuration
- Input: /root/Downloads/qimsdk_samples/media/Draw_1080p_180s_30FPS.mp4
- Output: /root/Downloads/qimsdk_samples/media/output/onnx_validation_wall.mp4
- CPU YOLOX model: /root/Downloads/qimsdk_samples/models/yolox-onnx-w8a8/yolox.onnx
- CPU YOLOX precision: W8A8
- CPU execution provider: cpu
- CPU threads: 8
- QNN YOLOX model: /root/Downloads/qimsdk_samples/models/yolox-onnx-w8a8/yolox.onnx
- QNN YOLOX precision: W8A8
- QNN execution provider: qnn
- QNN backend: /usr/lib/libQnnHtp.so
- Detection labels: /root/Downloads/qimsdk_samples/labels/yolov8.json
- Detection postprocess module: yolov8
- Detection results: 10
- DeepLab model: /root/Downloads/qimsdk_samples/models/deeplab_xception-onnx-w8a8/deeplab_xception.onnx
- DeepLab precision: W8A8
- DeepLab execution provider: qnn
- DeepLab backend: /usr/lib/libQnnHtp.so
- Segmentation labels: /root/Downloads/qimsdk_samples/labels/dv3-argmax.json
- Segmentation postprocess module: deeplab-argmax
- QuickSRNet model: /root/Downloads/qimsdk_samples/models/quicksrnetlarge-onnx-float/quicksrnetlarge.onnx
- QuickSRNet precision: float
- QuickSRNet execution provider: qnn
- QuickSRNet backend: /usr/lib/libQnnHtp.so
- QuickSRNet performance mode: burst
- Super-resolution postprocess module: srnet
- ONNX external data files remain beside their ONNX models:
  - /root/Downloads/qimsdk_samples/models/yolox-onnx-w8a8/yolox.data
  - /root/Downloads/qimsdk_samples/models/deeplab_xception-onnx-w8a8/deeplab_xception.data
  - /root/Downloads/qimsdk_samples/models/quicksrnetlarge-onnx-float/quicksrnetlarge.data
- Use a five-tile composition with one original tile and one tile for each inference branch
