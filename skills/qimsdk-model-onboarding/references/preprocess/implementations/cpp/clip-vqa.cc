/*
 * Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
 * SPDX-License-Identifier: BSD-3-Clause-Clear
 *
 * Extracted verbatim (preprocess-only) from
 * qimsdk/cpp/examples/reference-apps/qimsdk_ref_external_preprocess_postprocess_clip_vqa/main.cc
 *
 * Standalone MLVConverter custom preprocess building CLIP's dual
 * image+text input tensor: a [1,224,224,3] float32 image tensor (centered
 * square crop, bilinear resize to 224x224, BT.709 NV12->RGB, CLIP mean/std
 * normalize) and a [1,kClipCaptionCount,77] int32 text tensor (CLIP BPE
 * tokenizer over subject captions). Multi-tensor model: input tensor
 * blocks are detected by shape (4-D -> image, 3-D -> text) and cached.
 *
 * EXCLUDED on purpose (not real preprocess, or not a real API): the
 * postprocess callback and its L2Normalize/DotProduct/SoftmaxN helpers
 * (postprocess-only, owned by qimsdk-model-onboarding); MakeFrameSkipProbe
 * and its registration via q1.output(0).add_buffer_probe(...) — neither
 * add_buffer_probe nor ProbeHandle exist in this SDK snapshot, do not
 * reuse that pattern; full pipeline construction, main(), and getopt_long
 * argument parsing.
 */

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <map>
#include <optional>
#include <sstream>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#include <qti/qimsdk.h>

using namespace qti;

constexpr int kClipDim = 224;
constexpr int kClipContextLength = 77;
constexpr int32_t kClipSotId = 49406;
constexpr int32_t kClipEotId = 49407;
constexpr int kClipNMerges = 48894;

constexpr int kClipCaptionCount = 5;

// 3 subjects, 2 captions (positive/negative) each except the last, which
// only gets a positive caption (5 rows total): car+/-, person+/-, animal+.
const std::vector<std::string> kClipSubjects = {"car", "person", "animal"};

// CLIP per-channel normalization constants (RGB order).
constexpr float kClipMean[3] = {0.48145466f, 0.4578275f, 0.40821073f};
constexpr float kClipStd[3] = {0.26862954f, 0.26130258f, 0.27577711f};

// ---- CLIP BPE tokenizer -------------------------------------------------
//
// Faithful port of clip_tokenizer.c's / ClipTokenizer's byte-level BPE
// algorithm, with the same deliberate simplification as the Python version:
// the reference tokenizer's token-split regex uses Unicode property escapes
// that std::regex doesn't support, so letters/digits are restricted to
// plain ASCII. Actual usage here is English questions, so this produces
// identical tokenization to the real pattern for ASCII input.

// Splits `text` into candidate BPE tokens: a small set of English
// contractions, ASCII letter runs, single ASCII digits, or runs of any
// other non-space byte. Mirrors CLIP_TOKEN_PATTERN in the Python version.
std::vector<std::string> SplitIntoCandidateTokens(const std::string& text) {
  static const std::vector<std::string> kContractions = {
      "'s", "'t", "'re", "'ve", "'m", "'ll", "'d"};

  std::vector<std::string> tokens;
  size_t i = 0;
  const size_t n = text.size();

  while (i < n) {
    if (text[i] == ' ') {
      ++i;
      continue;
    }

    bool matched_contraction = false;
    for (const auto& c : kContractions) {
      if (text.compare(i, c.size(), c) == 0) {
        tokens.push_back(c);
        i += c.size();
        matched_contraction = true;
        break;
      }
    }
    if (matched_contraction) {
      continue;
    }

    const unsigned char ch = static_cast<unsigned char>(text[i]);
    if (std::isalpha(ch)) {
      size_t start = i;
      while (i < n && std::isalpha(static_cast<unsigned char>(text[i]))) {
        ++i;
      }
      tokens.push_back(text.substr(start, i - start));
    } else if (std::isdigit(ch)) {
      tokens.push_back(text.substr(i, 1));
      ++i;
    } else {
      size_t start = i;
      while (i < n && text[i] != ' ' &&
             !std::isalpha(static_cast<unsigned char>(text[i])) &&
             !std::isdigit(static_cast<unsigned char>(text[i]))) {
        ++i;
      }
      tokens.push_back(text.substr(start, i - start));
    }
  }

  return tokens;
}

