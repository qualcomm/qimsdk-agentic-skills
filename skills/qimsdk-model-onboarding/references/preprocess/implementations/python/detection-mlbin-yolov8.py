#!/usr/bin/env python3
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause-Clear
#
# Extracted verbatim (preprocess-only) from
# qimsdk/python/examples/reference-apps/qimsdk_ref_external_preprocess_detection_mlbin_yolov8.py
#
# Fused-bin (MLVideoTFLiteBin) custom preprocess. The conversion math is
# byte-identical to detection-yolov8.py; only the registration differs —
# no explicit engine=none is needed here (set_preprocess_handler() sets it
# automatically on the bin's internal mlpreprocess element).

from typing import List

import numpy as np

_scale_idx_cache: dict = {}


def _scale_indices(src_w: int, src_h: int, dst_w: int, dst_h: int):
    key = (src_w, src_h, dst_w, dst_h)
    idx = _scale_idx_cache.get(key)
    if idx is None:
        src_y_idx = np.minimum(src_h - 1, (np.arange(dst_h) * src_h) // dst_h)
        src_x_idx = np.minimum(src_w - 1, (np.arange(dst_w) * src_w) // dst_w)
        uv_y_idx = src_y_idx // 2
        uv_x_idx = (src_x_idx // 2) * 2
        idx = (src_y_idx, src_x_idx, uv_y_idx, uv_x_idx)
        _scale_idx_cache[key] = idx
    return idx


# NV12 -> int8 NHWC [1,H,W,3], zero-point rebase (sample-128), nearest-
# neighbor resize into the bin's preprocess output tensor the mlbin uses by
# default, letterbox fill -128.
def convert_nv12_to_nhwc_i8(planes: List[memoryview], info, destination, tensor: np.ndarray) -> bool:
    width, height = info.width, info.height
    if tensor.ndim != 4 or tensor.shape[0] != 1 or tensor.shape[3] != 3 or len(planes) < 2:
        print(
            f"preprocess failed: invalid input/output contract "
            f"| tensor.shape={tensor.shape} | planes={len(planes)}"
        )
        return False
    if tensor.dtype != np.int8:
        print(f"preprocess failed: expected int8 tensor | dtype={tensor.dtype}")
        return False
    out_h, out_w = tensor.shape[1], tensor.shape[2]
    if out_h == 0 or out_w == 0:
        print(f"preprocess failed: zero output size | out_wh={out_w}x{out_h}")
        return False

    y_stride = info.stride[0]
    uv_stride = info.stride[1]
    y_plane = np.frombuffer(planes[0], dtype=np.uint8).reshape(-1, y_stride)[:height, :width]
    uv_plane = np.frombuffer(planes[1], dtype=np.uint8).reshape(-1, uv_stride)[: (height + 1) // 2, :width]

    dst_x, dst_y, dst_w, dst_h = 0, 0, out_w, out_h
    if destination is not None:
        dst_x = max(0, destination.x)
        dst_y = max(0, destination.y)
        dst_w = max(1, min(destination.w, out_w - dst_x))
        dst_h = max(1, min(destination.h, out_h - dst_y))

    src_y_idx, src_x_idx, uv_y_idx, uv_x_idx = _scale_indices(width, height, dst_w, dst_h)

    y_sampled = y_plane[src_y_idx, :][:, src_x_idx].astype(np.int32)
    uv_rows = uv_plane[uv_y_idx, :]
    u_sampled = uv_rows[:, uv_x_idx].astype(np.int32)
    v_sampled = uv_rows[:, np.minimum(uv_x_idx + 1, width - 1)].astype(np.int32)

    np.subtract(y_sampled, 16, out=y_sampled)
    np.maximum(y_sampled, 0, out=y_sampled)
    np.multiply(y_sampled, 298, out=y_sampled)
    np.subtract(u_sampled, 128, out=u_sampled)  # d
    np.subtract(v_sampled, 128, out=v_sampled)  # e

    if dst_w != out_w or dst_h != out_h:
        tensor.fill(-128)

    dst = tensor[0, dst_y:dst_y + dst_h, dst_x:dst_x + dst_w, :]

    r = v_sampled * 409; r += y_sampled; r += 128; r >>= 8
    np.clip(r, 0, 255, out=r)
    dst[:, :, 0] = r - 128

    g = u_sampled * -100; g -= v_sampled * 208; g += y_sampled; g += 128; g >>= 8
    np.clip(g, 0, 255, out=g)
    dst[:, :, 1] = g - 128

    b = u_sampled * 516; b += y_sampled; b += 128; b >>= 8
    np.clip(b, 0, 255, out=b)
    dst[:, :, 2] = b - 128

    return True


def preprocess_callback(blits, output) -> bool:
    print(f"[external-preprocess][detection] called: blits={len(blits)}, tensors={output.info.n_tensors}")
    if not blits or output.info.n_tensors == 0:
        print(f"preprocess failed: empty blits or tensors | blits={len(blits)} | tensors={output.info.n_tensors}")
        return False

    first_blit = blits[0]
    info = first_blit.info
    if info is None:
        print("preprocess failed: blit has no video info")
        return False

    planes = first_blit.planes()
    if not planes:
        print(f"preprocess failed: image has no planes | wh={info.width}x{info.height}")
        return False

    tensor = output.get_tensor(0)
    if tensor is None:
        print("preprocess failed: output tensor 0 is unavailable")
        return False

    ok = convert_nv12_to_nhwc_i8(planes, info, first_blit.destination, tensor)
    if not ok:
        print("preprocess failed: conversion routine failed")
    return ok


# Registration (inside pipeline construction, before start()):
#
#   from qimsdk import MLVideoTFLiteBin
#
#   mlbin = (
#       MLVideoTFLiteBin("mlbin")
#       .set("inference-delegate", "external")
#       .set("inference-external-delegate-path", "libQnnTFLiteDelegate.so")
#       .set("inference-external-delegate-options", "QNNExternalDelegate,backend_type=htp;")
#       .set("inference-model", f"{model_base_path}/models/yolov8_det_quantized.tflite")
#       .set("postprocess-module", "yolov8")
#       .set("postprocess-labels", f"{model_base_path}/labels/yolov8.json")
#       .set_preprocess_handler(preprocess_callback)
#   )
#
# No explicit preprocess-engine=none is needed here: set_preprocess_handler()
# sets engine=none on the bin's internal mlpreprocess element. The C++
# example sets the property directly because its set_preprocess_handler()
# does not.
