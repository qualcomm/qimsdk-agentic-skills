#!/usr/bin/env python3
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause-Clear
#
# Extracted verbatim (preprocess-only) from
# qimsdk/python/examples/reference-apps/qimsdk_ref_external_preprocess_postprocess_clip_vqa.py
#
# Standalone MLVConverter custom preprocess building CLIP's dual
# image+text input tensor: a [1,224,224,3] float32 image tensor (centered
# square crop, bilinear resize to 224x224, BT.709 NV12->RGB, CLIP mean/std
# normalize) and a [1,CLIP_CAPTION_COUNT,77] int32 text tensor (CLIP BPE
# tokenizer over subject captions). Multi-tensor model: input tensor
# blocks are detected by shape (4-D -> image, 3-D -> text) and cached in
# a ClipState object shared with the (excluded here) postprocess callback.
#
# EXCLUDED on purpose (not real preprocess, or not a real API):
# make_postprocess_callback and its l2_normalize/softmax_n helpers
# (postprocess-only, owned by qimsdk-model-onboarding); make_frame_skip_probe
# and its registration via q1.output().add_buffer_probe(...) — neither
# add_buffer_probe nor a returned probe handle exist in this SDK snapshot,
# do not reuse that pattern; full pipeline construction, main(), and
# argparse argument parsing.

import re
from typing import Dict, List, Tuple

import numpy as np

CLIP_DIM = 224
CLIP_CONTEXT_LENGTH = 77
CLIP_SOT_ID = 49406
CLIP_EOT_ID = 49407
CLIP_N_MERGES = 48894

CLIP_CAPTION_COUNT = 5

# 3 subjects, 2 captions (positive/negative) each except the last, which
# only gets a positive caption (5 rows total): car+/-, person+/-, animal+.
CLIP_SUBJECTS = ("car", "person", "animal")

# CLIP per-channel normalization constants (RGB order).
CLIP_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
CLIP_STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)


# ---- CLIP BPE tokenizer -----------------------------------------------
#
# Faithful port of clip_tokenizer.c's algorithm (OpenAI's byte-level BPE),
# with one deliberate simplification: the reference tokenizer's token-split
# regex uses Unicode property escapes ([\p{L}]+, [\p{N}]) that require the
# third-party `regex` package: Python's stdlib `re` doesn't support them,
# and this SDK's examples have no third-party dependencies beyond numpy.
# Since actual usage here is English questions typed on stdin, letters/
# digits are restricted to plain ASCII ([a-zA-Z]+ / [0-9]) - this produces
# identical tokenization to the real pattern for ASCII input.
CLIP_TOKEN_PATTERN = re.compile(
    r"<\|startoftext\|>|<\|endoftext\|>|'s|'t|'re|'ve|'m|'ll|'d|"
    r"[a-zA-Z]+|[0-9]|[^\s a-zA-Z0-9]+",
    re.IGNORECASE,
)


def _build_byte_encoder() -> Dict[int, str]:
    # OpenAI's bytes_to_unicode(): printable bytes map to themselves, the
    # remaining 68 control/reserved bytes map to codepoints 256+n so every
    # byte has a stable, visible unicode representation.
    bs = list(range(ord("!"), ord("~") + 1)) + list(range(0xA1, 0xAD)) + list(range(0xAE, 0xFF + 1))
    cs = list(bs)
    n = 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    return {b: chr(c) for b, c in zip(bs, cs)}


