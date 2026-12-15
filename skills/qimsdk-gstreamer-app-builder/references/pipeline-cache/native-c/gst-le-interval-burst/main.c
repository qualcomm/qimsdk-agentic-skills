// Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
// SPDX-License-Identifier: BSD-3-Clause-Clear

/* Build profile: le-gstreamer. No upstream sample-app helper dependency. */
#include <gst/gst.h>
#include <gst/video/video.h>
#include <glib-unix.h>
#include <glib/gstdio.h>
#include <signal.h>

typedef struct {
  GstElement *pipeline;
  GMainLoop *loop;
  guint bus_watch;
  guint sigint_watch;
  guint sigterm_watch;
  guint duration_timer;
  guint eos_timer;
  gint failed;
  gboolean stopping;
  gboolean got_eos;
  gboolean (*before_eos) (gpointer owner);
  gpointer owner;
} Demo;

static void demo_send_eos (Demo *demo);

static gboolean
demo_eos_deadline (gpointer data)
{
  Demo *demo = data;
  demo->eos_timer = 0;
  g_atomic_int_set (&demo->failed, 1);
  g_printerr ("ERROR: timed out waiting for EOS; output is not finalized\n");
  g_main_loop_quit (demo->loop);
  return G_SOURCE_REMOVE;
}

static void
demo_send_eos (Demo *demo)
{
  if (demo->eos_timer != 0 || demo->got_eos)
    return;
  g_print ("STOP: sending EOS and waiting for MP4 finalization\n");
  demo->eos_timer = g_timeout_add_seconds (10, demo_eos_deadline, demo);
  if (!gst_element_send_event (demo->pipeline, gst_event_new_eos ())) {
    g_printerr ("ERROR: pipeline rejected EOS\n");
    g_atomic_int_set (&demo->failed, 1);
    g_main_loop_quit (demo->loop);
  }
}

static void
demo_request_stop (Demo *demo)
{
  if (demo->stopping)
    return;
  demo->stopping = TRUE;
  if (demo->before_eos != NULL && !demo->before_eos (demo->owner))
    return; /* The capture worker must restore the video pad before EOS. */
  demo_send_eos (demo);
}

static gboolean
demo_duration_elapsed (gpointer data)
{
  Demo *demo = data;
  demo->duration_timer = 0;
  demo_request_stop (demo);
  return G_SOURCE_REMOVE;
}

static gboolean
demo_signal_received (gpointer data)
{
  demo_request_stop (data);
  return G_SOURCE_CONTINUE;
}

static gboolean
demo_bus_watch (GstBus *bus, GstMessage *message, gpointer data)
{
  Demo *demo = data;
  (void) bus;

  switch (GST_MESSAGE_TYPE (message)) {
    case GST_MESSAGE_ERROR: {
      GError *error = NULL;
      gchar *details = NULL;
      gst_message_parse_error (message, &error, &details);
      g_printerr ("ERROR from %s: %s\n%s\n",
          GST_OBJECT_NAME (GST_MESSAGE_SRC (message)), error->message,
          details != NULL ? details : "");
      g_clear_error (&error);
      g_free (details);
      g_atomic_int_set (&demo->failed, 1);
      g_main_loop_quit (demo->loop);
      break;
    }
    case GST_MESSAGE_WARNING: {
      GError *error = NULL;
      gchar *details = NULL;
      gst_message_parse_warning (message, &error, &details);
      g_printerr ("WARNING from %s: %s\n",
          GST_OBJECT_NAME (GST_MESSAGE_SRC (message)), error->message);
      g_clear_error (&error);
      g_free (details);
      break;
    }
    case GST_MESSAGE_EOS:
      demo->got_eos = TRUE;
      g_print ("EOS: muxer drained successfully\n");
      g_main_loop_quit (demo->loop);
      break;
    case GST_MESSAGE_STATE_CHANGED:
      if (GST_MESSAGE_SRC (message) == GST_OBJECT (demo->pipeline)) {
        GstState oldstate, newstate, pending;
        gst_message_parse_state_changed (message, &oldstate, &newstate, &pending);
        g_print ("STATE: %s -> %s\n", gst_element_state_get_name (oldstate),
            gst_element_state_get_name (newstate));
      }
      break;
    default:
      break;
  }
  return G_SOURCE_CONTINUE;
}

