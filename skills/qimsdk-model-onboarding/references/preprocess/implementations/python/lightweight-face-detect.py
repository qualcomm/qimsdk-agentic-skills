#!/usr/bin/env python3
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause-Clear
#
# Extracted verbatim (preprocess-only) from
# qimsdk/python/examples/reference-apps/qimsdk_ref_external_preprocess_lightweight_face_detect.py
#
# Standalone MLVConverter custom preprocess: NV12 -> uint8 luma-only
# [1,H,W,1] passthrough (no color conversion, Y plane only), nearest-
# neighbor resize via a cached index table, letterbox fill 0 (only when
# the blit's destination rect doesn't cover the whole tensor).

from typing import List

import numpy as np

_scale_idx_cache: dict = {}


def _scale_indices(src_w: int, src_h: int, dst_w: int, dst_h: int):
    key = (src_w, src_h, dst_w, dst_h)
    idx = _scale_idx_cache.get(key)
    if idx is None:
        src_y_idx = np.minimum(src_h - 1, (np.arange(dst_h) * src_h) // dst_h)
        src_x_idx = np.minimum(src_w - 1, (np.arange(dst_w) * src_w) // dst_w)
        idx = (src_y_idx, src_x_idx)
        _scale_idx_cache[key] = idx
    return idx


def convert_nv12_to_y8(planes: List[memoryview], info, destination, tensor: np.ndarray) -> bool:
    width, height = info.width, info.height
    if (tensor.ndim != 4 or tensor.shape[0] != 1 or tensor.shape[3] != 1
            or len(planes) < 1):
        print(
            f"preprocess failed: invalid input/output contract "
            f"| tensor.shape={tensor.shape} | planes={len(planes)}"
        )
        return False
    if tensor.dtype != np.uint8:
        print(f"preprocess failed: expected uint8 tensor | dtype={tensor.dtype}")
        return False
    out_h, out_w = tensor.shape[1], tensor.shape[2]
    if out_h == 0 or out_w == 0:
        print(f"preprocess failed: zero output size | out_wh={out_w}x{out_h}")
        return False

    y_stride = info.stride[0]
    y_plane = np.frombuffer(planes[0], dtype=np.uint8).reshape(-1, y_stride)[:height, :width]

    dst_x, dst_y, dst_w, dst_h = 0, 0, out_w, out_h
    if destination is not None:
        dst_x = max(0, destination.x)
        dst_y = max(0, destination.y)
        dst_w = max(1, min(destination.w, out_w - dst_x))
        dst_h = max(1, min(destination.h, out_h - dst_y))

    src_y_idx, src_x_idx = _scale_indices(width, height, dst_w, dst_h)
    y_sampled = y_plane[src_y_idx, :][:, src_x_idx]

    if dst_w != out_w or dst_h != out_h:
        tensor.fill(0)

    tensor[0, dst_y:dst_y + dst_h, dst_x:dst_x + dst_w, 0] = y_sampled

    return True


def preprocess_callback(blits, output) -> bool:
    print(f"[external-preprocess][face-detect] called: blits={len(blits)}, tensors={output.info.n_tensors}")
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

    ok = convert_nv12_to_y8(planes, info, first_blit.destination, tensor)
    if not ok:
        print("preprocess failed: conversion routine failed")
    return ok


# Registration (inside pipeline construction, before start()):
#
#   from qimsdk import MLVConverter
#
#   preprocessing = (
#       MLVConverter("preprocessing")
#       .set(engine="none")
#       .set_handler(preprocess_callback)
#   )
