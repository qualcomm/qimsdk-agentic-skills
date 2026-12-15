// Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
// SPDX-License-Identifier: BSD-3-Clause-Clear

/* Build profile: le-gstreamer. No upstream sample-app helper dependency. */
#include <gst/gst.h>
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

#include <unistd.h>

typedef struct {
  Demo demo;
  GstElement *camera;
  GMutex lock;
  gchar *image_dir;
  guint requested;
  guint completed;
  guint pending;
  gint capture_mode;
  gint captures;
  gint interval_ms;
  gint64 next_capture;
  guint capture_timer;
  guint stdin_watch;
} SnapshotApp;

static gboolean
snapshot_request (SnapshotApp *app)
{
  gboolean accepted = FALSE;
  g_mutex_lock (&app->lock);
  if (app->pending != 0 || app->demo.stopping) {
    g_mutex_unlock (&app->lock);
    return FALSE;
  }
  /* Account before emit: a callback can race with the returning action. */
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
    g_atomic_int_set (&app->demo.failed, 1);
    g_printerr ("ERROR: video-image capture request was rejected\n");
    demo_request_stop (&app->demo);
    return FALSE;
  }
  g_print ("CAPTURE: requested video image %u\n", app->requested);
  return TRUE;
}

static void
snapshot_image (GstElement *sink, GstBuffer *buffer, GstPad *pad, gpointer data)
{
  SnapshotApp *app = data;
  GstMapInfo map = GST_MAP_INFO_INIT;
  gchar *path = NULL;
  GError *error = NULL;
  gboolean written = FALSE;
  guint number;
  (void) pad;

  /* handoff's buffer is borrowed for this callback, with no retained sample. */
  g_mutex_lock (&app->lock);
  number = app->completed + 1;
  g_mutex_unlock (&app->lock);
  path = g_strdup_printf ("%s/image-%03u.jpg", app->image_dir, number);
  if (!gst_buffer_map (buffer, &map, GST_MAP_READ)) {
    g_printerr ("ERROR: could not map JPEG capture\n");
  } else {
    written = g_file_set_contents (path, (const gchar *) map.data,
        (gssize) map.size, &error);
    if (!written) {
      g_printerr ("ERROR: JPEG write failed: %s\n", error->message);
      g_clear_error (&error);
    } else {
      g_print ("JPEG: completed=%u bytes=%" G_GSIZE_FORMAT " output=%s\n",
          number, map.size, path);
    }
    gst_buffer_unmap (buffer, &map);
  }
  g_mutex_lock (&app->lock);
  if (app->pending > 0)
    app->pending--;
  if (written)
    app->completed++;
  else
    g_atomic_int_set (&app->demo.failed, 1);
  g_mutex_unlock (&app->lock);
  if (!written)
    GST_ELEMENT_ERROR (sink, RESOURCE, WRITE,
        ("Could not write JPEG capture"), ("output=%s", path));
  g_free (path);
  /* The sink releases the buffer after handoff returns; do not unref it here. */
}

static gboolean
snapshot_auto_request (gpointer data)
{
  SnapshotApp *app = data;
  guint completed, pending;
  g_mutex_lock (&app->lock);
  completed = app->completed;
  pending = app->pending;
  g_mutex_unlock (&app->lock);
  if (app->demo.stopping || completed >= (guint) app->captures) {
    app->capture_timer = 0;
    return G_SOURCE_REMOVE;
  }
  if (pending == 0 && g_get_monotonic_time () >= app->next_capture) {
    snapshot_request (app);
    app->next_capture = g_get_monotonic_time () +
        (gint64) app->interval_ms * 1000;
  }
  return G_SOURCE_CONTINUE;
}

static gboolean
snapshot_stdin (GIOChannel *channel, GIOCondition condition, gpointer data)
{
  SnapshotApp *app = data;
  gchar *line = NULL;
  GIOStatus status;
  if ((condition & (G_IO_HUP | G_IO_ERR)) != 0 &&
      (condition & G_IO_IN) == 0) {
    app->stdin_watch = 0;
    return G_SOURCE_REMOVE;
  }
  status = g_io_channel_read_line (channel, &line, NULL, NULL, NULL);
  if (status == G_IO_STATUS_EOF || status == G_IO_STATUS_ERROR) {
    g_free (line);
    app->stdin_watch = 0;
    return G_SOURCE_REMOVE;
  }
  if (status == G_IO_STATUS_NORMAL) {
    g_strstrip (line);
    if (g_str_equal (line, "c"))
      snapshot_request (app);
    else if (g_str_equal (line, "q"))
      demo_request_stop (&app->demo);
    else
      g_print ("COMMANDS: c = capture JPEG, q = graceful EOS\n");
  }
  g_free (line);
  return G_SOURCE_CONTINUE;
}

static gboolean
snapshot_before_eos (gpointer data)
{
  SnapshotApp *app = data;
  gboolean cancelled = FALSE;
  g_signal_emit_by_name (app->camera, "cancel-capture", &cancelled);
  g_print ("CANCEL: cancel-capture accepted=%d\n", cancelled);
  return TRUE;
}