static gboolean
demo_parse (Demo *demo, const gchar *description)
{
  GError *error = NULL;
  demo->loop = g_main_loop_new (NULL, FALSE);
  demo->pipeline = gst_parse_launch (description, &error);
  /* A partially constructed pipeline with GError is still a failure. */
  if (error != NULL || demo->pipeline == NULL) {
    g_printerr ("ERROR: cannot construct pipeline: %s\n",
        error != NULL ? error->message : "no pipeline");
    g_clear_error (&error);
    g_atomic_int_set (&demo->failed, 1);
    return FALSE;
  }
  g_print ("PIPELINE: %s\n", description);
  return TRUE;
}

static gboolean
demo_start (Demo *demo, guint duration_seconds)
{
  GstBus *bus = gst_element_get_bus (demo->pipeline);
  GstStateChangeReturn changed;
  demo->bus_watch = gst_bus_add_watch (bus, demo_bus_watch, demo);
  gst_object_unref (bus);
  demo->sigint_watch = g_unix_signal_add (SIGINT, demo_signal_received, demo);
  demo->sigterm_watch = g_unix_signal_add (SIGTERM, demo_signal_received, demo);

  changed = gst_element_set_state (demo->pipeline, GST_STATE_PAUSED);
  if (changed != GST_STATE_CHANGE_FAILURE)
    changed = gst_element_get_state (demo->pipeline, NULL, NULL, 10 * GST_SECOND);
  if (changed == GST_STATE_CHANGE_FAILURE || changed == GST_STATE_CHANGE_ASYNC)
    goto state_failed;
  changed = gst_element_set_state (demo->pipeline, GST_STATE_PLAYING);
  if (changed != GST_STATE_CHANGE_FAILURE)
    changed = gst_element_get_state (demo->pipeline, NULL, NULL, 15 * GST_SECOND);
  if (changed == GST_STATE_CHANGE_FAILURE || changed == GST_STATE_CHANGE_ASYNC)
    goto state_failed;

  demo->duration_timer =
      g_timeout_add_seconds (duration_seconds, demo_duration_elapsed, demo);
  return TRUE;

state_failed:
  g_atomic_int_set (&demo->failed, 1);
  g_printerr ("ERROR: PAUSED -> PLAYING failed or timed out\n");
  return FALSE;
}

static void
demo_clear (Demo *demo)
{
  if (demo->duration_timer != 0)
    g_source_remove (demo->duration_timer);
  if (demo->eos_timer != 0)
    g_source_remove (demo->eos_timer);
  if (demo->sigint_watch != 0)
    g_source_remove (demo->sigint_watch);
  if (demo->sigterm_watch != 0)
    g_source_remove (demo->sigterm_watch);
  if (demo->bus_watch != 0)
    g_source_remove (demo->bus_watch);
  if (demo->pipeline != NULL) {
    GstStateChangeReturn changed =
        gst_element_set_state (demo->pipeline, GST_STATE_NULL);
    if (changed == GST_STATE_CHANGE_FAILURE) {
      g_printerr ("ERROR: could not return pipeline to NULL\n");
      g_atomic_int_set (&demo->failed, 1);
    }
    gst_object_unref (demo->pipeline);
  }
  if (demo->loop != NULL)
    g_main_loop_unref (demo->loop);
}

static GstPadProbeReturn
demo_count_buffers (GstPad *pad, GstPadProbeInfo *info, gpointer data)
{
  (void) pad;
  if ((GST_PAD_PROBE_INFO_TYPE (info) & GST_PAD_PROBE_TYPE_BUFFER) != 0)
    g_atomic_int_inc ((gint *) data);
  return GST_PAD_PROBE_OK;
}

static gboolean
demo_count_encoder (Demo *demo, gint *count)
{
  GstElement *encoder = gst_bin_get_by_name (GST_BIN (demo->pipeline), "encoder");
  GstPad *pad = encoder != NULL ? gst_element_get_static_pad (encoder, "src") : NULL;
  if (pad == NULL) {
    if (encoder != NULL)
      gst_object_unref (encoder);
    g_printerr ("ERROR: cannot find encoder output pad\n");
    g_atomic_int_set (&demo->failed, 1);
    return FALSE;
  }
  gst_pad_add_probe (pad, GST_PAD_PROBE_TYPE_BUFFER, demo_count_buffers, count,
      NULL);
  gst_object_unref (pad);
  gst_object_unref (encoder);
  return TRUE;
}

static gchar *
demo_record_branch (const gchar *output)
{
  gchar *escaped = g_strescape (output, NULL);
  gchar *branch = g_strdup_printf (
      "queue ! qtic2venc name=encoder control-rate=constant "
      "target-bitrate=6000000 ! video/x-h264 ! h264parse ! mp4mux ! "
      "filesink location=\"%s\" sync=false async=false ", escaped);
  g_free (escaped);
  return branch;
}

