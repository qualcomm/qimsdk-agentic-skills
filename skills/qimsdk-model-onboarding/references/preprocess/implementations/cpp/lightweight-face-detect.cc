/* Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
 * SPDX-License-Identifier: BSD-3-Clause-Clear
 *
 * Extracted verbatim (preprocess-only) from
 * qimsdk/cpp/examples/reference-apps/qimsdk_ref_external_preprocess_lightweight_face_detect/main.cc
 *
 * Standalone MLVConverter custom preprocess: NV12 -> uint8 luma-only
 * [1,H,W,1] passthrough (no color conversion, Y plane only), nearest-
 * neighbor resize, letterbox fill 0. Uses thread_local row-caching because
 * dma-buf/decoder memory reads are slow and strided on-device.
 */

#include <algorithm>
#include <cstdint>
#include <iostream>
#include <vector>

#include <qti/qimsdk.h>

using qti::MLFrame;
using qti::MLTensor;
using qti::MLTensorType;
using qti::MLVConverter;
using qti::MLVideoBlit;
using qti::MLVideoBlits;
using qti::MLVideoImage;

bool convert_nv12_to_y8(const MLVideoImage& image,
                             const MLVideoBlit* blit,
                             MLTensor& tensor) {
  if (tensor.type != MLTensorType::UInt8 || tensor.data == nullptr ||
      tensor.dimensions.size() != 4 || tensor.dimensions[0] != 1 ||
      tensor.dimensions[3] != 1 || image.format != "NV12" ||
      image.planes.empty() || image.width == 0 || image.height == 0) {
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
  const size_t needed = static_cast<size_t>(out_h) * out_w;
  if (tensor.size < needed) {
    std::cout << "preprocess failed: output tensor too small" << std::endl;
    return false;
  }
  const auto* y_plane = static_cast<const uint8_t*>(image.planes[0].data);
  const int y_stride = image.planes[0].stride;
  if (!y_plane || y_stride <= 0) {
    std::cout << "preprocess failed: invalid plane data" << std::endl;
    return false;
  }
  auto* dst_buf = static_cast<uint8_t*>(tensor.data);
  std::fill(dst_buf, dst_buf + needed, static_cast<uint8_t>(0));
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
  static thread_local std::vector<int> src_x_table;
  src_x_table.resize(dst_w);
  for (int x = 0; x < dst_w; ++x) {
    src_x_table[x] = std::min(src_w - 1, (x * src_w) / dst_w);
  }
  static thread_local std::vector<uint8_t> row_buf;
  row_buf.resize(src_w);
  int cached_src_y = -1;
  for (int y = 0; y < dst_h; ++y) {
    const int out_y = dst_y + y;
    const int src_y = std::min(src_h - 1, (y * src_h) / dst_h);
    if (src_y != cached_src_y) {
      std::copy(y_plane + src_y * y_stride, y_plane + src_y * y_stride + src_w, row_buf.begin());
      cached_src_y = src_y;
    }
    const size_t out_row = static_cast<size_t>(out_y) * out_w + dst_x;
    for (int x = 0; x < dst_w; ++x) {
      dst_buf[out_row + x] = row_buf[src_x_table[x]];
    }
  }
  return true;
}

// Registration (inside pipeline construction, before PLAYING):
//
//   MLVConverter preprocessing("preprocess");
//   preprocessing.set("engine", "none");
//   preprocessing.set_handler(
//       [](const MLVideoBlits& blits, MLFrame& output) {
//         std::cout << "[external-preprocess][face-detect] called: "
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
//         const bool ok = convert_nv12_to_y8(image, &first_blit, output.tensors.front());
//         if (!ok) { std::cout << "preprocess failed: conversion routine failed" << std::endl; }
//         return ok;
//       });
