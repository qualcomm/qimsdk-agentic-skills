/*
 * Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
 * SPDX-License-Identifier: BSD-3-Clause-Clear
 *
 * Standalone host harness for IMSDK post-process modules.
 *
 * Loads a module the same way ml-post-process-engine.cc does -- dlopen with
 * RTLD_NOW, dlsym the ML_POST_PROCESS_MODULE_NEW_FUNC symbol, construct inside
 * a try/catch, pre-type the std::any output from the declared caps -- so
 * interface, caps, and indexing bugs surface here instead of on the device.
 *
 * Usage:
 *   qti-postproc-harness <module.so> [options]
 *     --labels <path>          passed to Configure()
 *     --settings <json>        passed to Configure()
 *     --tensor-dump <dir>      replay real tensors from dump_reference_output.py
 *     --input-width <n>        input-tensor-dimensions width  (default 640)
 *     --input-height <n>       input-tensor-dimensions height (default 640)
 *     --region <x,y,w,h>       input-tensor-region (default 0,0,<w>,<h>)
 *     --shape <d0xd1xd2>       synthetic tensor shape, repeatable
 */

#include "qti-ml-post-process.h"

#include <dlfcn.h>

#include <cstdio>
#include <cstdlib>
#include <cmath>
#include <cstring>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

typedef IModule *(*NewIModule)(LogCallback);

