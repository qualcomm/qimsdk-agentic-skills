/*
 * Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
 * SPDX-License-Identifier: BSD-3-Clause-Clear
 */

/**
 * Application:
 * AI based Multi-Object Tracking on Live stream.
 *
 * Description:
 * The application takes a video stream from camera/file/rtsp, runs a YOLOX
 * object detector and a ByteTrack tracker on it, overlays the tracked boxes
 * on the video and either displays/streams/saves the overlayed video, or
 * publishes the tracking metadata as JSON on a Redis channel.
 *
 * Pipeline for Gstreamer with File source:
 * filesrc -> qtdemux -> h264parse -> v4l2h264dec -> capsfilter -> queue ->
 * tee (SPLIT)
 *
 * Pipeline for Gstreamer with RTSP source:
 * rtspsrc -> rtph264depay -> h264parse -> v4l2h264dec -> capsfilter ->
 * queue -> tee (SPLIT)
 *
 * Pipeline for Gstreamer with Camera source:
 * qticamsrc/libcamerasrc -> capsfilter -> queue -> tee (SPLIT)
 *
 *   tee -> Det-Preprocess -> Det-Inference -> Det-Postprocess -> obj_mux.
 *   tee ----------------------------------------------------- -> obj_mux.
 *   obj_mux -> qtiobjtracker (ByteTrack) -> qtivoverlay -> Output
 *
 *   Det-Preprocess : qtimlvconverter
 *   Det-Inference  : qtimltflite (YOLOX model)
 *   Det-Postprocess: qtimlpostprocess (module=yolov8)
 *   Output: waylandsink | filesink (mp4) | rtspsink | redissink (JSON meta)
 */

#include <stdio.h>
#include <glib-unix.h>
#include <gst/gst.h>
#include <gst/video/video.h>
#include <glib.h>
#include <json-glib/json-glib.h>

#include <gst_sample_apps_utils.h>

/**
 * Default models and labels path, if not provided by user
 */
#define DEFAULT_DET_MODEL "yolox_quantized.tflite"
#define DEFAULT_DET_LABELS "yolov8.json"

/**
 * Default settings of camera output resolution
 */
#define DEFAULT_CAMERA_OUTPUT_WIDTH 1280
#define DEFAULT_CAMERA_OUTPUT_HEIGHT 720
#define DEFAULT_CAMERA_FRAME_RATE 30
#define DEFAULT_OUTPUT_FILENAME "output_object_tracker.mp4"
#define DEFAULT_IP "127.0.0.1"
#define DEFAULT_PORT "8900"
#define DEFAULT_REDIS_HOST "127.0.0.1"
#define DEFAULT_REDIS_PORT "6380"
#define DEFAULT_REDIS_CHANNEL "sample-redis-channel"

/**
 * Default path of config file
 */
#define DEFAULT_CONFIG_FILE "config-multi-object-tracker.json"

/**
 * External QNN delegate library used for TFLite inference on DSP/HTP
 */
#define EXTERNAL_DELEGATE_PATH "libQnnTFLiteDelegate.so"

/**
 * Default confidence threshold (0-100) for the YOLOv8 postprocess module
 */
#define DEFAULT_THRESHOLD_VALUE 51.0

/**
 * Local output sink type, layered on top of the shared enum GstSinkType
 * (GST_WAYLANDSINK / GST_VIDEO_ENCODE / GST_RTSP_STREAMING) so that the
 * shared gst_sample_apps_utils.h header does not need to be modified.
 */
#define GST_REDIS_STREAMING (GST_RTSP_STREAMING + 1)

/**
 * Structure for various application specific options
 */
typedef struct {
  gchar *artifacts_dir;
  gchar *file_path;
  gchar *rtsp_ip_port;
  gchar *det_model_path;
  gchar *det_labels_path;
  gdouble threshold;
  gchar *output_file;
  gchar *output_ip_address;
  gchar *port_num;
  gchar *redis_host;
  gchar *redis_port;
  gchar *redis_channel;
  enum GstSinkType sinktype;
  GstCameraSourceType camera_type;
  gboolean use_cpu;
  gboolean use_gpu;
  gboolean use_dsp;
  gboolean use_file;
  gboolean use_rtsp;
  gboolean use_camera;
  gboolean is_camx_available;
} GstAppOptions;

/**
 * Free Application context:
 *
 * @param appctx Application Context object.
 * @param options Application specific options.
 * @param config_file Path to config file
 */
static void
gst_app_context_free (GstAppContext * appctx, GstAppOptions * options,
  gchar * config_file)
{
  if (appctx->mloop != NULL) {
    g_main_loop_unref (appctx->mloop);
    appctx->mloop = NULL;
  }

  if (options->file_path != NULL) {
    g_free ((gpointer)options->file_path);
  }

  if (options->rtsp_ip_port != NULL) {
    g_free ((gpointer)options->rtsp_ip_port);
  }

  if (options->det_model_path != NULL) {
    g_free ((gpointer)options->det_model_path);
  }

  if (options->det_labels_path != NULL) {
    g_free ((gpointer)options->det_labels_path);
  }

  if (options->output_file != NULL) {
    g_free ((gpointer)options->output_file);
  }

  if (options->output_ip_address != (gchar *)(&DEFAULT_IP) &&
      options->output_ip_address != NULL) {
    g_free ((gpointer)options->output_ip_address);
  }

  if (options->port_num != (gchar *)(&DEFAULT_PORT) &&
      options->port_num != NULL) {
    g_free ((gpointer)options->port_num);
  }

  if (options->redis_host != NULL) {
    g_free ((gpointer)options->redis_host);
  }

  if (options->redis_port != NULL) {
    g_free ((gpointer)options->redis_port);
  }

  if (options->redis_channel != NULL) {
    g_free ((gpointer)options->redis_channel);
  }

  if (options->artifacts_dir != NULL) {
    g_free ((gpointer)options->artifacts_dir);
  }

  if (config_file != NULL) {
    g_free ((gpointer)config_file);
  }

  if (appctx->pipeline != NULL) {
    gst_object_unref (appctx->pipeline);
    appctx->pipeline = NULL;
  }
}

/**
 * Function to link the dynamic video pad of demux/rtspsrc to queue:
 *
 * @param element GStreamer source element
 * @param pad GStreamer source element pad
 * @param data sink element object
 */
