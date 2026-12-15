# Full Onboarding (Preprocess + Postprocess)

How to run both sides of the skill for one model. Use this when the request is a
bare "onboard `<model>`", or names both sides. A request that names one side runs
only that side's track from `SKILL.md`.

## Order

1. **Identify** the model at a known local path.
2. **Inspect once**: `python3 scripts/inspect_model.py <model_path> --json model-io.json`.
   The same file feeds both tracks. Do not re-run it per side.
3. **Decide both sides before generating either** — it surfaces missing facts early:
   - Preprocess: Mode pre-B vs pre-C/pre-P (`SKILL.md` Step P1).
   - Postprocess: classify, catalog/implementation-library check, Mode M/C/P (Steps 3–4).
4. **Ask once** for everything missing across both sides (target language, color
   matrix, normalization, box convention, label set, …) rather than one question per
   side. Follow each side's no-guessing rule: no confirmed fact, no artifact.
5. **Generate** both artifacts (preprocess `Step P2`, postprocess `Step 5`).
6. **Verify** each side with its own harness (`preprocess/host-harness.md`,
   `host-harness.md`).

## Language consistency

If both sides need callbacks and the user is building one app, both must use the same
app language: pre-C with post-C (C++ app, `qimsdk-cpp-app-builder`) or pre-P with
post-P (Python app, `qimsdk-python-app-builder`). Mode M (native module) pairs with
any preprocess mode. State the pairing chosen and why.

## Deliverables

Two artifact folders, side by side, each with its own `README.md` and a copy of the
same `model-io.json`:

| Side | Folder prefix |
|---|---|
| Preprocess | `qimsdk-model-preprocess-adapter-` / `qimsdk-cpp-preprocess-adapter-` / `qimsdk-python-preprocess-adapter-` |
| Postprocess | `imsdk-postproc-` / `qimsdk-cpp-adapter-` / `qimsdk-python-adapter-` / `qimsdk-model-adapter-` |

Hand both folders to the app builder in one request so it integrates the preprocess
callback (`"process"` signal on `qtimlvconverter`) and the postprocess together.

## Reporting

Report per side, never combined:

| | Preprocess | Postprocess |
|---|---|---|
| Mode chosen and why | | |
| Verification tier reached (1–4) | | |
| Device validation | pending / verified / not-applicable | pending until `qimsdk-deploy` Mode M returns `module_registered: true` (Mode M); otherwise per artifact |

A passing tier on one side says nothing about the other. If one side was rejected for a
missing fact, say which fact, and still deliver the side that could be completed.