namespace {

const char *kLevelNames[] = {"ERROR", "WARN", "INFO", "DEBUG", "TRACE", "LOG"};

void HarnessLogger(uint32_t level, const char *message) {
  const char *name = (level < (sizeof(kLevelNames) / sizeof(kLevelNames[0])))
                         ? kLevelNames[level]
                         : "?";
  std::cout << "  [module:" << name << "] " << message << std::endl;
}

struct DumpTensor {
  std::string           name;
  std::string           raw_file;
  std::string           dtype;
  std::vector<uint32_t> dimensions;
  float                 qscale;
  float                 qoffset;
};

// Minimal extraction from manifest.json. Deliberately dependency-free: the
// harness must build with nothing but a C++17 compiler.
std::string JsonFind(const std::string &text, const std::string &key,
                     size_t from, size_t *end_out) {
  const std::string needle = "\"" + key + "\"";
  size_t pos = text.find(needle, from);
  if (pos == std::string::npos)
    return std::string();

  pos = text.find(':', pos + needle.size());
  if (pos == std::string::npos)
    return std::string();
  pos++;

  while ((pos < text.size()) && (isspace(text[pos]) != 0))
    pos++;

  size_t stop = pos;
  if (text[pos] == '"') {
    pos++;
    stop = text.find('"', pos);
  } else if (text[pos] == '[') {
    stop = text.find(']', pos);
    if (stop != std::string::npos)
      stop++;
  } else {
    stop = text.find_first_of(",}\n", pos);
  }

  if (stop == std::string::npos)
    return std::string();

  if (end_out != nullptr)
    *end_out = stop;

  return text.substr(pos, stop - pos);
}

std::vector<uint32_t> ParseDims(const std::string &array) {
  std::vector<uint32_t> dims;
  std::string cleaned;
  for (char ch : array) {
    if ((ch == '[') || (ch == ']'))
      continue;
    cleaned.push_back(ch);
  }

  std::stringstream stream(cleaned);
  std::string item;
  while (std::getline(stream, item, ',')) {
    try {
      dims.push_back(static_cast<uint32_t>(std::stoul(item)));
    } catch (const std::exception &) {
      // Skip unparsable entries rather than fabricating a dimension.
    }
  }
  return dims;
}

bool LoadManifest(const std::string &dir, std::vector<DumpTensor> *out) {
  const std::string path = dir + "/manifest.json";
  std::ifstream file(path);
  if (!file.good()) {
    std::cerr << "error: cannot read " << path << std::endl;
    return false;
  }

  std::stringstream buffer;
  buffer << file.rdbuf();
  const std::string text = buffer.str();

  size_t cursor = text.find("\"tensors\"");
  if (cursor == std::string::npos) {
    std::cerr << "error: no \"tensors\" array in " << path << std::endl;
    return false;
  }

  while (true) {
    size_t entry = text.find("\"ordinal\"", cursor);
    if (entry == std::string::npos)
      break;

    DumpTensor tensor;
    tensor.name = JsonFind(text, "name", entry, nullptr);
    tensor.raw_file = JsonFind(text, "raw", entry, nullptr);
    tensor.dtype = JsonFind(text, "dtype", entry, nullptr);
    tensor.dimensions = ParseDims(JsonFind(text, "shape", entry, nullptr));

    const std::string scale = JsonFind(text, "quant_scale", entry, nullptr);
    const std::string offset =
        JsonFind(text, "quant_zero_point", entry, nullptr);
    tensor.qscale = scale.empty() ? 0.0F : std::strtof(scale.c_str(), nullptr);
    tensor.qoffset = offset.empty() ? 0.0F : std::strtof(offset.c_str(), nullptr);

    if (tensor.raw_file.empty() || tensor.dimensions.empty()) {
      std::cerr << "error: incomplete manifest entry for tensor '"
                << tensor.name << "'" << std::endl;
      return false;
    }

    out->push_back(tensor);
    cursor = entry + 1;
  }

  return !out->empty();
}

TensorType TypeFromName(const std::string &dtype) {
  if (dtype == "float32") return TensorType::kFloat32;
  if (dtype == "float16") return TensorType::kFloat16;
  if (dtype == "int8")    return TensorType::kInt8;
  if (dtype == "uint8")   return TensorType::kUint8;
  if (dtype == "int16")   return TensorType::kInt16;
  if (dtype == "uint16")  return TensorType::kUint16;
  if (dtype == "int32")   return TensorType::kInt32;
  if (dtype == "uint32")  return TensorType::kUint32;
  if (dtype == "int64")   return TensorType::kInt64;
  if (dtype == "uint64")  return TensorType::kUint64;
  return TensorType::kFloat32;
}

size_t BytesPerElement(TensorType type) {
  switch (type) {
    case TensorType::kInt8:
    case TensorType::kUint8:
      return 1;
    case TensorType::kInt16:
    case TensorType::kUint16:
    case TensorType::kFloat16:
      return 2;
    case TensorType::kInt64:
    case TensorType::kUint64:
      return 8;
    default:
      return 4;
  }
}

size_t ElementCount(const std::vector<uint32_t> &dims) {
  size_t total = 1;
  for (uint32_t dim : dims)
    total *= dim;
  return total;
}

// Extract the "type" value from the module's caps JSON without a JSON library.
std::string CapsType(const std::string &caps) {
  return JsonFind(caps, "type", 0, nullptr);
}

void PrintResults(const std::string &type, const std::any &output) {
  if (type == "object-detection") {
    const auto &detections = std::any_cast<const ObjectDetections &>(output);
    std::cout << "  detections=" << detections.size() << std::endl;

    size_t out_of_range = 0;
    for (const ObjectDetection &box : detections) {
      std::printf("    %-16s conf=%6.2f  l=%.4f t=%.4f r=%.4f b=%.4f\n",
                  box.name.c_str(), box.confidence, box.left, box.top,
                  box.right, box.bottom);
      if ((box.left < 0.0F) || (box.top < 0.0F) || (box.right > 1.0F) ||
          (box.bottom > 1.0F)) {
        out_of_range++;
      }
    }

    if (out_of_range > 0) {
      std::cout << "\n  [SUSPECT] " << out_of_range
                << " box(es) fall outside 0.0-1.0.\n"
                   "            Detections must be in the relative coordinate "
                   "system. Either the\n"
                   "            input-tensor-region transform is missing, or "
                   "the coordinates were\n"
                   "            already normalized and got divided a second "
                   "time." << std::endl;
    }

    // Many near-identical boxes for one object means NMS has not run. Whether an
    // export bakes NMS in varies per model, so this is worth detecting rather
    // than assuming -- see references/decode-recipes.md.
    size_t duplicates = 0;
    for (size_t i = 0; i < detections.size(); i++) {
      for (size_t j = i + 1; j < detections.size(); j++) {
        if (detections[i].name != detections[j].name)
          continue;
        if ((std::fabs(detections[i].left - detections[j].left) < 0.02F) &&
            (std::fabs(detections[i].top - detections[j].top) < 0.02F) &&
            (std::fabs(detections[i].right - detections[j].right) < 0.02F) &&
            (std::fabs(detections[i].bottom - detections[j].bottom) < 0.02F)) {
          duplicates++;
          break;
        }
      }
    }
    if (duplicates > 0) {
      std::cout << "\n  [SUSPECT] " << duplicates
                << " box(es) nearly duplicate another of the same class.\n"
                   "            This export did NOT apply NMS in the graph -- "
                   "the module needs a\n"
                   "            suppression pass. Copy IntersectionScore/"
                   "NonMaxSuppression from\n"
                   "            the shipped ml-postprocess-yolov8.cc."
                << std::endl;
    }
  } else if (type == "pose-estimation") {
    const auto &poses = std::any_cast<const PoseEstimations &>(output);
    std::cout << "  poses=" << poses.size() << std::endl;
    for (const PoseEstimation &pose : poses) {
      std::printf("    %-16s conf=%6.2f keypoints=%zu links=%zu\n",
                  pose.name.c_str(), pose.confidence, pose.keypoints.size(),
                  pose.links.has_value() ? pose.links->size() : 0);
    }
  } else if (type == "image-classification") {
    const auto &classifications =
        std::any_cast<const ImageClassifications &>(output);
    for (const ImageClassification &entry : classifications)
      std::printf("    %-24s conf=%6.2f\n", entry.name.c_str(),
                  entry.confidence);
  } else if (type == "audio-classification") {
    const auto &classifications =
        std::any_cast<const AudioClassifications &>(output);
    for (const AudioClassification &entry : classifications)
      std::printf("    %-24s conf=%6.2f\n", entry.name.c_str(),
                  entry.confidence);
  } else if (type == "image-segmentation") {
    const auto &segmentations = std::any_cast<const Segmentations &>(output);
    for (const Segmentation &entry : segmentations)
      std::printf("    mask %ux%u labels=%zu colors=%zu\n", entry.n_columns,
                  entry.n_rows, entry.labels.size(), entry.colors.size());
  } else if (type == "depth-estimation") {
    const auto &depthmaps = std::any_cast<const DepthMaps &>(output);
    for (const DepthMap &entry : depthmaps)
      std::printf("    depth %ux%u values=%zu\n", entry.n_columns, entry.n_rows,
                  entry.values.size());
  } else if (type == "super-resolution") {
    const auto &frame = std::any_cast<const VideoFrame &>(output);
    std::printf("    frame %ux%u planes=%zu\n", frame.width, frame.height,
                frame.planes.size());
  } else if (type == "tensor") {
    const auto &tensors = std::any_cast<const Tensors &>(output);
    std::printf("    tensors=%zu\n", tensors.size());
  }
}

std::any MakeOutput(const std::string &type) {
  if (type == "object-detection")     return std::any(ObjectDetections());
  if (type == "pose-estimation")      return std::any(PoseEstimations());
  if (type == "image-classification") return std::any(ImageClassifications());
  if (type == "audio-classification") return std::any(AudioClassifications());
  if (type == "image-segmentation")   return std::any(Segmentations());
  if (type == "depth-estimation")     return std::any(DepthMaps());
  if (type == "super-resolution")     return std::any(VideoFrame());
  if (type == "tensor")               return std::any(Tensors());
  return std::any();
}

}  // namespace