static void
on_pad_added (GstElement * element, GstPad * pad, gpointer data)
{
  GstPad *sinkpad;
  GstElement *queue = (GstElement *) data;
  GstPadLinkReturn ret;

  (void) element;

  sinkpad = gst_element_get_static_pad (queue, "sink");

  ret = gst_pad_link (pad, sinkpad);
  if (ret != GST_PAD_LINK_OK) {
    g_printerr ("Failed to link pad to sinkpad\n");
  }

  gst_object_unref (sinkpad);
}

/**
 * Configure the TFLite ML element (qtimltflite) with the model path and the
 * selected runtime delegate (cpu/gpu/dsp). On "dsp" it uses the external
 * QNN delegate exactly as given by the reference pipeline.
 *
 * @param element qtimltflite element instance to configure.
 * @param model_path Path to the TFLite model.
 * @param options Application specific options (selected runtime).
 */
static gboolean
configure_tflite_delegate (GstElement * element, const gchar * model_path,
    GstAppOptions * options)
{
  gchar *delegate_str = NULL;
  GstStructure *delegate_options = NULL;

  if (options->use_cpu) {
    g_print ("Using CPU Delegate\n");
    g_object_set (G_OBJECT (element), "model", model_path,
        "delegate", GST_ML_TFLITE_DELEGATE_NONE, NULL);
  } else if (options->use_gpu) {
    g_print ("Using GPU Delegate\n");
    g_object_set (G_OBJECT (element), "model", model_path,
        "delegate", GST_ML_TFLITE_DELEGATE_GPU, NULL);
  } else if (options->use_dsp) {
    g_print ("Using backend: htp\n");

    delegate_str = g_strdup_printf (
        "QNNExternalDelegate,backend_type=htp,log_level=(string)1;");
    delegate_options = gst_structure_from_string (delegate_str, NULL);

    g_object_set (G_OBJECT (element), "model", model_path,
        "delegate", GST_ML_TFLITE_DELEGATE_EXTERNAL,
        "external-delegate-path", EXTERNAL_DELEGATE_PATH,
        "external-delegate-options", delegate_options, NULL);

    gst_structure_free (delegate_options);
    g_free (delegate_str);
  } else {
    g_printerr ("Invalid Runtime Selected\n");
    return FALSE;
  }

  return TRUE;
}

/**
 * Create GST pipeline: has 3 main steps
 * 1. Create all elements/GST Plugins
 * 2. Set Parameters for each plugin
 * 3. Link plugins to create GST pipeline
 *
 * @param appctx Application Context Pointer.
 * @param options Application specific options.
 */