// OpenAI's bytes_to_unicode(): printable bytes map to themselves, the
// remaining 68 control/reserved bytes map to codepoints 256+n so every byte
// has a stable, visible unicode representation. Returns UTF-8 encodings of
// those codepoints, indexed by byte value.
std::vector<std::string> BuildByteEncoder() {
  std::vector<bool> is_printable(256, false);
  std::vector<int> bytes_order;

  for (int b = static_cast<int>('!'); b <= static_cast<int>('~'); ++b) {
    is_printable[b] = true;
    bytes_order.push_back(b);
  }
  for (int b = 0xA1; b <= 0xAC; ++b) {
    is_printable[b] = true;
    bytes_order.push_back(b);
  }
  for (int b = 0xAE; b <= 0xFF; ++b) {
    is_printable[b] = true;
    bytes_order.push_back(b);
  }

  std::vector<int> codepoints(bytes_order.begin(), bytes_order.end());
  int n = 0;
  for (int b = 0; b < 256; ++b) {
    if (!is_printable[b]) {
      bytes_order.push_back(b);
      codepoints.push_back(256 + n);
      ++n;
    }
  }

  auto utf8_encode = [](int cp) {
    std::string out;
    if (cp < 0x80) {
      out.push_back(static_cast<char>(cp));
    } else if (cp < 0x800) {
      out.push_back(static_cast<char>(0xC0 | (cp >> 6)));
      out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    } else {
      out.push_back(static_cast<char>(0xE0 | (cp >> 12)));
      out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
      out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    }
    return out;
  };

  std::vector<std::string> encoder(256);
  for (size_t idx = 0; idx < bytes_order.size(); ++idx) {
    encoder[bytes_order[idx]] = utf8_encode(codepoints[idx]);
  }
  return encoder;
}

class ClipTokenizer {
 public:
  explicit ClipTokenizer(const std::string& vocab_path)
      : byte_encoder_(BuildByteEncoder()) {
    for (int b = 0; b < 256; ++b) {
      encoder_[byte_encoder_[b]] = b;
      encoder_[byte_encoder_[b] + "</w>"] = 256 + b;
    }

    std::ifstream file(vocab_path);
    if (!file.is_open()) {
      throw std::runtime_error("Failed to open CLIP vocab file '" +
                               vocab_path + "'");
    }

    std::string first_line;
    std::getline(file, first_line);

    std::vector<std::string> merges;
    std::string line;
    while (std::getline(file, line) &&
           merges.size() < static_cast<size_t>(kClipNMerges)) {
      merges.push_back(line);
    }

    if (merges.size() != static_cast<size_t>(kClipNMerges)) {
      std::ostringstream msg;
      msg << "CLIP vocab truncated: expected " << kClipNMerges
          << " merge lines, got " << merges.size() << " in '" << vocab_path
          << "'";
      throw std::runtime_error(msg.str());
    }

    for (size_t rank = 0; rank < merges.size(); ++rank) {
      const size_t sep = merges[rank].find(' ');
      const std::string first = merges[rank].substr(0, sep);
      const std::string second = merges[rank].substr(sep + 1);
      bpe_ranks_[{first, second}] = static_cast<int>(rank);
      encoder_[first + second] = 512 + static_cast<int>(rank);
    }

    encoder_["<|startoftext|>"] = kClipSotId;
    encoder_["<|endoftext|>"] = kClipEotId;
  }

  std::vector<int32_t> Tokenize(const std::string& text,
                                int context_length = kClipContextLength) {
    std::string cleaned = CollapseWhitespaceAndLower(text);

    std::vector<int32_t> ids;
    for (const auto& token : SplitIntoCandidateTokens(cleaned)) {
      EncodeToken(token, ids);
    }

    std::vector<int32_t> out(context_length, 0);
    const int n_used =
        std::min<int>(static_cast<int>(ids.size()), context_length - 2);
    out[0] = kClipSotId;
    for (int i = 0; i < n_used; ++i) {
      out[1 + i] = ids[i];
    }
    out[1 + n_used] = kClipEotId;
    return out;
  }

