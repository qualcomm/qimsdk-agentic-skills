## How the Engine Finds a Module

`qtimlpostprocess module=<name>` resolves to a shared library path by string
concatenation:

```
${GST_ML_MODULES_DIR}/lib + "ml-postprocess-" + <name> + ".so"
```

with `GST_ML_MODULES_DIR = <libdir>/imsdk/qtimlpostprocess/modules`, which is
`/usr/lib/imsdk/qtimlpostprocess/modules` on a QLI device.

So `module=yolov8` loads
`/usr/lib/imsdk/qtimlpostprocess/modules/libml-postprocess-yolov8.so`.

Consequences:

- The CMake target name **is** the module identity. Target `ml-postprocess-foo`
  produces `libml-postprocess-foo.so`, giving `module=foo`.
- The engine also enumerates that directory at class-init to build the `module`
  property's enum. A module whose `Caps()` fails to parse is dropped from the enum
  and `module=<name>` then reports an invalid value rather than a load error.
- Installing to the wrong directory yields "module not found" with no other clue.

## The Interface

```cpp
class IModule {
 public:
  virtual ~IModule() {};
  virtual std::string Caps() = 0;
  virtual bool Configure(const std::string& labels_file,
                         const std::string& json_settings) = 0;
  virtual bool Process(const Tensors& tensors, Dictionary& mlparams,
                       std::any& output) = 0;
};

extern "C" IModule* NewModule(LogCallback logger);
```

`NewModule` must be `extern "C"` and named exactly that — the engine looks up the
symbol via the `ML_POST_PROCESS_MODULE_NEW_FUNC` macro, whose value is `"NewModule"`.
It is called inside a `try`/`catch`, so throwing from the constructor produces a
clean error rather than a crash.

The `logger` argument is a `std::function<void(uint32_t, const char*)>` bridging to
the GStreamer log. Store it and log through the macro:

```cpp
LOG(logger_, kError, "Unexpected tensor count: %zu", tensors.size());
```

Levels are `kError`, `kWarning`, `kInfo`, `kDebug`, `kTrace`, `kLog`. The macro
formats into a 1024-byte stack buffer, so keep messages short.

## `Caps()` — Declaring Accepted Tensors

Return a JSON string. The engine parses it to (a) extract the module type and (b)
build the `GstCaps` used to negotiate with the upstream inference element.

```cpp
static const std::string kModuleCaps = R"(
{
  "type": "object-detection",
  "tensors": [
    {
      "format": ["FLOAT32"],
      "dimensions": [
        [1, [21, 42840], 4],
        [1, [21, 42840]],
        [1, [21, 42840]]
      ]
    },
    {
      "format": ["FLOAT32"],
      "dimensions": [
        [1, [5, 1005], [21, 42840]]
      ]
    }
  ]
}
)";
```

Semantics, exactly as the parser implements them:

- `"type"` — one of the eight strings in `references/signature-taxonomy.md`.
  Required; anything else fails module creation.
- `"tensors"` — an array of **alternative accepted layouts**. Each entry becomes a
  separate `neural-network/tensors` caps structure, so the example above accepts
  either a 3-tensor split layout or a 1-tensor fused layout.
- `"format"` — array of accepted element type strings for that alternative. Only
  `"FLOAT32"` and `"UINT8"` appear in the shipped modules; use `"FLOAT32"` unless
  the module genuinely handles raw quantized data.

  **This is not a stylistic default — getting it wrong crashes the device, not
  just the module.** `Caps()` is read before `Process()` is ever called: the
  engine uses its `"format"`/`"dimensions"` to negotiate the buffer the upstream
  inference element (`qtimltflite`, the QNN delegate) allocates and writes into.
  For a quantized (w8a8) model in the standard flow, that upstream element
  dequantizes its outputs to FLOAT32 **itself**, regardless of the model's
  on-disk dtype — `inspect_model.py` reporting `uint8` for a w8a8 export is a
  measurement of the `.tflite` file, not a description of what `Process()` will
  receive. Declaring `"UINT8"` for such a model makes the negotiated buffer
  1 byte/element while the upstream element writes 4-byte floats into it,
  corrupting memory and crashing inside the upstream element's own code (e.g.
  `gst_ml_tflite_engine_execute` in `libgstqtimltflite.so`) — not inside this
  module, and often well after `Process()` would have first been called, which
  makes it read like an unrelated pipeline/hardware bug. A host harness run
  against a tensor dump that itself preserves the on-disk dtype (uint8) will
  falsely pass tier 3/4 in this exact scenario, because it bypasses the upstream
  element's dequantization entirely — see `references/host-harness.md` and
  `references/troubleshooting.md` Issue 15 for the verification step that
  catches this before a device deploy.