int
main (int argc, char **argv)
{
  SnapshotApp app = { 0 };
  gint camera_id = -1, duration = 12, encoded = 0, result = 1;
  gchar *output = NULL, *branch = NULL, *description = NULL;
  GstElement *sink = NULL;
  GIOChannel *input = NULL;
  GError *error = NULL;
  GOptionEntry options[] = {
    { "camera", 'c', 0, G_OPTION_ARG_INT, &camera_id, "Required camera ID", "ID" },
    { "output", 'o', 0, G_OPTION_ARG_FILENAME, &output, "New MP4 path", "PATH" },
    { "image-dir", 0, 0, G_OPTION_ARG_FILENAME, &app.image_dir,
      "New JPEG directory", "PATH" },
    { "captures", 0, 0, G_OPTION_ARG_INT, &app.captures,
      "Automatic captures; 0 means stdin c/q only", "COUNT" },
    { "capture-interval-ms", 0, 0, G_OPTION_ARG_INT, &app.interval_ms,
      "Minimum interval between automatic requests", "MS" },
    { "duration", 'd', 0, G_OPTION_ARG_INT, &duration, "Run time limit", "SECONDS" },
    { NULL, 0, 0, 0, NULL, NULL, NULL }
  };
  GOptionContext *options_context =
      g_option_context_new ("- LE continuous recording and on-demand JPEG");
  g_mutex_init (&app.lock);
  app.captures = 3;
  app.interval_ms = 1500;
  app.demo.before_eos = snapshot_before_eos;
  app.demo.owner = &app;
  g_option_context_add_main_entries (options_context, options, NULL);
  g_option_context_add_group (options_context, gst_init_get_option_group ());
  if (!g_option_context_parse (options_context, &argc, &argv, &error)) {
    g_printerr ("ERROR: %s\n", error->message);
    g_clear_error (&error);
    goto cleanup;
  }
  if (camera_id < 0 || duration <= 0 || app.captures < 0 ||
      app.interval_ms <= 0 || !demo_check_output (output) ||
      app.image_dir == NULL || !g_path_is_absolute (app.image_dir) ||
      g_file_test (app.image_dir, G_FILE_TEST_EXISTS) ||
      g_mkdir_with_parents (app.image_dir, 0755) != 0)
    goto cleanup;
  branch = demo_record_branch (output);
  description = g_strdup_printf (
      "qtiqmmfsrc name=cam camera=%d video_0::type=video "
      "cam.video_0 ! video/x-raw(memory:GBM),format=NV12,"
      "width=1280,height=720,framerate=30/1 ! %s "
      "cam.image_1 ! image/jpeg,width=1280,height=720 ! queue ! "
      "fakesink name=images signal-handoffs=true sync=false async=false "
      "enable-last-sample=false", camera_id, branch);
  if (!demo_parse (&app.demo, description))
    goto cleanup;
  app.camera = gst_bin_get_by_name (GST_BIN (app.demo.pipeline), "cam");
  sink = gst_bin_get_by_name (GST_BIN (app.demo.pipeline), "images");
  if (app.camera == NULL || sink == NULL ||
      !capture_mode_from_signal (app.camera, "video", &app.capture_mode)) {
    g_printerr ("ERROR: current camera lacks the video capture action\n");
    goto cleanup;
  }
  g_signal_connect (sink, "handoff", G_CALLBACK (snapshot_image), &app);
  if (!demo_count_encoder (&app.demo, &encoded) ||
      !demo_start (&app.demo, (guint) duration))
    goto cleanup;
  if (app.captures > 0) {
    app.next_capture = g_get_monotonic_time () + G_USEC_PER_SEC;
    app.capture_timer = g_timeout_add (50, snapshot_auto_request, &app);
  }
  input = g_io_channel_unix_new (STDIN_FILENO);
  g_io_channel_set_flags (input, g_io_channel_get_flags (input) |
      G_IO_FLAG_NONBLOCK, NULL);
  app.stdin_watch = g_io_add_watch (input, G_IO_IN | G_IO_HUP | G_IO_ERR,
      snapshot_stdin, &app);
  g_print ("COMMANDS: c = capture JPEG, q = graceful EOS\n");
  g_main_loop_run (app.demo.loop);
  if (app.demo.got_eos && g_atomic_int_get (&encoded) > 0 &&
      !g_atomic_int_get (&app.demo.failed) &&
      (app.captures == 0 || app.completed == (guint) app.captures))
    result = 0;

cleanup:
  if (app.capture_timer != 0)
    g_source_remove (app.capture_timer);
  if (app.stdin_watch != 0)
    g_source_remove (app.stdin_watch);
  if (app.camera != NULL && !app.demo.stopping)
    snapshot_before_eos (&app);
  demo_clear (&app.demo);
  if (input != NULL)
    g_io_channel_unref (input);
  if (sink != NULL)
    gst_object_unref (sink);
  if (app.camera != NULL)
    gst_object_unref (app.camera);
  if (g_atomic_int_get (&app.demo.failed))
    result = 1;
  g_print ("RESULT: %s encoded-buffers=%d requested=%u completed=%u "
      "pending=%u eos=%d\n", result == 0 ? "PASS" : "FAIL",
      g_atomic_int_get (&encoded), app.requested, app.completed, app.pending,
      app.demo.got_eos);
  g_option_context_free (options_context);
  g_mutex_clear (&app.lock);
  g_free (description);
  g_free (branch);
  g_free (app.image_dir);
  g_free (output);
  return result;
}