static gboolean
create_pipe (GstAppContext * appctx, GstAppOptions * options)
{
  GstElement *camera_source = NULL, *camera_caps = NULL;
  GstElement *filesrc = NULL, *qtdemux = NULL;
  GstElement *rtspsrc = NULL, *rtph264depay = NULL;
  GstElement *h264parse_dec = NULL, *v4l2h264dec = NULL, *v4l2h264dec_caps = NULL;
  GstElement *queue_pre_tee = NULL, *tee = NULL;
  GstElement *queue_detection_pre = NULL, *detection_preprocess = NULL;
  GstElement *queue_detection_ml = NULL, *detection_ml = NULL;
  GstElement *queue_detection_post = NULL, *detection_postprocess = NULL;
  GstElement *detection_postprocess_caps = NULL;
  GstElement *queue_detection_mux = NULL, *queue_video = NULL, *obj_mux = NULL;
  GstElement *queue_tracker_in = NULL, *objtracker = NULL;
  GstElement *queue_overlay_in = NULL, *overlay = NULL;
  GstElement *waylandsink = NULL, *fpsdisplaysink = NULL;
  GstElement *v4l2h264enc_out = NULL, *h264parse_out = NULL, *mp4mux = NULL;
  GstElement *filesink = NULL;
  GstElement *qtirtspbin = NULL;
  GstElement *metaparser = NULL, *queue_redis_in = NULL, *redissink = NULL;
  GstCaps *filtercaps = NULL;
  gchar settings[128];
  gboolean ret = FALSE;
  gint enum_id = -1;

  // 1. Create the elements or Plugins
  if (options->use_file) {
    // Create file source element for file stream
    filesrc = gst_element_factory_make ("filesrc", "filesrc");
    if (!filesrc) {
      g_printerr ("Failed to create filesrc\n");
      goto error_clean_elements;
    }
    // Create qtdemux for demuxing the filesrc
    qtdemux = gst_element_factory_make ("qtdemux", "qtdemux");
    if (!qtdemux) {
      g_printerr ("Failed to create qtdemux\n");
      goto error_clean_elements;
    }
  } else if (options->use_rtsp) {
    // Create rtspsrc element for RTSP stream
    rtspsrc = gst_element_factory_make ("rtspsrc", "rtspsrc");
    if (!rtspsrc) {
      g_printerr ("Failed to create rtspsrc\n");
      goto error_clean_elements;
    }
    // Create rtph264depay for depayloading the RTSP stream
    rtph264depay = gst_element_factory_make ("rtph264depay", "rtph264depay");
    if (!rtph264depay) {
      g_printerr ("Failed to create rtph264depay\n");
      goto error_clean_elements;
    }
  } else if (options->use_camera) {
    // Create camera source bin for camera stream
    camera_source = create_camera_source_bin ("camera_source");
    if (!camera_source) {
      g_printerr ("Failed to create camera_source\n");
      goto error_clean_elements;
    }
    camera_caps = gst_element_factory_make ("capsfilter", "camera_caps");
    if (!camera_caps) {
      g_printerr ("Failed to create camera_caps\n");
      goto error_clean_elements;
    }
  } else {
    g_printerr ("Invalid source type\n");
    goto error_clean_elements;
  }

  if (options->use_file || options->use_rtsp) {
    // Create h264parse element for parsing the stream
    h264parse_dec = gst_element_factory_make ("h264parse", "h264parse-dec");
    if (!h264parse_dec) {
      g_printerr ("Failed to create h264parse-dec\n");
      goto error_clean_elements;
    }
    // Create v4l2h264dec element for decoding the stream
    v4l2h264dec = gst_element_factory_make ("v4l2h264dec", "v4l2h264dec");
    if (!v4l2h264dec) {
      g_printerr ("Failed to create v4l2h264dec\n");
      goto error_clean_elements;
    }
    v4l2h264dec_caps = gst_element_factory_make ("capsfilter", "v4l2h264dec-caps");
    if (!v4l2h264dec_caps) {
      g_printerr ("Failed to create v4l2h264dec-caps\n");
      goto error_clean_elements;
    }
  }

  queue_pre_tee = gst_element_factory_make ("queue", "queue-pre-tee");
  if (!queue_pre_tee) {
    g_printerr ("Failed to create queue-pre-tee\n");
    goto error_clean_elements;
  }
  tee = gst_element_factory_make ("tee", "t");
  if (!tee) {
    g_printerr ("Failed to create t\n");
    goto error_clean_elements;
  }

  queue_detection_pre = gst_element_factory_make ("queue", "queue-det-pre");
  if (!queue_detection_pre) {
    g_printerr ("Failed to create queue-det-pre\n");
    goto error_clean_elements;
  }
  detection_preprocess = gst_element_factory_make ("qtimlvconverter",
      "det-preprocess");
  if (!detection_preprocess) {
    g_printerr ("Failed to create det-preprocess\n");
    goto error_clean_elements;
  }
  queue_detection_ml = gst_element_factory_make ("queue", "queue-det-ml");
  if (!queue_detection_ml) {
    g_printerr ("Failed to create queue-det-ml\n");
    goto error_clean_elements;
  }
  detection_ml = gst_element_factory_make ("qtimltflite", "det-ml");
  if (!detection_ml) {
    g_printerr ("Failed to create det-ml\n");
    goto error_clean_elements;
  }
  queue_detection_post = gst_element_factory_make ("queue", "queue-det-post");
  if (!queue_detection_post) {
    g_printerr ("Failed to create queue-det-post\n");
    goto error_clean_elements;
  }
  detection_postprocess = gst_element_factory_make ("qtimlpostprocess",
      "det-postprocess");
  if (!detection_postprocess) {
    g_printerr ("Failed to create det-postprocess\n");
    goto error_clean_elements;
  }
  detection_postprocess_caps = gst_element_factory_make ("capsfilter",
      "det-postprocess-caps");
  if (!detection_postprocess_caps) {
    g_printerr ("Failed to create det-postprocess-caps\n");
    goto error_clean_elements;
  }
  queue_detection_mux = gst_element_factory_make ("queue", "queue-det-mux");
  if (!queue_detection_mux) {
    g_printerr ("Failed to create queue-det-mux\n");
    goto error_clean_elements;
  }
  queue_video = gst_element_factory_make ("queue", "queue-video");
  if (!queue_video) {
    g_printerr ("Failed to create queue-video\n");
    goto error_clean_elements;
  }
  obj_mux = gst_element_factory_make ("qtimetamux", "obj_mux");
  if (!obj_mux) {
    g_printerr ("Failed to create obj_mux\n");
    goto error_clean_elements;
  }

  queue_tracker_in = gst_element_factory_make ("queue", "queue-tracker-in");
  if (!queue_tracker_in) {
    g_printerr ("Failed to create queue-tracker-in\n");
    goto error_clean_elements;
  }
  objtracker = gst_element_factory_make ("qtiobjtracker", "objtracker");
  if (!objtracker) {
    g_printerr ("Failed to create objtracker\n");
    goto error_clean_elements;
  }
  queue_overlay_in = gst_element_factory_make ("queue", "queue-overlay-in");
  if (!queue_overlay_in) {
    g_printerr ("Failed to create queue-overlay-in\n");
    goto error_clean_elements;
  }
  overlay = gst_element_factory_make ("qtivoverlay", "overlay");
  if (!overlay) {
    g_printerr ("Failed to create overlay\n");
    goto error_clean_elements;
  }
  if (options->sinktype == GST_WAYLANDSINK) {
    waylandsink = gst_element_factory_make ("waylandsink", "waylandsink");
    if (!waylandsink) {
      g_printerr ("Failed to create waylandsink\n");
      goto error_clean_elements;
    }
    fpsdisplaysink = gst_element_factory_make ("fpsdisplaysink", "fpsdisplaysink");
    if (!fpsdisplaysink) {
      g_printerr ("Failed to create fpsdisplaysink\n");
      goto error_clean_elements;
    }
  } else if (options->sinktype == GST_VIDEO_ENCODE) {
    v4l2h264enc_out = gst_element_factory_make ("v4l2h264enc", "v4l2h264enc-out");
    if (!v4l2h264enc_out) {
      g_printerr ("Failed to create v4l2h264enc-out\n");
      goto error_clean_elements;
    }
    h264parse_out = gst_element_factory_make ("h264parse", "h264parse-out");
    if (!h264parse_out) {
      g_printerr ("Failed to create h264parse-out\n");
      goto error_clean_elements;
    }
    mp4mux = gst_element_factory_make ("mp4mux", "mp4mux");
    if (!mp4mux) {
      g_printerr ("Failed to create mp4mux\n");
      goto error_clean_elements;
    }
    filesink = gst_element_factory_make ("filesink", "filesink");
    if (!filesink) {
      g_printerr ("Failed to create filesink\n");
      goto error_clean_elements;
    }
  } else if (options->sinktype == GST_RTSP_STREAMING) {
    v4l2h264enc_out = gst_element_factory_make ("v4l2h264enc", "v4l2h264enc-out");
    if (!v4l2h264enc_out) {
      g_printerr ("Failed to create v4l2h264enc-out\n");
      goto error_clean_elements;
    }
    h264parse_out = gst_element_factory_make ("h264parse", "h264parse-out");
    if (!h264parse_out) {
      g_printerr ("Failed to create h264parse-out\n");
      goto error_clean_elements;
    }
    qtirtspbin = gst_element_factory_make ("qtirtspbin", "qtirtspbin");
    if (!qtirtspbin) {
      g_printerr ("Failed to create qtirtspbin\n");
      goto error_clean_elements;
    }
  } else if (options->sinktype == GST_REDIS_STREAMING) {
    metaparser = gst_element_factory_make ("qtimlmetaparser", "metaparser");
    if (!metaparser) {
      g_printerr ("Failed to create metaparser\n");
      goto error_clean_elements;
    }
    queue_redis_in = gst_element_factory_make ("queue", "queue-redis-in");
    if (!queue_redis_in) {
      g_printerr ("Failed to create queue-redis-in\n");
      goto error_clean_elements;
    }
    redissink = gst_element_factory_make ("qtiredissink", "redissink");
    if (!redissink) {
      g_printerr ("Failed to create redissink\n");
      goto error_clean_elements;
    }
  } else {
    g_printerr ("Invalid output Sink Type\n");
    goto error_clean_elements;
  }

  // 2. Set properties for all GST plugin elements
  if (options->use_file) {
    g_object_set (G_OBJECT (filesrc), "location", options->file_path, NULL);
  } else if (options->use_rtsp) {
    g_object_set (G_OBJECT (rtspsrc), "location", options->rtsp_ip_port, NULL);
  }

  if (options->use_file || options->use_rtsp) {
    gst_element_set_enum_property (v4l2h264dec, "capture-io-mode", "dmabuf");
    gst_element_set_enum_property (v4l2h264dec, "output-io-mode", "dmabuf");
    filtercaps = gst_caps_new_simple ("video/x-raw",
        "format", G_TYPE_STRING, "NV12", NULL);
    g_object_set (G_OBJECT (v4l2h264dec_caps), "caps", filtercaps, NULL);
    gst_caps_unref (filtercaps);
  } else if (options->use_camera) {
    if (options->is_camx_available) {
      g_print ("Using qticamsrc\n");
      g_object_set (G_OBJECT (camera_source), "camera", options->camera_type,
          NULL);
    } else {
      g_print ("Using libcamerasrc\n");
    }

    filtercaps = gst_caps_new_simple ("video/x-raw",
        "format", G_TYPE_STRING, "NV12",
        "width", G_TYPE_INT, DEFAULT_CAMERA_OUTPUT_WIDTH,
        "height", G_TYPE_INT, DEFAULT_CAMERA_OUTPUT_HEIGHT,
        "framerate", GST_TYPE_FRACTION, DEFAULT_CAMERA_FRAME_RATE, 1, NULL);
    g_object_set (G_OBJECT (camera_caps), "caps", filtercaps, NULL);
    gst_caps_unref (filtercaps);
  }

  // 2.1 Configure the detection TFLite model (YOLOX) and its runtime delegate
  if (!configure_tflite_delegate (detection_ml, options->det_model_path,
      options)) {
    goto error_clean_elements;
  }

  // 2.2 Configure the detection postprocess module (YOLOv8)
  enum_id = get_enum_value (detection_postprocess, "module", "yolov8");
  if (enum_id == -1) {
    g_printerr ("Module yolov8 is not available in qtimlpostprocess.\n");
    goto error_clean_elements;
  }
  snprintf (settings, sizeof (settings), "{\"confidence\": %.1f}",
      options->threshold);
  g_object_set (G_OBJECT (detection_postprocess), "module", enum_id,
      "labels", options->det_labels_path, "settings", settings, NULL);

  filtercaps = gst_caps_new_empty_simple ("text/x-raw");
  g_object_set (G_OBJECT (detection_postprocess_caps), "caps", filtercaps, NULL);
  gst_caps_unref (filtercaps);

  // 2.3 Configure the object tracker (ByteTrack)
  enum_id = get_enum_value (objtracker, "algo", "bytetrack");
  if (enum_id == -1) {
    g_printerr ("Algorithm bytetrack is not available in qtiobjtracker.\n");
    goto error_clean_elements;
  }
  g_object_set (G_OBJECT (objtracker), "algo", enum_id, NULL);

  // 2.4 Configure the selected output sink
  if (options->sinktype == GST_WAYLANDSINK) {
    g_object_set (G_OBJECT (waylandsink), "sync", FALSE, "fullscreen", TRUE, NULL);
    g_object_set (G_OBJECT (fpsdisplaysink), "signal-fps-measurements", FALSE,
        "sync", TRUE, "text-overlay", TRUE, "video-sink", waylandsink, NULL);
  } else if (options->sinktype == GST_VIDEO_ENCODE) {
    gst_element_set_enum_property (v4l2h264enc_out, "capture-io-mode", "dmabuf");
    gst_element_set_enum_property (v4l2h264enc_out, "output-io-mode",
        "dmabuf-import");
    g_object_set (G_OBJECT (filesink), "location", options->output_file, NULL);
  } else if (options->sinktype == GST_RTSP_STREAMING) {
    gst_element_set_enum_property (v4l2h264enc_out, "capture-io-mode", "dmabuf");
    gst_element_set_enum_property (v4l2h264enc_out, "output-io-mode",
        "dmabuf-import");
    g_object_set (G_OBJECT (h264parse_out), "config-interval", 1, NULL);
    g_object_set (G_OBJECT (qtirtspbin), "address", options->output_ip_address,
        "port", options->port_num, NULL);
  } else if (options->sinktype == GST_REDIS_STREAMING) {
    enum_id = get_enum_value (metaparser, "module", "json");
    if (enum_id == -1) {
      g_printerr ("Module json is not available in qtimlmetaparser.\n");
      goto error_clean_elements;
    }
    g_object_set (G_OBJECT (metaparser), "module", enum_id, NULL);

    // qtiredissink's "port" property is a guint (unlike qtirtspbin's
    // string "port"), so the config string must be converted here.
    g_object_set (G_OBJECT (redissink), "sync", FALSE, "async", FALSE,
        "channel", options->redis_channel, "host", options->redis_host,
        "port", (guint) g_ascii_strtoull (options->redis_port, NULL, 10),
        NULL);
  } else {
    g_printerr ("Incorrect output sink type\n");
    goto error_clean_elements;
  }

  // 3. Setup the pipeline
  g_print ("Adding all elements to the pipeline...\n");

  if (options->use_file) {
    gst_bin_add_many (GST_BIN (appctx->pipeline), filesrc, qtdemux, NULL);
  } else if (options->use_rtsp) {
    gst_bin_add_many (GST_BIN (appctx->pipeline), rtspsrc, rtph264depay, NULL);
  } else if (options->use_camera) {
    gst_bin_add_many (GST_BIN (appctx->pipeline), camera_source, camera_caps,
        NULL);
  } else {
    g_printerr ("Incorrect input source type\n");
    goto error_clean_elements;
  }

  if (options->use_file || options->use_rtsp) {
    gst_bin_add_many (GST_BIN (appctx->pipeline), h264parse_dec,
        v4l2h264dec, v4l2h264dec_caps, NULL);
  }

  gst_bin_add_many (GST_BIN (appctx->pipeline), queue_pre_tee, tee,
      queue_detection_pre, detection_preprocess, queue_detection_ml, detection_ml,
      queue_detection_post, detection_postprocess, detection_postprocess_caps,
      queue_detection_mux, queue_video, obj_mux,
      queue_tracker_in, objtracker, queue_overlay_in, overlay, NULL);

  if (options->sinktype == GST_WAYLANDSINK) {
    gst_bin_add_many (GST_BIN (appctx->pipeline), fpsdisplaysink, NULL);
  } else if (options->sinktype == GST_VIDEO_ENCODE) {
    gst_bin_add_many (GST_BIN (appctx->pipeline), v4l2h264enc_out,
        h264parse_out, mp4mux, filesink, NULL);
  } else if (options->sinktype == GST_RTSP_STREAMING) {
    gst_bin_add_many (GST_BIN (appctx->pipeline), v4l2h264enc_out,
        h264parse_out, qtirtspbin, NULL);
  } else if (options->sinktype == GST_REDIS_STREAMING) {
    gst_bin_add_many (GST_BIN (appctx->pipeline), metaparser,
        queue_redis_in, redissink, NULL);
  }

  g_print ("Linking elements...\n");

  // Source -> queue -> tee
  if (options->use_file) {
    ret = gst_element_link_many (filesrc, qtdemux, NULL);
    if (!ret) {
      g_printerr ("Pipeline elements cannot be linked for filesrc->qtdemux\n");
      goto error_clean_pipeline;
    }
    ret = gst_element_link_many (h264parse_dec, v4l2h264dec,
        v4l2h264dec_caps, queue_pre_tee, tee, NULL);
    if (!ret) {
      g_printerr ("Pipeline elements cannot be linked for parse->tee\n");
      goto error_clean_pipeline;
    }
    g_signal_connect (qtdemux, "pad-added", G_CALLBACK (on_pad_added),
        h264parse_dec);
  } else if (options->use_rtsp) {
    ret = gst_element_link_many (rtph264depay, h264parse_dec,
        v4l2h264dec, v4l2h264dec_caps, queue_pre_tee, tee, NULL);
    if (!ret) {
      g_printerr ("Pipeline elements cannot be linked for rtspsrc->tee\n");
      goto error_clean_pipeline;
    }
    g_signal_connect (rtspsrc, "pad-added", G_CALLBACK (on_pad_added),
        rtph264depay);
  } else if (options->use_camera) {
    ret = gst_element_link_many (camera_source, camera_caps, queue_pre_tee, tee,
        NULL);
    if (!ret) {
      g_printerr ("Pipeline elements cannot be linked for camera->tee\n");
      goto error_clean_pipeline;
    }
  }

  // Detection branch: tee -> det-preprocess -> det-ml -> det-postprocess
  // -> obj_mux
  ret = gst_element_link_many (tee, queue_detection_pre, detection_preprocess,
      queue_detection_ml, detection_ml, queue_detection_post,
      detection_postprocess, detection_postprocess_caps, queue_detection_mux,
      obj_mux, NULL);
  if (!ret) {
    g_printerr ("Pipeline elements cannot be linked for"
        " tee->det-preprocess->obj_mux\n");
    goto error_clean_pipeline;
  }

  // tee raw video branch -> obj_mux
  ret = gst_element_link_many (tee, queue_video, obj_mux, NULL);
  if (!ret) {
    g_printerr ("Pipeline elements cannot be linked for tee->obj_mux\n");
    goto error_clean_pipeline;
  }

  // obj_mux -> tracker -> overlay
  ret = gst_element_link_many (obj_mux, queue_tracker_in, objtracker,
      queue_overlay_in, overlay, NULL);
  if (!ret) {
    g_printerr ("Pipeline elements cannot be linked for"
        " obj_mux->objtracker->overlay\n");
    goto error_clean_pipeline;
  }

  // Output branch
  if (options->sinktype == GST_WAYLANDSINK) {
    ret = gst_element_link_many (overlay, fpsdisplaysink, NULL);
    if (!ret) {
      g_printerr ("Pipeline elements cannot be linked for overlay->"
          " fpsdisplaysink\n");
      goto error_clean_pipeline;
    }
  } else if (options->sinktype == GST_VIDEO_ENCODE) {
    ret = gst_element_link_many (overlay, v4l2h264enc_out,
        h264parse_out, mp4mux, filesink, NULL);
    if (!ret) {
      g_printerr ("Pipeline elements cannot be linked for overlay->filesink\n");
      goto error_clean_pipeline;
    }
  } else if (options->sinktype == GST_RTSP_STREAMING) {
    ret = gst_element_link_many (overlay, v4l2h264enc_out,
        h264parse_out, qtirtspbin, NULL);
    if (!ret) {
      g_printerr ("Pipeline elements cannot be linked for overlay->qtirtspbin\n");
      goto error_clean_pipeline;
    }
  } else if (options->sinktype == GST_REDIS_STREAMING) {
    ret = gst_element_link_many (overlay, metaparser,
        queue_redis_in, redissink, NULL);
    if (!ret) {
      g_printerr ("Pipeline elements cannot be linked for overlay->redissink\n");
      goto error_clean_pipeline;
    }
  }

  return TRUE;

error_clean_elements:
  cleanup_gst (&camera_source, &camera_caps, &filesrc, &qtdemux,
      &rtspsrc, &rtph264depay, &h264parse_dec, &v4l2h264dec, &v4l2h264dec_caps,
      &queue_pre_tee, &tee, &queue_detection_pre, &detection_preprocess,
      &queue_detection_ml, &detection_ml, &queue_detection_post,
      &detection_postprocess, &detection_postprocess_caps,
      &queue_detection_mux, &queue_video, &obj_mux,
      &queue_tracker_in, &objtracker, &queue_overlay_in, &overlay,
      &waylandsink, &fpsdisplaysink,
      &v4l2h264enc_out, &h264parse_out, &mp4mux, &filesink, &qtirtspbin,
      &metaparser, &queue_redis_in, &redissink, NULL);
  return FALSE;

error_clean_pipeline:
  gst_object_unref (appctx->pipeline);
  return FALSE;
}

