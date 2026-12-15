Debug a QIM SDK detection pipeline that runs normally but draws no boxes on the display, using the qimsdk-debug skill and the attached GStreamer debug log.

## Triage Behavior
- Confirm from the log that inference runs and that the postprocess element receives tensors
- Work through the possible causes in order: wrong postprocess module, labels or settings mismatch, confidence threshold too high, tensor dtype or layout mismatch, metadata not reaching the muxer or overlay
- For each cause, say whether the log supports it, contradicts it, or cannot tell
- Do not assume the model is wrong; do not conclude from a synthetic or blank test input
- Name the single most likely cause and the one change that would confirm it

## Inputs
- Log:      <path to the GStreamer debug log>
- Pipeline: <gst-launch command or application source>
- Model:    <model file> with postprocess module <module>
- Symptom:  video plays, no detections are drawn, no errors in the console