 private:
  static std::string CollapseWhitespaceAndLower(const std::string& text) {
    std::istringstream iss(text);
    std::string word;
    std::string out;
    while (iss >> word) {
      if (!out.empty()) {
        out += ' ';
      }
      out += word;
    }
    std::transform(out.begin(), out.end(), out.begin(),
                   [](unsigned char c) { return std::tolower(c); });
    return out;
  }

  std::string Bpe(const std::string& token) {
    auto cached = cache_.find(token);
    if (cached != cache_.end()) {
      return cached->second;
    }

    std::vector<std::string> word;
    for (size_t i = 0; i < token.size();) {
      // token is already byte-encoder-mapped UTF-8; walk one encoded
      // "character" at a time by UTF-8 lead-byte length.
      const unsigned char lead = static_cast<unsigned char>(token[i]);
      size_t len = 1;
      if ((lead & 0xE0) == 0xC0) len = 2;
      else if ((lead & 0xF0) == 0xE0) len = 3;
      word.push_back(token.substr(i, len));
      i += len;
    }
    if (word.empty()) {
      return "";
    }
    word.back() += "</w>";

    while (word.size() > 1) {
      std::optional<int> best_rank;
      size_t best_i = 0;

      for (size_t i = 0; i + 1 < word.size(); ++i) {
        auto it = bpe_ranks_.find({word[i], word[i + 1]});
        if (it != bpe_ranks_.end() &&
            (!best_rank || it->second < *best_rank)) {
          best_rank = it->second;
          best_i = i;
        }
      }
      if (!best_rank) {
        break;
      }

      const std::string first = word[best_i];
      const std::string second = word[best_i + 1];
      std::vector<std::string> new_word;
      size_t i = 0;
      while (i < word.size()) {
        if (i + 1 < word.size() && word[i] == first && word[i + 1] == second) {
          new_word.push_back(first + second);
          i += 2;
        } else {
          new_word.push_back(word[i]);
          i += 1;
        }
      }
      word = std::move(new_word);
    }

    std::string result;
    for (size_t i = 0; i < word.size(); ++i) {
      if (i > 0) {
        result += ' ';
      }
      result += word[i];
    }
    cache_[token] = result;
    return result;
  }

  void EncodeToken(const std::string& token, std::vector<int32_t>& ids) {
    std::string mapped;
    for (unsigned char b : token) {
      mapped += byte_encoder_[b];
    }

    std::istringstream iss(Bpe(mapped));
    std::string symbol;
    while (iss >> symbol) {
      auto it = encoder_.find(symbol);
      if (it == encoder_.end()) {
        std::cout << "clip: unknown bpe symbol '" << symbol << "'"
                  << std::endl;
        continue;
      }
      ids.push_back(it->second);
    }
  }

  std::vector<std::string> byte_encoder_;
  std::unordered_map<std::string, int32_t> encoder_;
  std::map<std::pair<std::string, std::string>, int> bpe_ranks_;
  std::unordered_map<std::string, std::string> cache_;
};

// ---- CLIP preprocess (NV12 video frame -> [1,224,224,3] float32 tensor) ----
//
// Plain nested-loop port of clip_preprocess_core.c's / the Python version's
// algorithm (centered square crop, bilinear resize to 224x224, BT.709
// NV12->RGB, CLIP mean/std normalize), following the same style as
// convert_nv12_to_nhwc_i8 in qimsdk_test_external_preprocess_detection_yolov8.

inline uint8_t ClampU8(int value) {
  if (value < 0) return 0;
  if (value > 255) return 255;
  return static_cast<uint8_t>(value);
}

