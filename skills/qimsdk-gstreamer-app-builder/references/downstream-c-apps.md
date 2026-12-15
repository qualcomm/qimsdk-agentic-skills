# Downstream Native GStreamer C Apps

Use only after `family=downstream` and the complete LE workspace/board gates
in `workspace-contract.md` pass. This file is an explicit LE override of
upstream sample-app utility templates, not another software family or mode.

## Select the build profile from evidence

- **sample-utils** (default): the current project proves the upstream-style
  utility header, matching API and `gstappsutils` library. Keep the existing
  upstream C guardrails; LE does not make these dependencies magically exist.
- **le-gstreamer**: the existing project proves ordinary GStreamer C examples,
  public GLib/GStreamer headers and recipe/CMake/install integration. Use
  application-owned context, bus/signal callbacks and state/cleanup handling.
  Do not include or link upstream sample-app utilities.

The evidenced reference is Kailua AU1037, GStreamer 1.20.7, with
`gst-plugin-examples/gst-appsink/main.c`, its CMake target, and
`gstreamer1.0-plugins-qti-oss-examples.bb`. Another image must pass the same
local gates; these paths are reference evidence, not universal LE layout.

For `le-gstreamer`, emit this marker in CMake and record the source/recipe
evidence and selected profile in README:

```cmake
# QIMSDK_C_APP_PROFILE: le-gstreamer
```

Verify explicitly:

```bash
QIMSDK_SP_FAMILY=downstream QIMSDK_C_APP_PROFILE=le-gstreamer bash references/verify-c-app.sh <artifact>/main.c <artifact>/CMakeLists.txt
```

Do not auto-select the profile merely because a model generated the marker.
A static verifier pass does not prove compilation or camera behavior.

## Native C artifact rules

Emit complete `main.c`, `CMakeLists.txt` and `README.md` in a
`qimsdk-gstreamer-<description>/` artifact. Cache names and local example
target names retain their `gst-le-*` source conventions.

1. Construct/link elements with public GStreamer C APIs or
   `gst_parse_launch()`. Check both the returned object and `GError`;
   a partial pipeline plus an error is a failed parse.
2. Resolve enum/flags by their registered nicks. Do not invent helper APIs,
   numeric QTI enum IDs or properties copied from another family.
3. Own ERROR/WARNING/EOS and SIGINT/SIGTERM handling. Begin with PAUSED, then
   PLAYING; keep transitions, completion waits and EOS shutdown bounded.
4. Preserve Appsink ownership: pull one sample, borrow its buffer, map/write,
   unmap, unref the sample once. Never use the buffer after sample unref.
   Disable sink last-sample retention on QMMF still buffers. GStreamer 1.20
   Appsink also retains its internal reusable sample, independent of that
   BaseSink property; callback unref alone can leave a QMMF image outstanding.
   The JPEG/burst examples therefore use standard fakesink buffer handoffs
   with `enable-last-sample=false`, while Case 2 demonstrates Appsink.
   A handoff buffer is borrowed: map/unmap within the callback, never unref
   it or store its pointer afterwards. Do not copy the legacy burst sample's
   access to a sample after unref.
   The `pull-sample` action returns one sample pointer, not a flow-return
   output parameter. Direct `gst_app_*` calls are also valid when
   `gstreamer-app-1.0` is explicitly linked in this ordinary-C profile.
5. Use a C-only build with public dependencies explicitly linked:
   `gstreamer-1.0`, `gstreamer-app-1.0`, `gstreamer-video-1.0`,
   and `gio-unix-2.0` as the app requires. Enable warnings and compile the
   actual target; do not infer PASS from verifier text.
6. Preserve the user's native scope. Do not replace an app with a
   `gst-launch` shell wrapper when callbacks/workers/capture are requested.

## Camera capture facts proved in the LE source

- Request `video_%u` and `image_%u` pads; specify
  the stream role from the original request and current source/device evidence.
  Ordinary recording examples use `video_0::type=video`. The evidenced
  fastswitch/NZSL interval-burst example uses `video_0::type=preview` even
  though that track feeds an H.264 encoder. Do not infer a source track role
  from its file extension or codec, or make preview a universal LE default.
- An image pad selects JPEG through `image/jpeg` caps. There is no
  `image_1::type=jpeg` property in this implementation; the pad already
  produces JPEG, so an extra JPEG encoder is unnecessary.
- Resolve the first parameter type of `capture-image` using
  `g_signal_query()`, then select `video` or `still` by enum nick.
  The action takes mode, count and a `GPtrArray *` metadata argument and
  returns gboolean. NULL metadata uses the source's default capture settings.
