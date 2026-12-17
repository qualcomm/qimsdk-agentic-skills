#!/usr/bin/env python3
# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause-Clear
"""Map a measured model signature to a candidate IMSDK post-process type.

Reads the JSON written by inspect_model.py and suggests:
  - the IMSDK post-process type (one of eight)
  - a candidate built-in module to REUSE, when one plausibly fits
  - the facts that still must be sourced before code can be written

This is an ADVISOR, not an oracle. Tensor shapes cannot reveal box convention,
coordinate scale, score activation, NMS presence, or class index base -- those
come from references/decode-recipes.md, the model's reference implementation, or
the user. Confirm every verdict against references/signature-taxonomy.md.

Usage:
    python3 classify_signature.py model-io.json
    python3 classify_signature.py model-io.json --json verdict.json
"""

import argparse
import json
import sys

# The eight valid Caps() "type" values, with the std::any payload each requires.
# This is what Process() actually casts `output` to, confirmed by reading every
# shipped module's Process() -- NOT the doubly-nested *Prediction typedefs that
# qti-ml-post-process.h also defines for batch-of-frames use at the pipeline
# level; Process() itself never sees those.
TYPE_PAYLOADS = {
    "object-detection": "ObjectDetections (vector<ObjectDetection>)",
    "pose-estimation": "PoseEstimations (vector<PoseEstimation>)",
    "image-classification": "ImageClassifications (vector<ImageClassification>)",
    "audio-classification": "AudioClassifications (vector<AudioClassification>)",
    "image-segmentation": "Segmentations (vector<Segmentation>)",
    "depth-estimation": "DepthMaps (vector<DepthMap>)",
    "super-resolution": "VideoFrame (pre-allocated -- fill planes[].data in place)",
    "tensor": "Tensors (pre-allocated -- memcpy into existing .data, don't push_back)",
}

# Facts no signature can reveal. Emitted per type so the caller knows what is
# still missing before any decode code is legitimate.
UNKNOWABLE = {
    "object-detection": [
        "box convention (xyxy corners vs xywh centre vs ltwh)",
        "coordinate scale (normalized 0..1 vs input pixels)",
        "score activation (raw logits vs sigmoid vs softmax already applied)",
        "whether NMS already ran inside the graph",
        "class index base (0-based vs 1-based with background at 0)",
    ],
    "pose-estimation": [
        "keypoint order and names",
        "skeleton link list",
        "coordinate scale and whether heatmap argmax needs sub-pixel refinement",
    ],
    "image-classification": [
        "whether softmax is already applied (sum a real inference to check)",
        "label file class count agreement (watch for a background class)",
    ],
    "audio-classification": [
        "whether softmax is already applied",
        "for per-timestep outputs, the collapse/CTC decoding rule",
    ],
    "image-segmentation": [
        "whether argmax already ran",
        "label and color mapping per mask index",
    ],
    "depth-estimation": [
        "whether values are relative/disparity or metric",
        "normalization policy for display",
    ],
    "super-resolution": [
        "output channel order and value range",
        "target VideoFormat and plane strides",
    ],
    "tensor": [],
}


def is_int_shape(shape):
    return all(isinstance(dim, int) for dim in shape)


def numeric_shape(shape):
    """Drop symbolic dims so heuristics can still run on partial ONNX shapes."""
    return [dim for dim in shape if isinstance(dim, int)]


