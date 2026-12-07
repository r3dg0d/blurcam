#pragma once

#include <array>
#include <cstdint>
#include <cstring>
#include <opencv2/core.hpp>
#include <stdexcept>

namespace blurcam {

enum class Turn { None, CounterClockwise, Half, Clockwise };

inline Turn display_turn(const uint8_t *data, size_t size) {
  constexpr int32_t unit = 1 << 16;
  constexpr int32_t homogeneous_unit = 1 << 30;
  using Matrix = std::array<int32_t, 9>;
  // FFmpeg supplies native-endian fixed-point matrices. Match all nine
  // components so reflection, perspective, scaling and translation fail.
  constexpr std::array<std::pair<Matrix, Turn>, 4> turns{{
      {{unit, 0, 0, 0, unit, 0, 0, 0, homogeneous_unit}, Turn::None},
      {{0, -unit, 0, unit, 0, 0, 0, 0, homogeneous_unit}, Turn::CounterClockwise},
      {{-unit, 0, 0, 0, -unit, 0, 0, 0, homogeneous_unit}, Turn::Half},
      {{0, unit, 0, -unit, 0, 0, 0, 0, homogeneous_unit}, Turn::Clockwise},
  }};
  if (data && size == sizeof(Matrix)) {
    Matrix matrix;
    std::memcpy(matrix.data(), data, sizeof(matrix));
    for (const auto &[expected, turn] : turns)
      if (matrix == expected)
        return turn;
  }
  throw std::runtime_error("unsupported display matrix; normalize orientation to pixels first");
}

inline bool swaps_axes(Turn turn) { return turn == Turn::Clockwise || turn == Turn::CounterClockwise; }

inline void check_display_turn(Turn expected, const uint8_t *data, size_t size) {
  if (data && display_turn(data, size) != expected)
    throw std::runtime_error("Video orientation changed after stream setup; output cancelled");
}

inline void rotate_display(const cv::Mat &coded, cv::Mat &display, Turn turn) {
  switch (turn) {
  case Turn::None: break;
  case Turn::CounterClockwise: cv::rotate(coded, display, cv::ROTATE_90_COUNTERCLOCKWISE); break;
  case Turn::Half: cv::rotate(coded, display, cv::ROTATE_180); break;
  case Turn::Clockwise: cv::rotate(coded, display, cv::ROTATE_90_CLOCKWISE); break;
  }
}

} // namespace blurcam