// BT.709 limited-range YUV to full-range RGB, in fixed point (8-bit shift).
inline void Nv12ToRgbBt709(uint8_t y, uint8_t u, uint8_t v, uint8_t& r,
                           uint8_t& g, uint8_t& b) {
  const int c = std::max(0, static_cast<int>(y) - 16);
  const int d = static_cast<int>(u) - 128;
  const int e = static_cast<int>(v) - 128;

  const int c_scaled = c * 298;
  r = ClampU8((c_scaled + 459 * e + 128) >> 8);
  g = ClampU8((c_scaled - 55 * d - 136 * e + 128) >> 8);
  b = ClampU8((c_scaled + 541 * d + 128) >> 8);
}

bool ConvertNv12ToClipTensor(const MLVideoImage& image, MLTensor& tensor) {
  if (tensor.type != MLTensorType::Float32 || tensor.data == nullptr ||
      tensor.dimensions.size() != 4 || tensor.dimensions[0] != 1 ||
      tensor.dimensions[1] != static_cast<uint32_t>(kClipDim) ||
      tensor.dimensions[2] != static_cast<uint32_t>(kClipDim) ||
      tensor.dimensions[3] != 3 || image.format != "NV12" ||
      image.planes.size() < 2 || image.width == 0 || image.height == 0) {
    std::cout << "clip preprocess failed: invalid input/output contract"
              << " | tensor.type=" << static_cast<int>(tensor.type)
              << "(expect Float32)"
              << " | tensor.data=" << tensor.data
              << " | image.format=" << image.format
              << " | image.planes=" << image.planes.size()
              << " | image.wh=" << image.width << "x" << image.height
              << std::endl;
    return false;
  }

  const auto* y_plane = static_cast<const uint8_t*>(image.planes[0].data);
  const auto* uv_plane = static_cast<const uint8_t*>(image.planes[1].data);
  const int y_stride = image.planes[0].stride;
  const int uv_stride = image.planes[1].stride;
  if (!y_plane || !uv_plane || y_stride <= 0 || uv_stride <= 0) {
    std::cout << "clip preprocess failed: invalid NV12 planes"
              << " | y_stride=" << y_stride << " | uv_stride=" << uv_stride
              << std::endl;
    return false;
  }

  const int width = static_cast<int>(image.width);
  const int height = static_cast<int>(image.height);
  const int side = std::min(width, height);
  const int crop_x = (width - side) / 2;
  const int crop_y = (height - side) / 2;
  const double scale = static_cast<double>(side) / kClipDim;

  auto* dst = static_cast<float*>(tensor.data);

  for (int oy = 0; oy < kClipDim; ++oy) {
    const double fy = (oy + 0.5) * scale - 0.5;
    int sy0 = static_cast<int>(std::floor(fy));
    float wy = static_cast<float>(fy - sy0);
    if (sy0 < 0) {
      sy0 = 0;
      wy = 0.0f;
    }
    int sy1 = std::min(sy0 + 1, side - 1);
    sy0 = std::min(sy0, side - 1);

    const int src_y0 = crop_y + sy0;
    const int src_y1 = crop_y + sy1;

    for (int ox = 0; ox < kClipDim; ++ox) {
      const double fx = (ox + 0.5) * scale - 0.5;
      int sx0 = static_cast<int>(std::floor(fx));
      float wx = static_cast<float>(fx - sx0);
      if (sx0 < 0) {
        sx0 = 0;
        wx = 0.0f;
      }
      int sx1 = std::min(sx0 + 1, side - 1);
      sx0 = std::min(sx0, side - 1);

      const int src_x0 = crop_x + sx0;
      const int src_x1 = crop_x + sx1;

      auto sample_rgb = [&](int sx, int sy, uint8_t& r, uint8_t& g,
                            uint8_t& b) {
        const uint8_t yv = y_plane[sy * y_stride + sx];
        const int uv_y = sy / 2;
        const int uv_x = (sx / 2) * 2;
        const uint8_t u = uv_plane[uv_y * uv_stride + uv_x];
        const uint8_t v =
            uv_plane[uv_y * uv_stride + std::min(uv_x + 1, width - 1)];
        Nv12ToRgbBt709(yv, u, v, r, g, b);
      };

      uint8_t r00, g00, b00, r01, g01, b01, r10, g10, b10, r11, g11, b11;
      sample_rgb(src_x0, src_y0, r00, g00, b00);
      sample_rgb(src_x1, src_y0, r01, g01, b01);
      sample_rgb(src_x0, src_y1, r10, g10, b10);
      sample_rgb(src_x1, src_y1, r11, g11, b11);

      auto bilinear = [&](uint8_t p00, uint8_t p01, uint8_t p10,
                          uint8_t p11) {
        const float top = p00 * (1.0f - wx) + p01 * wx;
        const float bot = p10 * (1.0f - wx) + p11 * wx;
        return top * (1.0f - wy) + bot * wy;
      };

      const float rgb[3] = {
          bilinear(r00, r01, r10, r11),
          bilinear(g00, g01, g10, g11),
          bilinear(b00, b01, b10, b11),
      };

      const size_t out_idx =
          (static_cast<size_t>(oy) * kClipDim + ox) * 3;
      for (int c = 0; c < 3; ++c) {
        dst[out_idx + c] = (rgb[c] / 255.0f - kClipMean[c]) / kClipStd[c];
      }
    }
  }

  return true;
}

