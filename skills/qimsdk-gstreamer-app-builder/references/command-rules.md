# LE Command Construction Rules

Cross-cutting rules for building GStreamer commands against downstream (LE)
targets. They also apply to element selection and wiring in C, C++ and Python
artifacts, using this skill's own API references. Both LE-specific and shared
GStreamer elements follow these rules.

Read `workspace-contract.md` first, then this file together with
the Downstream (LE / Yocto) section in `plugin-catalog.md`. Element facts live
there; selection and wiring policy lives here. For shared elements, upstream references are a
baseline and the current LE workspace or target device decides exact syntax.

## Local Validation Before Reuse

Before copying an upstream element or example literally, confirm every exact
property, request pad, caps field, memory feature, and enum value that affects
the requested topology. Prefer target `gst-inspect-1.0`; otherwise inspect the
current workspace source plus its recipe/machine configuration. Do not download
an upstream project to fill a downstream evidence gap.

Retrieved examples and pipeline caches may establish graph intent, but must be
adapted for the selected LE codec path, camera id, memory type, filesystem,
runtime assets, and caller-owned output/WiFi requirements.

## Codec Selection

Both codec paths exist on LE. Choose deliberately.

- **Prefer `qtic2venc` / `qtic2vdec`** for LE video encode and decode. This is
  the Codec2 path and the default for MMF and E2E work.
- **`v4l2*` codecs are available**, not absent. `gstreamer1.0-plugins-good`
  ships for LE machines with QTI v4l2 patches applied, including QC08C format
  support, `V4L2_BUF_FLAG_LAST` EOS handling, HEVC pixel format mapping, fd
  memory import, AV1 support, and encoder sink-before-src ordering.
- When current source or target evidence confirms the fd-memory-import patch,
  use the upstream IO-mode guidance as the downstream starting point:
  `dmabuf`=4, `dmabuf-import`=5;
  decoders and file/RTSP-source pipelines use `capture-io-mode=4 output-io-mode=4`;
  camera-source encode and AV-record into a mux use `capture-io-mode=4 output-io-mode=5`.
  Confirm the selected target and consult the upstream catalog for the full
  table rather than duplicating it here.
- **Do not swap `qtic2*` for `v4l2*` merely because an upstream AI example uses
  v4l2 elements.** Switch only when the caller asks for a v4l2 path explicitly,
  or when evidence shows the Codec2 path is unavailable on the target.
- `qtivenc` and `qtivdec` do not exist in the LE tree. Never emit them.
- For H.265 10-bit, insert `video/x-h265,profile=main-10` between encoder and
  parser.

## Camera

- `qtiqmmfsrc` is the LE camera source. `qticamsrc` is also registered on most
  LE SPs; its properties are documented upstream and apply as written.
- **Never default `camera=0`.** Keep `camera=<CAMERA_ID>` as a placeholder until
  the caller, an ATT document, or device evidence selects a concrete id. A
  guessed camera id produces a command that opens the wrong sensor or fails.
- Preserve caller-supplied stream caps verbatim: format, memory type, width,
  height, framerate, and stream pad names.
- Pad naming families are `video_%u`, `image_%u`, and `audio_%u`. Stream type is
  set per pad, e.g. `video_0::type=preview`.
- **Camera display branches require `video/x-raw(memory:GBM)`.** Shared memory
  cannot carry NV12 from the camera source; a display branch without the GBM
  memory qualifier will fail to negotiate.
- Pad index is sequential across all pad types on the same element. Two video
  pads means the first image pad is `image_2`.
- Image pads are on-demand and are triggered by the `capture-image` action
  signal, which requires `gst-pipeline-app` rather than `gst-launch-1.0`.

## File Output

- Every branch that writes a file ends with `sync=false async=false` unless the
  caller explicitly says otherwise. Omitting this is the most common cause of a
  truncated or empty output file in automated runs.
- `mp4mux` for MP4 outputs, `mpegtsmux` for TS and RTSP surrogate outputs,
  `multifilesink` for repeated snapshots.
- Do not force the upstream `sync=true` sink default onto E2E file-validation
  branches.

## Snapshot Packers

- `qtijpegpacker` and `qtidngpacker` are valid LE elements — see
  `plugin-catalog.md` for properties and constraints.
- **Fan-in topology belongs to the caller.** If the caller supplies a selected
  thumbnail variant, wire exactly that variant. Do not connect every arrow of a
  pipeline diagram into a single packer unless asked.
- `qtidngpacker` accepts exactly one image pad.
- `qtijpegenc camera-id=<id>` must match the camera id used by the source in
  camera snapshot branches.

## Display and RTSP

- Add `waylandsink` for preview or display branches only when requested.
- Generate WiFi or RTSP paths only when the caller states that WiFi or RTSP is
  in scope.

## AI Metadata Overlay

- Upstream AI topologies apply on LE, but keep caller-provided source, camera
  id, and sink requirements.
- For camera-source AI metadata overlay through `qtimetamux`, a
  `qtivtransform ! video/x-raw,format=NV12` branch may be needed before the mux
  to make buffers writable. Apply this to AI metadata overlay topologies only,
  never to ordinary snapshot packer flows.
- Prefer `qtivoverlay` (documented upstream) for metadata-driven overlay.
  `qtioverlay` is for property-driven static overlay.

## Verification Tooling Caveat

Upstream verify scripts blocklist a set of invented element names. One entry,
`qtioverlay`, is a **real element on LE** and will be falsely flagged. When
verifying an LE command that legitimately uses `qtioverlay`, treat that
particular finding as a false positive.

Genuinely nonexistent on LE, and correctly flagged: `qtivdec`, `qtivenc`,
`qtijpegdec`, `qticamdec`, `qtimlinference`, `qtimlpostprocessing`.

Name corrections that hold on LE: `qtiredissink` not `qtiredisink`;
`qtimlpostprocess` not `qtimlvpostprocess`; `qtirestrictedzonedbg` not
`qtirestrictedzone`; `qtisocketsink` / `qtisocketsrc` not `qtisocket`;
`qtimsgpub` / `qtimsgsub` not `qtimsgbroker`.

## Linting

Commands built for downstream targets should be linted against the generated
inventory in this directory for source-name sanity. That inventory is not proof
that a recipe built or an image installed an element; use current-workspace or
target evidence for availability. **The caller owns lint invocation** — this
skill does not run it and does not reference caller-side script paths.

Report assumptions and any placeholders left in the command so the caller can
resolve them before execution.

When a downstream orchestrator is the caller, its machine-readable command or
ATT contract and linter decide final acceptance. This file supplies element and
LE policy facts; it does not override ATT stream intent, settings modes, menu
timing, formal WiFi layout, or PTT formatting.