static gboolean
demo_check_output (const gchar *path)
{
  gchar *parent;
  if (path == NULL || !g_path_is_absolute (path) ||
      g_file_test (path, G_FILE_TEST_EXISTS)) {
    g_printerr ("ERROR: output must be a new absolute path\n");
    return FALSE;
  }
  parent = g_path_get_dirname (path);
  if (g_mkdir_with_parents (parent, 0755) != 0) {
    g_printerr ("ERROR: cannot create output directory %s\n", parent);
    g_free (parent);
    return FALSE;
  }
  g_free (parent);
  return TRUE;
}

static gboolean
capture_mode_from_signal (GstElement *camera, const gchar *nick, gint *mode)
{
  guint signal_id = g_signal_lookup ("capture-image", G_OBJECT_TYPE (camera));
  GSignalQuery query = { 0 };
  GEnumClass *enum_class;
  GEnumValue *value;
  if (signal_id == 0)
    return FALSE;
  g_signal_query (signal_id, &query);
  if (query.n_params != 3 || !G_TYPE_IS_ENUM (query.param_types[0]))
    return FALSE;
  enum_class = g_type_class_ref (query.param_types[0]);
  value = g_enum_get_value_by_nick (enum_class, nick);
  if (value != NULL)
    *mode = value->value;
  g_type_class_unref (enum_class);
  return value != NULL;
}

static gboolean
burst_check_video_pad_type (GstPad *pad)
{
  GParamSpec *spec = g_object_class_find_property (G_OBJECT_GET_CLASS (pad),
      "type");
  GValue configured = G_VALUE_INIT;
  GEnumClass *enum_class;
  GEnumValue *value;
  gboolean matched;

  if (spec == NULL || !G_IS_PARAM_SPEC_ENUM (spec)) {
    g_printerr ("ERROR: video pad has no registered stream-type enum\n");
    return FALSE;
  }
  g_value_init (&configured, G_PARAM_SPEC_VALUE_TYPE (spec));
  g_object_get_property (G_OBJECT (pad), "type", &configured);
  enum_class = g_type_class_ref (G_VALUE_TYPE (&configured));
  value = g_enum_get_value (enum_class, g_value_get_enum (&configured));
  matched = value != NULL && g_str_equal (value->value_nick, "preview");
  g_print ("VIDEO-CONFIG: pad=%s type=%s expected=preview\n",
      GST_OBJECT_NAME (pad), value != NULL ? value->value_nick : "(unknown)");
  if (!matched)
    g_printerr ("ERROR: interval burst requires its evidenced preview track\n");
  g_type_class_unref (enum_class);
  g_value_unset (&configured);
  return matched;
}

typedef struct {
  Demo demo;
  GstElement *camera;
  GstPad *video_pad;
  GThread *worker;
  GMutex lock;
  GCond condition;
  gchar *image_dir;
  gchar *format;
  gchar *bayer_format;
  gchar *bpp;
  const gchar *extension;
  gint capture_mode;
  gint rounds;
  gint count;
  gint interval_ms;
  gint settle_ms;
  gint image_width;
  gint image_height;
  gint cancel_after_ms;
  gint encoded;
  gint video_buffers;
  guint requested;
  guint completed;
  guint pending;
  guint cancelled_requests;
  guint completed_rounds;
  guint pauses;
  guint resumes;
  guint recoveries;
  guint finish_source;
  guint cancel_timer;
  gboolean cancel;
  gboolean worker_done;
  gboolean video_deactivated;
  gboolean locks_applied;
  gboolean capture_cancelled;
} BurstApp;

static void
burst_fail (BurstApp *app, const gchar *reason)
{
  g_printerr ("ERROR: %s\n", reason);
  g_atomic_int_set (&app->demo.failed, 1);
  g_mutex_lock (&app->lock);
  app->cancel = TRUE;
  g_cond_broadcast (&app->condition);
  g_mutex_unlock (&app->lock);
}

/* Interruptible timed waits let SIGINT/cancel stop long interval rounds. */
static gboolean
burst_wait (BurstApp *app, gint64 microseconds)
{
  gint64 deadline = g_get_monotonic_time () + microseconds;
  gboolean running;
  g_mutex_lock (&app->lock);
  while (!app->cancel && g_get_monotonic_time () < deadline)
    g_cond_wait_until (&app->condition, &app->lock, deadline);
  running = !app->cancel;
  g_mutex_unlock (&app->lock);
  return running;
}

