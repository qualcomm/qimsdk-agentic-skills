# Module Templates (Mode M)

Skeletons per post-process type. Fill the marked regions from the **measured**
signature and a sourced decode recipe. Every template compiles under
`-Wall -Wextra -Werror` as written, with the decode body left as a TODO while
it is being filled in. A marked region whose source cannot be confirmed — not
`decode-recipes.md`, not the reference implementation, not the user — must not
ship unresolved: follow `references/generation-rules.md`'s No-Guess Rules and
either ask or reject the build instead of delivering the template as-is.

Read `references/module-contract.md` first — these templates assume its rules about
indices, coordinates, output casting, and `mlparams`.

## Common Skeleton

Header, `ml-postprocess-<name>.h`:

```cpp
/*
 * Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
 * SPDX-License-Identifier: BSD-3-Clause-Clear
 */

#pragma once

#include "qti-ml-post-process.h"
#include "qti-labels-parser.h"

#include <string>

class Module : public IModule {
 public:
  Module(LogCallback cb);
  ~Module() {};

  std::string Caps() override;

  bool Configure(const std::string& labels_file,
                 const std::string& json_settings) override;

  bool Process(const Tensors& tensors, Dictionary& mlparams,
               std::any& output) override;

 private:
  // Logging callback.
  LogCallback  logger_;
  // Confidence threshold value.
  double       threshold_;
  // Labels parser.
  LabelsParser labels_parser_;
};
```

Source preamble, `ml-postprocess-<name>.cc`:

```cpp
/*
 * Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
 * SPDX-License-Identifier: BSD-3-Clause-Clear
 */

#include "ml-postprocess-<name>.h"

#include <cmath>

/* Measured output signature this module decodes.
 *
 * Source: <model file name> (sha256 <hash>, <source URL>, <precision>)
 * Read with: scripts/inspect_model.py
 *
 *   IN   0  image      [1, 640, 640, 3]  float32
 *   OUT  0  boxes      [1, 8400, 4]      float32
 *   OUT  1  scores     [1, 8400]         float32
 *   OUT  2  class_idx  [1, 8400]         float32
 *
 * Decode recipe source: <recipes entry | reference impl URL | user-supplied>
 */

static const float kDefaultThreshold = 50.0;

static const std::string kModuleCaps = R"(
{
  "type": "<TYPE>",
  "tensors": [
    {
      "format": ["FLOAT32"],
      "dimensions": [
        <MEASURED SHAPES, exact ints or [min,max] ranges>
      ]
    }
  ]
}
)";

Module::Module(LogCallback cb)
    : logger_(cb),
      threshold_(kDefaultThreshold) {
}

std::string Module::Caps() {
  return kModuleCaps;
}

bool Module::Configure(const std::string& labels_file,
                       const std::string& json_settings) {

  if (!labels_file.empty() && !labels_parser_.LoadFromFile(labels_file)) {
    LOG(logger_, kError, "Failed to load labels file: %s", labels_file.c_str());
    return false;
  }

  if (!json_settings.empty()) {
    // Canonical settings key is "confidence", on the 0-100 scale.
    // Parse with qti-json-parser.h's JsonValue; keep threshold_ unchanged if absent.
  }

  return true;
}

extern "C" IModule* NewModule(LogCallback logger) {
  return new Module(logger);
}
```

`LabelsParser::LoadFromFile`/`GetLabel`/`GetColor`/`Size` are the real,
confirmed API from `qti-labels-parser.h` — see `references/module-contract.md`
for the full reference and the canonical labels JSON format to generate.

## Object Detection