- `"dimensions"` — array of tensor shapes for that alternative, in the tensor order
  the module expects. Each shape is an array whose elements are either
  an integer (exact) or a two-element `[min, max]` array (an inclusive range).
- Order matters. The Nth shape in `"dimensions"` corresponds to the Nth entry of the
  `Tensors` vector delivered to `Process()`.

Use ranges for dimensions that vary with input resolution or class count, and exact
integers for structural dimensions such as the trailing `4` of a box tensor. Ranges
that are too tight cause a silent caps negotiation failure — the pipeline fails to
link with no message from the module itself.

## `Configure()` — Labels and Settings

```cpp
bool Configure(const std::string& labels_file, const std::string& json_settings);
```

Called once before streaming, with the `labels` and `settings` property values from
the element. Both can be empty; handle that without failing unless the module truly
cannot work without them.

Use the bundled helpers rather than writing parsers — they are the actual, and
only, labels/JSON facilities available to a module. Do not add nlohmann/json,
rapidjson, or a hand-rolled parser.

### `qti-labels-parser.h` — `LabelsParser`

```cpp
class LabelsParser {
 public:
  bool        LoadFromFile(const std::string& path);
  std::string GetLabel(int32_t idx) const;
  uint32_t    GetColor(int32_t idx) const;
  int32_t     Size() const;
};
```

`LoadFromFile` tries JSON first (an array of `{"id", "label", "color"}` objects —
see the canonical format below) and falls back to one-label-per-line plain text
only when the content does not parse as that JSON array. `GetLabel`/`GetColor`
return `"unknown"` / a default color for an out-of-range index rather than
throwing, so don't wrap them in a bounds guard for that reason — but do still
bound-check a class index against `Size()` before deciding whether it is
plausible at all; an index outside the model's own known range is a decode bug,
not a missing label.

### Canonical labels JSON format — always generate labels in this exact shape

```json
[
  {"id":  0, "color": "0x00FF00FF", "label": "person"},
  {"id":  1, "color": "0x00FF00FF", "label": "bicycle"},
  {"id":  2, "color": "0x0000FFFF", "label": "car"}
]
```

This is `LoadJsonLabels`'s expected schema: a JSON **array**, one object per
class, keys `id` (number), `label` (string), `color` (an `"0xRRGGBBAA"` hex
string, parsed with `strtoul(..., 16)` — include the alpha channel). Whenever
this skill generates a labels file, use exactly this shape — never the
plain-text one-label-per-line fallback, and never invented names or colors for
classes not sourced from the model's real label set. Match the model's class
index base (0-based unless the model itself is 1-based with a background
class) and say which one in the artifact's README.

### `qti-json-parser.h` — `JsonValue`

The only JSON reader/writer available to a module:

```cpp
static JsonValue::Ptr JsonValue::Parse(const std::string& input);
static std::string    JsonValue::Stringify(const JsonValue::Ptr& value);
static JsonValue::Ptr JsonValue::Object();   // empty object builder
static JsonValue::Ptr JsonValue::Array();    // empty array builder

JsonType GetType() const;                             // Null/Bool/Number/String/Array/Object
std::string      GetString(const std::string& key) const;   // object member access, throws if missing
double           GetNumber(const std::string& key) const;
bool             GetBool(const std::string& key) const;
std::vector<Ptr> GetArray(const std::string& key) const;
const std::map<std::string, Ptr>& GetObject() const;

const std::string& AsString() const;                  // direct value access, throws if wrong type
double   AsNumber() const;
bool     AsBool() const;
const std::vector<Ptr>& AsArray() const;
const std::map<std::string, Ptr>& AsObject() const;

void Put(const std::string& key, const std::string& val);   // object mutation
void Put(const std::string& key, double val);
void Put(const std::string& key, bool val);
void Put(const std::string& key, const Ptr& val);
void Add(const std::string& val);                            // array mutation
void Add(double val);
void Add(bool val);
void Add(const Ptr& val);
```