static gboolean
burst_wait_pending (BurstApp *app)
{
  gint64 deadline = g_get_monotonic_time () + 10 * G_USEC_PER_SEC;
  gboolean completed, cancelled;
  g_mutex_lock (&app->lock);
  while (app->pending != 0 && !app->cancel) {
    if (!g_cond_wait_until (&app->condition, &app->lock, deadline))
      break;
  }
  completed = app->pending == 0;
  cancelled = app->cancel;
  g_mutex_unlock (&app->lock);
  if (!completed && !cancelled)
    burst_fail (app, "capture completion deadline exceeded");
  return completed && !cancelled;
}

static gboolean
burst_lock_camera (BurstApp *app)
{
  gboolean exposure = FALSE, white_balance = FALSE;
  g_object_set (app->camera, "exposure-lock", TRUE, "white-balance-lock",
      TRUE, NULL);
  app->locks_applied = TRUE;
  g_object_get (app->camera, "exposure-lock", &exposure,
      "white-balance-lock", &white_balance, NULL);
  g_print ("LOCK: exposure-lock=%d white-balance-lock=%d "
      "(property readback, not result-metadata convergence)\n",
      exposure, white_balance);
  if (!exposure || !white_balance) {
    burst_fail (app, "camera lock property readback did not match");
    return FALSE;
  }
  return TRUE;
}

static gboolean
burst_restore_video (BurstApp *app)
{
  gboolean restored = TRUE;
  gboolean was_deactivated = app->video_deactivated;
  gint before = g_atomic_int_get (&app->video_buffers);
  if (app->video_deactivated) {
    restored = gst_pad_set_active (app->video_pad, TRUE);
    if (restored) {
      app->video_deactivated = FALSE;
      app->resumes++;
    } else {
      burst_fail (app, "could not reactivate the video pad");
    }
    g_print ("VIDEO: reactivated=%d buffers=%d\n", restored,
        g_atomic_int_get (&app->video_buffers));
  }
  if (app->locks_applied) {
    g_object_set (app->camera, "exposure-lock", FALSE, "white-balance-lock",
        FALSE, NULL);
    app->locks_applied = FALSE;
    g_print ("LOCK: exposure-lock=0 white-balance-lock=0\n");
  }
  if (restored && was_deactivated) {
    gint after;
    gint64 deadline = g_get_monotonic_time () + 2 * G_USEC_PER_SEC;
    g_mutex_lock (&app->lock);
    while (g_atomic_int_get (&app->video_buffers) <= before &&
        g_get_monotonic_time () < deadline)
      g_cond_wait_until (&app->condition, &app->lock,
          MIN (deadline, g_get_monotonic_time () + 20000));
    after = g_atomic_int_get (&app->video_buffers);
    g_mutex_unlock (&app->lock);
    if (after <= before) {
      burst_fail (app, "video pad activated but no recovered frame arrived");
      restored = FALSE;
    } else {
      app->recoveries++;
      g_print ("RECOVERY: new-video-buffers=%d recovery=%u\n",
          after - before, app->recoveries);
    }
  }
  return restored;
}

static void
burst_cancel_pending (BurstApp *app)
{
  gboolean accepted = FALSE;
  if (app->requested == 0 || app->capture_cancelled)
    return;
  g_signal_emit_by_name (app->camera, "cancel-capture", &accepted);
  if (!accepted) {
    burst_fail (app, "still-image cancellation rejected");
    return;
  }
  app->capture_cancelled = TRUE;
  g_mutex_lock (&app->lock);
  app->cancelled_requests += app->pending;
  app->pending = 0;
  g_cond_broadcast (&app->condition);
  g_mutex_unlock (&app->lock);
  g_print ("CANCEL: cancel-capture accepted=%d\n", accepted);
}

