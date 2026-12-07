// Test-only interposer for the real packaged CLI. No face image or model
// inference: a geometric rectangle, one fault, then geometric rectangles.
#include <opencv2/objdetect/face.hpp>

namespace {
class ScriptedDetector final : public cv::FaceDetectorYN {
  cv::Size size_;
  int calls_ = 0;

public:
  explicit ScriptedDetector(cv::Size size) : size_(size) {}
  void setInputSize(const cv::Size &size) override { size_ = size; }
  cv::Size getInputSize() override { return size_; }
  void setScoreThreshold(float) override {}
  float getScoreThreshold() override { return .75f; }
  void setNMSThreshold(float) override {}
  float getNMSThreshold() override { return .3f; }
  void setTopK(int) override {}
  int getTopK() override { return 5000; }
  int detect(cv::InputArray, cv::OutputArray faces) override {
    if (++calls_ == 3)
      CV_Error(cv::Error::StsError, "synthetic detector fault");
    cv::Mat row = cv::Mat::zeros(1, 15, CV_32F);
    auto *data = row.ptr<float>();
    data[0] = 20;
    data[1] = 20;
    data[2] = 60;
    data[3] = 60;
    data[14] = .99f;
    row.copyTo(faces);
    return 1;
  }
};
} // namespace

cv::Ptr<cv::FaceDetectorYN> cv::FaceDetectorYN::create(const cv::String &, const cv::String &,
    const cv::Size &size, float, float, int, int, int) {
  return cv::makePtr<ScriptedDetector>(size);
}
