# qimsdk-debug Sample Prompts

Prompts that exercise `skills/qimsdk-debug/`, which triages GStreamer and plugin problems from debug logs. Each prompt expects a log and the pipeline or source that produced it.

- `DBG_01_pipeline_never_reaches_playing.md` - pipeline stuck before PLAYING
- `DBG_02_empty_overlay_after_postprocess.md` - pipeline runs but no detections are drawn
- `DBG_03_custom_preprocess_callback_not_firing.md` - custom preprocess callback never called

Paths in angle brackets are placeholders; replace them with your own.
