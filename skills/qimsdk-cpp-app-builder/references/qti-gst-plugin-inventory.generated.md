# QTI GStreamer Plugin Inventory

Generated from local `gst-plugins-qti-oss` source.

> This is a source-registration inventory. It does not prove that a
> recipe built the element or that the target image installed it.

- Repo: `$LOCAL_WORKSPACE/molokai/au348/src/vendor/qcom/opensource/gst-plugins-qti-oss`
- Branch: `HEAD`
- Commit: `461037a2`
- Elements: 54

## Elements

| Element | Category | Source | Notable properties |
|---|---|---|---|
| `qtibatch` | ml-ai | `gst-plugin-batch/batch.c` | `moving-window-size` |
| `qtic2adec` | codec | `gst-plugin-codec2/c2adec/c2adec.c` | - |
| `qtic2aenc` | codec | `gst-plugin-codec2/c2aenc/c2aenc.c` | `bitrate` |
| `qtic2vdec` | codec | `gst-plugin-codec2/c2vdec/c2vdec.c` | `secure` |
| `qtic2venc` | codec | `gst-plugin-codec2/c2venc/c2venc.c` | `b-frames`, `bitrate-boost-margin`, `cac`, `chroma-qp-offset`, `control-rate`, `encoding-mode`, `entropy-mode`, `flip`, `hdr-mode`, `idr-interval`, `intra-refresh-mode`, `intra-refresh-period`, `loop-filter-mode`, `max-quant-b-frames`, `max-quant-i-frames`, `max-quant-p-frames`, ... |
| `qticamimgreproc` | camera | `gst-plugin-camimgreproc/camera-image-reprocess.c` | `queue-size` |
| `qticamreproc` | camera | `gst-plugin-camreproc/camera-reprocess.c` | `camera-id`, `eis`, `request-meta-path`, `request-meta-step`, `session-metadata` |
| `qticamsrc` | camera | `gst-plugin-qmmfsrc/camera_source.c` | `adrc`, `antibanding`, `camera`, `camera-switch-index`, `contrast`, `control-mode`, `custom-exposure-table`, `defog-table`, `effect`, `eis`, `exp-time`, `exposure-compensation`, `exposure-lock`, `exposure-metering`, `exposure-mode`, `focus-mode`, ... |
| `qticvimgpyramid` | utility | `gst-plugin-cv-imgpyramid/imagepyramid.c` | `num-octaves`, `num-scales`, `value` |
| `qticvoptclflow` | utility | `gst-plugin-cv-optclflow/opticalflow.c` | `stats`, `stats-sad-thld`, `stats-variance-thld` |
| `qtidfs` | utility | `gst-plugin-dfs/dfs.c` | `config`, `filter-height`, `filter-width`, `min-disparity`, `mode`, `num-disparity-level`, `pplevel`, `rectification` |
| `qtidngpacker` | image-snapshot | `gst-plugin-dngpacker/dngpacker.c` | - |
| `qtidrmdecryptor` | utility | `gst-plugin-drmdecryptor/drmdecryptor.cc` | `cdm-instance`, `session-id` |
| `qtiheifmux` | utility | `gst-plugin-heifmux/heifmux.c` | `queue-size` |
| `qtihexagon` | ml-ai | `gst-plugin-hexagon/hexagon.c` | `module` |
| `qtijpegenc` | image-snapshot | `gst-plugin-jpegenc/jpegenc.c` | `camera-id`, `orientation`, `quality` |
| `qtijpegpacker` | image-snapshot | `gst-plugin-jpegpacker/jpegpacker.c` | `pack-type` |
| `qtimetamux` | utility | `gst-plugin-metamux/metamux.c` | `mode`, `queue-size` |
| `qtimetatransform` | utility | `gst-plugin-metatransform/metatransform.c` | `module`, `module-params` |
| `qtimlaclassification` | ml-ai | `gst-plugin-mlaclassification/mlaclassification.c` | `labels`, `module`, `results`, `threshold` |
| `qtimlaconverter` | ml-ai | `gst-plugin-mlaconverter/mlaconverter.c` | `feature`, `params`, `sample-rate` |
| `qtimlaic` | ml-ai | `gst-plugin-mlaic/mlaic.c` | `activations`, `id`, `model` |
| `qtimldemux` | ml-ai | `gst-plugin-mldemux/mldemux.c` | - |
| `qtimlmetaextractor` | ml-ai | `gst-plugin-mlmetaextractor/mlmetaextractor.c` | - |
| `qtimlmetaparser` | ml-ai | `gst-plugin-mlmetaparser/mlmetaparser.c` | `module`, `module-params` |
| `qtimlonnx` | ml-ai | `gst-plugin-mlonnx/mlonnx.c` | `backend-path`, `execution-provider`, `htp-performance-mode`, `model`, `optimization-level`, `threads` |
| `qtimlpostprocess` | ml-ai | `gst-plugin-mlpostprocess/mlpostprocess.cc` | `bbox-stabilization`, `labels`, `module`, `results`, `settings` |
| `qtimlqnn` | ml-ai | `gst-plugin-mlqnn/mlqnn.c` | `backend`, `backend-device-id`, `model`, `name`, `system` |
| `qtimlsnpe` | ml-ai | `gst-plugin-mlsnpe/mlsnpe.c` | `delegate`, `model`, `name`, `performance-profile`, `priority`, `profiling-level` |
| `qtimltflite` | ml-ai | `gst-plugin-mltflite/mltflite.c` | `delegate`, `external-delegate-options`, `external-delegate-path`, `model`, `priority`, `threads` |
| `qtimlvclassification` | ml-ai | `gst-plugin-mlvclassification/mlvclassification.c` | `constants`, `extra-operation`, `labels`, `module`, `results`, `threshold` |
| `qtimlvconverter` | ml-ai | `gst-plugin-mlvconverter/mlvconverter.c` | `engine`, `image-disposition`, `mode`, `subpixel-layout`, `value` |
| `qtimlvdetection` | ml-ai | `gst-plugin-mlvdetection/mlvdetection.c` | `constants`, `labels`, `module`, `results`, `stabilization`, `threshold` |
| `qtimlvpose` | ml-ai | `gst-plugin-mlvpose/mlvpose.c` | `constants`, `labels`, `module`, `results`, `threshold` |
| `qtimlvsegmentation` | ml-ai | `gst-plugin-mlvsegmentation/mlvsegmentation.c` | `constants`, `labels`, `module` |
| `qtimlvsuperresolution` | ml-ai | `gst-plugin-mlvsuperresolution/mlvsuperresolution.c` | `constants`, `module` |
| `qtimsgpub` | transport | `gst-plugin-msgbroker/msgpub/msgpub.c` | `config`, `host`, `json`, `message`, `port`, `protocol`, `topic` |
| `qtimsgsub` | transport | `gst-plugin-msgbroker/msgsub/msgsub.c` | `config`, `host`, `port`, `protocol`, `topic` |
| `qtiobjtracker` | ml-ai | `gst-plugin-objtracker/objtracker.c` | `algo`, `parameters` |
| `qtioverlay` | video-graphics | `gst-plugin-overlay/gstoverlay.cc` | `arrows-color`, `arrows-ft-mv`, `arrows-ft-sad`, `arrows-ft-var`, `bbox-color`, `bbox-font-size`, `bbox-stroke-width`, `coord`, `date-color`, `date-font-size`, `engine`, `overlay-bbox`, `overlay-date`, `overlay-mask`, `overlay-simg`, `overlay-text`, ... |
| `qtiqmmfsrc` | camera | `gst-plugin-qmmfsrc/camera_source.c` | `adrc`, `antibanding`, `camera`, `camera-switch-index`, `contrast`, `control-mode`, `custom-exposure-table`, `defog-table`, `effect`, `eis`, `exp-time`, `exposure-compensation`, `exposure-lock`, `exposure-metering`, `exposure-mode`, `focus-mode`, ... |
| `qtiredissink` | transport | `gst-plugin-redissink/redissink.c` | `channel`, `host`, `password`, `port`, `username` |
| `qtirestrictedzonedbg` | utility | `gst-plugin-restricted-zone/gstrestrictedzone.c` | `zone-config` |
| `qtirtspbin` | transport | `gst-plugin-rtspbin/rtspbin.c` | `address`, `mode`, `mpoint`, `port` |
| `qtismartvencbin` | utility | `gst-plugin-smartvencbin/vencbin.c` | `default-gop`, `encoder`, `levels-override`, `max-bitrate`, `max-gop`, `min-buffers`, `roi-quality-cfg`, `smart-framerate`, `smart-gop` |
| `qtisocketsink` | transport | `gst-plugin-socket/qtisocketsink.c` | `socket` |
| `qtisocketsrc` | transport | `gst-plugin-socket/qtisocketsrc.c` | `socket` |
| `qtisync` | utility | `gst-plugin-sync/sync.c` | - |
| `qtiuridecodebin` | utility | `gst-plugin-uridecodebin/uridecodebin.c` | `iterations`, `uri` |
| `qtivcomposer` | video-graphics | `gst-plugin-vcomposer/videocomposer.c` | `background`, `engine` |
| `qtivideotemplate` | utility | `gst-plugin-videotemplate/qtivideotemplate.c` | `custom-lib-name`, `custom-params` |
| `qtivoverlay` | video-graphics | `gst-plugin-voverlay/overlay.c` | `bboxes`, `images`, `masks`, `strings`, `timestamps` |
| `qtivsplit` | video-graphics | `gst-plugin-vsplit/videosplit.c` | `engine` |
| `qtivtransform` | video-graphics | `gst-plugin-vtransform/videotransform.c` | `background`, `engine`, `engine-param`, `flip-horizontal`, `flip-vertical`, `rotate`, `value` |

## Unresolved Macro Registrations

- `GST_ML_BIN_PLUGIN_NAME` in `gst-plugin-mlbin/mlbin.c`
