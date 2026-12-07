#include "blurcam/media.hpp"
#include <cstdio>
#include <iostream>

namespace {
class FixtureDetector final : public blurcam::Detector {
public:
  std::vector<blurcam::Face> detect(const cv::Mat &) override { return {}; }
  std::string backend() const override { return "test"; }
};
}

int main(int argc, char **argv) {
  if (argc < 3)
    return 2;
  blurcam::Config config;
  config.codec = "ffv1";
  config.audio = "drop";
  config.privacy_failsafe = false;
  config.quiet = true;
  for (int i = 3; i < argc; ++i) {
    const std::string option = argv[i];
    if (option == "--overwrite") {
      config.overwrite = true;
    } else if (option == "--metadata" && i + 1 < argc) {
      config.metadata = argv[++i];
    } else if (option == "--redact-region" && i + 1 < argc) {
      blurcam::RedactionRegion region;
      if (std::sscanf(argv[++i], "%d,%d,%d,%d", &region.x, &region.y, &region.width, &region.height) != 4)
        return 2;
      config.redaction_regions.push_back(region);
    } else {
      return 2;
    }
  }
  try {
    blurcam::process_file(argv[1], argv[2], config, false, std::make_unique<FixtureDetector>());
  } catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
  }
}
