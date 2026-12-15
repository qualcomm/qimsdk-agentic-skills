cmake_minimum_required(VERSION 3.16)
project(QTI_POSTPROC_HARNESS LANGUAGES CXX)

# Standalone host harness for IMSDK post-process modules. Dependency-free by
# design: a C++17 compiler and libdl are all it needs, so it builds anywhere the
# module itself builds.

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -Wall -Wextra")

# Path to the IMSDK post-process module headers, i.e. the directory holding
# qti-ml-post-process.h. Normally:
#   <imsdk>/gstreamer/gst-plugin-mlpostprocess/modules
if(NOT DEFINED IMSDK_MODULES_INCLUDE_DIR)
  message(FATAL_ERROR
    "IMSDK_MODULES_INCLUDE_DIR is not set.\n"
    "Configure with:\n"
    "  cmake -DIMSDK_MODULES_INCLUDE_DIR=<imsdk>/gstreamer/"
    "gst-plugin-mlpostprocess/modules ..")
endif()

if(NOT EXISTS "${IMSDK_MODULES_INCLUDE_DIR}/qti-ml-post-process.h")
  message(FATAL_ERROR
    "qti-ml-post-process.h not found in ${IMSDK_MODULES_INCLUDE_DIR}")
endif()

add_executable(qti-postproc-harness main.cc)

target_include_directories(qti-postproc-harness PRIVATE
  ${IMSDK_MODULES_INCLUDE_DIR}
)

target_link_libraries(qti-postproc-harness PRIVATE ${CMAKE_DL_LIBS})