static void
burst_image (GstElement *sink, GstBuffer *buffer, GstPad *pad, gpointer data)
{
  BurstApp *app = data;
  GstMapInfo map = GST_MAP_INFO_INIT;
  gchar *path = NULL;
  GError *error = NULL;
  guint number;
  gboolean written = FALSE;

  /* handoff never gives the app ownership of the buffer or a cached sample. */
  g_mutex_lock (&app->lock);
  if (app->cancel) {
    g_mutex_unlock (&app->lock);
    return; /* Ignore a late completion; the sink releases its buffer. */
  }
  number = app->completed + 1;
  g_mutex_unlock (&app->lock);
  path = g_strdup_printf ("%s/image-%03u.%s", app->image_dir, number,
      app->extension);
  if (!gst_buffer_map (buffer, &map, GST_MAP_READ)) {
    burst_fail (app, "could not map still-image buffer");
  } else {
    written = g_file_set_contents (path, (const gchar *) map.data,
        (gssize) map.size, &error);
    if (!written) {
      burst_fail (app, error->message);
      g_clear_error (&error);
    } else {
      GstCaps *caps = gst_pad_get_current_caps (pad);
      gchar *caps_string = caps != NULL ? gst_caps_to_string (caps) :
          g_strdup ("(unknown)");
      g_print ("IMAGE: completed=%u bytes=%" G_GSIZE_FORMAT
          " caps=%s output=%s\n", number, map.size, caps_string, path);
      {
        GstVideoMeta *meta = gst_buffer_get_video_meta (buffer);
        if (meta != NULL)
          g_print ("IMAGE-LAYOUT: image=%u planes=%u stride0=%d stride1=%d "
              "offset1=%" G_GSIZE_FORMAT "\n", number, meta->n_planes,
              meta->stride[0], meta->n_planes > 1 ? meta->stride[1] : 0,
              meta->n_planes > 1 ? meta->offset[1] : (gsize) 0);
      }
      g_free (caps_string);
      if (caps != NULL)
        gst_caps_unref (caps);
    }
    gst_buffer_unmap (buffer, &map);
  }
  g_mutex_lock (&app->lock);
  if (written)
    app->completed++;
  if (app->pending > 0)
    app->pending--;
  g_cond_broadcast (&app->condition);
  g_mutex_unlock (&app->lock);
  if (!written)
    GST_ELEMENT_ERROR (sink, RESOURCE, WRITE,
        ("Could not write burst image"), ("output=%s", path));
  g_free (path);
}

static gboolean
burst_worker_finished (gpointer data)
{
  BurstApp *app = data;
  g_mutex_lock (&app->lock);
  app->finish_source = 0;
  g_mutex_unlock (&app->lock);
  if (app->demo.stopping)
    demo_send_eos (&app->demo);
  else
    demo_request_stop (&app->demo);
  return G_SOURCE_REMOVE;
}

static gpointer
burst_worker (gpointer data)
{
  BurstApp *app = data;
  gint round, image;
  for (round = 0; round < app->rounds; round++) {
    if (!burst_wait (app, (gint64) app->settle_ms * 1000))
      break;
    g_print ("ROUND: start=%d count=%d interval-ms=%d\n", round + 1,
        app->count, app->interval_ms);
    if (!burst_lock_camera (app) || !burst_wait (app, 100000))
      break;
    if (!gst_pad_set_active (app->video_pad, FALSE)) {
      burst_fail (app, "could not deactivate the video pad");
      break;
    }
    app->video_deactivated = TRUE;
    app->pauses++;
    g_print ("VIDEO: deactivated=1 buffers=%d\n",
        g_atomic_int_get (&app->video_buffers));

    for (image = 0; image < app->count; image++) {
      gboolean accepted = FALSE;
      g_mutex_lock (&app->lock);
      if (app->cancel) {
        g_mutex_unlock (&app->lock);
        break;
      }
      /* Increment before emit: asynchronous callbacks may arrive immediately. */
      app->pending++;
      app->requested++;
      g_mutex_unlock (&app->lock);
      g_signal_emit_by_name (app->camera, "capture-image", app->capture_mode,
          1u, NULL, &accepted);
      if (!accepted) {
        g_mutex_lock (&app->lock);
        if (app->pending > 0)
          app->pending--;
        g_mutex_unlock (&app->lock);
        burst_fail (app, "still-image capture request rejected");
        break;
      }
      g_print ("REQUEST: round=%d image=%d\n", round + 1, image + 1);
      if (image + 1 < app->count &&
          !burst_wait (app, (gint64) app->interval_ms * 1000))
        break;
    }
    /* NZSL requires a live video track before cancelling the still session.
     * Resume after the last submitted request, then drain completions. */
    if (!burst_restore_video (app))
      break;
    if (!burst_wait_pending (app))
      break;
    /* Reuse the configured still stream across completed rounds. Cancelling
     * here clears the LE client's FD map while the callback side still caches
     * sent buffer IDs. Cancel once at shutdown, with video active. */
    app->completed_rounds++;
    g_print ("ROUND: completed=%u total-images=%u pending=%u\n",
        app->completed_rounds, app->completed, app->pending);
  }
  burst_restore_video (app); /* Also restore first on cancellation/error. */
  burst_cancel_pending (app);
  /* Leave a short recorded section after recovery, unless explicitly cancelled. */
  burst_wait (app, G_USEC_PER_SEC);
  g_mutex_lock (&app->lock);
  app->worker_done = TRUE;
  app->finish_source = g_idle_add (burst_worker_finished, app);
  g_mutex_unlock (&app->lock);
  return NULL;
}

