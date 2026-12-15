# Image-Classification Implementations

This category covers `image-classification`-typed IMSDK postprocess modules. The
source files in this directory were copied **verbatim** from the shipped IMSDK
`gst-plugin-mlpostprocess` modules for Retrieval Grounding — so a reuse/adapt/
no-match decision for a new model can be checked against real, running code
instead of a description of it. See `../README.md` for the exact-match /
similar-match / no-match / uncertain procedure this file's entries feed into.
Six modules are documented below: `mobilenet`, `mobilenet-softmax`, `qfr`,
`qfr-softmax`, `ocr`, `ocr-recognizer`.

**A note on reading `kModuleCaps` for these six modules.** For `mobilenet` /
`mobilenet-softmax`, the `"tensors"` array has exactly one entry and that entry's
`"dimensions"` list holds range-bounded alternatives for the single tensor
`Process()` reads (`tensors[0]`) — straightforward. For `ocr` / `ocr-recognizer`,
the `"tensors"` array has **two** entries, but `Process()` for both only ever reads
`tensors[0]`; the two entries read as two alternative shapes for that one tensor,
not two concurrent tensors. For `qfr` / `qfr-softmax`, the `"tensors"` array has
only **one** entry whose `"dimensions"` lists six fixed shapes, yet `Process()`
indexes `tensors[0]` through `tensors[5]` as six distinct, ordered tensors. Whether
the JSON schema itself distinguishes "alternative shapes for one tensor" from
"an ordered list of required tensors" is **not determinable from these six source
files alone** — the schema's authoritative definition lives outside this
directory (e.g. whatever parses `Caps()` in the GStreamer plugin). Treat
`Process()`'s actual indexing, documented per module below under "Runtime
assumptions", as the ground truth for tensor count/order — not a literal reading
of the JSON structure.

---

## `module=mobilenet`

**Files:** `ml-postprocess-mobilenet.cc`, `ml-postprocess-mobilenet.h`

### Tensor contract (from `Caps()`)
- type: `image-classification`
- Alternative 1: format=`["FLOAT32"]`, dimensions=`[1, [2, 6440]]` — a single
  batch=1 tensor of per-class scores, class count ranging 2..6440.

### Decode semantics
- Score handling: values are used **as-is**, no softmax/sigmoid applied.
  `confidence = data[idx];` (`ml-postprocess-mobilenet.cc:107`) — i.e. the tensor
  is treated as already-normalized probabilities. Confirms
  `decode-recipes.md`'s "Softmax Classification" section, "values already sum to
  ~1.0 over `C`" branch.
- Top-K / thresholding: no top-K; every class index is compared individually
  against `threshold_` and kept if `confidence >= threshold_` (lines 109-111).
  No sorting — output order follows tensor index order, not confidence order.
- Class index base: `idx` is a plain 0-based loop over `n_inferences =
  tensors[0].dimensions[1]`; mapped to a label via `labels_parser_.GetLabel(idx)`
  / `GetColor(idx)` — i.e. tensor index `idx` must equal the label file's 0-based
  row index.
- `json_settings`: `"confidence"` (number, percent) → `threshold_ =
  confidence / 100.0`. Default `threshold_ = kDefaultThreshold = 0.70` if
  `json_settings` is empty.
- Labels file: **mandatory**. `Configure()` returns `false` immediately if
  `labels_parser_.LoadFromFile(labels_file)` fails (line 71-74).
- **Observed quirk:** `entry.confidence = confidence;` stores the raw 0..1
  tensor value directly — it is **not** multiplied by 100 before being stored,
  unlike `mobilenet-softmax` (below) which does `* 100`. The default
  `threshold_` (`0.70`) is on the same 0..1 scale, so the comparison is
  internally consistent, but the resulting `ImageClassification.confidence`
  for this module reports on a 0..1 scale while `mobilenet-softmax` reports
  0..100. This is present in the shipped source as-is; flagged here rather than
  "fixed" in the writeup.

### Runtime assumptions
- `Caps()` declares `FLOAT32`; `Process()` reads via
  `static_cast<const float*>(tensors[0].data)` — matches, no dtype mismatch.
- No external library dependency beyond the shared headers
  (`qti-ml-post-process.h`, `qti-labels-parser.h` via the `.h`); only
  `<cstdio>`, `<cstdlib>`, `<cmath>`, `<algorithm>` from the header.