def classify(tensors):
    """Return a list of (confidence, type, module, rationale) candidates."""
    inputs = [t for t in tensors if t["direction"] == "input"]
    outputs = [t for t in tensors if t["direction"] == "output"]

    if not outputs:
        return []

    shapes = [numeric_shape(t["shape"]) for t in outputs]
    n_out = len(outputs)
    candidates = []

    audio_input = is_audio_input(inputs)

    # ---- object detection ------------------------------------------------
    if n_out == 3:
        box, score, cls = shapes[0], shapes[1], shapes[2]
        if (len(box) == 3 and box[-1] == 4 and len(score) == 2
                and len(cls) == 2 and box[1] == score[1] == cls[1]):
            candidates.append((
                "high", "object-detection", "yolov8",
                "3-tensor split layout: boxes [1,N,4] + scores [1,N] + "
                "classes [1,N] with N=%d. This is the standard AI Hub detector "
                "export; module=yolov8 declares a matching triple-block "
                "alternative, so REUSE is likely -- verify its caps ranges "
                "cover N=%d." % (box[1], box[1])))

    if n_out == 4:
        if (len(shapes[0]) == 3 and shapes[0][-1] == 4
                and len(shapes[3]) <= 2):
            candidates.append((
                "high", "object-detection", "ssd-mobilenet",
                "4 tensors ending in a scalar count: the TFLite "
                "Detection_PostProcess op signature (boxes/classes/scores/"
                "count). Boxes are normalized [ymin,xmin,ymax,xmax]; iterate "
                "only to count[0]."))

    if n_out == 2:
        first, second = shapes[0], shapes[1]
        if (len(first) == 3 and first[1] == 4 and len(second) == 3
                and first[2] == second[2]):
            candidates.append((
                "high", "object-detection", "yolov8",
                "dual-block layout: boxes [1,4,N] + scores [1,C,N] with N=%d, "
                "C=%d. module=yolov8 declares a matching alternative. Boxes "
                "are xywh centre form; NMS is required."
                % (first[2], second[1])))

    if n_out == 1:
        shape = shapes[0]
        if len(shape) == 3:
            # Fused block: one axis is 4+C, the other is N (large).
            if shape[1] > 64 and 5 <= shape[2] <= 1100:
                candidates.append((
                    "medium", "object-detection", "yolov8",
                    "single [1,N,4+C] box-major fused block (N=%d, 4+C=%d). "
                    "Boxes are xywh centre; class is argmax over C; NMS "
                    "required. Confirm the axis roles before indexing."
                    % (shape[1], shape[2])))
            elif shape[2] > 64 and 5 <= shape[1] <= 1100:
                candidates.append((
                    "medium", "object-detection", "yolov8",
                    "single [1,4+C,N] channel-major fused block (4+C=%d, "
                    "N=%d). Channel stride is N, not 1 -- indexing this as "
                    "box-major reads garbage without crashing."
                    % (shape[1], shape[2])))
            if shape[2] == 6:
                candidates.append((
                    "medium", "object-detection", None,
                    "single [1,N,6] tensor: likely post-NMS rows of "
                    "[x1,y1,x2,y2,score,class]. Already thresholded; stop at "
                    "the first all-zero row. No built-in module targets this "
                    "layout directly."))
            if shape[2] == 5:
                candidates.append((
                    "low", "object-detection", None,
                    "single [1,N,5] tensor: could be oriented boxes "
                    "(x,y,w,h,angle) or [box+score]. No built-in module "
                    "handles oriented boxes -- resolve from the model's docs."))

    # ---- pose ------------------------------------------------------------
    for index, shape in enumerate(shapes):
        if len(shape) == 3 and shape[2] in (2, 3) and 3 <= shape[1] <= 200:
            candidates.append((
                "medium", "pose-estimation", None,
                "output %d is [1,K,%d] with K=%d: direct keypoint regression. "
                "Keypoint order and skeleton links are model-specific and not "
                "derivable from the shape." % (index, shape[2], shape[1])))
        # Keypoint heatmaps: a stack of per-keypoint spatial maps. Channel
        # counts of 1/3/4 are image channels, not keypoints, and heatmap grids
        # are small (stride 4 of the input), which separates them from an
        # upscaled image output.
        if (len(shape) == 4 and 5 <= shape[3] <= 200
                and shape[1] == shape[2] and 8 <= shape[1] <= 256):
            channels = shape[3]
            known = channels in KEYPOINT_COUNTS
            candidates.append((
                "medium" if known else "low",
                "pose-estimation", "hrnet",
                "output %d is [1,%d,%d,%d]: %d spatial maps on a small square "
                "grid, consistent with per-keypoint heatmaps%s. Argmax each "
                "channel; module=hrnet targets this family. This shape is also "
                "consistent with %d-class segmentation logits -- resolve from "
                "the model's documented task."
                % (index, shape[1], shape[2], channels, channels,
                   " (%d is a known keypoint-set size)" % channels if known
                   else "", channels)))

    # ---- classification --------------------------------------------------
    if n_out == 1:
        shape = shapes[0]
        squeezed = [dim for dim in shape if dim != 1]
        if len(squeezed) == 1 and squeezed[0] >= 2:
            kind = "audio-classification" if audio_input else "image-classification"
            module = None if audio_input else "mobilenet / mobilenet-softmax"
            candidates.append((
                "high", kind, module,
                "single [1,C] output with C=%d: classifier logits or "
                "probabilities. Choose mobilenet (already normalized) vs "
                "mobilenet-softmax (needs softmax) by summing one real "
                "inference -- sum ~1.0 means already softmaxed. Verify C "
                "against the label file length." % squeezed[0]))
        if len(shape) == 3 and audio_input:
            candidates.append((
                "medium", "audio-classification", None,
                "[1,T,C] per-timestep logits with an audio input: CTC-style "
                "output needing a collapse/decode rule (wave2vec family)."))

    # ---- segmentation / depth / super-resolution -------------------------
    if n_out == 1:
        shape = shapes[0]
        dtype = str(outputs[0]["dtype"]).lower()
        integral = any(tag in dtype for tag in ("int", "uint"))
        input_hw = largest_spatial(inputs)

        if len(shape) == 4 and shape[1] > 8 and shape[2] > 8:
            channels = shape[3]
            out_hw = (shape[1], shape[2])

            # An image-shaped output (1/3/4 channels) is a picture, not a mask.
            if channels in (3, 4):
                upscaled = (input_hw is not None
                            and out_hw[0] > input_hw[0]
                            and out_hw[1] > input_hw[1])
                factor = ("%.3gx" % (out_hw[0] / input_hw[0])
                          if upscaled else "unknown")
                candidates.append((
                    "high" if upscaled else "medium",
                    "super-resolution", "srnet",
                    "[1,%d,%d,%d] image-shaped output%s: an image, not a mask. "
                    "Scale factor vs input: %s. Written into a VideoFrame -- "
                    "honour each plane's stride, which is not always "
                    "width*bpp."
                    % (shape[1], shape[2], channels,
                       " larger than the input" if upscaled else "",
                       factor)))
            elif channels > 4:
                if channels > 40 or channels in SEGMENTATION_CLASS_COUNTS:
                    confidence = "high" if channels > 40 else "medium"
                else:
                    confidence = "low"
                candidates.append((
                    confidence, "image-segmentation", "deeplab-argmax",
                    "[1,H,W,C] with C=%d over a %dx%d grid: per-pixel class "
                    "logits needing argmax. n_rows/n_columns come from the "
                    "MASK dims (%d/%d), not the input image.%s"
                    % (channels, shape[2], shape[1], shape[1], shape[2],
                       "" if channels > 40 else
                       " A small channel count on a square grid is also "
                       "consistent with keypoint heatmaps -- see the pose "
                       "candidate.")))

        if (len(shape) == 3 or (len(shape) == 4 and shape[3] == 1)) \
                and len(shape) >= 3 and shape[1] > 8 and shape[2] > 8 \
                and is_plausible_spatial_map(shape[1], shape[2]):
            if integral:
                candidates.append((
                    "medium", "image-segmentation", "deeplab-argmax",
                    "single-channel INTEGER map %dx%d: argmax already applied, "
                    "so these are mask class indices. An integer map is almost "
                    "never depth." % (shape[2], shape[1])))
            else:
                candidates.append((
                    "medium", "depth-estimation", "midas-v2",
                    "single-channel FLOAT map %dx%d: continuous per-pixel "
                    "values, i.e. depth/disparity (usually relative, not "
                    "metric). Same shape as a binary mask -- distinguish by "
                    "the model's documented task."
                    % (shape[2], shape[1])))

    # ---- fallback --------------------------------------------------------
    candidates.append((
        "fallback", "tensor", "tensor",
        "Always available: type 'tensor' passes raw tensors to the app. Use as "
        "a staging step while decode logic is unconfirmed, or when the result "
        "feeds another model rather than a renderer."))

    return candidates


