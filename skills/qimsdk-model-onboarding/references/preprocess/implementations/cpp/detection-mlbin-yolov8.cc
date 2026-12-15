/* Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
 * SPDX-License-Identifier: BSD-3-Clause-Clear
 *
 * Extracted verbatim (preprocess-only) from
 * qimsdk/cpp/examples/reference-apps/qimsdk_ref_external_preprocess_detection_mlbin_yolov8/main.cc
 *
 * Fused-bin (MLVideoTFLiteBin) custom preprocess. The conversion math is
 * byte-identical to detection-yolov8.cc; only the registration differs
 * (bin's prefixed "preprocess-engine" property, set_preprocess_handler()).
 */

#include <algorithm>
#include <cstdint>
#include <iostream>

#include <qti/qimsdk.h>

using qti::MLFrame;
using qti::MLTensor;
using qti::MLTensorType;
using qti::MLVideoBlit;
using qti::MLVideoBlits;
using qti::MLVideoImage;
using qti::MLVideoTFLiteBin;

inline uint8_t clamp_u8(int value) {
  if (value < 0) return 0;
  if (value > 255) return 255;
  return static_cast<uint8_t>(value);
}

// BT.601 limited-range YUV to full-range RGB, in fixed point (8-bit shift).
inline void nv12_to_rgb(uint8_t y, uint8_t u, uint8_t v,
                        uint8_t& r, uint8_t& g, uint8_t& b) {
  const int c = static_cast<int>(y) - 16;
  const int d = static_cast<int>(u) - 128;
  const int e = static_cast<int>(v) - 128;
  const int c_scaled = std::max(0, c) * 298;
  r = clamp_u8((c_scaled + 409 * e + 128) >> 8);
  g = clamp_u8((c_scaled - 100 * d - 208 * e + 128) >> 8);
  b = clamp_u8((c_scaled + 516 * d + 128) >> 8);
}

// NV12 -> int8 NHWC [1,H,W,3], zero-point rebase (sample-128), nearest-
// neighbor resize into the bin's internal preprocess output GstMLFrame
// block, letterbox fill -128.
bool convert_nv12_to_nhwc_i8(const MLVideoImage& image,
                             const MLVideoBlit* blit,
                             MLTensor& tensor) {
  if (tensor.type != MLTensorType::Int8 || tensor.data == nullptr ||
      tensor.dimensions.size() != 4 || tensor.dimensions[0] != 1 ||
      tensor.dimensions[3] != 3 || image.format != "NV12" ||
      image.planes.size() < 2 || image.width == 0 || image.height == 0) {
    std::cout << "preprocess failed: invalid input/output contract"
              << std::endl;
    return false;
  }
  const uint32_t out_h = tensor.dimensions[1];
  const uint32_t out_w = tensor.dimensions[2];
  if (out_h == 0 || out_w == 0) {
    std::cout << "preprocess failed: zero output size" << std::endl;
    return false;
  }
  const size_t needed = static_cast<size_t>(out_h) * out_w * 3;
  if (tensor.size < needed) {
    std::cout << "preprocess failed: output tensor too small" << std::endl;
    return false;
  }
  const auto* y_plane = static_cast<const uint8_t*>(image.planes[0].data);
  const auto* uv_plane = static_cast<const uint8_t*>(image.planes[1].data);
  const int y_stride = image.planes[0].stride;
  const int uv_stride = image.planes[1].stride;
  if (!y_plane || !uv_plane || y_stride <= 0 || uv_stride <= 0) {
    std::cout << "preprocess failed: invalid plane data" << std::endl;
    return false;
  }
  auto* dst_i8 = static_cast<int8_t*>(tensor.data);
  std::fill(dst_i8, dst_i8 + needed, static_cast<int8_t>(-128));
  int dst_x = 0, dst_y = 0;
  int dst_w = static_cast<int>(out_w), dst_h = static_cast<int>(out_h);
  if (blit) {
    dst_x = std::max(0, blit->destination.x);
    dst_y = std::max(0, blit->destination.y);
    dst_w = std::max(1, std::min<int>(blit->destination.w, static_cast<int>(out_w) - dst_x));
    dst_h = std::max(1, std::min<int>(blit->destination.h, static_cast<int>(out_h) - dst_y));
  }
  const int src_w = static_cast<int>(image.width);
  const int src_h = static_cast<int>(image.height);
  for (int y = 0; y < dst_h; ++y) {
    const int out_y = dst_y + y;
    const int src_y = std::min(src_h - 1, (y * src_h) / dst_h);
    for (int x = 0; x < dst_w; ++x) {
      const int out_x = dst_x + x;
      const int src_x = std::min(src_w - 1, (x * src_w) / dst_w);
      const uint8_t yv = y_plane[src_y * y_stride + src_x];
      const int uv_y = src_y / 2;
      const int uv_x = (src_x / 2) * 2;
      const uint8_t u = uv_plane[uv_y * uv_stride + uv_x];
      const uint8_t v = uv_plane[uv_y * uv_stride + std::min(uv_x + 1, src_w - 1)];
      uint8_t r = 0, g = 0, b = 0;
      nv12_to_rgb(yv, u, v, r, g, b);
      const size_t out_idx = (static_cast<size_t>(out_y) * out_w + out_x) * 3;
      dst_i8[out_idx + 0] = static_cast<int8_t>(static_cast<int>(r) - 128);
      dst_i8[out_idx + 1] = static_cast<int8_t>(static_cast<int>(g) - 128);
      dst_i8[out_idx + 2] = static_cast<int8_t>(static_cast<int>(b) - 128);
    }
  }
  return true;
}

// Registration (inside pipeline construction, before PLAYING):
//
//   MLVideoTFLiteBin mlbin("mlbin");
//   mlbin.set("preprocess-engine", "none");  // NOT "engine" — the bin prefixes it
//   mlbin.set("inference-delegate", "external");
//   mlbin.set("inference-external-delegate-path", "libQnnTFLiteDelegate.so");
//   mlbin.set("inference-external-delegate-options", "QNNExternalDelegate,backend_type=htp;");
//   mlbin.set("inference-model", model_base_path + "/models/yolov8_det_quantized.tflite");
//   mlbin.set("postprocess-module", "yolov8");
//   mlbin.set("postprocess-labels", model_base_path + "/labels/yolov8.json");
//   mlbin.set_preprocess_handler(
//       [](const MLVideoBlits& blits, MLFrame& output) {
//         std::cout << "[external-preprocess][detection] called: "
//                   << "blits=" << blits.entries.size()
//                   << ", tensors=" << output.tensors.size() << std::endl;
//         if (blits.entries.empty() || output.tensors.empty()) {
//           std::cout << "preprocess failed: empty blits or tensors" << std::endl;
//           return false;
//         }
//         const MLVideoBlit& first_blit = blits.entries.front();
//         const MLVideoImage& image = first_blit.image;
//         if (image.planes.empty()) {
//           std::cout << "preprocess failed: image has no planes" << std::endl;
//           return false;
//         }
//         const bool ok = convert_nv12_to_nhwc_i8(image, &first_blit, output.tensors.front());
//         if (!ok) { std::cout << "preprocess failed: conversion routine failed" << std::endl; }
//         return ok;
//       });
