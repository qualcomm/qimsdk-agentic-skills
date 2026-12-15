# Custom Postprocess Handoff (Modes C and P)

Modes C and P put the decode logic in the **application** instead of a shared `.so`.
The investigation (acquire → inspect → classify) is identical to Mode M; only the
output shape changes.

This skill owns the callback body and delivers it inside its own standalone
adapter folder — `qimsdk-cpp-adapter-<model>/` or `qimsdk-python-adapter-<model>/`,
per `references/artifact-contract.md`'s Modes C and P section. The sibling app
builders own the app the folder gets integrated into:

- C++ app structure, build, README → `qimsdk-cpp-app-builder`
- Python app structure, packaging, README → `qimsdk-python-app-builder`

Do not reimplement their app conventions here, and do not let them dictate this
folder's naming — it is fixed by `references/artifact-contract.md`. Generate the
adapter folder, then hand it off — and when dispatching a sub-agent, tell it to
read that skill's `SKILL.md` first.

## Mode C — C++ Callback

### Registration

Two attachment points, and they use different method names:

```cpp
// Discrete pipeline stage.
qti::MLPostprocess postprocessing("postprocessing");
postprocessing.set_handler(detection_callback);
pipeline.add(postprocessing);

// Fused ML-bin.
qti::MLVideoTFLiteBin mlbin("mlbin");
mlbin.set_postprocess_handler(detection_callback);
```

`set_handler` is on `MLPostprocess`; `set_postprocess_handler` is on the ML bins.
They are not interchangeable.

### Callback signatures

Dispatch is by overload resolution on the third parameter, so the annotation
selects the kind:

```cpp
using ClassificationPostprocessCallback  = std::function<bool(const MLFrame&, const MLParam&, MLClassifications&)>;
using ObjectDetectionPostprocessCallback = std::function<bool(const MLFrame&, const MLParam&, MLDetections&)>;
using PoseEstimationPostprocessCallback  = std::function<bool(const MLFrame&, const MLParam&, MLPoses&)>;
using DepthEstimationPostprocessCallback = std::function<bool(const MLFrame&, const MLParam&, MLDepthMaps&)>;
using SegmentationPostprocessCallback    = std::function<bool(const MLFrame&, const MLParam&, MLSegmentations&)>;
using TensorsPostprocessCallback         = std::function<bool(const MLFrame&, const MLParam&, MLFrame&)>;
```

### Types

```cpp
enum class MLTensorType { Unknown, Int8, UInt8, Int16, UInt16, Int32, UInt32, Int64, UInt64, Float16, Float32 };
struct MLTensor { MLTensorType type; std::vector<uint32_t> dimensions; void* data; size_t size; };
struct MLFrame  { std::vector<MLTensor> tensors; };
struct MLParam  { template <typename T> bool get(const std::string& key, T& out) const; };

struct MLDetection { std::string name; float confidence; uint32_t color;
                     float top, left, bottom, right;
                     std::vector<MLKeypoint> landmarks; MLExtraParam extra; };

struct MLKeypoint { std::string name; float confidence; uint32_t color; float x, y; };
```