`As*()` and `Get*(key)` throw `std::runtime_error` on a type mismatch or missing
key, so guard with `GetType()`/a null check first — the pattern every shipped
module uses:

```cpp
if (!json_settings.empty()) {
  auto root = JsonValue::Parse(json_settings);
  if (!root || root->GetType() != JsonType::Object)
    return false;
  threshold_ = root->GetNumber("confidence");
}
```

The canonical settings key for a confidence threshold is `confidence`, expressed on
the 0–100 scale used by the rest of IMSDK:

```json
{"confidence": 50.0}
```

Do not introduce `confidence_threshold`, `confidence-threshold`, or
semicolon-delimited settings — the sibling app builders emit the canonical form and
a module that expects a different key silently keeps its default.

Return `false` only when configuration genuinely makes the module unusable; the
element treats that as a fatal setup error.

## `Process()` — Decoding

```cpp
bool Process(const Tensors& tensors, Dictionary& mlparams, std::any& output);
```

### Input tensors

```cpp
struct Tensor {
  TensorType            type;        // kInt8…kFloat32
  std::string           name;
  std::vector<uint32_t> dimensions;
  void*                 data;
  float                 qscale;
  float                 qoffset;
};
```

Rules that matter:

- **Index, not name.** The `Tensor` struct carries no index field — a tensor's
  only address is its position in the `tensors` vector, matching the `Caps()`
  `"dimensions"` order for whichever alternative was negotiated. `name` varies
  between exports of the same model and must not be used to identify a role.
- **Validate before indexing.** Check `tensors.size()` and each tensor's
  `dimensions` against what the code assumes, and log and return `false` on a
  mismatch. A wrong assumption here is an out-of-bounds read on `data`.
- **`data` is borrowed.** Valid only for the duration of the call. Never store the
  pointer; copy anything that must outlive the call.
- **Dequantize when the type is integral**: `real = (raw - qoffset) * qscale`.
  Declaring `"FLOAT32"` in `Caps()` means the engine delivers float data and the
  quantization fields are not needed. If a module declares `"UINT8"`, it must
  dequantize itself using each tensor's own `qscale`/`qoffset` — never a constant
  copied from elsewhere. **Declaring `"UINT8"` is rare and must be justified by
  evidence that the specific pipeline path genuinely delivers raw quantized
  bytes** (e.g. a module explicitly documented as bypassing the standard
  delegate dequantization) — not by the model's on-disk dtype alone. Default to
  `"FLOAT32"`; see the `Caps()` section above for why the wrong choice here
  crashes the upstream engine rather than just producing wrong data.

### `mlparams`

`Dictionary` is `unordered_map<string, std::any>`. The engine supplies, for
`object-detection`, `pose-estimation`, `image-segmentation`, `depth-estimation`,
and `super-resolution`:

| Key | Type | Meaning |
|---|---|---|
| `input-tensor-dimensions` | `Resolution` | Width/height of the model input tensor these outputs came from |
| `input-tensor-region` | `Region` | The sub-rectangle of that input tensor actually filled with image data |

Classification and tensor-generation modules receive no parameters.

Read them defensively — `std::any_cast` on a missing key throws:

```cpp
Region region{};
auto it = mlparams.find("input-tensor-region");
if (it != mlparams.end() && it->second.type() == typeid(Region))
  region = std::any_cast<Region>(it->second);
```

### The coordinate contract — the most common bug

`ObjectDetection::{left,top,right,bottom}` and `Keypoint::{x,y}` **must be in the
0.0–1.0 relative coordinate system** of the ROI the tensors came from.

Model outputs are typically in input-tensor pixels (0..640) or normalized to the
padded input including letterbox bars. The `input-tensor-region` gives the
rectangle that holds real image data, so the transform is:

```cpp
void Module::TransformDimensions(ObjectDetection& box, const Region& region) {
  box.top    = (box.top    - region.y) / region.height;
  box.bottom = (box.bottom - region.y) / region.height;
  box.left   = (box.left   - region.x) / region.width;
  box.right  = (box.right  - region.x) / region.width;
}
```

Applied with box coordinates already in input-tensor pixels. Skipping this puts
boxes at a fraction of their true size in the top-left corner — the classic
symptom of a module that "sort of works".