static gboolean
burst_before_eos (gpointer data)
{
  BurstApp *app = data;
  gboolean done;
  g_mutex_lock (&app->lock);
  done = app->worker_done || app->worker == NULL;
  if (!done) {
    app->cancel = TRUE;
    g_cond_broadcast (&app->condition);
  }
  g_mutex_unlock (&app->lock);
  /* EOS is deferred until the worker has cancelled and restored the video pad. */
  return done;
}

static gboolean
burst_cancel_timer (gpointer data)
{
  BurstApp *app = data;
  app->cancel_timer = 0;
  g_print ("CONTROL: timed cancellation requested\n");
  demo_request_stop (&app->demo);
  return G_SOURCE_REMOVE;
}

static gboolean
burst_configure_image_caps (BurstApp *app, GstElement *filter)
{
  GstCaps *caps = NULL;
  if (g_str_equal (app->format, "bayer")) {
    GValue sensor = G_VALUE_INIT;
    guint length;
    g_value_init (&sensor, GST_TYPE_ARRAY);
    g_object_get_property (G_OBJECT (app->camera), "active-sensor-size", &sensor);
    length = gst_value_array_get_size (&sensor);
    if (length != 4) {
      g_value_unset (&sensor);
      return FALSE;
    }
    if (app->image_width == 0)
      app->image_width =
          g_value_get_int (gst_value_array_get_value (&sensor, 2));
    if (app->image_height == 0)
      app->image_height =
          g_value_get_int (gst_value_array_get_value (&sensor, 3));
    g_value_unset (&sensor);
    app->extension = "bayer";
    caps = gst_caps_new_simple ("video/x-bayer",
        "format", G_TYPE_STRING, app->bayer_format,
        "bpp", G_TYPE_STRING, app->bpp,
        "width", G_TYPE_INT, app->image_width,
        "height", G_TYPE_INT, app->image_height,
        "framerate", GST_TYPE_FRACTION, 30, 1, NULL);
  } else {
    if (app->image_width == 0)
      app->image_width = 1280;
    if (app->image_height == 0)
      app->image_height = 720;
    if (g_str_equal (app->format, "jpeg")) {
      app->extension = "jpg";
      caps = gst_caps_new_simple ("image/jpeg",
          "width", G_TYPE_INT, app->image_width,
          "height", G_TYPE_INT, app->image_height,
          "framerate", GST_TYPE_FRACTION, 30, 1, NULL);
    } else if (g_str_equal (app->format, "yuv")) {
      app->extension = "nv21";
      caps = gst_caps_new_simple ("video/x-raw",
          "format", G_TYPE_STRING, "NV21",
          "width", G_TYPE_INT, app->image_width,
          "height", G_TYPE_INT, app->image_height,
          "framerate", GST_TYPE_FRACTION, 30, 1, NULL);
    }
  }
  if (caps == NULL || app->image_width <= 0 || app->image_height <= 0) {
    if (caps != NULL)
      gst_caps_unref (caps);
    return FALSE;
  }
  g_object_set (filter, "caps", caps, NULL);
  {
    gchar *description = gst_caps_to_string (caps);
    g_print ("IMAGE-CAPS: %s\n", description);
    g_free (description);
  }
  gst_caps_unref (caps);
  return TRUE;
}