def is_audio_input(inputs):
    """Audio vs image is decided by the INPUT tensor, not the output."""
    for tensor in inputs:
        shape = numeric_shape(tensor["shape"])
        squeezed = [dim for dim in shape if dim != 1]
        # An image input has a channel axis of 1/3/4 alongside two large dims.
        if len(squeezed) >= 3:
            return False
        # [samples] or [frames, mels] with no channel axis reads as audio.
        if len(squeezed) in (1, 2):
            return True
    return False


def is_plausible_spatial_map(height, width):
    """Reject shapes too lopsided to be an image-like map.

    A detection block such as [1, 84, 8400] has two dims > 8 but a 100:1
    aspect ratio -- it is a candidate list, not a depth map or mask.
    """
    if height <= 0 or width <= 0:
        return False
    if max(height, width) > 8192:
        return False
    return max(height, width) / float(min(height, width)) <= 8.0


def largest_spatial(inputs):
    """Return (height, width) of the primary image input, or None.

    Used only to compare an output image's size against the input, which
    distinguishes an upscaler from a same-size image-to-image model.
    """
    best = None
    for tensor in inputs:
        shape = numeric_shape(tensor["shape"])
        if len(shape) != 4:
            continue
        # NHWC assumed for tflite/QNN; for NCHW the two large dims are still
        # the spatial ones, so taking the two largest is layout-agnostic.
        dims = sorted(shape[1:], reverse=True)
        if len(dims) >= 2:
            candidate = (dims[0], dims[1])
            if best is None or candidate[0] > best[0]:
                best = candidate
    return best


