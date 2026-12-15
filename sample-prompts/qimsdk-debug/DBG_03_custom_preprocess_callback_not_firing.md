Debug a QIM SDK application whose custom preprocess callback is never called, using the qimsdk-debug skill and the attached GStreamer debug log.

## Triage Behavior
- Determine from the log whether the `qtimlvconverter` `process` signal handler was connected and whether the callback ever ran
- Check the conditions that stop the callback from firing, including the converter's `engine` setting and whether the handler is registered before the pipeline starts
- Check whether the model input then received zeros or unconverted data, and whether `mean` and `sigma` were also set
- State the root cause with the log lines that support it
- Propose the fix for the C++ case and the Python case separately, since the two differ

## Inputs
- Log:         <path to the GStreamer debug log>
- Application: <C++ or Python source that registers the preprocess callback>
- Symptom:     inference runs but outputs look like a blank input; a log line inside the callback never appears
