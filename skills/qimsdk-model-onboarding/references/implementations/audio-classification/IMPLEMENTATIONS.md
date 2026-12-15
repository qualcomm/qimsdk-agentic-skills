# Audio Classification — Proven Implementations

Task: classifying audio clips/streams into labeled events or decoded speech
text. Two shipped modules in this category: `module=yamnet` (per-clip
multi-label sound-event classification) and `module=wave2vec` (per-frame
CTC-style speech decoding). Source copied verbatim from the shipped IMSDK
`gst-plugin-mlpostprocess` for retrieval grounding — see `../README.md` for
the exact/similar/no-match/uncertain match procedure.

## `module=yamnet`

**Files:** `ml-postprocess-yamnet.cc`, `ml-postprocess-yamnet.h`

### Tensor contract (from `Caps()`)
- type: `audio-classification`
- Alternative 1 (only alternative): format=`FLOAT32`, dimensions=`[1, 521]` — one flat per-class score vector, 521 classes (AudioSet-sized).

### Decode semantics
- `Process()` iterates every one of the 521 class scores
  (`dimensions[1]`) and treats each `data[idx]` as an **already-activated**
  0..1 probability — `confidence = data[idx] * 100`; no softmax/sigmoid is
  applied anywhere in the code.
- This is **multi-label**, not top-1: every class index whose confidence
  clears the threshold gets its own `AudioClassification` entry (name + color
  from `labels_parser_`), not just the single highest-scoring class.
- `Configure()` reads an optional `json_settings` object's `"confidence"`
  field (0..100 scale) and sets `threshold_ = confidence / 100`. Default
  `threshold_` is the literal constant `0.70` (unscaled).
- **Observed scale mismatch, documented as written, not fixed:** the
  per-class `confidence` computed in `Process()` is on a `0..100` scale
  (`data[idx] * 100`), but it is compared directly against `threshold_`,
  which is on a `0..1` scale (default `0.70`, or `settings/100`). The check
  `if (confidence < threshold_) continue;` therefore only discards scores
  below `0.7` out of `100` — i.e. as coded this threshold is effectively far
  looser than the `"confidence"` setting name implies. This is read directly
  from the source, not an inference.
- **Labels file: mandatory.** `Configure()` fails if
  `labels_parser_.LoadFromFile(labels_file)` fails. Must have at least 521
  entries, indexed 0..520, used for both `GetLabel()` (name) and `GetColor()`
  (color).

### Runtime assumptions
- Caps declares `FLOAT32`; `Process()` reads via
  `static_cast<const float*>` — consistent with `Caps()`.
- No external library dependency beyond the shared headers.
- Assumes exactly one input tensor, accessed as `tensors[0]` with no
  `tensors.size()` guard. Also requires `output.type() == typeid(AudioClassifications)`,
  checked and failed explicitly otherwise.

### Reuse criteria
- **Exact match:** a single `FLOAT32` `[1, 521]` tensor of independent,
  already-0..1-activated per-class probabilities (no softmax needed), where
  the desired behavior is multi-label (emit every class above threshold, not
  just top-1), and a 521-entry label file matching the AudioSet class order
  is available.
- **Similar match:** same flat `[1, C]` per-clip shape/dtype but a different
  class count/vocabulary (custom sound-event set) — `Caps()`'s literal `521`
  and the label file need to change together; or the raw values are
  unbounded logits rather than already-activated probabilities — a softmax
  step would need to be added, this module does not do one.
- **No match:** the output has a time axis (per-frame scores, e.g.
  `[1, T, C]` like `wave2vec` below) rather than one flat per-clip vector, or
  the task needs CTC-style sequence decoding.

## `module=wave2vec`

**Files:** `ml-postprocess-wave2vec.cc`, `ml-postprocess-wave2vec.h`

### Tensor contract (from `Caps()`)
- type: `audio-classification`
- Alternative 1 (only alternative): format=`FLOAT32`, dimensions=`[1, 124, 32]` — per-timestep (124 frames) distribution over 32 symbols (a CTC-style vocabulary/alphabet, e.g. letters + a blank token).

### Decode semantics
- `Process()` performs a **greedy CTC-style decode** across the
  `sequence_length` (124) timesteps: for each frame it finds
  `max_class`/`max_conf` via per-frame argmax over `num_classes` (32); it
  **skips** the frame if `max_class == 0` (index 0 treated as the CTC blank
  token) or if `max_class == last_class` (collapses consecutive repeated
  predictions, the standard CTC repeat-collapse rule). Otherwise it appends
  `labels_parser_.GetLabel(max_class)` onto one growing string and accumulates
  `max_conf` into a running sum.
- The result is a **single** `AudioClassification` entry (not one per class)
  whose `name` is the full decoded character string, and whose `confidence`
  is the average of the kept per-frame max confidences
  (`confidence /= res_num`), emitted only `if (confidence >= threshold_)`.
  Values are used directly as probabilities — no softmax/sigmoid applied.
- `Configure()` reads the same optional `json_settings["confidence"]`/100
  pattern as `yamnet`; default `threshold_ = 0.70`. Unlike `yamnet`, the scale
  here is self-consistent: both `confidence` (an average of raw per-frame
  values assumed already `0..1`-ish) and `threshold_` are on the same `0..1`
  scale.
- **Labels file: mandatory.** `Configure()` fails on load failure. Index 0 is
  implicitly reserved as the blank/skip token and is never emitted as text —
  the label file's entry at index 0 (if any) is effectively unused.

### Runtime assumptions
- Caps declares `FLOAT32`; `Process()` reads via
  `static_cast<const float*>` — consistent with `Caps()`.
- No external library dependency beyond the shared headers.
- Assumes exactly one input tensor, accessed as `tensors[0]` with no
  `tensors.size()` guard; also requires `output.type() == typeid(AudioClassifications)`.
- Hard-codes blank-token index as `0` and does the decode as a single pass
  with no beam search / language-model rescoring.

### Reuse criteria
- **Exact match:** a single `FLOAT32` `[1, 124, 32]` (or same-shaped `[1,T,C]`
  family) tensor representing a per-frame CTC distribution over symbols where
  index 0 is the blank/skip token, a simple greedy (non-beam-search) decode is
  acceptable, and a label file maps indices `1..31` to characters.
- **Similar match:** same per-frame-distribution-over-symbols semantics but a
  different `T` (sequence length) or `C` (vocabulary size) — `Caps()`'s
  literal `[1, 124, 32]` needs relaxing/updating to the measured shape, same
  index-mapping/decode logic otherwise; or the model's blank index is not `0`
  — that constant needs changing.
- **No match:** the model outputs a single per-clip classification (no time
  axis), or the task requires beam-search/language-model-assisted CTC
  decoding, or there are multiple output heads.