RANK = {"high": 0, "medium": 1, "low": 2, "fallback": 3}

# A square [1,H,W,C] map is read as keypoint heatmaps or as segmentation logits
# depending on C. These are the channel counts each reading is known for; a hit
# raises that candidate's confidence. Where the sets overlap (C=21: VOC classes
# and hand keypoints both) the reading is genuinely ambiguous and the AMBIGUOUS
# banner fires -- the tiebreak below only decides presentation order.
KEYPOINT_COUNTS = frozenset((5, 17, 21, 33, 68, 133))
SEGMENTATION_CLASS_COUNTS = frozenset((19, 20, 21, 81, 91, 133, 150, 151))

TYPE_TIEBREAK = {
    "object-detection": 0,
    "image-classification": 0,
    "audio-classification": 0,
    "super-resolution": 0,
    "depth-estimation": 0,
    "image-segmentation": 1,
    "pose-estimation": 2,
    "tensor": 9,
}


def sort_key(candidate):
    confidence, mltype, _module, _rationale = candidate
    return (RANK[confidence], TYPE_TIEBREAK.get(mltype, 5))


def main():
    parser = argparse.ArgumentParser(
        description="Suggest an IMSDK post-process type from a measured "
                    "signature.")
    parser.add_argument("signature", help="model-io.json from inspect_model.py")
    parser.add_argument("--json", dest="json_out",
                        help="write the verdict to this path")
    args = parser.parse_args()

    try:
        with open(args.signature) as handle:
            report = json.load(handle)
    except (OSError, ValueError) as exc:
        print("error: cannot read %s: %s" % (args.signature, exc),
              file=sys.stderr)
        return 2

    tensors = report.get("tensors") or []
    if not tensors:
        print("error: no tensor table in %s.\n"
              "For .dlc / QNN .bin the table must be filled in by hand from "
              "the tool output -- see references/model-inspection.md."
              % args.signature, file=sys.stderr)
        return 3

    candidates = classify(tensors)
    candidates.sort(key=sort_key)

    outputs = [t for t in tensors if t["direction"] == "output"]

    print("=" * 72)
    print("Signature: %s (%s, %s)" % (report.get("model_filename", "?"),
                                      report.get("format", "?"),
                                      report.get("signature_status", "?")))
    print("Outputs:   %d" % len(outputs))
    for tensor in outputs:
        print("  ord %d  %-24s %s  %s"
              % (tensor["ordinal"], tensor["name"][:24],
                 tensor["shape"], tensor["dtype"]))
    print("=" * 72)

    if report.get("signature_status") != "measured":
        print("\n[WARN] Signature is %r, not measured. A declared signature can "
              "disagree with\n       the compiled artifact. Treat these "
              "candidates as provisional."
              % report.get("signature_status"))

    print("\nCandidates, best first:\n")
    for confidence, mltype, module, rationale in candidates:
        print("[%s] type=%s" % (confidence.upper(), mltype))
        if module:
            print("     reuse candidate: module=%s" % module)
        print("     payload: %s" % TYPE_PAYLOADS[mltype])
        print("     %s" % _wrap(rationale, 66, "     "))
        print()

    best = candidates[0]
    print("-" * 72)
    print("Leading candidate: type=%s%s"
          % (best[1], "  module=%s" % best[2] if best[2] else ""))

    # Two different types at the same confidence rank is a genuine ambiguity,
    # not a ranking to be trusted. Shapes alone cannot separate them.
    tied = [c for c in candidates
            if RANK[c[0]] == RANK[best[0]] and c[1] != best[1]]
    if tied:
        print("\n[AMBIGUOUS] These types are equally consistent with the "
              "signature:")
        print("    %s" % ", ".join(sorted({best[1]} | {c[1] for c in tied})))
        print("    Shapes cannot separate them. Resolve by: the model's "
              "documented task;")
        print("    the input tensor (audio vs image); or the VALUE distribution "
              "of a real")
        print("    inference (dump_reference_output.py) -- detection scores "
              "peak sparsely,")
        print("    classification logits spread, depth is smooth, masks are "
              "piecewise")
        print("    constant. Do not resolve it by picking the more common type.")

    print("\nStill unknowable from the signature alone -- source each before "
          "writing decode code:")
    for item in UNKNOWABLE.get(best[1], []):
        print("  - %s" % item)
    if not UNKNOWABLE.get(best[1]):
        print("  (none for this type)")

    print("\nNext steps:")
    print("  1. Confirm the type against references/signature-taxonomy.md.")
    print("  2. Check the reuse candidate's real Caps() in "
          "references/module-catalog.md.")
    print("  3. Source the decode facts above from "
          "references/decode-recipes.md,")
    print("     the model's reference implementation, or the user.")

    if args.json_out:
        verdict = {
            "model_filename": report.get("model_filename"),
            "sha256": report.get("sha256"),
            "signature_status": report.get("signature_status"),
            "candidates": [
                {"confidence": c, "type": t, "reuse_module": m,
                 "rationale": r}
                for c, t, m, r in candidates
            ],
            "leading_type": best[1],
            "leading_reuse_module": best[2],
            "unresolved_facts": UNKNOWABLE.get(best[1], []),
        }
        with open(args.json_out, "w") as handle:
            json.dump(verdict, handle, indent=2)
        print("\nWrote %s" % args.json_out)

    return 0


def _wrap(text, width, indent):
    words = text.split()
    lines, current = [], ""
    for word in words:
        if len(current) + len(word) + 1 > width:
            lines.append(current)
            current = word
        else:
            current = (current + " " + word).strip()
    if current:
        lines.append(current)
    return ("\n" + indent).join(lines)


if __name__ == "__main__":
    sys.exit(main())