// ---- CLIP caption helpers (near-verbatim port of clip_answer.c) --------
//
// Shared with the postprocess callback so the printed captions always
// match what was actually tokenized and fed to the model.

const std::vector<std::string>& SubjectLeads() {
  static const std::vector<std::string> kLeads = {
      "is there a ", "is there an ", "is there ", "are there ",
      "do you see a ", "do you see an ", "do you see ",
      "can you see a ", "can you see an ", "can you see ",
      "is this a ", "is this an ", "is this ", "is it a ", "is it an ",
      "is it ", "does this show a ", "does this show an ",
      "does this show ",
  };
  return kLeads;
}

std::string ExtractSubject(const std::string& question) {
  std::string cleaned = question;
  std::transform(cleaned.begin(), cleaned.end(), cleaned.begin(),
                 [](unsigned char c) { return std::tolower(c); });

  {
    std::istringstream iss(cleaned);
    std::string word, collapsed;
    while (iss >> word) {
      if (!collapsed.empty()) collapsed += ' ';
      collapsed += word;
    }
    cleaned = collapsed;
  }

  for (const auto& lead : SubjectLeads()) {
    if (cleaned.compare(0, lead.size(), lead) == 0) {
      cleaned = cleaned.substr(lead.size());
      break;
    }
  }

  while (!cleaned.empty() &&
        (cleaned.back() == '?' || cleaned.back() == '.')) {
    cleaned.pop_back();
  }
  while (!cleaned.empty() && cleaned.back() == ' ') {
    cleaned.pop_back();
  }
  size_t start = 0;
  while (start < cleaned.size() && cleaned[start] == ' ') {
    ++start;
  }
  cleaned = cleaned.substr(start);

  return cleaned.empty() ? "object" : cleaned;
}

std::string PositiveCaption(const std::string& subject) {
  return "photo containing " + subject;
}

std::string NegativeCaption(const std::string& subject) {
  return "photo not containing " + subject;
}

// Builds the caption for text-tensor row idx (0..kClipCaptionCount-1), using
// the same kClipSubjects[idx / 2] / idx % 2 (positive/negative) scheme the
// preprocess callback uses to fill every row of the text tensor.
std::string BuildCaption(int idx) {
  const std::string prompt =
      "Do you see " + kClipSubjects[idx / 2] + "?";
  const std::string subject = ExtractSubject(prompt);
  return (idx % 2 == 0) ? PositiveCaption(subject) : NegativeCaption(subject);
}

// ---- Shared preprocess/postprocess state --------------------------------
//
// Bridges the per-frame preprocess and postprocess callbacks, which run on
// different queue-decoupled pipeline threads. Caches the detected
// image/text tensor block indices (both input and output side) after the
// first frame, since the DLC's own tensor enumeration order is fixed for
// the life of the pipeline. Kept whole (including the out_*_block members
// the preprocess side never touches) for fidelity with the shipped app —
// the preprocess callback below only ever reads/writes image_block()/
// text_block().
class ClipState {
 public:
  int image_block() const { return image_block_; }
  int text_block() const { return text_block_; }
  void set_image_block(int idx) { image_block_ = idx; }
  void set_text_block(int idx) { text_block_ = idx; }

