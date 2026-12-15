# Tensor Generation — Proven Implementations

Task: raw tensor pass-through/repackaging — taking a model's own raw output
tensors and copying/re-exposing them to the app with little or no decode
logic, for models whose "postprocessing" is really just reshaping which
tensors the app receives. One shipped module in this category:
`module=tensor`. Source copied verbatim from the shipped IMSDK
`gst-plugin-mlpostprocess` for retrieval grounding — see `../README.md` for
the exact/similar/no-match/uncertain match procedure.

## `module=tensor`

**Files:** `ml-postprocess-tensor.cc`, `ml-postprocess-tensor.h`

### Tensor contract (from `Caps()`)
- type: `tensor`
- The `Caps()` JSON lists a single `"tensors"` block whose `"dimensions"`
  array has four entries: `[1, 63]`, `[1, 1]`, `[1, 1]`, `[1, 63]`, all under
  one `"format": ["FLOAT32"]`.
- **This is structurally different from every other module in this skill's
  catalog.** In every other module, multiple entries in a `"dimensions"` list
  mean *alternative* shapes for the *same single* input tensor. Here,
  `Process()` (see below) proves the four entries are instead the **four
  distinct input tensors expected together, in positional order** — not
  alternatives. Read this `Caps()` block positionally, not as alternatives,
  when comparing it against a candidate model's real signature.
- Mapped against the `.cc` comments: tensor 0 = `[1,63]` hand/pose landmark
  coordinates in image space (63 = 21 keypoints × 3 coords, per the module's
  own comment), tensor 1 = `[1,1]` (unused by `Process()`, see below), tensor
  2 = `[1,1]` handedness scalar ("closer to 0 → left hand, closer to 1 → right
  hand" per the code comment), tensor 3 = `[1,63]` the same keypoints in world
  coordinates.

### Decode semantics
- `Process()` hard-requires exactly 4 input tensors
  (`tensors.size() != 4` → log error, `return false`) and exactly 3
  pre-allocated output `Tensors` (`output_tensors.size() != 3` → same).
- It cross-checks `tensors[0].dimensions[1] == tensors[3].dimensions[1]`
  (coordinate tensor and world-coordinate tensor must agree on keypoint
  count), and uses `ValidateTensorSize()` (product of each tensor's
  `dimensions`, **not** byte size) to confirm `tensors[0]`↔`output_tensors[0]`,
  `tensors[2]`↔`output_tensors[1]`, and `tensors[3]`↔`output_tensors[2]`
  element counts match.
- It then `memcpy`s: `tensors[0]` (image coords) → `output_tensors[0]`,
  `tensors[2]` (handedness) → `output_tensors[1]`, `tensors[3]` (world
  coords) → `output_tensors[2]`. **`tensors[1]` is read only for the count
  check and is never copied anywhere — it is silently dropped.** This is a
  selective raw pass-through/repackaging, not a learned decode: no math is
  applied to any value, only reordering/dropping/copying.
- `Configure()` ignores both `labels_file` and `json_settings` and always
  returns `true`.
- Labels file: **not used** at all.

### Runtime assumptions
- `GetTensorTypeSize()` only has cases for `kInt8`, `kUint8`, `kInt32`,
  `kUint32`, `kFloat16` (computed as `sizeof(float)/2`, i.e. just the byte
  count `2`, not a real half-float conversion), and `kFloat32`. There is
  **no case for `kInt16`/`kUint16`/`kInt64`/`kUint64`** — any of those output
  tensor dtypes falls to the `default:` branch, logs an error, and returns
  size `0`, which would make the subsequent `memcpy` copy zero bytes.
- `ValidateTensorSize()` compares only the **product of dimensions**
  (element count) between input and output tensors — it does not check that
  their element byte-widths/dtypes agree. Two tensors with the same element
  count but different dtypes would still "pass" this check.
- Despite that, every `memcpy` in `Process()` unconditionally reinterprets
  all three copied *source* tensors (`tensors[0]`, `tensors[2]`,
  `tensors[3]`) as `const float*`, regardless of their own declared `type`
  field — the module hard-assumes all three are `FLOAT32` on the wire.
  The copy length used is the **output** tensor's type size
  (`GetTensorTypeSize(output_tensors[N].type)`), not the input's.
- No external library dependency beyond `<cstring>` (`memcpy`).
- Fixed index mapping is assumed: exactly 4 inputs / 3 outputs, with input
  indices `0, 2, 3` kept (in that order) and index `1` always dropped.

### Reuse criteria
- **Exact match:** the model's real output signature is exactly this 4-tensor
  layout — `[1,63]` landmark coordinates, `[1,1]` presence/score, `[1,1]`
  handedness, `[1,63]` world coordinates — all genuinely `FLOAT32` on the
  wire, and the app wants exactly 3 repackaged output tensors (coords,
  handedness, world-coords) with the presence/score tensor dropped.
- **Similar match:** same 4-tensor family/intent (coords + score + handedness
  + world-coords pass-through) but a different keypoint count (not 63 = 21×3,
  e.g. a different landmark model with more/fewer points) — `Caps()`'s
  literal `[1,63]`/`[1,63]` entries need relaxing to the measured count; the
  index mapping (`0,2,3` kept, `1` dropped) and the float-reinterpret
  assumption still apply unchanged.
- **No match:** any tensor count other than exactly 4 in / 3 out, a model
  whose outputs aren't already in this specific coordinate-triplet shape, or
  any of the three copied source tensors (`0`, `2`, `3`) is genuinely a
  non-float dtype on the wire — this module would mis-copy it since it always
  reinterprets as `float`.
