# Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
# SPDX-License-Identifier: BSD-3-Clause-Clear
# QIMSDK_C_APP_PROFILE: le-gstreamer
cmake_minimum_required(VERSION 3.16)
project(gst-le-record-transform LANGUAGES C)

find_package(PkgConfig REQUIRED)
pkg_check_modules(LE_GST REQUIRED IMPORTED_TARGET
  gstreamer-1.0>=1.20 gstreamer-app-1.0 gstreamer-video-1.0 gio-unix-2.0)

add_executable(gst-le-record-transform main.c)
target_link_libraries(gst-le-record-transform PRIVATE PkgConfig::LE_GST)
target_compile_options(gst-le-record-transform PRIVATE -Wall -Wextra -Werror)

include(GNUInstallDirs)
if(DEFINED GST_PLUGINS_QTI_OSS_INSTALL_BINDIR)
  set(LE_APP_BINDIR "${GST_PLUGINS_QTI_OSS_INSTALL_BINDIR}")
else()
  set(LE_APP_BINDIR "${CMAKE_INSTALL_BINDIR}")
endif()
install(TARGETS gst-le-record-transform RUNTIME DESTINATION "${LE_APP_BINDIR}")
