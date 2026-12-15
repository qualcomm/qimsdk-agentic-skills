# Generation Rules

Common rules for every artifact this skill produces, in any mode.

## Evidence Discipline

Every concrete value in generated code must have a traceable source. Before you
write a number or a tensor index, know which of these it came from:

| Source | Trust | Example |
|---|---|---|
| `inspect_model.py` output for this exact file | Authoritative | tensor index, shape, dtype, qscale, qoffset |
| The user's own statement in the prompt | Authoritative | "boxes are xyxy in pixels" |
| The model's reference implementation | Authoritative | official repo's decode function |
| `references/decode-recipes.md` | Authoritative for listed families only | YOLOv8 3-tensor split layout |
| `references/module-catalog.md` | Authoritative for built-in module facts | `qfd` is `object-detection` |
| Model name, paper, or your recollection | **Not a source** | "YOLO outputs 84 channels" |

If a value has no source in the top five rows, it is a TODO, not a value.

## No-Guess Rules

When decode information is missing, do not generate a stub artifact and present
it as finished. Ask the user a targeted question for the specific missing fact —
box convention, keypoint order, label set, normalization constant, whichever
single thing blocks the body — after doing everything that does not depend on
the answer (fetch, inspect, classify, catalog check, build scaffolding). See
"Clarification Rules" below for how to ask without blocking on things that are
actually measurable.

If the user cannot supply the missing fact and no recipe or reference
implementation covers it either, **reject the generation request**: say exactly
which fact is missing, where it would have to come from (a recipe, the
reference implementation, or the user), and stop. Do not deliver a compiling,
non-crashing artifact as if the request were complete — code that runs but
decodes nothing is indistinguishable, to whoever receives it next, from code
that correctly found nothing, which makes an unresolved TODO worse than an
honest rejection.

Return failure (`false` / `False`) only from a real validation branch — a
missing required tensor, a shape mismatch against the measured signature —
never as a stand-in for "decode not yet confirmed."

Placeholder names used while scaffolding (before a confirm-or-reject decision)
use angle brackets: `<MODEL_PATH>`, `<LABELS_PATH>`, `<SETTINGS_PATH>`,
`<MODULE_NAME>`. Never invent a filesystem path that looks real.

## Clarification Rules

Ask a targeted question — do not guess — when the missing information changes the
generated structure:

- Which mode (M / C / P) when the request does not imply one
- Task type when the signature is genuinely ambiguous (for example a single
  `[1, N, 4]` float tensor could be boxes or landmarks)
- Box coordinate convention when no recipe or reference covers the model
- Keypoint count and skeleton link order for a pose model not in the recipes
- Which label set and class order to use, when the model's class count does not
  match a known label set — but never the file's JSON schema itself: any
  generated `labels.json` always uses the canonical IMSDK format in
  `references/module-contract.md` (`{"id", "color", "label"}` objects), which is
  not a question to ask about

Do not ask about things you can measure. Run `inspect_model.py` instead of asking
the user for shapes.

Do everything that does not depend on the answer before asking. If only the decode
math is unknown, still inspect, classify, scaffold the module, wire the build, and verify it compiles —
then ask the one question that unblocks the body.

## Scope Rules

- Match the requested scope. A request for one module produces one module, not a
  module plus an app plus a deploy script.
- Do not add multi-stage daisy-chaining, ROI batching, tracking, or stabilization
  unless the user asked or the model's structure requires it.
- Do not convert, quantize, or re-export the model. If the model needs conversion
  to be usable, say so and stop — that is a different toolchain.
- Do not modify the IMSDK source tree in place unless the user explicitly asked for
  an in-tree module. Default to a standalone out-of-tree artifact folder.

## Comment Rules

Comment the non-obvious and skip the obvious. Comment-worthy in this domain:

- the measured tensor signature the code assumes, as a header block
- which tensor index maps to which semantic role
- dequantization math and where the scale/offset came from
- the coordinate transform out of ROI space into relative coordinates
- every TODO placeholder, naming the missing input
- any deviation from the model family's usual layout

Do not narrate `for` loops or restate what a line does.

## Code Style — Mode M

Match the surrounding IMSDK module sources exactly; generated code is read next to
them:

- 2-space indent, no tabs
- `snake_case` locals, `CamelCase` methods, trailing-underscore members (`logger_`)
- `static const` file-scope constants with a `k` prefix (`kDefaultThreshold`)
- the `Caps()` JSON in a raw string literal named `kModuleCaps`
- Qualcomm copyright header and `SPDX-License-Identifier: BSD-3-Clause-Clear`
- C++17, and the module must build clean under `-Wall -Wextra -Werror`
- log through the `LOG(logger_, kError, ...)` macro, never `printf` or `std::cout`

## Naming Rules

| Thing | Convention | Example |
|---|---|---|
| Module identity (`module=` value) | lowercase, dash-separated, model family | `yolov11-obb` |
| Source files | `ml-postprocess-<module>.{cc,h}` | `ml-postprocess-yolov11-obb.cc` |
| Built library | `libml-postprocess-<module>.so` (automatic from CMake target) | — |
| CMake target | `ml-postprocess-<module>` | — |
| Artifact folder (Mode M) | `imsdk-postproc-<module>` | `imsdk-postproc-yolov11-obb` |

The `module=` value and the file/target names must agree, because the engine
resolves the library path by string concatenation. See
`references/module-contract.md`.

## Reporting Rules

In the response after generating, state plainly:

1. The measured signature you built against (tensor names, shapes, dtypes).
2. The type and module decision, and whether you reused or built.
3. Where the decode math came from, or — if it could not be confirmed — that
   generation was rejected pending that information, and from whom/where it
   must come.
4. The verification tier reached, and what blocked a higher tier.
5. The exact `qtimlpostprocess` / callback wiring the user needs next.

Do not claim functional detection results without a tier-3 or tier-4 run.