`MLKeypoint::name` has **no non-empty default** (defaults to `""`). An empty name
is accepted silently by the struct but fails GStreamer's internal
`gst_structure_validate_name` assertion when that detection's metadata is
serialized downstream — a `SIGSEGV` that surfaces in `qtimetamux` or similar, not
in this callback, making it look unrelated. Every `MLKeypoint` pushed into
`landmarks` must get a non-empty, reference-sourced name (e.g. "left_eye",
"mouth_left" for a face model's landmark order) before being pushed — never leave
it default-constructed. See `references/troubleshooting.md` Issue 22.


`MLParam::get<T>` returns `bool` — check it. It has a `Region` specialization, and
the key `"input-tensor-region"` is remapped internally to the `"input-region"`
prefix, composing `-x` / `-y` / `-width` / `-height` into one rect.

Note the differences from the Mode M module API: `MLTensor` has `size` but **no**
`qscale` / `qoffset` fields and no `name`, and `MLDetection` field order is
`top, left, bottom, right`. Code cannot be copied between modes unchanged.

### Template

```cpp
// Measured signature this callback decodes:
//   OUT 0  boxes      [1, 8400, 4]  float32
//   OUT 1  scores     [1, 8400]     float32
//   OUT 2  class_idx  [1, 8400]     float32
// Source: <model file>, read with scripts/inspect_model.py
// Decode recipe source: <recipes entry | reference impl | user>

qti::ObjectDetectionPostprocessCallback detection_callback =
    [](const qti::MLFrame& frame, const qti::MLParam& params,
       qti::MLDetections& detections) -> bool {

  if (frame.tensors.size() != 3)
    return false;                       // real validation failure

  qti::Region region{};
  if (!params.get("input-tensor-region", region))
    return false;

  // TODO: decode boxes/scores/classes from frame.tensors[...] using the
  //       model's confirmed box convention and coordinate scale.
  // TODO: transform to the 0.0-1.0 relative system using `region`.
  // TODO: threshold, and apply NMS only if the graph did not already.
  // TODO: push_back MLDetection entries.

  // Empty output is valid once a confirmed decode legitimately finds nothing;
  // returning true keeps the pipeline flowing. These TODOs must be resolved
  // from decode-recipes.md / the reference implementation / the user before
  // this callback ships — see generation-rules.md's No-Guess Rules.
  return true;
};
```

Rules:

- `return true` with an empty vector when a confirmed decode legitimately finds
  nothing on a given frame — never `false` for that case, which stalls the
  pipeline and looks like a fault.
- Do not ship this template with its `TODO:` decode markers unresolved as the
  final callback. If the box convention, keypoint order, or any other marked
  fact cannot be sourced from `decode-recipes.md`, the reference implementation,
  or the user, stop and follow `references/generation-rules.md`'s No-Guess
  Rules — ask, and reject the build if the answer never arrives.
- `return false` only for genuine validation failures.
- Never fall off the end of the lambda without returning a `bool`.
- Coordinates are still 0.0–1.0 relative, exactly as in Mode M.
- Every `MLKeypoint` pushed into `landmarks` must have a non-empty `name` — an
  empty/default name compiles and runs fine here but crashes downstream during
  metadata serialization (`references/troubleshooting.md` Issue 22).

## Mode P — Python Callback

### Required import block

Handler registration depends on the `GstQtiML-1.0.typelib` runtime package. Generated
apps must make that explicit before using the wrappers:

```python
import gi

gi.require_version("GLib", "2.0")
gi.require_version("Gst", "1.0")
gi.require_version("GstQtiML", "1.0")

from gi.repository import GLib, Gst, GstQtiML
```

If the typelib is missing on the device, functional apps fail at import and
placeholder apps fail later when qimsdk connects the `process-*` signal. Note the
dependency in the app README.

### Registration

```python
post = MLPostprocess("postprocess").set_handler(callback)      # discrete
mlbin.set_postprocess_handler(callback)                         # ML-bin
```

### Kinds

Kind is inferred from the output parameter's annotation:

| Kind | Signal | Annotation |
|---|---|---|
| `object-detection` | `process-object-detection` | `ObjectDetections` |
| `pose-estimation` | `process-pose-estimation` | `Poses` |
| `image-segmentation` | `process-segmentation` | `Segmentations` |
| `depth-estimation` | `process-depth-estimation` | `DepthMaps` |
| `image-classification` | `process-image-classification` | `ImageClassifications` |
| `audio-classification` | `process-audio-classification` | `AudioClassifications` |
| `tensors` | `process-tensors` | `Tensors` |

Signatures are `(mlframe, mlparams, results)` or
`(mlpostprocess, mlframe, mlparams, results)`.

### Runtime objects

`mlframe` and `mlparams` are opaque SDK objects, not plain Python types.
`mlparams.get_*()` returns `(ok, value)` — always check `ok`:

```python
ok_w, tensor_w = mlparams.get_uint("input-tensor-width")
ok_h, tensor_h = mlparams.get_uint("input-tensor-height")
if not (ok_w and ok_h):
    raise KeyError("Missing input tensor width/height in mlparams")
```

Results are built with concrete `GstQtiML` objects — `GstQtiML.Detection()`,
`Pose()`, `Keypoint()`, `KeypointLink()`, `Segmentation()`, `DepthMap()`,
`Classification()` — and appended to the passed container. For `Tensors` kind, write
into `tensors.get_tensor(index)` instead, for example with `numpy.copyto(...)`.

Tensor quantization metadata is read via
`GstQtiML.buffer_get_ml_tensor_meta_id(mlframe.buffer, index)`.

### Template

```python
def detection_callback(mlframe, mlparams, detections: ObjectDetections):
    """Decode <model> outputs into IMSDK detections.

    Measured signature (scripts/inspect_model.py on <model file>):
      OUT 0  boxes      [1, 8400, 4]  float32
      OUT 1  scores     [1, 8400]     float32
      OUT 2  class_idx  [1, 8400]     float32
    Decode recipe source: <recipes entry | reference impl | user>
    """
    ok_w, tensor_w = mlparams.get_uint("input-tensor-width")
    ok_h, tensor_h = mlparams.get_uint("input-tensor-height")
    if not (ok_w and ok_h):
        return False                     # real validation failure

    # TODO: read the three output tensors from mlframe.
    # TODO: threshold on scores; NMS only if the graph did not already do it.
    # TODO: build GstQtiML.Detection() objects with left/top/right/bottom in
    #       0.0-1.0 relative coordinates, confidence, and name.
    # TODO: append them to `detections`.

    # Empty metadata is valid once a confirmed decode legitimately finds
    # nothing; True keeps the pipeline moving. These TODOs must be resolved
    # from decode-recipes.md / the reference implementation / the user before
    # this callback ships — see generation-rules.md's No-Guess Rules.
    return True
```

Rules:

- Return `True` even when a confirmed decode's result set is legitimately
  empty. Never a bare `return`.
- Do not ship this template with its `TODO:` decode markers unresolved as the
  final callback. If a marked fact cannot be sourced from `decode-recipes.md`,
  the reference implementation, or the user, stop and follow
  `references/generation-rules.md`'s No-Guess Rules — ask, and reject the build
  if the answer never arrives.
- `False` only for real validation/error branches.
- Do not return the container object.
- Annotate the output parameter so kind inference works; pass explicit `kind` only
  when annotation is impossible.
- Every `GstQtiML.Keypoint()` appended to a `Pose()`'s keypoints (or a
  `Detection()`'s landmarks) must have its name set to a non-empty,
  reference-sourced value — same underlying `MLKeypoint`/`Keypoint` field as the
  C++ and Mode M types, same empty-name crash downstream during metadata
  serialization (`references/troubleshooting.md` Issue 22).

## Choosing Between Modes

| Situation | Mode |
|---|---|
| The model should work in any IMSDK app, `gst-launch` included | M |
| Decode belongs to one app; app is C++ | C |
| Decode belongs to one app; app is Python | P |
| Iterating fast on unconfirmed decode math | P first, then M once confirmed |
| The team will maintain it as part of the platform | M |

Mode P is the cheapest place to confirm a decode recipe empirically — no
cross-compile, no deploy, edit-and-rerun. Promoting a confirmed Python callback to
a Mode M module afterwards is a good pattern; say so when the recipe is still
uncertain.
