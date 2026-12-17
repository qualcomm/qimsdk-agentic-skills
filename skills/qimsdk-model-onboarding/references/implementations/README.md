# Implementation Reference Library — Retrieval Grounding

This directory is the skill's **retrieval-grounding store**: the proven, shipping
IMSDK postprocessing implementations, kept inside the skill itself so they are
always available as grounded reference material — independent of whether an
external `qimsdk`/`gst-plugin-mlpostprocess` checkout happens to be present on
this host.

## Why this exists

Generating decode code from memory is how a plausible-but-wrong postprocess
module gets built — the Non-Negotiable Invariants in `SKILL.md` already forbid
inventing decode math. This directory gives Step 3/4 of the workflow something
concrete to check *before* falling back to the documented contract in
`module-contract.md` / `module-templates.md` / `decode-recipes.md`: a model whose
measured signature and semantics line up with one of these files should reuse or
adapt that file's actual logic, not have its decode re-derived from scratch.

## Layout

```
references/implementations/
├── README.md                     — this file
├── shared/                        — qti-ml-post-process.h, qti-json-parser.h,
│                                    qti-labels-parser.h — the IModule interface,
│                                    Tensors/Dictionary/Region/Resolution types,
│                                    and JSON/labels parsing every module below
│                                    is written against
├── object-detection/              — 10 modules (yolov8, yolov5, yolo-nas,
│                                    ssd-mobilenet, qfd, qpd, palmd, east-textdt,
│                                    easy-ocr-detector, mediapipe-pose)
├── image-classification/          — 6 modules (mobilenet, mobilenet-softmax,
│                                    qfr, qfr-softmax, ocr, ocr-recognizer)
├── image-segmentation/            — 2 modules (deeplab-argmax, yolov8-seg)
├── pose-estimation/                — 5 modules (hrnet, posenet, hlandmark,
│                                    lite-3dmm, mediapipe-pose-landmark)
├── depth-estimation/               — 1 module (midas-v2)
├── super-resolution/               — 1 module (srnet)
├── audio-classification/           — 2 modules (yamnet, wave2vec)
└── tensor-generation/               — 1 module (tensor, raw passthrough)
```

Each category directory contains the module source **copied verbatim** from the
shipped `gst-plugin-mlpostprocess/modules/<category>/` (the `.cc`/`.h` pair per
module, plus the category's `CMakeLists.txt`), and one `IMPLEMENTATIONS.md`
documenting every module in it: tensor contract, decode semantics, runtime
assumptions, and reuse criteria. These names and categories mirror
`references/module-catalog.md`'s "Modules by Type" table — that table is the
one-line index; the `IMPLEMENTATIONS.md` files here are the grounded detail
behind each row.

This is a documentation and grounding store, not a build target — nothing here
is compiled by this skill. A Mode M build still goes through
`references/module-templates.md` and `references/module-contract.md`, using a
file in this directory as its starting point when one is a similar match.

## The Match Procedure

After Step 3 (Classify the signature) produces a candidate type and the measured
tensor signature, and before/alongside the Step 4 built-in-module catalog check,
check this directory for a matching implementation. Four outcomes:

| Outcome | Meaning | Action |
|---|---|---|
| **Exact match** | The measured signature falls inside the implementation's documented `Caps()` tensor contract, and the model's confirmed decode semantics (box convention, activation, NMS, class base, etc.) agree with that implementation's documented decode semantics | Reuse the existing module or logic as-is. If the signature matches a shipped built-in module's caps, this is the same outcome as `module-catalog.md`'s Reuse Decision Procedure — generate the reuse manifest artifact, do not rebuild. |
| **Similar match** | Shapes/tensor roles are close (often within the same `Caps()` alternative or an adjacent one) but something documented differs — a different box convention, a different activation, a different class count outside the declared range, NMS present where the reference has none, etc. | Use the matching implementation as a **grounded reference**: start from its actual code, and change only the specific, named differences. Document in the generated artifact's README exactly which lines/behaviors were adapted and why — citing the source implementation file and the specific fact that changed. |
| **No match** | The measured signature and semantics do not resemble any implementation documented in this directory | Generate a new implementation using the documented contract (`module-contract.md`, `module-templates.md`) and whatever decode source `decode-recipes.md`/the model's own reference implementation/the user supplies. This is new code, not grounded in an existing implementation — say so explicitly. |
| **Uncertain match** | It is not clear from the measured signature and available decode facts whether this is "similar" or "no match" — e.g. tensor shapes match an alternative but no decode-semantics source is available to confirm or rule out agreement | **Ask the user a targeted question**, or **reject** generation and say exactly what fact is missing. Never guess a match and never guess a "no match" either — both are a guess with the same failure mode `SKILL.md`'s No-Guessing invariant already forbids. |

State which implementation(s) were checked and which outcome was reached, the
same way `module-catalog.md`'s Reuse Decision Procedure already requires stating
which built-in modules were checked — "no implementation matches" without having
actually checked this directory is the failure mode this store exists to prevent.

## Each Implementation Documents

Every `IMPLEMENTATIONS.md` entry covers, per module:

- **Tensor contract** — the tensor count, shapes, dtypes, and per-tensor role, as
  declared in that module's actual `Caps()` JSON (not recalled, not summarized
  from the model's name).
- **Decode semantics** — box convention / coordinate scale / score activation /
  NMS presence / class-index base / keypoint or mask layout, as implemented in
  that module's actual `Process()`, cited to the code.
- **Runtime assumptions** — anything about the dtype a module actually reads at
  vs. what `Caps()` declares (see `module-catalog.md`'s FLOAT32-vs-on-disk-dtype
  note — the same caution applies to every file here), external library
  dependencies, and settings/labels requirements from `Configure()`.
- **Reuse criteria** — concrete, checkable conditions for exact match, similar
  match, and no match, specific to that module — not a restatement of the
  generic table above.

## Keeping This Store Current

When Step 5 generates a genuinely new implementation (the "no match" outcome)
and it is later confirmed working through verification, add it to the matching
category directory here with its own `IMPLEMENTATIONS.md` entry, the same way
`decode-recipes.md` asks confirmed recipes to be added so "the next model in the
same family does not repeat the investigation." This directory's value compounds
only if it stays a complete record of what has actually been proven, not a
one-time snapshot.
