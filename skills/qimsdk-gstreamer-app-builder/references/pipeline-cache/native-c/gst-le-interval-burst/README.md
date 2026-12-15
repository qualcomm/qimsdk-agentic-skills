# gst-le-interval-burst

## Purpose

Runs interval still-image burst rounds alongside H.264 recording, with a worker thread, AE/AWB property locks, temporary video-pad deactivation, bounded pending-capture waits, cancellation and video-pad recovery. Supports JPEG, NV21 YUV, and sensor-sized Bayer by explicit selection.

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
This interval-burst topology uses `op-mode=fastswitch` and
`video_0::type=preview`, including when the branch records H.264 MP4.
The source track role is not selected by its downstream codec. This preview
configuration is evidenced on Pakala AU163; it is not a default for ordinary
LE recording apps. The app reads back the registered pad enum before READY
and rejects a mismatched role. Revalidate the role for another source/image.

## Placeholders to Fill

The placeholders above must be resolved from the caller's workspace and board;
no camera, build directory or target serial is silently guessed.

## Pipeline Flow

### Text Summary

The fastswitch camera's preview-type `video_0` records NV12 GBM through Codec2 H.264
and MP4. In READY, the app configures JPEG, NV21 or sensor-sized Bayer caps
before requesting `image_1`; its queue and fakesink handoff write numbered
images. A worker configures locks, pauses video and submits each interval
round, then restores actual video flow and drains completions. Completed
rounds reuse the still stream; interruption/final shutdown restores video
before one cancellation, worker join and recording EOS.

### Mermaid Diagram

```mermaid
flowchart TD
  C[qtiqmmfsrc] -->|video_0| V[NV12 GBM caps]
  C -->|image_1| J[JPEG NV21 or Bayer caps]
  subgraph Recording
    V --> Q[queue] --> E[qtic2venc] --> H[H264 caps]
    H --> P[h264parse] --> M[mp4mux] --> F[filesink]
  end
  subgraph Interval images
    J --> I[queue] --> A[fakesink]
  end
  W[Native burst worker and recovery] -.-> C
```

## Steps to Compile

1. Put this artifact in the existing source tree as
   `src/vendor/qcom/opensource/gst-plugins-qti-oss/gst-plugin-examples/gst-le-interval-burst/`.
2. Add `add_subdirectory(gst-le-interval-burst)` inside the parent CMake
   `ENABLE_CAMERA AND ENABLE_VIDEO_ENCODE` block. LE uses explicit registration.
3. Use the existing machine/distro build configuration; for Kailua:

```bash
cd <LE_WORKSPACE>
MACHINE=kalama DISTRO=qti-distro-rb-debug source poky/qti-conf/set_bb_env.sh build-qti-distro-rb-debug
bitbake gstreamer1.0-plugins-qti-oss-examples
```

Find the installed binary in that recipe's `image/usr/bin/gst-le-interval-burst`.
If the image inherits `rm_work`, its normal cleanup can remove that workdir
after packaging. Extract only `usr/bin/gst-le-interval-burst` from the generated
examples IPK into a fresh host directory, preserving executable permissions.
Do not use an upstream SSH SDK installer, host pkg-config outside the Yocto
sysroot, or a cleansstate command merely to build a new example.

Artifact preflight (not a compile or runtime result):

```bash
QIMSDK_SP_FAMILY=downstream QIMSDK_C_APP_PROFILE=le-gstreamer QIMSDK_EXPECTED_VIDEO_PAD_TYPE=preview bash <BUILDER_SKILL>/references/verify-c-app.sh main.c CMakeLists.txt
```

The expected pad type comes from the original request/source evidence,
not from generated README text. `QIMSDK_EXPECTED_VIDEO_PAD` defaults to
`video_0`; set it explicitly when validating another requested pad. The
optional check requires Python 3 and a literal pipeline template. A dynamic
configuration it cannot resolve is rejected, not silently accepted.

## Steps to Run

The binary and any referenced files must be present on the device. No model,
label, audio or external media asset is required. Deploy only the newly built
application; do not replace platform multimedia libraries.

Host:

```bash
adb -s <ADB_SERIAL> push <BUILT_BIN> /usr/bin/gst-le-interval-burst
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
/usr/bin/gst-le-interval-burst --camera <CAMERA_ID> --output /data/output/<RUN_ID>/record.mp4 --image-dir /data/output/<RUN_ID>/images --format jpeg --rounds 2 --count 3 --interval-ms 200 --duration 40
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
Require `VIDEO-CONFIG: pad=video_0 type=preview expected=preview` and
`WORKER: joined` in the actual run log. For raw images, use `IMAGE-LAYOUT`
planes, strides and offsets together with negotiated caps and file size;
do not assume the allocation is tightly packed.
Use a parser/demuxer on the generated MP4 to confirm decodability; caps alone
do not prove measured FPS or visual orientation. A timeout or ERROR is a
failure, even if a partial file exists. SIGINT/SIGTERM request graceful EOS;
shutdown has a 10-second EOS deadline.

## Burst and Cancellation Controls

The normal run must complete exactly `rounds * count` files, zero pending
requests, matching video deactivate/reactivate counts and clean recording EOS.
Keep the configured still stream across completed rounds. Cancel it once at
shutdown or interruption, only after reactivating video. On this LE source,
per-round cancellation clears the client image-FD cache while the callback
side can retain its sent-buffer cache, invalidating later mappings.
The worker owns request timing and recovery; image completions use a standard
fakesink buffer-handoff callback with `enable-last-sample=false`, not
Appsink's retained reusable sample. Never mutate a sample after unref.

Run the same executable with `--format yuv` or `--format bayer` under
new output/image directories. YUV is NV21. Bayer uses sensor dimensions read in
READY unless overridden; pass sensor-proved `--bayer-format` and string
`--bpp` explicitly. Raw files include allocation padding, not a universal
packed-layout promise.

For a recovery test use `--count 30 --interval-ms 200
--cancel-after-ms 2200` with a new output directory. This intentionally ends
an active burst: not all 30 files are expected. Require cancel-capture,
zero pending requests, video recovery, worker join and muxer EOS.
The pure-C lock check is property readback only, not metadata AE/AWB convergence.
