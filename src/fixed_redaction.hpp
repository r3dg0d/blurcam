#pragma once

#include "blurcam/config.hpp"
#include <opencv2/core.hpp>
#include <stdexcept>

namespace blurcam {

inline void apply_fixed_redactions(cv::Mat &image, const std::vector<RedactionRegion> &regions) {
  // Validate the complete mask set before changing any pixels. Coordinates
  // describe the upright frame, and a misconfigured mask must never clip.
  for (const auto &region : regions) {
    if (region.x < 0 || region.y < 0 || region.width <= 0 || region.height <= 0 ||
        region.x > image.cols - region.width || region.y > image.rows - region.height)
      throw std::runtime_error("--redact-region is outside decoded frame bounds; output cancelled");
  }
  for (const auto &region : regions)
    image(cv::Rect(region.x, region.y, region.width, region.height)).setTo(cv::Scalar::all(0));
}

} // namespace blurcam