For letterboxed input, `region` already describes the letterbox content area, so
this single transform removes the padding too. Do not additionally hand-roll a
letterbox correction unless the measurements show one is needed.

### Output

`output` arrives already holding the **per-call, single-frame** container for the
module's declared type — never the doubly-nested `*Prediction` typedefs that
`qti-ml-post-process.h` also defines (`DetectionPrediction`, `PosePrediction`,
`ImageClassPrediction`, `AudioClassPrediction`). Those describe a batch of frames
at the pipeline level; `Process()` is called once per buffer and only ever
sees/fills the single inner container. This is confirmed by reading every shipped
module's `Process()` (`ml-postprocess-yolov8.cc`, `-hrnet.cc`, `-mobilenet.cc`,
`-yamnet.cc`, …) — casting to a `*Prediction` type makes `output.type()` mismatch
and silently drops every result.

| Caps `"type"` | Cast `output` to | Fill by |
|---|---|---|
| `object-detection` | `ObjectDetections` (`vector<ObjectDetection>`) | `detections.emplace_back(entry)` per box |
| `pose-estimation` | `PoseEstimations` (`vector<PoseEstimation>`) | `estimations.emplace_back(pose)` per pose |
| `image-classification` | `ImageClassifications` (`vector<ImageClassification>`) | `classifications.emplace_back(entry)` per label |
| `audio-classification` | `AudioClassifications` (`vector<AudioClassification>`) | `classifications.emplace_back(entry)` per label |
| `image-segmentation` | `Segmentations` (`vector<Segmentation>`) | `segmentations.push_back(mask)` — one `Segmentation` per call |
| `depth-estimation` | `DepthMaps` (`vector<DepthMap>`) | `depthmaps.push_back(map)` — one `DepthMap` per call |
| `super-resolution` | `VideoFrame` | fill the **already-allocated** `frame.planes[...].data` in place |
| `tensor` | `Tensors` (`vector<Tensor>`) | `memcpy` into the **already-allocated** `outtensors[i].data` |

Check the type before casting — every shipped module does:

```cpp
if (output.type() != typeid(ObjectDetections)) {
  LOG(logger_, kError, "Unexpected output type!");
  return false;
}
ObjectDetections& detections = std::any_cast<ObjectDetections&>(output);
```

Two of the eight types do **not** follow the "cast an empty vector, then append
new entries" pattern the other six use:

- **`super-resolution`**: the engine pre-allocates `frame` with real `width`,
  `height`, `format`, and `planes[i].data` from the negotiated downstream caps.
  `Process()` must validate those against the tensor's own dimensions (the
  shipped `ml-postprocess-srnet.cc` returns `false` on a mismatch) and write
  pixels into the existing plane buffer — never replace `frame` with a freshly
  constructed `VideoFrame`.
- **`tensor`**: the engine pre-allocates `outtensors` with the count and
  per-tensor `dimensions`/`data` buffers the downstream element expects (the
  shipped `ml-postprocess-tensor.cc` validates `outtensors.size()` and then
  `memcpy`s into each `.data`). Never `push_back`/`resize` this vector — the
  caller-owned buffers behind its existing entries are what downstream elements
  actually read.

Cast to a **reference** and fill it in place for all eight types; assigning a
fresh value into `output` loses the engine's pre-typing (and, for
`super-resolution`/`tensor`, its pre-allocated buffers).

Return `true` on success. Returning `false` makes the element log a processing
failure for that buffer — use it for real errors, not for "nothing detected". Zero
detections with `true` is the correct way to say "nothing in this frame".

## Result Structs — Required Fields

| Type | Must fill |
|---|---|
| `ObjectDetection` | `name`, `confidence`, `left`, `top`, `right`, `bottom` (relative); optional `color`, `landmarks`, `xtraparams` — **if `landmarks` is populated, every `Keypoint`'s `name` is mandatory, not optional** (see note below) |
| `PoseEstimation` | `name`, `confidence`, `keypoints` (relative x/y); optional `links`, `xtraparams` — **every `Keypoint` in `keypoints` must have a non-empty `name`** (see note below) |
| `ImageClassification` / `AudioClassification` | `name`, `confidence`; optional `color`, `xtraparams` |
| `Segmentation` | `labels`, `colors`, `n_rows`, `n_columns` |
| `DepthMap` | `values`, `colors`, `n_rows`, `n_columns` |
| `VideoFrame` (super-resolution) | `width`, `height`, `format`, `planes` |