- `session-metadata`, `video-metadata`, `static-metadata` and related
  pointers are C++ CameraMetadata objects here. Do not pretend they are
  GstStructure objects or dereference them in pure C.
- Interval capture can use `op-mode=fastswitch`, mutable boolean
  `exposure-lock`/`white-balance-lock` and video-pad
  deactivation/reactivation, as the local burst example does.
  Property readback proves configured locks, not AE/AWB result-state
  convergence. Do not claim the latter without a real metadata bridge.
- `active-sensor-size` is readable after READY. Query it before Bayer
  caps negotiation in PAUSED; Bayer `bpp` is a string. CFA/bpp and supported
  sizes still require sensor-specific evidence.
  Do not request/link an image pad against ANY caps before that query: this
  source can fixate default caps on first link and reject a later JPEG/Bayer
  filter. Enter READY without the image branch, set its typed caps, then
  request/link the image pad and synchronize the new elements with the parent.
- Increment pending captures before emitting the action; callbacks can race
  with action return. Wait using a condition/deadline, handle late callbacks,
  cancel outstanding requests and restore video/locks before EOS and join.
  For NZSL burst, reactivate the video pad before cancelling still capture,
  including on interruption; the local source example warns that cancelling
  with the video stream inactive can kill the camera service. After submitting
  the last request, resume video and drain pending completions. Reuse the
  configured still stream across completed rounds; cancel it once at shutdown
  or interruption. In this LE client, per-round cancellation clears the image
  FD map while the callback can retain its sent-buffer cache. Verify an actual
  recovered video frame, not just a successful pad-activation return value.

## Four complete examples, increasing in complexity

| Cache directory under `pipeline-cache/native-c/` | Native behavior |
|---|---|
| `gst-le-camera-record/` | Camera, Codec2 H.264 MP4, error/state/EOS handling |
| `gst-le-record-transform/` | Recording + hardware scale/rotate + Appsink callback |
| `gst-le-record-snapshot/` | Recording + on-demand JPEG, async completion/cancel |
| `gst-le-interval-burst/` | Worker, multiple interval rounds, JPEG/YUV/Bayer, locks, video recovery and cancellation |

The interval example's architecture covers the local burst/interval sample,
not just timer-triggered snapshots. Its pure-C lock check is deliberately
limited to public property readback.

## Preserve the caller's video-pad contract

Before adapting a cached C app, carry through the requested camera mode,
pad name and stream type. For an explicit pad-type requirement, run
`verify-c-app.sh` with `QIMSDK_EXPECTED_VIDEO_PAD_TYPE=preview` or `video`,
selected from the original request/source evidence, not the generated README.
`QIMSDK_EXPECTED_VIDEO_PAD` defaults to `video_0`.

The optional Python 3 check inspects literal pipeline templates in C calls,
not comments or documentation. Missing, conflicting or dynamically unresolved
settings fail preflight. A preflight pass still requires the actual target:
read back the pad's registered enum nick, then check completed files,
pending=0, recovered frames, worker join and EOS. The interval cache includes
that runtime readback before opening the camera.

## Build and deploy through existing Mode C

Use the caller's existing Yocto environment. Register each example explicitly
with `add_subdirectory()` in the parent `gst-plugin-examples/CMakeLists.txt`;
this LE tree does not auto-discover new app directories. Build the existing
`gstreamer1.0-plugins-qti-oss-examples` recipe and use its binary/package output.

The image may inherit `rm_work`: after a successful full bitbake, the
recipe's `image/usr/bin/` can be removed by its normal cleanup task. In that
case extract only the requested new executable(s) from the recipe's generated
IPK into a unique host directory, preserving executable permissions. Do not
disable cleanup globally or assume a missing workdir means build failure.

Deploy only the new binary through explicit-serial ADB (or another transport
proved by the caller). Use the recipe's evidenced install directory
(`/usr/bin` on this image), not an executable script under `/data`.
Do not issue device `chmod`; scripts go non-executable under `/tmp` and
are run with `sh`. Media and verbose logs go under unique
`/data/output/<run>/` paths and are pulled before the next camera case.

Confirm the image's GST library/plugin/scanner and display environment in one
device shell. On the evidenced Kailua image, `qtivtransform` needs a valid
Wayland environment even when its output is Appsink, not display.

Report generation/preflight, real Yocto compilation and board run separately.
For MP4, check muxer EOS plus independent demux/parser validation. For capture,
check exact file count, formats, pending completion and recovery/cancel paths.
Do not claim measured FPS or visual correctness solely from negotiated caps.
