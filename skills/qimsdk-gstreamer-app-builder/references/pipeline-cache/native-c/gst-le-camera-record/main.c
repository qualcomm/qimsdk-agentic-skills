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

int
main (int argc, char **argv)
{
  Demo demo = { 0 };
  gint camera_id = -1, width = 1280, height = 720, fps = 30, duration = 10;
  gint encoded = 0, result = 1;
  gchar *output = NULL, *branch = NULL, *description = NULL;
  GError *error = NULL;
  GOptionEntry options[] = {
    { "camera", 'c', 0, G_OPTION_ARG_INT, &camera_id, "Required camera ID", "ID" },
    { "output", 'o', 0, G_OPTION_ARG_FILENAME, &output, "New MP4 path", "PATH" },
    { "width", 0, 0, G_OPTION_ARG_INT, &width, "Camera width", "PIXELS" },
    { "height", 0, 0, G_OPTION_ARG_INT, &height, "Camera height", "PIXELS" },
    { "fps", 0, 0, G_OPTION_ARG_INT, &fps, "Camera frame rate", "FPS" },
    { "duration", 'd', 0, G_OPTION_ARG_INT, &duration, "Run time", "SECONDS" },
    { NULL, 0, 0, 0, NULL, NULL, NULL }
  };
  GOptionContext *options_context =
      g_option_context_new ("- LE native C camera to H.264 MP4");
  g_option_context_add_main_entries (options_context, options, NULL);
  g_option_context_add_group (options_context, gst_init_get_option_group ());
  if (!g_option_context_parse (options_context, &argc, &argv, &error)) {
    g_printerr ("ERROR: %s\n", error->message);
    g_clear_error (&error);
    goto cleanup;
  }
  if (camera_id < 0 || width <= 0 || height <= 0 || fps <= 0 ||
      duration <= 0 || !demo_check_output (output))
    goto cleanup;
  branch = demo_record_branch (output);
  description = g_strdup_printf (
      "qtiqmmfsrc name=cam camera=%d video_0::type=video "
      "cam.video_0 ! video/x-raw(memory:GBM),format=NV12,"
      "width=%d,height=%d,framerate=%d/1 ! %s",
      camera_id, width, height, fps, branch);
  if (!demo_parse (&demo, description) ||
      !demo_count_encoder (&demo, &encoded) ||
      !demo_start (&demo, (guint) duration))
    goto cleanup;
  g_main_loop_run (demo.loop);
  if (demo.got_eos && g_atomic_int_get (&encoded) > 0 &&
      !g_atomic_int_get (&demo.failed))
    result = 0;

cleanup:
  demo_clear (&demo);
  if (g_atomic_int_get (&demo.failed))
    result = 1;
  g_print ("RESULT: %s encoded-buffers=%d eos=%d output=%s\n",
      result == 0 ? "PASS" : "FAIL", g_atomic_int_get (&encoded),
      demo.got_eos, output != NULL ? output : "(unset)");
  g_option_context_free (options_context);
  g_free (description);
  g_free (branch);
  g_free (output);
  return result;
}