`confidence` is a percentage in IMSDK's convention (0–100), matching the
`confidence` settings key. Convert from a 0–1 model score.

`color` is a packed 32-bit overlay color; take it from `LabelsParser` rather than
hardcoding, so the labels file controls rendering.

**`Keypoint::name` (and its Mode C/P equivalent `MLKeypoint::name`) has no
non-empty default — it defaults to `""`.** Whenever `landmarks` (on
`ObjectDetection`) or `keypoints` (on `PoseEstimation`) is populated, every
element pushed must get an explicit, non-empty, reference-sourced name before
being pushed. An empty name compiles and runs fine in this module/callback's own
code, then crashes downstream — `SIGSEGV` from a `gst_structure_validate_name`
assertion failure — the moment that detection's metadata is serialized by
`qtimetamux` or an equivalent stage, which makes the fault look unrelated to this
code. See `references/troubleshooting.md` Issue 22 and
`references/module-templates.md`'s Pose Estimation section.

## Build and Install

### Standalone (default)

`CMakeLists.txt` for an out-of-tree module:

```cmake
cmake_minimum_required(VERSION 3.16)
project(IMSDK_POSTPROC_<NAME> LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -Wall -Wextra -Werror -Wno-unused-parameter")

# Headers copied from the IMSDK tree, or pointed at it via IMSDK_MODULES_INCLUDE_DIR.
include_directories(${IMSDK_MODULES_INCLUDE_DIR})

set(TARGET_NAME ml-postprocess-<name>)

add_library(${TARGET_NAME} SHARED ml-postprocess-<name>.cc)

install(
  TARGETS ${TARGET_NAME}
  LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR}/imsdk/qtimlpostprocess/modules
  PERMISSIONS OWNER_EXECUTE OWNER_WRITE OWNER_READ
              GROUP_EXECUTE GROUP_READ
              WORLD_EXECUTE WORLD_READ
)
```

Required headers from
`gstreamer/gst-plugin-mlpostprocess/modules/`: `qti-ml-post-process.h`, plus
`qti-labels-parser.h` and `qti-json-parser.h` if used. Copy them into an
`include/` subfolder of the artifact or point `IMSDK_MODULES_INCLUDE_DIR` at the
source tree — state which in the README.

### In-tree

Only when the user asks. Add `ml-postprocess-<name>.{cc,h}` under the matching
`modules/<category>/` directory, append an `add_library` + `install` block to that
directory's `CMakeLists.txt` following the existing blocks exactly, and — for a new
category directory — add `add_subdirectory(<category>)` to `modules/CMakeLists.txt`.
Note that the in-tree build compiles with `-Werror`.

### Deploying to a device

Route this through `qimsdk-deploy` Mode M rather than copying by hand:

```bash
python3 <qimsdk-deploy>/references/deploy_mode_m.py --artifact-path <artifact_dir>
```

The library must be built for the device's architecture (aarch64), not the
workstation's. Cross-compilation and deployment belong to `qimsdk-deploy` Mode M
(the plain `g++-aarch64-linux-gnu` cross-compiler — a post-process module links no
IMSDK library, so no SDK or sysroot is involved); do not hand-roll a cross toolchain
here.

A plain `scp` into the module directory is the wrong move for three reasons Mode M
handles: the directory is compiled into the plugin and differs by plugin family, so it
must be read off the device rather than assumed; around two dozen module names ship in
the OS image, so an unguarded copy can silently replace part of `/usr/lib`; and an
interrupted transfer leaves a truncated `.so` exactly where the plugin will `dlopen` it.

Verify on device:

```bash
gst-inspect-1.0 qtimlpostprocess | grep -A5 module
```

The new module appears in the `module` property's enum once its `Caps()` parses.
If it does not appear, the library failed to load or the caps JSON is malformed —
run with `GST_DEBUG=qtimlpostprocess:5` and see `references/troubleshooting.md`.

## Usage After Installation

```bash
gst-launch-1.0 ... ! qtimlpostprocess \
    module=<name> \
    labels=<LABELS_PATH> \
    settings='{"confidence": 50.0}' \
  ! ...
```

For live camera or RTSP detection pipelines also set `bbox-stabilization=true`.
Full pipeline construction belongs to `qimsdk-gstreamer-app-builder`.
