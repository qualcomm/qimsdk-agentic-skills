# gst-le-record-snapshot

## Purpose

Records a 1280x720, 30 FPS H.264 MP4 while capturing JPEGs on demand through the separate image pad. Tracks asynchronous completion and cancels outstanding requests before shutdown.

## Files

- `main.c`: complete native GStreamer C application, not a gst-launch wrapper.
- `CMakeLists.txt`: C-only target linked to the existing LE GStreamer libraries.
- `README.md`: configuration, build, run and expected outputs.

## Assumptions

Build profile: **le-gstreamer**. The current complete LE workspace must prove
this ordinary GStreamer C contract before selecting it. The reference evidence
is Kailua AU1037: `gst-plugin-examples/gst-appsink/main.c`, its CMake target,
and `gstreamer1.0-plugins-qti-oss-examples.bb`. This profile does not use or
require upstream `gst/sampleapps/gst_sample_apps_utils.h` or `gstappsutils`.
It requires GStreamer >= 1.20, GStreamer app/video libraries, and GLib Unix APIs.
Do not download a replacement upstream project or SDK.

The camera ID is mandatory; do not infer it from the software product. Caps,
image formats and camera action signals must be confirmed in the current
`qtiqmmfsrc` source and on the selected board. Image pads select JPEG through
caps, not a fictional `image_1::type=jpeg` property. Metadata pointer
properties contain C++ CameraMetadata objects, not GstStructure data.

## Configuration

Supply `<LE_WORKSPACE>`, the existing build directory, `<ADB_SERIAL>`,
`<CAMERA_ID>`, `<BUILT_BIN>` and a new `<RUN_ID>`. All outputs are under
`/data/output/<RUN_ID>`; an existing MP4 output is rejected.
The reference recording caps are 1280x720 NV12 GBM at 30 FPS.

## Placeholders to Fill

The placeholders above must be resolved from the caller's workspace and board;
no camera, build directory or target serial is silently guessed.

## Pipeline Flow

### Text Summary

Camera `video_0` records NV12 GBM frames through Codec2 H.264, parser,
MP4 muxer and filesink. The separate `image_1` JPEG branch feeds a queued
fakesink handoff callback, which writes numbered JPEGs without retaining the
camera buffer. Stdin `c` or the automatic timer submits video-image captures;
`q`, signals or the duration limit drain/cancel requests before recording EOS.

### Mermaid Diagram

```mermaid
flowchart TD
  C[qtiqmmfsrc] -->|video_0| V[NV12 GBM caps]
  C -->|image_1| J[JPEG caps]
  subgraph Recording
    V --> Q[queue] --> E[qtic2venc] --> H[H264 caps]
    H --> P[h264parse] --> M[mp4mux] --> F[filesink]
  end
  subgraph Image capture
    J --> I[queue] --> A[fakesink]
  end
  R[Native capture controls] -.-> C
```

## Steps to Compile

1. Put this artifact in the existing source tree as
   `src/vendor/qcom/opensource/gst-plugins-qti-oss/gst-plugin-examples/gst-le-record-snapshot/`.
2. Add `add_subdirectory(gst-le-record-snapshot)` inside the parent CMake
   `ENABLE_CAMERA AND ENABLE_VIDEO_ENCODE` block. LE uses explicit registration.
3. Use the existing machine/distro build configuration; for Kailua:

```bash
cd <LE_WORKSPACE>
MACHINE=kalama DISTRO=qti-distro-rb-debug source poky/qti-conf/set_bb_env.sh build-qti-distro-rb-debug
bitbake gstreamer1.0-plugins-qti-oss-examples
```

Find the installed binary in that recipe's `image/usr/bin/gst-le-record-snapshot`.
If the image inherits `rm_work`, its normal cleanup can remove that workdir
after packaging. Extract only `usr/bin/gst-le-record-snapshot` from the generated
examples IPK into a fresh host directory, preserving executable permissions.
Do not use an upstream SSH SDK installer, host pkg-config outside the Yocto
sysroot, or a cleansstate command merely to build a new example.

Artifact preflight (not a compile or runtime result):

```bash
QIMSDK_SP_FAMILY=downstream QIMSDK_C_APP_PROFILE=le-gstreamer bash <BUILDER_SKILL>/references/verify-c-app.sh main.c CMakeLists.txt
```

## Steps to Run

The binary and any referenced files must be present on the device. No model,
label, audio or external media asset is required. Deploy only the newly built
application; do not replace platform multimedia libraries.

Host:

```bash
adb -s <ADB_SERIAL> push <BUILT_BIN> /usr/bin/gst-le-record-snapshot
adb -s <ADB_SERIAL> shell
```

Device shell (the recipe installed executable permissions; no device chmod):

```bash
export PATH=/opt/qti/qimsdk/usr/bin:$PATH
export LD_LIBRARY_PATH=/opt/qti/qimsdk/usr/lib:/opt/qti/qimsdk/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
export GST_PLUGIN_PATH=/opt/qti/qimsdk/usr/lib/gstreamer-1.0${GST_PLUGIN_PATH:+:$GST_PLUGIN_PATH}
export GST_PLUGIN_SCANNER=/opt/qti/qimsdk/usr/libexec/gstreamer-1.0/gst-plugin-scanner
export XDG_RUNTIME_DIR=/run/user/root
export WAYLAND_DISPLAY=wayland-1
/usr/bin/gst-le-record-snapshot --camera <CAMERA_ID> --output /data/output/<RUN_ID>/record.mp4 --image-dir /data/output/<RUN_ID>/jpeg --captures 3 --capture-interval-ms 1500 --duration 12
```

The shown runtime paths/socket are evidenced on Kailua AU1037, not universal
LE defaults. Confirm them for another image. Wayland environment is needed by
this image's hardware transform even when no display sink is used.

Host retrieval:

```bash
adb -s <ADB_SERIAL> pull /data/output/<RUN_ID> ./<RUN_ID>
```

## Expected Result

Exit status 0, `RESULT: PASS`, nonzero encoded-buffer count and muxer EOS.
Use a parser/demuxer on the generated MP4 to confirm decodability; caps alone
do not prove measured FPS or visual orientation. A timeout or ERROR is a
failure, even if a partial file exists. SIGINT/SIGTERM request graceful EOS;
shutdown has a 10-second EOS deadline.

## Capture Controls

Use `--captures 0` for interactive operation: enter `c` to request one
JPEG and `q` to finish recording. The automatic mode uses the same
capture-image action, serializes outstanding requests, and checks the requested
file count. JPEG files are written by a standard fakesink buffer-handoff
callback with `enable-last-sample=false`; the callback borrows/maps the
buffer and the sink releases it after return.

This is deliberate on GStreamer 1.20: Appsink keeps an internal reusable sample
even when BaseSink last-sample is disabled, which can retain a QMMF still
buffer during teardown. Do not copy legacy code that accesses a sample after
unref. Case 2 remains the Appsink example.