int32_t main(int32_t argc, char *argv[]) {
  if (argc < 2) {
    std::cerr << "usage: " << argv[0] << " <module.so> [options]" << std::endl;
    return 2;
  }

  const std::string module_path = argv[1];
  std::string labels;
  std::string settings;
  std::string dump_dir;
  uint32_t input_width = 640;
  uint32_t input_height = 640;
  bool region_given = false;
  Region region;
  std::vector<std::vector<uint32_t>> synthetic_shapes;

  for (int32_t idx = 2; idx < argc; idx++) {
    const std::string flag = argv[idx];
    const bool has_value = (idx + 1) < argc;

    if ((flag == "--labels") && has_value) {
      labels = argv[++idx];
    } else if ((flag == "--settings") && has_value) {
      settings = argv[++idx];
    } else if ((flag == "--tensor-dump") && has_value) {
      dump_dir = argv[++idx];
    } else if ((flag == "--input-width") && has_value) {
      input_width = static_cast<uint32_t>(std::stoul(argv[++idx]));
    } else if ((flag == "--input-height") && has_value) {
      input_height = static_cast<uint32_t>(std::stoul(argv[++idx]));
    } else if ((flag == "--region") && has_value) {
      std::vector<uint32_t> parts = ParseDims(argv[++idx]);
      if (parts.size() != 4) {
        std::cerr << "error: --region needs x,y,w,h" << std::endl;
        return 2;
      }
      region = Region(parts[0], parts[1], parts[2], parts[3]);
      region_given = true;
    } else if ((flag == "--shape") && has_value) {
      std::string spec = argv[++idx];
      for (char &ch : spec) {
        if ((ch == 'x') || (ch == 'X'))
          ch = ',';
      }
      synthetic_shapes.push_back(ParseDims(spec));
    } else {
      std::cerr << "error: unknown or incomplete option: " << flag << std::endl;
      return 2;
    }
  }

  if (!region_given)
    region = Region(0, 0, input_width, input_height);

  std::cout << "=== tier 2a: dlopen + symbol resolution ===" << std::endl;

  void *handle = dlopen(module_path.c_str(), RTLD_NOW);
  if (handle == nullptr) {
    std::cerr << "FAIL tier2a: dlopen: " << dlerror() << std::endl;
    return 1;
  }

  NewIModule NewModule = reinterpret_cast<NewIModule>(
      dlsym(handle, ML_POST_PROCESS_MODULE_NEW_FUNC));
  if (NewModule == nullptr) {
    std::cerr << "FAIL tier2a: dlsym(" << ML_POST_PROCESS_MODULE_NEW_FUNC
              << "): " << dlerror()
              << "\n  The factory must be declared extern \"C\" and named "
                 "exactly NewModule." << std::endl;
    dlclose(handle);
    return 1;
  }
  std::cout << "OK   loaded " << module_path << ", resolved "
            << ML_POST_PROCESS_MODULE_NEW_FUNC << std::endl;

  IModule *submodule = nullptr;
  try {
    submodule = NewModule(HarnessLogger);
  } catch (const std::exception &e) {
    std::cerr << "FAIL tier2a: constructor threw: " << e.what() << std::endl;
    dlclose(handle);
    return 1;
  }

  if (submodule == nullptr) {
    std::cerr << "FAIL tier2a: NewModule returned nullptr" << std::endl;
    dlclose(handle);
    return 1;
  }
  std::cout << "OK   constructed module instance" << std::endl;

  std::cout << "\n=== tier 2b: Caps() ===" << std::endl;
  const std::string caps = submodule->Caps();
  const std::string type = CapsType(caps);

  std::cout << caps << std::endl;

  if (type.empty()) {
    std::cerr << "FAIL tier2b: caps JSON has no \"type\" member" << std::endl;
    delete submodule;
    dlclose(handle);
    return 1;
  }

  std::any output = MakeOutput(type);
  if (!output.has_value()) {
    std::cerr << "FAIL tier2b: \"type\" is " << type
              << ", which is not one of the eight recognized values."
              << std::endl;
    delete submodule;
    dlclose(handle);
    return 1;
  }
  std::cout << "OK   type=" << type << " (recognized)" << std::endl;

  if (caps.find("\"tensors\"") == std::string::npos) {
    std::cerr << "FAIL tier2b: caps JSON has no \"tensors\" member" << std::endl;
    delete submodule;
    dlclose(handle);
    return 1;
  }
  std::cout << "OK   caps declares a \"tensors\" list" << std::endl;

  std::cout << "\n=== tier 2c: Configure() ===" << std::endl;
  if (!submodule->Configure(labels, settings)) {
    std::cerr << "FAIL tier2c: Configure() returned false"
              << " (labels='" << labels << "', settings='" << settings << "')"
              << std::endl;
    delete submodule;
    dlclose(handle);
    return 1;
  }
  std::cout << "OK   Configure() accepted labels='" << labels
            << "' settings='" << settings << "'" << std::endl;

  // Build the tensor set: real data when a dump is given, else zero-filled
  // buffers of the requested shapes.
  Tensors tensors;
  std::vector<std::vector<uint8_t>> storage;
  std::string tier;

  if (!dump_dir.empty()) {
    tier = "tier 3: real tensors";
    std::vector<DumpTensor> dumped;
    if (!LoadManifest(dump_dir, &dumped)) {
      delete submodule;
      dlclose(handle);
      return 1;
    }

    storage.reserve(dumped.size());
    for (const DumpTensor &entry : dumped) {
      const TensorType tensor_type = TypeFromName(entry.dtype);
      const size_t expected =
          ElementCount(entry.dimensions) * BytesPerElement(tensor_type);

      std::ifstream file(dump_dir + "/" + entry.raw_file, std::ios::binary);
      if (!file.good()) {
        std::cerr << "error: cannot read " << dump_dir << "/" << entry.raw_file
                  << std::endl;
        delete submodule;
        dlclose(handle);
        return 1;
      }

      storage.emplace_back(std::istreambuf_iterator<char>(file),
                           std::istreambuf_iterator<char>());
      if (storage.back().size() != expected) {
        std::cerr << "error: " << entry.raw_file << " is "
                  << storage.back().size() << " bytes, expected " << expected
                  << " for shape/dtype in the manifest" << std::endl;
        delete submodule;
        dlclose(handle);
        return 1;
      }

      std::vector<uint32_t> dims = entry.dimensions;
      tensors.push_back(Tensor(tensor_type, entry.name, dims,
                               storage.back().data(), entry.qscale,
                               entry.qoffset));
    }
  } else {
    tier = "tier 2d: synthetic tensors";
    if (synthetic_shapes.empty()) {
      std::cout << "\n[SKIP] " << tier
                << " -- no --shape given and no --tensor-dump.\n"
                   "       Pass --shape 1x8400x4 --shape 1x8400 ... to exercise "
                   "Process()." << std::endl;
      std::cout << "\nPASS through tier 2c (load, caps, configure)." << std::endl;
      delete submodule;
      dlclose(handle);
      return 0;
    }

    storage.reserve(synthetic_shapes.size());
    for (size_t idx = 0; idx < synthetic_shapes.size(); idx++) {
      std::vector<uint32_t> dims = synthetic_shapes[idx];
      const size_t bytes =
          ElementCount(dims) * BytesPerElement(TensorType::kFloat32);
      storage.emplace_back(bytes, 0);
      tensors.push_back(Tensor(TensorType::kFloat32,
                               "synthetic_" + std::to_string(idx), dims,
                               storage.back().data(), 1.0F, 0.0F));
    }
  }

  std::cout << "\n=== " << tier << " ===" << std::endl;
  for (const Tensor &tensor : tensors) {
    std::cout << "  in  " << tensor.name << "  [";
    for (size_t idx = 0; idx < tensor.dimensions.size(); idx++)
      std::cout << (idx ? ", " : "") << tensor.dimensions[idx];
    std::cout << "]  qscale=" << tensor.qscale << " qoffset=" << tensor.qoffset
              << std::endl;
  }

  Dictionary mlparams;
  mlparams["input-tensor-dimensions"] = Resolution(input_width, input_height);
  mlparams["input-tensor-region"] = region;

  std::cout << "  mlparams: input-tensor-dimensions=" << input_width << "x"
            << input_height << "  input-tensor-region=" << region.x << ","
            << region.y << "," << region.width << "," << region.height
            << std::endl;

  bool ok = false;
  try {
    ok = submodule->Process(tensors, mlparams, output);
  } catch (const std::exception &e) {
    std::cerr << "FAIL " << tier << ": Process() threw: " << e.what()
              << std::endl;
    delete submodule;
    dlclose(handle);
    return 1;
  }

  if (!ok) {
    std::cerr << "FAIL " << tier << ": Process() returned false.\n"
                 "  Note: 'nothing detected' must return true with an empty "
                 "result set;\n  false means a real error." << std::endl;
    delete submodule;
    dlclose(handle);
    return 1;
  }

  std::cout << "OK   Process() returned true" << std::endl;
  std::cout << "\nResults:" << std::endl;
  PrintResults(type, output);

  std::cout << "\nPASS " << tier << std::endl;
  if (dump_dir.empty()) {
    std::cout << "Reached tier 2 only. Zero results on synthetic zero tensors "
                 "is expected and\nproves nothing about decode correctness -- "
                 "run with --tensor-dump for tier 3."
              << std::endl;
  }

  delete submodule;
  dlclose(handle);
  return 0;
}