```cpp
bool Module::Process(const Tensors& tensors, Dictionary& mlparams,
                     std::any& output) {

  // Validate against the measured signature before any indexing.
  if (tensors.size() != 3) {
    LOG(logger_, kError, "Expected 3 tensors, got %zu!", tensors.size());
    return false;
  }

  if (output.type() != typeid(ObjectDetections)) {
    LOG(logger_, kError, "Unexpected output type!");
    return false;
  }

  ObjectDetections& detections = std::any_cast<ObjectDetections&>(output);

  // ROI rectangle inside the model input tensor, for the relative transform.
  Region region{};
  auto it = mlparams.find("input-tensor-region");
  if (it != mlparams.end() && it->second.type() == typeid(Region))
    region = std::any_cast<Region>(it->second);

  if ((region.width == 0) || (region.height == 0)) {
    LOG(logger_, kError, "Invalid input tensor region!");
    return false;
  }

  // Tensor roles fixed by the Caps() dimensions order.
  const float *boxes   = static_cast<const float*>(tensors[0].data);
  const float *scores  = static_cast<const float*>(tensors[1].data);
  const float *classes = static_cast<const float*>(tensors[2].data);

  const uint32_t n_boxes = tensors[1].dimensions[1];

  for (uint32_t idx = 0; idx < n_boxes; idx++) {
    // Model scores are 0..1; IMSDK confidence is 0..100.
    float confidence = scores[idx] * 100.0F;

    if (confidence < threshold_)
      continue;

    ObjectDetection box{};
    box.confidence = confidence;

    // TODO: fill box.left/top/right/bottom from boxes[idx * 4 .. + 3]
    //       in input-tensor PIXEL coordinates, per the model's box convention
    //       (xyxy vs xywh-centre, normalized vs pixel). Do not guess the
    //       convention -- source it from decode-recipes.md, the model's
    //       reference implementation, or the user.

    // TODO: map the class index to a name and color via labels_parser_.
    //       Confirm the index base (0-based vs 1-based-with-background).

    // Convert input-tensor pixels to the 0.0-1.0 relative system IMSDK requires.
    TransformDimensions(box, region);

    // TODO: apply NMS if the model graph did not already do it -- see
    //       "Checking whether NMS already ran" in decode-recipes.md.

    detections.emplace_back(std::move(box));
  }

  return true;
}
```

`TransformDimensions` and the NMS/IoU helpers are in
`references/module-contract.md` and `references/decode-recipes.md`; copy the shipped
implementations rather than rewriting them.

## Pose Estimation

```cpp
  if (output.type() != typeid(PoseEstimations)) {
    LOG(logger_, kError, "Unexpected output type!");
    return false;
  }

  PoseEstimations& estimations = std::any_cast<PoseEstimations&>(output);

  PoseEstimation pose{};
  pose.name = "person";

  // TODO: decode K keypoints from the measured layout
  //       ([1,K,3] regression, [1,H,W,K] heatmap argmax, or flat [1,K*3]).
  // TODO: keypoint ORDER and NAMES are model-specific -- source them, never guess.
  for (uint32_t k = 0; k < kNumKeypoints; k++) {
    Keypoint kp{};
    // REQUIRED, not optional: Keypoint::name has no non-empty default. An
    // empty/default name compiles and runs fine here but crashes downstream
    // during metadata serialization (GStreamer's gst_structure_validate_name
    // assertion, SIGSEGV in qtimetamux, not here -- see
    // references/troubleshooting.md Issue 22). Source kKeypointNames from the
    // model's reference implementation, never invent an order.
    kp.name = kKeypointNames[k];
    // kp.x, kp.y must be 0.0-1.0 relative, transformed out of `region`.
    // kp.confidence on the 0-100 scale.
    pose.keypoints.push_back(kp);
  }

  // TODO: optional skeleton links. The link list is model-specific.
  //   KeypointLinks links;
  //   links.push_back(KeypointLink(pose.keypoints[a], pose.keypoints[b]));
  //   pose.links = links;

  estimations.emplace_back(std::move(pose));
  return true;
```

## Image / Audio Classification

Swap `ImageClass*` for `AudioClass*` for audio; the shape is identical.

```cpp
  if (output.type() != typeid(ImageClassifications)) {
    LOG(logger_, kError, "Unexpected output type!");
    return false;
  }

  ImageClassifications& classifications = std::any_cast<ImageClassifications&>(output);

  const float *logits    = static_cast<const float*>(tensors[0].data);
  const uint32_t n_classes = tensors[0].dimensions.back();

  // TODO: apply softmax only if the model does not already output probabilities.
  //       Check by summing a real inference's output: ~1.0 means already softmaxed.
  // TODO: select top-k, map index to label via labels_parser_, set confidence 0-100,
  //       and classifications.emplace_back(entry) for each. Confirm the label
  //       file's class count matches n_classes before mapping.

  return true;
```

## Image Segmentation