- Assumes exactly one tensor at index 0, 2-D `[1, N]`. No bounds-check on
  `tensors.size()` or `tensors[0].dimensions.size()` before indexing — passing
  a tensor with fewer than 2 dimensions would be undefined behavior.

### Reuse criteria
- **Exact match:** model emits a single `FLOAT32` tensor `[1, N]` (2 ≤ N ≤
  6440) whose values already sum to ~1.0 (verify empirically per
  `decode-recipes.md`), with a label file whose row order matches tensor index
  order 0-based.
- **Similar match:** same single-tensor `[1, N]` layout but values are
  unbounded logits (sum far from 1.0) — use `mobilenet-softmax` instead; only
  the activation step differs, everything else (labels, threshold key,
  per-index iteration) is identical. Also similar if N falls outside 2..6440
  (caps range would need adjusting, decode logic is unaffected).
- **No match:** class count tensor is multi-dimensional beyond `[1, N]` (e.g.
  spatial logits), or the model needs top-K selection / per-class NMS, or no
  labels file is available (this module hard-fails `Configure()` without one).

---

## `module=mobilenet-softmax`

**Files:** `ml-postprocess-mobilenet-softmax.cc`, `ml-postprocess-mobilenet-softmax.h`

### Tensor contract (from `Caps()`)
- type: `image-classification`
- Alternative 1: format=`["FLOAT32"]`, dimensions=`[1, [2, 2000]]` — single
  batch=1 tensor of per-class logits, class count ranging 2..2000. (Note: this
  module's class-count ceiling, 2000, is lower than plain `mobilenet`'s 6440 —
  verbatim from each module's own `kModuleCaps`.)

### Decode semantics
- Score handling: softmax is explicitly computed over all classes before use:
  `sum += exp(data[idx])` for all classes, then
  `confidence = (exp(data[idx]) / sum) * 100` (lines 106-112). Confirms
  `decode-recipes.md`'s "values are unbounded logits → apply softmax" branch.
- Top-K / thresholding: same per-index threshold filter as `mobilenet`, no
  sorting/top-K; `confidence < threshold_` discards that class.
- Class index base: identical to `mobilenet` — 0-based tensor index, mapped
  through `labels_parser_.GetLabel(idx)` / `GetColor(idx)`.
- `json_settings`: `"confidence"` (percent) → `threshold_ = confidence /
  100.0`, default `0.70`.
- Labels file: **mandatory**, same hard failure in `Configure()` as `mobilenet`.
- **Observed quirk:** unlike `mobilenet`, here `confidence` is explicitly scaled
  `* 100` before the threshold compare and before being stored in
  `entry.confidence` — so this module's output is on a 0..100 scale while
  `threshold_`'s *default* (0.70) is still on a 0..1-ish scale copied from the
  same `kDefaultThreshold` constant as `mobilenet`. With no `json_settings`
  override, nearly every softmax output class will exceed a `0.70` threshold
  when the scale is 0..100 — i.e. the default threshold is effectively
  non-filtering for this module unless `json_settings` explicitly sets
  `"confidence"` (which is itself expected as a 0..100 percent value per the
  `/100.0` conversion). Document as observed; a real deployment of this module
  should always pass `"confidence"` in `json_settings` explicitly.

### Runtime assumptions
- `Caps()` declares `FLOAT32`; `Process()` reads via
  `static_cast<const float*>(...)` — matches.
- No external library dependency beyond `<cmath>` (`exp`) used from the shared
  headers.
- Same single-tensor, 2-D `[1, N]`, no-bounds-check assumption as `mobilenet`.

### Reuse criteria
- **Exact match:** single `FLOAT32` tensor `[1, N]` (2 ≤ N ≤ 2000) carrying
  unbounded logits (empirically: values not already summing to ~1.0), labels
  file available with matching 0-based row order.
- **Similar match:** same shape but values already normalized — use
  `mobilenet` instead. Also similar if N > 2000 (only the caps range differs,
  not the decode math).
- **No match:** multi-dimensional per-class output, or no labels file
  available (hard Configure() failure here too).

---

## `module=qfr`

**Files:** `ml-postprocess-qfr.cc`, `ml-postprocess-qfr.h`

### Tensor contract (from `Caps()`)
- type: `image-classification`
- Single declared tensor descriptor: format=`["FLOAT32"]`, dimensions=
  `[1, 512]`, `[1, 32]`, `[1, 2]`, `[1, 2]`, `[1, 2]`, `[1, 2]` (six shapes
  listed verbatim). See the top-of-file note: `Process()` actually treats
  these as **six separate, ordered tensors** (`tensors[0]`..`tensors[5]`), not
  six alternatives for one tensor — confirmed by indexing, not by the JSON
  shape alone.

### Decode semantics
- Score handling (face match): `tensors[0]` (`[1,512]`) is a face-embedding
  vector. `FaceRecognition()` computes cosine similarity
  (`CosineSimilarityScore`, `product / sqrt(v1²) / sqrt(v2²)`) between it and
  every stored face template's `whole` feature vector loaded from the face
  database; the database entry with the highest similarity becomes `pid` /
  `confidence` (raw cosine similarity, 0..1-ish, no further activation).
- Score handling (accessory tensors): `AccessoryTensorScore(tensors, idx)` for
  `idx` in `{2,3,4,5}` (open-eyes, glasses, mask, sunglasses) returns
  `data[1]` **directly, with no softmax** (`ml-postprocess-qfr.cc:247`) — the
  2-element accessory tensor is assumed already a probability pair, this is
  the module's defining difference from `qfr-softmax` (see below).
- Score handling (liveliness): `tensors[1]` (`[1,32]`) is compared to the
  face's stored `liveliness` vector via `CosineDistanceScore` =
  `sqrt(2 * (1 - cosine_similarity))`.
- Thresholding: a single `threshold_` (default `0.70`, or `json_settings`
  `"confidence"/100`) gates: (a) whether `pid` counts as a match
  (`confidence < threshold_` after `FaceRecognition()`), (b) each accessory
  flag (`score >= threshold_`), (c) the liveliness flag.
- Class index base: `pid` is the 0-based index into `face_database_`, which is
  populated in the order the `"databases"` array appears in `json_settings`;
  label lookup is `labels_parser_.GetLabel(pid)` / `GetColor(pid)` — so the
  labels file row order must match the `"databases"` array order, and
  `LoadFaceDatabase()` enforces this at load time (`face->name !=
  labels_parser_.GetLabel(idx)` → hard failure).
- `json_settings` fields: `"confidence"` (percent, default 0.70 effectively
  since `threshold_` default is `kDefaultThreshold = 0.70` unscaled) →
  `threshold_`; `"databases"`: array of objects, each with a `"database"`
  string — path to a per-face binary template file, loaded via
  `LoadFaceDatabase(idx, filename)`.
- Labels file: **mandatory** (`Configure()` fails if `LoadFromFile` fails),
  and additionally cross-checked by name against each loaded face database
  entry.
- Binary face-database format (from `LoadFaceDatabase`): `uint32 version`,
  `uint32 n_features` (must be `512`), `uint32 n_lvns_features` (must be
  `32`), `char[20] name`, `float[32] liveliness`, `uint32
  n_feature_templates`, then per template: `float[512] half` + `float[512]
  whole`.
- **Observed quirk:** `has_open_eyes`, `has_glasses`, `has_mask`,
  `has_sunglasses`, `has_lvns` are all computed and only `LOG(..., kTrace,
  ...)`'d — none of them are written into `entry.xtraparams` or any other
  field of the output `ImageClassification`. Only `name`, `confidence`, and
  `color` reach the caller. A consumer that needs those accessory flags
  downstream gets nothing from this module as shipped.
- **Observed quirk:** `entry.confidence = (pid != -1) ? confidence : (100.0 -
  confidence); entry.confidence *= 100.0;` — in the no-match branch this can
  produce values far above 100 if `confidence` (a cosine similarity, normally
  0..1) is near 0 (`(100.0 - ~0) * 100.0 ≈ 10000`). Reported as literally
  present in source, not a corrected interpretation.
- Not an OCR module — no character-decode logic present.

### Runtime assumptions
- `Caps()` declares `FLOAT32` for all six slots; `Process()`
  `reinterpret_cast<const float*>(tensors[idx].data)` for each — matches, no
  dtype mismatch.
- External dependency: `<fstream>` (via the `.h`, for `std::ifstream` reading
  face-database files from disk) and `<cxxabi.h>` is `#include`d in the `.cc`
  but has no visible use in the code shown (dead include as far as this file
  goes).
- **Strong ordering/count assumption:** `Process()` unconditionally indexes
  `tensors[0]` through `tensors[5]` with no `tensors.size()` bounds check — a
  model producing fewer than six tensors, or tensors in a different order,
  causes undefined behavior (out-of-range vector access), not a graceful
  failure.

### Reuse criteria
- **Exact match:** model emits exactly six ordered `FLOAT32` tensors —
  `[1,512]` face embedding, `[1,32]` liveliness embedding, then four `[1,2]`
  accessory pairs (open-eyes, glasses, mask, sunglasses in that order) — where
  each accessory tensor's index-1 value is already a probability (no softmax
  needed), and a face database in the binary format above is available per
  enrolled identity.