/**
 * Parse JSON file to read input parameters
 *
 * @param config_file Path to config file
 * @param options Application specific options
 */
gint
parse_json (gchar * config_file, GstAppOptions * options)
{
  JsonParser *parser = NULL;
  JsonNode *root = NULL;
  JsonObject *root_obj = NULL;
  GError *error = NULL;
  const gchar *input_filename = NULL;
  const gchar *output_filename = NULL;
  const gchar *model_filename = NULL;
  const gchar *label_filename = NULL;

  parser = json_parser_new ();

  if (!json_parser_load_from_file (parser, config_file, &error)) {
    g_printerr ("Unable to parse JSON file: %s\n", error->message);
    g_error_free (error);
    g_object_unref (parser);
    return -1;
  }

  root = json_parser_get_root (parser);
  if (!JSON_NODE_HOLDS_OBJECT (root)) {
    gst_printerr ("Failed to load json object\n");
    g_object_unref (parser);
    return -1;
  }

  root_obj = json_node_get_object (root);

  if (options->is_camx_available) {
    if (json_object_has_member (root_obj, "camera"))
      options->camera_type = json_object_get_int_member (root_obj, "camera");
  }

  if (json_object_has_member (root_obj, "file-path")) {
    input_filename = json_object_get_string_member (root_obj, "file-path");
    if (g_path_is_absolute (input_filename)) {
      options->file_path = g_strdup (input_filename);
    } else {
      if (options->artifacts_dir == NULL) {
        g_printerr ("Invalid artifacts directory");
        g_object_unref (parser);
        return -1;
      }
      options->file_path =
          g_build_filename (options->artifacts_dir, "media", input_filename, NULL);
    }
  }

  if (json_object_has_member (root_obj, "rtsp-ip-port")) {
    options->rtsp_ip_port =
        g_strdup (json_object_get_string_member (root_obj, "rtsp-ip-port"));
  }

  if (json_object_has_member (root_obj, "det-model")) {
    model_filename = json_object_get_string_member (root_obj, "det-model");
    if (g_path_is_absolute (model_filename)) {
      options->det_model_path = g_strdup (model_filename);
    } else {
      if (options->artifacts_dir == NULL) {
        g_printerr ("Invalid artifacts directory");
        g_object_unref (parser);
        return -1;
      }
      options->det_model_path =
          g_build_filename (options->artifacts_dir, "models", model_filename,
              NULL);
    }
  }

  if (json_object_has_member (root_obj, "det-labels")) {
    label_filename = json_object_get_string_member (root_obj, "det-labels");
    if (g_path_is_absolute (label_filename)) {
      options->det_labels_path = g_strdup (label_filename);
    } else {
      if (options->artifacts_dir == NULL) {
        g_printerr ("Invalid artifacts directory");
        g_object_unref (parser);
        return -1;
      }
      options->det_labels_path =
          g_build_filename (options->artifacts_dir, "labels", label_filename,
              NULL);
    }
  }

  if (json_object_has_member (root_obj, "threshold")) {
    options->threshold =
        json_object_get_int_member (root_obj, "threshold");
  }

  if (json_object_has_member (root_obj, "output-file")) {
    output_filename = json_object_get_string_member (root_obj, "output-file");
    if (g_path_is_absolute (output_filename)) {
      options->output_file = g_strdup (output_filename);
    } else {
      if (options->artifacts_dir == NULL) {
        g_printerr ("Invalid artifacts directory");
        g_object_unref (parser);
        return -1;
      }
      options->output_file =
          g_build_filename (options->artifacts_dir, "media", output_filename,
              NULL);
    }
    g_print ("Output File Name : %s\n", options->output_file);
  }

  if (json_object_has_member (root_obj, "runtime")) {
    const gchar *delegate = json_object_get_string_member (root_obj, "runtime");
    if (g_strcmp0 (delegate, "cpu") == 0)
      options->use_cpu = TRUE;
    else if (g_strcmp0 (delegate, "dsp") == 0)
      options->use_dsp = TRUE;
    else if (g_strcmp0 (delegate, "gpu") == 0)
      options->use_gpu = TRUE;
    else {
      gst_printerr ("Runtime can only be one of \"cpu\", \"dsp\" or \"gpu\"\n");
      g_object_unref (parser);
      return -1;
    }
  }

  if (json_object_has_member (root_obj, "output-type")) {
    const gchar *output_type = json_object_get_string_member (root_obj,
        "output-type");
    if (g_strcmp0 (output_type, "waylandsink") == 0)
      options->sinktype = GST_WAYLANDSINK;
    else if (g_strcmp0 (output_type, "filesink") == 0)
      options->sinktype = GST_VIDEO_ENCODE;
    else if (g_strcmp0 (output_type, "rtspsink") == 0)
      options->sinktype = GST_RTSP_STREAMING;
    else if (g_strcmp0 (output_type, "redissink") == 0)
      options->sinktype = GST_REDIS_STREAMING;
    else {
      gst_printerr ("output-type can only be one of "
          "\"waylandsink\", \"filesink\", \"rtspsink\" or \"redissink\"\n");
      g_object_unref (parser);
      return -1;
    }
  }

  if (json_object_has_member (root_obj, "output-ip-address")) {
    options->output_ip_address =
        g_strdup (json_object_get_string_member (root_obj, "output-ip-address"));
    g_print ("Output Ip Address : %s\n", options->output_ip_address);
  }

  if (json_object_has_member (root_obj, "port")) {
    options->port_num =
        g_strdup (json_object_get_string_member (root_obj, "port"));
    g_print ("Port Number : %s\n", options->port_num);
  }

  if (json_object_has_member (root_obj, "redis-host")) {
    g_free (options->redis_host);
    options->redis_host =
        g_strdup (json_object_get_string_member (root_obj, "redis-host"));
    g_print ("Redis Host : %s\n", options->redis_host);
  }

  if (json_object_has_member (root_obj, "redis-port")) {
    g_free (options->redis_port);
    options->redis_port =
        g_strdup (json_object_get_string_member (root_obj, "redis-port"));
    g_print ("Redis Port : %s\n", options->redis_port);
  }

  if (json_object_has_member (root_obj, "redis-channel")) {
    g_free (options->redis_channel);
    options->redis_channel =
        g_strdup (json_object_get_string_member (root_obj, "redis-channel"));
    g_print ("Redis Channel : %s\n", options->redis_channel);
  }

  g_object_unref (parser);
  return 0;
}