```cpp
  if (output.type() != typeid(Segmentations)) {
    LOG(logger_, kError, "Unexpected output type!");
    return false;
  }

  auto& segmentations = std::any_cast<Segmentations&>(output);

  // Mask geometry comes from the MASK tensor, not the input image.
  const uint32_t rows = tensors[0].dimensions[1];
  const uint32_t cols = tensors[0].dimensions[2];

  Segmentation segmentation{};
  segmentation.n_rows    = rows;
  segmentation.n_columns = cols;

  // TODO: for [1,H,W,C] logits, argmax over C per pixel to get a class index.
  //       For an already-argmaxed [1,H,W] tensor, read indices directly.
  // TODO: fill labels/colors per mask index from labels_parser_. The vectors are
  //       indexed by the mask value, so their length must cover the class range.

  segmentations.push_back(segmentation);
  return true;
```

## Depth Estimation

```cpp
  if (output.type() != typeid(DepthMaps)) {
    LOG(logger_, kError, "Unexpected output type!");
    return false;
  }

  auto& depthmaps = std::any_cast<DepthMaps&>(output);

  const float *depth = static_cast<const float*>(tensors[0].data);
  const uint32_t rows = tensors[0].dimensions[1];
  const uint32_t cols = tensors[0].dimensions[2];

  DepthMap map{};
  map.n_rows    = rows;
  map.n_columns = cols;
  map.values.reserve(static_cast<size_t>(rows) * cols);

  // TODO: most depth models emit RELATIVE depth or disparity, not metres.
  //       Normalize per frame (min/max) for display unless the model documents
  //       a metric scale. Fill colors per value if the overlay needs them.
  for (uint32_t i = 0; i < rows * cols; i++)
    map.values.push_back(static_cast<double>(depth[i]));

  depthmaps.push_back(map);
  return true;
```

## Super Resolution

```cpp
  if (output.type() != typeid(VideoFrame)) {
    LOG(logger_, kError, "Unexpected output type!");
    return false;
  }

  VideoFrame& frame = std::any_cast<VideoFrame&>(output);

  // The engine pre-allocates frame with real width/height/format/planes[].data
  // from the negotiated downstream caps -- validate against the tensor's own
  // dimensions and fail rather than silently mismatching.
  const uint32_t mlwidth  = tensors[0].dimensions[2];
  const uint32_t mlheight = tensors[0].dimensions[1];

  if ((frame.width != mlwidth) || (frame.height != mlheight)) {
    LOG(logger_, kError, "Mismatch between video frame and tensor resolution!");
    return false;
  }

  // TODO: write upscaled pixels into frame.planes[...].data, honouring each
  //       plane's stride -- stride is not always width * bytes-per-pixel.
  // TODO: convert the model's channel order/range to frame.format. Never
  //       replace `frame` with a freshly constructed VideoFrame -- its plane
  //       buffers are caller-owned.
  return true;
```

## Tensor Pass-Through

```cpp
  if (output.type() != typeid(Tensors)) {
    LOG(logger_, kError, "Unexpected output type!");
    return false;
  }

  Tensors& outtensors = std::any_cast<Tensors&>(output);

  // The engine pre-allocates outtensors with the count and per-tensor
  // dimensions/data buffers the downstream element expects -- validate the
  // count, never push_back/resize, and memcpy into the existing .data.
  if (outtensors.size() != kExpectedOutputTensorCount) {
    LOG(logger_, kError, "Expected %zu output tensors, got %zu!",
        kExpectedOutputTensorCount, outtensors.size());
    return false;
  }

  // TODO: memcpy from `tensors` into outtensors[i].data, sized by
  //       outtensors[i].dimensions and each element's byte size. Never publish
  //       the borrowed input `data` pointer downstream -- it is only valid for
  //       the duration of this call. Copy the bounds-checking pattern from the
  //       shipped ml-postprocess-tensor.cc rather than rewriting it.
  return true;
```

## Helper Snippets

**IoU and greedy NMS** — copy from the shipped `ml-postprocess-yolov8.cc`
(`IntersectionScore` and `NonMaxSuppression`) instead of rewriting. Its NMS returns
an index to replace, `-1` to append, or `-2` to drop, and callers must handle all
three.

**Sigmoid / softmax**:

```cpp
static inline float Sigmoid(float x) {
  return 1.0F / (1.0F + std::exp(-x));
}
```

Apply either only when the measured values show it is needed — a real inference
whose scores already lie in 0..1 and sum to ~1.0 over classes is already activated,
and double-activating silently compresses every score toward 0.5.

**Dequantization**, when the module declares `"UINT8"` caps:

```cpp
static inline float Dequantize(uint8_t raw, float qscale, float qoffset) {
  return (static_cast<float>(raw) - qoffset) * qscale;
}
```

Use each tensor's own `qscale`/`qoffset` fields — never a constant.