int
main (int argc, char **argv)
{
  BurstApp app = { 0 };
  gint camera_id = -1, duration = 40, result = 1;
  gchar *output = NULL, *branch = NULL, *description = NULL;
  GstElement *sink = NULL, *filter = NULL, *image_queue = NULL;
  GstPad *image_pad = NULL, *filter_pad = NULL;
  GError *error = NULL;
  GstStateChangeReturn changed;
  GOptionEntry options[] = {
    { "camera", 'c', 0, G_OPTION_ARG_INT, &camera_id, "Required camera ID", "ID" },
    { "output", 'o', 0, G_OPTION_ARG_FILENAME, &output, "New MP4 path", "PATH" },
    { "image-dir", 0, 0, G_OPTION_ARG_FILENAME, &app.image_dir,
      "New still-image directory", "PATH" },
    { "format", 'f', 0, G_OPTION_ARG_STRING, &app.format,
      "Image format: jpeg, yuv, bayer", "FORMAT" },
    { "rounds", 0, 0, G_OPTION_ARG_INT, &app.rounds, "Burst rounds", "COUNT" },
    { "count", 0, 0, G_OPTION_ARG_INT, &app.count, "Captures per round", "COUNT" },
    { "interval-ms", 0, 0, G_OPTION_ARG_INT, &app.interval_ms,
      "Capture interval", "MS" },
    { "settle-ms", 0, 0, G_OPTION_ARG_INT, &app.settle_ms,
      "Video/lock settle delay per round", "MS" },
    { "image-width", 0, 0, G_OPTION_ARG_INT, &app.image_width,
      "0: 1280 for JPEG/YUV or sensor width for Bayer", "PIXELS" },
    { "image-height", 0, 0, G_OPTION_ARG_INT, &app.image_height,
      "0: 720 for JPEG/YUV or sensor height for Bayer", "PIXELS" },
    { "bayer-format", 0, 0, G_OPTION_ARG_STRING, &app.bayer_format,
      "Bayer CFA nick proven for this sensor", "CFA" },
    { "bpp", 0, 0, G_OPTION_ARG_STRING, &app.bpp,
      "Bayer bpp string proven for this sensor", "BITS" },
    { "cancel-after-ms", 0, 0, G_OPTION_ARG_INT, &app.cancel_after_ms,
      "Exercise cancellation/recovery; 0 disables it", "MS" },
    { "duration", 'd', 0, G_OPTION_ARG_INT, &duration,
      "Maximum run time", "SECONDS" },
    { NULL, 0, 0, 0, NULL, NULL, NULL }
  };
  GOptionContext *options_context =
      g_option_context_new ("- LE native C multi-round interval burst");
  app.rounds = 2;
  app.count = 3;
  app.interval_ms = 200;
  app.settle_ms = 1000;
  g_mutex_init (&app.lock);
  g_cond_init (&app.condition);
  app.demo.before_eos = burst_before_eos;
  app.demo.owner = &app;
  g_option_context_add_main_entries (options_context, options, NULL);
  g_option_context_add_group (options_context, gst_init_get_option_group ());
  if (!g_option_context_parse (options_context, &argc, &argv, &error)) {
    g_printerr ("ERROR: %s\n", error->message);
    g_clear_error (&error);
    goto cleanup;
  }
  if (app.format == NULL)
    app.format = g_strdup ("jpeg");
  if (app.bayer_format == NULL)
    app.bayer_format = g_strdup ("rggb");
  if (app.bpp == NULL)
    app.bpp = g_strdup ("10");
  if (camera_id < 0 || duration <= 0 || app.rounds <= 0 || app.rounds > 10 ||
      app.count <= 0 || app.count > 30 || app.interval_ms <= 0 ||
      app.settle_ms < 0 || app.image_width < 0 || app.image_height < 0 ||
      app.cancel_after_ms < 0 || !demo_check_output (output) ||
      app.image_dir == NULL || !g_path_is_absolute (app.image_dir) ||
      g_file_test (app.image_dir, G_FILE_TEST_EXISTS) ||
      g_mkdir_with_parents (app.image_dir, 0755) != 0)
    goto cleanup;
  branch = demo_record_branch (output);
  description = g_strdup_printf (
      "qtiqmmfsrc name=cam camera=%d op-mode=fastswitch video_0::type=preview "
      "cam.video_0 ! video/x-raw(memory:GBM),format=NV12,"
      "width=1280,height=720,framerate=30/1 ! %s", camera_id, branch);
  if (!demo_parse (&app.demo, description))
    goto cleanup;
  app.camera = gst_bin_get_by_name (GST_BIN (app.demo.pipeline), "cam");
  if (app.camera == NULL ||
      !capture_mode_from_signal (app.camera, "still", &app.capture_mode)) {
    g_printerr ("ERROR: current source lacks required still-capture interfaces\n");
    goto cleanup;
  }
  app.video_pad = gst_element_get_static_pad (app.camera, "video_0");
  if (app.video_pad == NULL || !burst_check_video_pad_type (app.video_pad))
    goto cleanup;
  gst_pad_add_probe (app.video_pad, GST_PAD_PROBE_TYPE_BUFFER,
      demo_count_buffers, &app.video_buffers, NULL);

  /* Open the camera before requesting image_1. Linking an ANY image branch
   * earlier makes this LE source fixate default caps, incompatible with a
   * later JPEG/Bayer filter. Query sensor size in READY, then set/link caps. */
  changed = gst_element_set_state (app.demo.pipeline, GST_STATE_READY);
  if (changed != GST_STATE_CHANGE_FAILURE)
    changed = gst_element_get_state (app.demo.pipeline, NULL, NULL,
        10 * GST_SECOND);
  if (changed == GST_STATE_CHANGE_FAILURE || changed == GST_STATE_CHANGE_ASYNC)
    goto cleanup;

  sink = gst_element_factory_make ("fakesink", "images");
  if (sink == NULL)
    goto cleanup;
  gst_object_ref_sink (sink); /* Own a ref independently of bin membership. */
  filter = gst_element_factory_make ("capsfilter", "imagecaps");
  if (filter == NULL)
    goto cleanup;
  gst_object_ref_sink (filter);
  image_queue = gst_element_factory_make ("queue", "imagequeue");
  if (image_queue == NULL)
    goto cleanup;
  gst_object_ref_sink (image_queue);
  g_object_set (sink, "signal-handoffs", TRUE, "sync", FALSE, "async", FALSE,
      "enable-last-sample", FALSE, NULL);
  if (!burst_configure_image_caps (&app, filter) ||
      !gst_bin_add (GST_BIN (app.demo.pipeline), filter) ||
      !gst_bin_add (GST_BIN (app.demo.pipeline), image_queue) ||
      !gst_bin_add (GST_BIN (app.demo.pipeline), sink) ||
      !gst_element_link_many (filter, image_queue, sink, NULL))
    goto cleanup;
  image_pad = gst_element_request_pad_simple (app.camera, "image_1");
  filter_pad = gst_element_get_static_pad (filter, "sink");
  if (image_pad == NULL || filter_pad == NULL ||
      gst_pad_link (image_pad, filter_pad) != GST_PAD_LINK_OK) {
    g_printerr ("ERROR: could not link the typed image capture branch\n");
    goto cleanup;
  }
  if (!gst_element_sync_state_with_parent (filter) ||
      !gst_element_sync_state_with_parent (image_queue) ||
      !gst_element_sync_state_with_parent (sink))
    goto cleanup;
  g_signal_connect (sink, "handoff", G_CALLBACK (burst_image), &app);
  if (!demo_count_encoder (&app.demo, &app.encoded) ||
      !demo_start (&app.demo, (guint) duration))
    goto cleanup;
  app.worker = g_thread_new ("interval-capture", burst_worker, &app);
  if (app.cancel_after_ms > 0)
    app.cancel_timer = g_timeout_add ((guint) app.cancel_after_ms,
        burst_cancel_timer, &app);
  g_main_loop_run (app.demo.loop);

cleanup:
  if (app.cancel_timer != 0)
    g_source_remove (app.cancel_timer);
  /* Wake/join the worker while camera/pad objects and callback context exist. */
  g_mutex_lock (&app.lock);
  if (!app.worker_done)
    app.cancel = TRUE;
  g_cond_broadcast (&app.condition);
  g_mutex_unlock (&app.lock);
  if (app.worker != NULL) {
    g_thread_join (app.worker);
    g_print ("WORKER: joined\n");
  }
  if (app.finish_source != 0)
    g_source_remove (app.finish_source);
  if (app.camera != NULL && app.video_pad != NULL) {
    burst_restore_video (&app);
    burst_cancel_pending (&app);
  }
  demo_clear (&app.demo); /* Stop callbacks before freeing files/locks/context. */
  if (app.demo.got_eos && !g_atomic_int_get (&app.demo.failed) &&
      g_atomic_int_get (&app.encoded) > 0 && !app.video_deactivated &&
      app.pauses == app.resumes && app.resumes == app.recoveries &&
      ((app.completed_rounds == (guint) app.rounds &&
        app.completed == (guint) (app.rounds * app.count)) ||
       (app.cancel_after_ms > 0 && app.cancel && app.pauses > 0)))
    result = 0;
  g_print ("RESULT: %s format=%s rounds=%u requested=%u completed=%u "
      "cancelled=%u pending=%u video-pauses=%u video-resumes=%u "
      "video-recoveries=%u encoded-buffers=%d eos=%d\n",
      result == 0 ? "PASS" : "FAIL",
      app.format != NULL ? app.format : "(unset)", app.completed_rounds,
      app.requested, app.completed, app.cancelled_requests, app.pending,
      app.pauses, app.resumes, app.recoveries, g_atomic_int_get (&app.encoded),
      app.demo.got_eos);
  if (app.video_pad != NULL)
    gst_object_unref (app.video_pad);
  if (image_pad != NULL)
    gst_object_unref (image_pad);
  if (filter_pad != NULL)
    gst_object_unref (filter_pad);
  if (image_queue != NULL)
    gst_object_unref (image_queue);
  if (filter != NULL)
    gst_object_unref (filter);
  if (sink != NULL)
    gst_object_unref (sink);
  if (app.camera != NULL)
    gst_object_unref (app.camera);
  g_option_context_free (options_context);
  g_cond_clear (&app.condition);
  g_mutex_clear (&app.lock);
  g_free (description);
  g_free (branch);
  g_free (app.image_dir);
  g_free (app.format);
  g_free (app.bayer_format);
  g_free (app.bpp);
  g_free (output);
  return result;
}