- **Similar match:** same six-tensor layout and order, but the accessory
  tensors are raw 2-class logits needing softmax — use `qfr-softmax` instead
  (the only coded difference between the two modules is
  `AccessoryTensorScore`'s activation; everything else is byte-identical).
  Also similar if the module needs to surface the accessory/liveliness flags
  downstream — that requires adding `xtraparams` population, since the
  shipped code only logs them.
- **No match:** anything other than exactly this six-tensor face-recognition
  layout (e.g. a single face-embedding-only model with no liveliness/accessory
  heads, or a face model with a different database format).

---

## `module=qfr-softmax`

**Files:** `ml-postprocess-qfr-softmax.cc`, `ml-postprocess-qfr-softmax.h`

### Tensor contract (from `Caps()`)
- type: `image-classification`
- Identical to `qfr`: single tensor descriptor, format=`["FLOAT32"]`,
  dimensions=`[1, 512]`, `[1, 32]`, `[1, 2]`, `[1, 2]`, `[1, 2]`, `[1, 2]` —
  byte-identical `kModuleCaps` string to `qfr`.

### Decode semantics
- Everything is identical to `qfr` (`FaceRecognition`, `CosineSimilarityScore`,
  `CosineDistanceScore`, `FaceHasLiveliness`, thresholding, labels/database
  loading, `json_settings` keys, the two "observed quirks" above) **except**
  `AccessoryTensorScore`:
  ```cpp
  for (idx = 0; idx < n_values; ++idx) { value = data[idx]; sum += exp(value); }
  float score = (exp(data[1]) / sum);
  ```
  (`ml-postprocess-qfr-softmax.cc:249-259`) — a 2-class softmax is computed
  over the accessory tensor's two values and the softmax probability of index
  1 is returned, instead of `qfr`'s raw `data[1]`. This is the single
  confirmed semantic difference between the two modules.
- Not an OCR module.

### Runtime assumptions
- Identical to `qfr` in every respect (dtype match, `<fstream>` dependency,
  unused `<cxxabi.h>` include, six-tensor fixed-order assumption with no
  bounds check).

### Reuse criteria
- **Exact match:** same six-tensor face-recognition layout as `qfr`, but the
  four accessory tensors are raw 2-class logits (not already probabilities) —
  verify by checking whether the two values already sum to ~1.0 (if so, use
  `qfr`; if they are unbounded, use this module), per the same
  distinguish-empirically rule `decode-recipes.md` states for
  `mobilenet`/`mobilenet-softmax`.
- **Similar match:** same six-tensor shape with already-probability accessory
  values — use `qfr` instead (swap is a one-line activation change). Same
  xtraparams-surfacing caveat as `qfr`.
- **No match:** same as `qfr` — any layout other than this exact six-tensor
  face-recognition signature.

---

## `module=ocr`

**Files:** `ml-postprocess-ocr.cc`, `ml-postprocess-ocr.h`

### Tensor contract (from `Caps()`)
- type: `image-classification`
- Alternative 1: format=`["FLOAT32"]`, dimensions=`[26, 1, 37]` — fixed
  26-timestep, batch=1, 37-class layout.
- Alternative 2: format=`["FLOAT32"]`, dimensions=`[1, [26, 48], 37]` —
  batch=1, timestep count ranging 26..48, 37-class layout. (Per the top-of-file
  note, `Process()` only ever reads `tensors[0]`, so these two entries are
  alternative shapes for that one tensor, not two concurrent tensors.)
- 37 = `strlen("_0123456789abcdefghijklmnopqrstuvwxyz")` — blank + 10 digits +
  26 lowercase letters, matching `kAlphabet` in the source.

### Decode semantics
- Score handling: **plain per-timestep argmax**, no softmax/sigmoid applied —
  `for (num = 1; num < n_characters; ++num) c_id = (pclass[num] > pclass[c_id])
  ? num : c_id;` (lines 122-123). Argmax is activation-invariant so this works
  regardless of whether the tensor is raw logits or probabilities.
- Top-K / thresholding: **`threshold_` is configured in `Configure()` but
  never referenced in `Process()`.** No thresholding is actually applied to
  the decoded output — confirmed by reading `Process()` end to end; no use of
  `threshold_` appears.
- Class index base: 0-based per timestep; index 0 is the blank/underscore
  character and is skipped (`if (!c_id) continue;`); any other index appends
  `kAlphabet[c_id]` to the result string directly, with **no CTC-style
  repeated-character collapsing** — consecutive timesteps mapping to the same
  non-blank character both get appended (contrast with `ocr-recognizer`
  below, which does collapse repeats).
- `json_settings`: `"confidence"` (percent) → `threshold_ = confidence /
  100.0`, default `0.70` — read but, per above, not used in `Process()`.
- Labels file: **not used**. `Configure()` never references `labels_file` or
  any `LabelsParser` (the `.h` has no `LabelsParser` member at all).
- Character-decode logic: per-timestep independent argmax over the 37-class
  alphabet, blank skipped, no repeat collapsing, no CTC blank-separated
  re-emission handling.
- **Observed quirk:** `entry.confidence = data[idx];` after the row loop uses
  `idx`'s final value, which equals `n_rows` (the loop-exit value), as a flat
  index straight into `data` — not scaled by `n_characters`/stride, and not
  tied to any particular character's probability. This does not correspond to
  a meaningful confidence score; reported as literally present in source, not
  corrected.

### Runtime assumptions
- `Caps()` declares `FLOAT32`; `Process()` reads via
  `reinterpret_cast<const float*>(tensors[0].data)` — matches.
- No external library dependency beyond `qti-json-parser.h` (for
  `json_settings` parsing only).
- Assumes exactly one tensor at index 0, handles the `[26,1,37]` vs
  `[1,N,37]` shape ambiguity by checking `if (n_rows == 1) n_rows =
  tensors[0].dimensions[1];` — i.e. it detects which axis is the "1" and reads
  timesteps from the other. No bounds-check on `tensors.size()` or dimension
  count before indexing.

### Reuse criteria
- **Exact match:** model emits a single `FLOAT32` tensor shaped `[26,1,37]`
  or `[1,N,37]` (26 ≤ N ≤ 48), 37-class alphabet exactly matching
  `_0123456789abcdefghijklmnopqrstuvwxyz` order, and the use case tolerates
  (a) no thresholding and (b) no repeated-character collapsing (i.e. the
  model's own head is expected to not repeat a character across consecutive
  timesteps, or repeats are acceptable in the output).
- **Similar match:** same tensor shape/alphabet but the task needs CTC-style
  blank/repeat collapsing or per-character confidence thresholding — those
  are present in `ocr-recognizer`, not here; porting that logic onto this
  tensor shape (37-class instead of 97-class alphabet) is the adaptation
  needed.
- **No match:** alphabet size other than 37, or timestep count outside
  26..48 (unless caps are widened), or need for an actual working confidence
  threshold / repeat-collapse out of the box.

---

## `module=ocr-recognizer`

**Files:** `ml-postprocess-ocr-recognizer.cc`, `ml-postprocess-ocr-recognizer.h`

### Tensor contract (from `Caps()`)
- type: `image-classification`
- Alternative 1: format=`["FLOAT32"]`, dimensions=`[250, 1, 97]` — fixed
  250-timestep, batch=1, 97-class layout.
- Alternative 2: format=`["FLOAT32"]`, dimensions=`[1, [26, 250], 97]` —
  batch=1, timestep count ranging 26..250, 97-class layout. Same
  single-tensor-with-alternatives reading as `ocr` (only `tensors[0]` is
  read).
- 97 = 1 CTC blank (index 0) + `kAlphabet.size()` (96: 10 digits + 34
  punctuation/symbol characters + 26 uppercase + 26 lowercase), confirmed by
  counting the `kAlphabet` vector literal in the source.

### Decode semantics
- Score handling: **true per-timestep softmax**, not just argmax — for each
  timestep, `max_logit`/`k` (argmax) found first, then
  `exp_values[c] = exp(logits[c] - max_logit)` for all 97 classes, summed, and
  `p = exp_values[k] / sum_exp` is the emitted probability for the argmax
  class (lines 119-143) — a numerically-stable softmax, confirming values are
  treated as raw logits needing activation (unlike `ocr`'s plain argmax).
- Top-K / thresholding: no top-K; a **per-character** threshold is applied —
  a character is only appended if `p > threshold_` (default `kDefaultThreshold
  = 0.90`, notably higher than every other module in this directory, which
  default to `0.70`).
- Class index base / CTC collapse: `blank = 0`. For each timestep, the
  character is appended only if `k != blank && k != prev && k < alpha_size &&
  k > 0` — i.e. **classic CTC collapse**: consecutive timesteps with the same
  non-blank argmax are merged into one character (only the first of a run
  emits), and `prev` is updated every timestep (including blank timesteps),
  so a blank between two same-character runs correctly allows the character
  to re-emit. `kAlphabet[k-1]` maps the 1-based (post-blank-removal) class
  index to a character; the character is kept only if
  `std::isalnum(ch[0]) || ch[0] == ' '` **and** `p > threshold_` — a
  character that is itself alnum/space but below the per-character confidence
  floor is dropped (logged at `kTrace`), not substituted or retried.
- `json_settings`: `"confidence"` (percent) → `threshold_ = confidence /
  100`, default `0.90`.
- Labels file: **not used** — `Configure()` never references `labels_file`
  (the `.h` has no `LabelsParser` member).
- Character-decode / CTC-like logic actually present: yes, in full — per-step
  softmax, blank skip, consecutive-repeat collapse, per-character
  alnum/space + probability-floor filter, confidence = mean of emitted
  per-character probabilities if any character was emitted, else mean of all
  per-timestep max-probabilities as a fallback (lines 159-170). Output name is
  prefixed `"label_" + result` (e.g. `"label_ABC123"`), not the raw decoded
  string.

### Runtime assumptions
- `Caps()` declares `FLOAT32`; `Process()` reads via `(float *)
  tensors[0].data` — matches.
- No external library dependency beyond `<limits>` (`std::numeric_limits`) and
  `<cmath>` (`std::exp`), plus `qti-json-parser.h` for settings.
- Defensive checks present (unlike every other module in this directory):
  explicit `tensors.empty()` check and `tensors[0].dimensions.size() < 3`
  check, both returning `false` with a logged error before any indexing.
  Still assumes exactly one tensor at index 0 and resolves the `[250,1,97]`
  vs `[1,N,97]` ambiguity the same way as `ocr` (`if (n_rows == 1) n_rows =
  tensors[0].dimensions[1];`).

### Runtime assumptions — CTC specifics
- `prev` is initialized to `std::numeric_limits<uint32_t>::max()`, so the
  very first timestep can never incorrectly collapse against a nonexistent
  prior character.

### Reuse criteria
- **Exact match:** model emits a single `FLOAT32` tensor shaped `[250,1,97]`
  or `[1,N,97]` (26 ≤ N ≤ 250), 97-class alphabet in exactly this module's
  `kAlphabet` order (blank at 0, then digits/punctuation/upper/lower as listed
  in source), raw (un-activated) logits, and CTC-style decoding (blank +
  repeat collapse) is the desired behavior.
- **Similar match:** same CTC decode need but a different alphabet size/order,
  or timestep range outside 26..250 — the collapse/threshold/softmax logic
  transfers directly, only `kAlphabet` and the `97`/range in `Caps()` need
  changing. Also similar to `ocr` if the model's head doesn't need true CTC
  collapse (plain argmax decode) — in that direction, drop the softmax and
  collapse logic, keep the single-tensor shape handling.
- **No match:** output already decoded to text/token-ids outside the model
  (nothing left for this module to do), or a transformer-decoder-style
  autoregressive text head (no per-timestep classification tensor at all).