gint
main (gint argc, gchar * argv[])
{
  GstBus *bus = NULL;
  GMainLoop *mloop = NULL;
  GstElement *pipeline = NULL;
  GOptionContext *ctx = NULL;
  const gchar *app_name = NULL;
  GstAppContext appctx = {};
  gchar help_description[4096];
  gboolean ret = FALSE;
  guint intrpt_watch_id = 0;
  GstAppOptions options = {};
  gchar *config_file = NULL;
  const gchar *home_dir = NULL;

  home_dir = g_getenv ("HOME");

  options.artifacts_dir = NULL;
  options.file_path = NULL;
  options.rtsp_ip_port = NULL;
  options.det_model_path = NULL;
  options.det_labels_path = NULL;
  options.threshold = DEFAULT_THRESHOLD_VALUE;
  options.output_file = NULL;
  options.use_cpu = FALSE, options.use_gpu = FALSE, options.use_dsp = FALSE;
  options.use_file = FALSE, options.use_rtsp = FALSE, options.use_camera = FALSE;
  options.is_camx_available = FALSE;
  options.camera_type = GST_CAMERA_TYPE_NONE;
  options.sinktype = GST_WAYLANDSINK;
  options.output_ip_address = DEFAULT_IP;
  options.port_num = DEFAULT_PORT;
  options.redis_host = g_strdup (DEFAULT_REDIS_HOST);
  options.redis_port = g_strdup (DEFAULT_REDIS_PORT);
  options.redis_channel = g_strdup (DEFAULT_REDIS_CHANNEL);

  GOptionEntry entries[] = {
    { "config-file", 0, 0, G_OPTION_ARG_STRING,
      &config_file,
      "Path to config file\n",
      NULL
    },
    { NULL }
  };

  app_name = strrchr (argv[0], '/') ? (strrchr (argv[0], '/') + 1) : argv[0];

  options.is_camx_available = is_camx_present ();

  gchar camera_description[255] = {};

  if (options.is_camx_available) {
    snprintf (camera_description, sizeof (camera_description),
        "camera: 0 or 1\n"
        "      Select (0) for Primary Camera and (1) for secondary one.\n"
    );
  } else {
    snprintf (camera_description, sizeof (camera_description),
        "NOTE: libcamera is used by default as qticamsrc is not available.\n"
    );
  }

  snprintf (help_description, 4095, "\nExample:\n"
      "  %s --config-file=%s\n"
      "\nThis Sample App demonstrates Multi-Object Tracking on Stream\n"
      "\nConfig file Fields:\n"
      "  %s\n"
      "  file-path: \"/PATH\"\n"
      "      Path to the input media file.\n"
      "      The media file should be placed in:\n"
      "        $HOME/Downloads/qimsdk_samples/media\n"
      "      Alternatively, provide an absolute file path.\n"
      "  rtsp-ip-port: \"rtsp://<ip>:<port>/<stream>\"\n"
      "      Use this parameter to provide the rtsp input.\n"
      "      Input should be provided as rtsp://<ip>:<port>/<stream>,\n"
      "      eg: rtsp://192.168.1.110:8554/live.mkv\n"
      "  det-model: \"/PATH\"\n"
      "      Path to the YOLOX detection TFLite model.\n"
      "      Default: " DEFAULT_DET_MODEL "\n"
      "  det-labels: \"/PATH\"\n"
      "      Path to the detection label file.\n"
      "      Default: " DEFAULT_DET_LABELS "\n"
      "      The model/label files should be placed in:\n"
      "        $HOME/Downloads/qimsdk_samples/{models,labels}\n"
      "      Alternatively, provide absolute file paths.\n"
      "  threshold: 0 to 100\n"
      "      Confidence threshold for the YOLOv8 postprocess module.\n"
      "      Default threshold value: " G_STRINGIFY (DEFAULT_THRESHOLD_VALUE) "\n"
      "  output-type: waylandsink, filesink, rtspsink or redissink\n"
      "  output-file: Use this Parameter to set output file path\n"
      "      Default output file path is: \n"
      "       $HOME/Downloads/qimsdk_samples/media/" DEFAULT_OUTPUT_FILENAME "\n"
      "      Alternatively, provide an absolute file path.\n"
      "  runtime: \"cpu\" or \"gpu\" or \"dsp\"\n"
      "      This is an optional parameter. If not filled, "
      "then default dsp runtime is selected\n"
      "  output-ip-address: Use this parameter to provide the rtsp output "
      "address.\n"
      "      eg: 127.0.0.1\n"
      "      Default ip is:" DEFAULT_IP "\n"
      "  port: Use this parameter to provide the rtsp output port.\n"
      "      eg: 8900\n"
      "      Default port is:" DEFAULT_PORT "\n"
      "  redis-host: Redis server IP address for redissink output.\n"
      "      Default host is:" DEFAULT_REDIS_HOST "\n"
      "  redis-port: Redis server port for redissink output.\n"
      "      Default port is:" DEFAULT_REDIS_PORT "\n"
      "  redis-channel: Redis pub/sub channel name for redissink output.\n"
      "      Default channel is:" DEFAULT_REDIS_CHANNEL "\n",
      app_name, DEFAULT_CONFIG_FILE, camera_description);
  help_description[4095] = '\0';

  if ((ctx = g_option_context_new (help_description)) != NULL) {
    GError *error = NULL;
    gboolean success = FALSE;

    g_option_context_add_main_entries (ctx, entries, NULL);
    g_option_context_add_group (ctx, gst_init_get_option_group ());

    success = g_option_context_parse (ctx, &argc, &argv, &error);
    g_option_context_free (ctx);

    if (!success && (error != NULL)) {
      g_printerr ("Failed to parse command line options: %s!\n",
          GST_STR_NULL (error->message));
      g_clear_error (&error);
      gst_app_context_free (&appctx, &options, config_file);
      return -EFAULT;
    } else if (!success && (NULL == error)) {
      g_printerr ("Initializing: Unknown error!\n");
      gst_app_context_free (&appctx, &options, config_file);
      return -EFAULT;
    }
  } else {
    g_printerr ("Failed to create options context!\n");
    gst_app_context_free (&appctx, &options, config_file);
    return -EFAULT;
  }

  if (home_dir == NULL) {
    g_printerr ("HOME env variable is not set!\n");
    gst_app_context_free (&appctx, &options, config_file);
    return EXIT_FAILURE;
  }

  if (config_file == NULL) {
    config_file = resolve_config_file (DEFAULT_CONFIG_FILE);
  }

  if (config_file == NULL) {
    g_printerr ("Unable to resolve configuration file path\n");
    gst_app_context_free (&appctx, &options, NULL);
    return -EINVAL;
  }

  if (!file_exists (config_file)) {
    g_printerr ("Invalid config file path: %s\n", config_file);
    gst_app_context_free (&appctx, &options, config_file);
    return -EINVAL;
  }

  options.artifacts_dir = g_build_filename (home_dir, "Downloads",
      "qimsdk_samples", NULL);

  if (parse_json (config_file, &options) != 0) {
    gst_app_context_free (&appctx, &options, config_file);
    return -EINVAL;
  }

  if (options.output_file == NULL && options.sinktype == GST_VIDEO_ENCODE) {
    options.output_file =
        g_build_filename (options.artifacts_dir, "media", DEFAULT_OUTPUT_FILENAME,
            NULL);
  }

  // Check for input source
  if (options.is_camx_available) {
    g_print ("TARGET Can support file source, RTSP source and qticamsrc\n");
  } else {
    g_print ("TARGET Can support file source, RTSP source and libcamerasrc\n");
  }

  if (options.file_path != NULL) {
    options.use_file = TRUE;
  }

  if (options.rtsp_ip_port != NULL) {
    options.use_rtsp = TRUE;
  }

  // Use camera by default if user does not set anything
  if (!(options.use_file || (options.camera_type != GST_CAMERA_TYPE_NONE) ||
      options.use_rtsp)) {
    options.use_camera = TRUE;
    if (options.is_camx_available) {
      options.camera_type = GST_CAMERA_TYPE_PRIMARY;
      g_print ("Using PRIMARY camera by default, Not valid camera id selected\n");
    } else {
      g_print ("Using libcamera by default\n");
    }
  }

  if (options.is_camx_available) {
    if (options.camera_type < GST_CAMERA_TYPE_NONE ||
        options.camera_type > GST_CAMERA_TYPE_SECONDARY) {
      g_printerr ("Invalid Camera ID selected\n"
          "Available options:\n"
          "    PRIMARY: %d\n"
          "    SECONDARY %d\n",
          GST_CAMERA_TYPE_PRIMARY,
          GST_CAMERA_TYPE_SECONDARY);
      gst_app_context_free (&appctx, &options, config_file);
      return -EINVAL;
    }

    if (options.camera_type == GST_CAMERA_TYPE_SECONDARY ||
        options.camera_type == GST_CAMERA_TYPE_PRIMARY)
      options.use_camera = TRUE;
  }

  // Terminate if more than one source are there.
  if (options.use_file + options.use_camera + options.use_rtsp > 1) {
    g_printerr ("Select anyone source type either Camera or File or RTSP\n");
    gst_app_context_free (&appctx, &options, config_file);
    return -EINVAL;
  }

  if (options.use_file) {
    g_print ("File Source is Selected\n");
  } else if (options.use_rtsp) {
    g_print ("RTSP Source is Selected\n");
  } else {
    g_print ("Camera Source is Selected\n");
  }

  if ((options.use_cpu + options.use_gpu + options.use_dsp) > 1) {
    g_print ("Select any one runtime from CPU or GPU or DSP\n");
    gst_app_context_free (&appctx, &options, config_file);
    return -EINVAL;
  }

  if (options.use_cpu == FALSE && options.use_gpu == FALSE
      && options.use_dsp == FALSE) {
    g_print ("Setting DSP as default Runtime\n");
    options.use_dsp = TRUE;
  }

  // Set model/label paths for execution
  if (options.det_model_path == NULL) {
    options.det_model_path =
        g_build_filename (options.artifacts_dir, "models", DEFAULT_DET_MODEL,
            NULL);
  }

  if (options.det_labels_path == NULL) {
    options.det_labels_path =
        g_build_filename (options.artifacts_dir, "labels", DEFAULT_DET_LABELS,
            NULL);
  }

  if (options.threshold < 0 || options.threshold > 100) {
    g_printerr ("Invalid threshold value selected\n");
    gst_app_context_free (&appctx, &options, config_file);
    return -EINVAL;
  }

  if (!file_exists (options.det_model_path)) {
    g_print ("Invalid detection model file path: %s\n", options.det_model_path);
    gst_app_context_free (&appctx, &options, config_file);
    return -EINVAL;
  }

  if (!file_exists (options.det_labels_path)) {
    g_print ("Invalid detection labels file path: %s\n", options.det_labels_path);
    gst_app_context_free (&appctx, &options, config_file);
    return -EINVAL;
  }

  if (options.file_path != NULL) {
    if (!file_exists (options.file_path)) {
      g_print ("Invalid file source path: %s\n", options.file_path);
      gst_app_context_free (&appctx, &options, config_file);
      return -EINVAL;
    }
  }

  g_print ("Running app with det-model: %s, det-labels: %s, threshold: %.1f\n",
      options.det_model_path, options.det_labels_path, options.threshold);

  gst_init (&argc, &argv);

  pipeline = gst_pipeline_new (app_name);
  if (!pipeline) {
    g_printerr ("ERROR: failed to create pipeline.\n");
    gst_app_context_free (&appctx, &options, config_file);
    return -1;
  }

  appctx.pipeline = pipeline;

  ret = create_pipe (&appctx, &options);
  if (!ret) {
    g_printerr ("ERROR: failed to create GST pipe.\n");
    gst_app_context_free (&appctx, &options, config_file);
    return -1;
  }

  if ((mloop = g_main_loop_new (NULL, FALSE)) == NULL) {
    g_printerr ("ERROR: Failed to create Main loop!\n");
    gst_app_context_free (&appctx, &options, config_file);
    return -1;
  }
  appctx.mloop = mloop;

  if ((bus = gst_pipeline_get_bus (GST_PIPELINE (pipeline))) == NULL) {
    g_printerr ("ERROR: Failed to retrieve pipeline bus!\n");
    gst_app_context_free (&appctx, &options, config_file);
    return -1;
  }

  gst_bus_add_signal_watch (bus);

  g_signal_connect (bus, "message::state-changed",
      G_CALLBACK (state_changed_cb), pipeline);

  g_signal_connect (bus, "message::error", G_CALLBACK (error_cb), mloop);
  g_signal_connect (bus, "message::warning", G_CALLBACK (warning_cb), mloop);

  g_signal_connect (bus, "message::eos", G_CALLBACK (eos_cb), mloop);
  gst_object_unref (bus);

  intrpt_watch_id = g_unix_signal_add (SIGINT, handle_interrupt_signal, &appctx);

  g_print ("Set pipeline to PAUSED state ...\n");
  switch (gst_element_set_state (pipeline, GST_STATE_PAUSED)) {
    case GST_STATE_CHANGE_FAILURE:
      g_printerr ("ERROR: Failed to transition to PAUSED state!\n");
      goto error;
    case GST_STATE_CHANGE_NO_PREROLL:
      g_print ("Pipeline is live and does not need PREROLL.\n");
      if (gst_element_set_state (pipeline,
              GST_STATE_PLAYING) == GST_STATE_CHANGE_FAILURE) {
        g_printerr ("ERROR: Failed to transition to PLAYING state!\n");
        goto error;
      }
      break;
    case GST_STATE_CHANGE_ASYNC:
      g_print ("Pipeline is PREROLLING ...\n");
      break;
    case GST_STATE_CHANGE_SUCCESS:
      g_print ("Pipeline state change was successful\n");
      break;
  }

  g_print ("g_main_loop_run\n");
  g_main_loop_run (mloop);
  g_print ("g_main_loop_run ends\n");

error:
  if (intrpt_watch_id)
    g_source_remove (intrpt_watch_id);

  g_print ("Set pipeline to NULL state ...\n");
  gst_element_set_state (pipeline, GST_STATE_NULL);

  g_print ("Destroy pipeline\n");
  gst_app_context_free (&appctx, &options, config_file);

  g_print ("gst_deinit\n");
  gst_deinit ();

  return 0;
}