  int out_image_block() const { return out_image_block_; }
  int out_text_block() const { return out_text_block_; }
  void set_out_image_block(int idx) { out_image_block_ = idx; }
  void set_out_text_block(int idx) { out_text_block_ = idx; }

 private:
  // Detected once, from the negotiated input tensor shapes.
  int image_block_ = -1;
  int text_block_ = -1;

  // Detected once, from the model's output tensor shapes.
  int out_image_block_ = -1;
  int out_text_block_ = -1;
};

// ---- MLVConverter preprocess callback -----------------------------------
//
// Fills the CLIP model's two input tensors in place:
//
//   - image tensor [1,224,224,3] FLOAT32: from the incoming NV12 frame.
//   - text tensor [1,kClipCaptionCount,77] INT32: kClipCaptionCount
//     captions built from kClipSubjects (two per subject - positive and
//     negative - except the last subject, which only gets a positive
//     caption), tokenized with the CLIP BPE tokenizer and written one row
//     per caption.
bool ClipPreprocess(ClipState& state, ClipTokenizer& tokenizer,
                    const MLVideoBlits& blits, MLFrame& output) {
  if (blits.entries.empty() || output.tensors.size() != 2) {
    std::cout << "clip preprocess failed: expected 2 output tensors, got "
              << output.tensors.size() << std::endl;
    return false;
  }

  if (state.image_block() < 0) {
    // Detect which input block is the [1,224,224,3] image tensor and
    // which is the [1,kClipCaptionCount,77] text tensor, by shape - the
    // DLC's own tensor enumeration order is not guaranteed.
    for (int i = 0; i < 2; ++i) {
      const size_t dims = output.tensors[i].dimensions.size();
      if (dims == 4) {
        state.set_image_block(i);
      } else if (dims == 3) {
        state.set_text_block(i);
      }
    }

    if (state.image_block() < 0 || state.text_block() < 0) {
      std::cout << "clip preprocess failed: could not identify image/text "
                   "tensor blocks by shape"
                << std::endl;
      return false;
    }
  }

  const MLVideoBlit& first_blit = blits.entries.front();
  const MLVideoImage& image = first_blit.image;
  if (image.planes.empty()) {
    std::cout << "clip preprocess failed: image has no planes" << std::endl;
    return false;
  }

  MLTensor& image_tensor = output.tensors[state.image_block()];
  if (!ConvertNv12ToClipTensor(image, image_tensor)) {
    return false;
  }

  MLTensor& text_tensor = output.tensors[state.text_block()];
  if (text_tensor.type != MLTensorType::Int32 ||
      text_tensor.size <
          static_cast<size_t>(kClipCaptionCount) * kClipContextLength *
              sizeof(int32_t)) {
    std::cout << "clip preprocess failed: text tensor contract mismatch"
              << " | type=" << static_cast<int>(text_tensor.type)
              << " | size=" << text_tensor.size << std::endl;
    return false;
  }

  int32_t* text_data = static_cast<int32_t*>(text_tensor.data);
  for (int idx = 0; idx < kClipCaptionCount; ++idx) {
    const std::string caption = BuildCaption(idx);
    const std::vector<int32_t> token_ids = tokenizer.Tokenize(caption);
    std::copy(token_ids.begin(), token_ids.end(),
             text_data + idx * kClipContextLength);
  }

  return true;
}

// Registration (inside pipeline construction, before PLAYING):
//
//   ClipTokenizer tokenizer(model_base_path + "/models/bpe_simple_vocab_16e6.txt");
//   ClipState state;
//   MLVConverter preprocessing("preprocessing");
//   preprocessing.set("engine", "none");
//   preprocessing.set_handler(
//       [&state, &tokenizer](const MLVideoBlits& blits, MLFrame& output) {
//         return ClipPreprocess(state, tokenizer, blits, output);
//       });
//
// `state` must outlive the pipeline — it is also read/written by the
// (excluded here) postprocess callback via its out_image_block()/
// out_text_block() accessors, which this preprocess-only extract does not
// use.