class ClipTokenizer:
    """Byte-level BPE tokenizer matching OpenAI CLIP's simple_tokenizer.py."""

    def __init__(self, vocab_path: str) -> None:
        self.byte_encoder = _build_byte_encoder()
        self.encoder: Dict[str, int] = {}
        self.bpe_ranks: Dict[Tuple[str, str], int] = {}
        self.cache: Dict[str, str] = {}

        for idx, ch in self.byte_encoder.items():
            self.encoder[ch] = idx
            self.encoder[ch + "</w>"] = 256 + idx

        with open(vocab_path, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()

        merges = lines[1:1 + CLIP_N_MERGES]
        if len(merges) != CLIP_N_MERGES:
            raise ValueError(
                f"CLIP vocab truncated: expected {CLIP_N_MERGES} merge lines, "
                f"got {len(merges)} in '{vocab_path}'"
            )

        for rank, line in enumerate(merges):
            first, second = line.split(" ")
            self.bpe_ranks[(first, second)] = rank
            self.encoder[first + second] = 512 + rank

        self.encoder["<|startoftext|>"] = CLIP_SOT_ID
        self.encoder["<|endoftext|>"] = CLIP_EOT_ID

    def _bpe(self, token: str) -> str:
        cached = self.cache.get(token)
        if cached is not None:
            return cached

        word = list(token)
        if not word:
            return ""
        word[-1] = word[-1] + "</w>"

        while len(word) > 1:
            best_rank = None
            best_i = -1
            for i in range(len(word) - 1):
                rank = self.bpe_ranks.get((word[i], word[i + 1]))
                if rank is not None and (best_rank is None or rank < best_rank):
                    best_rank = rank
                    best_i = i
            if best_rank is None:
                break

            first, second = word[best_i], word[best_i + 1]
            new_word: List[str] = []
            i = 0
            while i < len(word):
                if i + 1 < len(word) and word[i] == first and word[i + 1] == second:
                    new_word.append(first + second)
                    i += 2
                else:
                    new_word.append(word[i])
                    i += 1
            word = new_word

        result = " ".join(word)
        self.cache[token] = result
        return result

    def _encode_token(self, token: str, ids: List[int]) -> None:
        mapped = "".join(self.byte_encoder[b] for b in token.encode("utf-8"))
        for symbol in self._bpe(mapped).split(" "):
            token_id = self.encoder.get(symbol)
            if token_id is None:
                print(f"clip: unknown bpe symbol '{symbol}'")
                continue
            ids.append(token_id)

    def tokenize(self, text: str, context_length: int = CLIP_CONTEXT_LENGTH) -> np.ndarray:
        cleaned = " ".join((text or "").split()).strip().lower()

        ids: List[int] = []
        for match in CLIP_TOKEN_PATTERN.finditer(cleaned):
            token = match.group(0)
            if token:
                self._encode_token(token, ids)

        out_ids = np.zeros(context_length, dtype=np.int32)
        n_used = min(len(ids), context_length - 2)
        out_ids[0] = CLIP_SOT_ID
        if n_used > 0:
            out_ids[1:1 + n_used] = ids[:n_used]
        out_ids[1 + n_used] = CLIP_EOT_ID
        return out_ids


# ---- CLIP preprocess (NV12 video frame -> [1,224,224,3] float32 tensor) ----
#
# Numpy-vectorized port of clip_preprocess_core.c's algorithm (centered
# square crop, bilinear resize to 224x224, BT.709 NV12->RGB, CLIP mean/std
# normalize) - not a line-by-line translation, since a Python per-pixel
# loop over 224x224 x4-neighbor bilinear samples would be far too slow.
# Follows the same index-cache + in-place int32 arithmetic style already
# used by qimsdk_test_external_preprocess_detection_yolov8.py.
_clip_scale_idx_cache: dict = {}


def _clip_scale_indices(width: int, height: int):
    key = (width, height)
    idx = _clip_scale_idx_cache.get(key)
    if idx is None:
        side = min(width, height)
        crop_x = (width - side) // 2
        crop_y = (height - side) // 2
        scale = side / CLIP_DIM

        dst = np.arange(CLIP_DIM, dtype=np.float64)
        fs = (dst + 0.5) * scale - 0.5
        s0 = np.floor(fs).astype(np.int64)
        w = (fs - s0).astype(np.float32)
        s1 = s0 + 1

        w = np.where(s0 < 0, 0.0, w).astype(np.float32)
        s0 = np.clip(s0, 0, side - 1)
        s1 = np.clip(s1, 0, side - 1)

        idx = (crop_x + s0, crop_x + s1, w, crop_y + s0, crop_y + s1, w)
        _clip_scale_idx_cache[key] = idx
    return idx


def _nv12_bilinear_rgb(y_plane: np.ndarray, uv_plane: np.ndarray, width: int, height: int) -> np.ndarray:
    sx0, sx1, wx, sy0, sy1, wy = _clip_scale_indices(width, height)

    # Sample the 4 bilinear-neighbour Y/UV values for every output pixel via
    # a row-then-column gather (avoids np.ix_()'s full 2D outer product).
    y00 = y_plane[sy0, :][:, sx0].astype(np.int32)
    y01 = y_plane[sy0, :][:, sx1].astype(np.int32)
    y10 = y_plane[sy1, :][:, sx0].astype(np.int32)
    y11 = y_plane[sy1, :][:, sx1].astype(np.int32)

    uv_y0 = sy0 // 2
    uv_y1 = sy1 // 2
    uv_x0 = (sx0 // 2) * 2
    uv_x1 = (sx1 // 2) * 2

    u00 = uv_plane[uv_y0, :][:, uv_x0].astype(np.int32)
    u01 = uv_plane[uv_y0, :][:, uv_x1].astype(np.int32)
    u10 = uv_plane[uv_y1, :][:, uv_x0].astype(np.int32)
    u11 = uv_plane[uv_y1, :][:, uv_x1].astype(np.int32)

    v00 = uv_plane[uv_y0, :][:, uv_x0 + 1].astype(np.int32)
    v01 = uv_plane[uv_y0, :][:, uv_x1 + 1].astype(np.int32)
    v10 = uv_plane[uv_y1, :][:, uv_x0 + 1].astype(np.int32)
    v11 = uv_plane[uv_y1, :][:, uv_x1 + 1].astype(np.int32)

    def nv12_to_rgb(yv, uv, vv):
        c = yv - 16
        d = uv - 128
        e = vv - 128
        c_scaled = c * 298
        r = np.clip((c_scaled + 459 * e + 128) >> 8, 0, 255)
        g = np.clip((c_scaled - 55 * d - 136 * e + 128) >> 8, 0, 255)
        b = np.clip((c_scaled + 541 * d + 128) >> 8, 0, 255)
        return r, g, b

    r00, g00, b00 = nv12_to_rgb(y00, u00, v00)
    r01, g01, b01 = nv12_to_rgb(y01, u01, v01)
    r10, g10, b10 = nv12_to_rgb(y10, u10, v10)
    r11, g11, b11 = nv12_to_rgb(y11, u11, v11)

    wx_col = wx[np.newaxis, :]
    wy_row = wy[:, np.newaxis]

    def bilinear(p00, p01, p10, p11):
        top = p00 * (1.0 - wx_col) + p01 * wx_col
        bot = p10 * (1.0 - wx_col) + p11 * wx_col
        return top * (1.0 - wy_row) + bot * wy_row

    r = bilinear(r00, r01, r10, r11)
    g = bilinear(g00, g01, g10, g11)
    b = bilinear(b00, b01, b10, b11)

    return np.stack([r, g, b], axis=-1)


def convert_nv12_to_clip_tensor(planes: List[memoryview], info, tensor: np.ndarray) -> bool:
    if tensor.ndim != 4 or tensor.shape[0] != 1 or tensor.shape[1] != CLIP_DIM \
            or tensor.shape[2] != CLIP_DIM or tensor.shape[3] != 3 or len(planes) < 2:
        print(
            f"clip preprocess failed: invalid input/output contract "
            f"| tensor.shape={tensor.shape} | planes={len(planes)}"
        )
        return False

    width, height = info.width, info.height
    y_stride = info.stride[0]
    uv_stride = info.stride[1]
    y_plane = np.frombuffer(planes[0], dtype=np.uint8).reshape(-1, y_stride)[:height, :width]
    uv_plane = np.frombuffer(planes[1], dtype=np.uint8).reshape(-1, uv_stride)[: (height + 1) // 2, :width]

    rgb = _nv12_bilinear_rgb(y_plane, uv_plane, width, height)
    normalized = (rgb / 255.0 - CLIP_MEAN) / CLIP_STD
    tensor[0] = normalized.astype(np.float32)
    return True


# ---- CLIP caption helpers (near-verbatim port of clip_answer.c) --------
#
# Shared with the postprocess callback so the printed captions always
# match what was actually tokenized and fed to the model.

_SUBJECT_LEADS = (
    "is there a ", "is there an ", "is there ", "are there ",
    "do you see a ", "do you see an ", "do you see ",
    "can you see a ", "can you see an ", "can you see ",
    "is this a ", "is this an ", "is this ", "is it a ", "is it an ",
    "is it ", "does this show a ", "does this show an ", "does this show ",
)


def extract_subject(question: str) -> str:
    cleaned = " ".join(question.lower().split()).strip()

    for lead in _SUBJECT_LEADS:
        if cleaned.startswith(lead):
            cleaned = cleaned[len(lead):]
            break

    cleaned = cleaned.rstrip("?.").strip()
    return cleaned if cleaned else "object"


def positive_caption(subject: str) -> str:
    return f"photo containing {subject}"


def negative_caption(subject: str) -> str:
    return f"photo not containing {subject}"


def build_caption(idx: int) -> str:
    """Builds the caption for text-tensor row idx (0..CLIP_CAPTION_COUNT-1),
    using the same CLIP_SUBJECTS[idx // 2] / idx % 2 (positive/negative)
    scheme the preprocess callback uses to fill every row of the text
    tensor. Shared with the postprocess callback so the printed captions
    always match what was actually tokenized and fed to the model."""
    prompt = f"Do you see {CLIP_SUBJECTS[idx // 2]}?"
    subject = extract_subject(prompt)
    return positive_caption(subject) if idx % 2 == 0 else negative_caption(subject)


# ---- Shared preprocess/postprocess state --------------------------------

class ClipState:
    """Bridges the per-frame preprocess and postprocess callbacks, which
    run on different queue-decoupled pipeline threads. Caches the detected
    image/text tensor block indices (both input and output side) after the
    first frame, since the DLC's own tensor enumeration order is fixed for
    the life of the pipeline."""

    def __init__(self) -> None:
        # Detected once, from the negotiated input tensor shapes.
        self.image_block: int | None = None
        self.text_block: int | None = None

        # Detected once, from the model's output tensor shapes. Only read/
        # written by the (excluded here) postprocess callback.
        self.out_image_block: int | None = None
        self.out_text_block: int | None = None


# ---- MLVConverter preprocess callback -----------------------------------
#
# Fills the CLIP model's two input tensors in place:
#
#   - image tensor [1,224,224,3] FLOAT32: from the incoming NV12 frame.
#   - text tensor [1,CLIP_CAPTION_COUNT,77] INT32: CLIP_CAPTION_COUNT
#     captions built from CLIP_SUBJECTS (two per subject - positive and
#     negative - except the last subject, which only gets a positive
#     caption), tokenized with the CLIP BPE tokenizer and written one row
#     per caption.

def make_preprocess_callback(state: ClipState, tokenizer: ClipTokenizer):

    def preprocess_callback(blits, output) -> bool:
        if not blits or output.info.n_tensors != 2:
            print(
                f"clip preprocess failed: expected 2 output tensors, "
                f"got {output.info.n_tensors if blits else 0}"
            )
            return False

        if state.image_block is None:
            # Detect which input block is the [1,224,224,3] image tensor
            # and which is the [1,CLIP_CAPTION_COUNT,77] text tensor, by
            # shape - the DLC's own input enumeration order is not
            # guaranteed.
            for i in (0, 1):
                dims = output.info.n_dimensions[i]
                if dims == 4:
                    state.image_block = i
                elif dims == 3:
                    state.text_block = i

            if state.image_block is None or state.text_block is None:
                print(
                    f"clip preprocess failed: could not identify image/text "
                    f"tensor blocks by shape (dims={list(output.info.n_dimensions)})"
                )
                return False

        first_blit = blits[0]
        info = first_blit.info
        if info is None:
            print("clip preprocess failed: blit has no video info")
            return False

        planes = first_blit.planes()
        if not planes:
            print("clip preprocess failed: image has no planes")
            return False

        image_tensor = output.get_tensor(state.image_block)
        if not convert_nv12_to_clip_tensor(planes, info, image_tensor):
            return False

        text_tensor = output.get_tensor(state.text_block)
        text_view = text_tensor.view(np.int32).reshape(CLIP_CAPTION_COUNT, CLIP_CONTEXT_LENGTH)
        for idx in range(CLIP_CAPTION_COUNT):
            caption = build_caption(idx)
            text_view[idx, :] = tokenizer.tokenize(caption)

        return True

    return preprocess_callback


# Registration (inside pipeline construction, before start()):
#
#   from qimsdk import MLVConverter
#
#   tokenizer = ClipTokenizer(f"{model_base_path}/models/bpe_simple_vocab_16e6.txt")
#   state = ClipState()
#   preprocessing = (
#       MLVConverter("preprocessing")
#       .set(engine="none")
#       .set_handler(make_preprocess_callback(state, tokenizer))
#   )
#
# `state` must outlive the pipeline — it is also read/written by the
# (excluded here) postprocess callback via its out_image_block/
# out_text_block attributes, which this preprocess-only extract does not
# use.
