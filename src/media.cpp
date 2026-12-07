#include "blurcam/media.hpp"
#include "fixed_redaction.hpp"
#include "orientation.hpp"
extern "C" {
#include <libavcodec/avcodec.h>
#include <libavdevice/avdevice.h>
#include <libavutil/avutil.h>
#include <libavutil/opt.h>
#include <libswscale/swscale.h>
}
#include <cerrno>
#include <chrono>
#include <cstring>
#include <fcntl.h>
#include <iostream>
#include <map>
#include <mutex>
#include <sys/stat.h>
#include <unistd.h>
#include <unordered_set>
namespace blurcam {
volatile sig_atomic_t interrupted = 0;
static void check_export_cancelled() {
  if (interrupted)
    throw std::runtime_error("Interrupted; export cancelled");
}
static std::string error(int n) {
  char s[AV_ERROR_MAX_STRING_SIZE];
  av_strerror(n, s, sizeof(s));
  return s;
}
static void check(int n, const char *action) {
  if (n < 0)
    throw std::runtime_error(std::string(action) + ": " + error(n));
}
namespace {
// Some decoders (notably FFV1 CRC failures) conceal damage and emit a frame
// without any public error flag. Observe error-level messages only for codec
// contexts belonging to BlurCam readers, including their FFmpeg worker copies.
std::mutex decoder_log_mutex;
std::unordered_set<std::atomic_bool *> decoder_error_flags;
std::once_flag decoder_log_setup;

void watch_decoder_logs(void *object, int level, const char *message, va_list args) {
  if (object && level <= AV_LOG_ERROR &&
      *static_cast<const AVClass **>(object) == avcodec_get_class()) {
    auto *flag = static_cast<std::atomic_bool *>(static_cast<AVCodecContext *>(object)->opaque);
    std::lock_guard lock(decoder_log_mutex);
    if (decoder_error_flags.contains(flag))
      flag->store(true);
  }
  av_log_default_callback(object, level, message, args);
}
} // namespace

struct Reader::Impl {
  AVFormatContext *input = nullptr;
  AVCodecContext *decoder = nullptr;
  AVFrame *frame = av_frame_alloc();
  AVPacket *packet = av_packet_alloc();
  SwsContext *sws = nullptr;
  Turn turn = Turn::None;
  cv::Mat coded_image;
  int video = -1;
  bool draining = false;
  int64_t fallback = 0;
  std::atomic<int64_t> deadline{0};
  std::atomic_bool decoder_error{false};
  ~Impl() {
    sws_freeContext(sws);
    av_frame_free(&frame);
    av_packet_free(&packet);
    avcodec_free_context(&decoder);
    {
      std::lock_guard lock(decoder_log_mutex);
      decoder_error_flags.erase(&decoder_error);
    }
    avformat_close_input(&input);
  }
  static int interrupt(void *opaque) {
    auto *self = static_cast<Impl *>(opaque);
    auto now = std::chrono::duration_cast<std::chrono::milliseconds>(
                   std::chrono::steady_clock::now().time_since_epoch())
                   .count();
    return interrupted || (self->deadline.load() > 0 && now > self->deadline.load());
  }
  void timeout() {
    deadline = std::chrono::duration_cast<std::chrono::milliseconds>(
                   std::chrono::steady_clock::now().time_since_epoch())
                   .count() +
               3000;
  }
};
Reader::Reader(const std::string &path, const Config &c, bool camera)
    : impl_(std::make_unique<Impl>()) {
  auto &s = *impl_;
  s.input = avformat_alloc_context();
  if (!s.input || !s.frame || !s.packet)
    throw std::bad_alloc();
  s.input->interrupt_callback = {Impl::interrupt, &s};
  AVDictionary *options = nullptr;
  auto set_input_option = [&](const char *key, const char *value) {
    const int result = av_dict_set(&options, key, value, 0);
    if (result < 0) {
      av_dict_free(&options);
      check(result, "Set input option");
    }
  };
  set_input_option("protocol_whitelist", "file,pipe");
  const AVInputFormat *format = nullptr;
  if (camera) {
    avdevice_register_all();
    format = av_find_input_format("v4l2");
    std::string resolution = std::to_string(c.width) + "x" + std::to_string(c.height);
    set_input_option("video_size", resolution.c_str());
    set_input_option("framerate", std::to_string(c.fps).c_str());
    s.timeout();
  } else {
    // File mode and paced replay are single-container inputs, not playlists.
    // A protocol allowlist alone still permits an HLS manifest to read
    // additional local files, whose audio could otherwise be copied out.
    set_input_option("format_whitelist", "mov,matroska,webm");
    set_input_option("enable_drefs", "0");
    set_input_option("use_absolute_path", "0");
  }
  int r = avformat_open_input(&s.input, path == "-" ? "pipe:0" : path.c_str(), format, &options);
  av_dict_free(&options);
  check(r, camera ? "Open camera (check device permission)"
                  : "Open standalone MP4-family, MKV or WebM input");
  check(avformat_find_stream_info(s.input, nullptr), "Read stream metadata");
  s.video = av_find_best_stream(s.input, AVMEDIA_TYPE_VIDEO, -1, -1, nullptr, 0);
  check(s.video, "Find video stream");
  auto *params = s.input->streams[s.video]->codecpar;
  if (params->width <= 0 || params->height <= 0 ||
      int64_t(params->width) * params->height > 7680LL * 4320)
    throw std::runtime_error("Input resolution exceeds 7680x4320 pixel budget");
  if (av_dict_get(s.input->streams[s.video]->metadata, "rotate", nullptr, 0))
    throw std::runtime_error(
        "Rotation metadata not supported; normalize orientation with FFmpeg first");
#if LIBAVCODEC_VERSION_MAJOR >= 61
  for (int i = 0; i < params->nb_coded_side_data; i++)
    if (const auto &data = params->coded_side_data[i]; data.type == AV_PKT_DATA_DISPLAYMATRIX)
      s.turn = display_turn(data.data, data.size);
#else
  size_t matrix_size = 0;
  if (auto *matrix = av_stream_get_side_data(s.input->streams[s.video], AV_PKT_DATA_DISPLAYMATRIX,
                                             &matrix_size))
    s.turn = display_turn(matrix, matrix_size);
#endif
  const auto *dec = avcodec_find_decoder(params->codec_id);
  if (!dec)
    throw std::runtime_error("Video decoder unavailable");
  s.decoder = avcodec_alloc_context3(dec);
  if (!s.decoder)
    throw std::bad_alloc();
  check(avcodec_parameters_to_context(s.decoder, params), "Initialize decoder");
  s.decoder->thread_count = c.threads;
  s.decoder->max_pixels = 7680LL * 4320;
  // Prefer a stopped stream to a decoder concealing damaged pixels that may
  // invalidate tracking or look like successfully processed source footage.
  s.decoder->err_recognition |= AV_EF_CRCCHECK | AV_EF_EXPLODE;
  std::call_once(decoder_log_setup, [] { av_log_set_callback(watch_decoder_logs); });
  {
    std::lock_guard lock(decoder_log_mutex);
    decoder_error_flags.insert(&s.decoder_error);
  }
  s.decoder->opaque = &s.decoder_error;
  check(avcodec_open2(s.decoder, dec, nullptr), "Open decoder");
  s.deadline = 0;
}
Reader::~Reader() = default;
AVFormatContext *Reader::format() const { return impl_->input; }
int Reader::video_index() const { return impl_->video; }
AVRational Reader::fps() const {
  auto r = av_guess_frame_rate(impl_->input, impl_->input->streams[impl_->video], nullptr);
  return r.num && r.den ? r : AVRational{30, 1};
}
AVRational Reader::timebase() const { return impl_->input->streams[impl_->video]->time_base; }
cv::Size Reader::size() const {
  auto &s = *impl_;
  return swaps_axes(s.turn) ? cv::Size(s.decoder->height, s.decoder->width)
                            : cv::Size(s.decoder->width, s.decoder->height);
}
AVRational Reader::sample_aspect_ratio() const {
  auto &s = *impl_;
  auto ratio = av_guess_sample_aspect_ratio(s.input, s.input->streams[s.video], nullptr);
  return swaps_axes(s.turn) && ratio.num > 0 && ratio.den > 0 ? av_inv_q(ratio) : ratio;
}
bool Reader::next(VideoFrame &out, const std::function<void(const AVPacket *)> &audio) {
  auto &s = *impl_;
  while (!interrupted) {
    int r = avcodec_receive_frame(s.decoder, s.frame);
    if (s.decoder_error.load())
      throw std::runtime_error("Decode video: decoder reported an error");
    if (r == 0) {
      auto *f = s.frame;
      if ((f->flags & AV_FRAME_FLAG_CORRUPT) || f->decode_error_flags)
        throw std::runtime_error("Decode video: corrupt or concealed frame");
      if (const auto *matrix = av_frame_get_side_data(f, AV_FRAME_DATA_DISPLAYMATRIX))
        check_display_turn(s.turn, matrix->data, matrix->size);
      if (f->width <= 0 || f->height <= 0 || int64_t(f->width) * f->height > 7680LL * 4320)
        throw std::runtime_error("Decoded frame exceeds pixel budget");
      s.sws = sws_getCachedContext(s.sws, f->width, f->height, AVPixelFormat(f->format), f->width,
                                   f->height, AV_PIX_FMT_BGR24, SWS_BILINEAR, nullptr, nullptr,
                                   nullptr);
      if (!s.sws)
        throw std::runtime_error("Cannot allocate color conversion");
      auto &coded = s.turn == Turn::None ? out.image : s.coded_image;
      coded.create(f->height, f->width, CV_8UC3);
      uint8_t *data[4] = {coded.data, nullptr, nullptr, nullptr};
      int stride[4] = {int(coded.step), 0, 0, 0};
      check(sws_scale(s.sws, f->data, f->linesize, 0, f->height, data, stride), "Convert frame");
      rotate_display(coded, out.image, s.turn);
      out.pts = f->best_effort_timestamp == AV_NOPTS_VALUE ? s.fallback : f->best_effort_timestamp;
      out.duration = f->duration > 0 ? f->duration : av_rescale_q(1, av_inv_q(fps()), timebase());
      s.fallback = out.pts + out.duration;
      av_frame_unref(f);
      return true;
    }
    if (r == AVERROR_EOF)
      return false;
    if (r != AVERROR(EAGAIN))
      check(r, "Decode video");
    if (s.draining)
      throw std::runtime_error("Decoder failed to drain");
    while (true) {
      av_packet_unref(s.packet);
      s.timeout();
      r = av_read_frame(s.input, s.packet);
      s.deadline = 0;
      if (r == AVERROR_EOF) {
        if (s.input->pb && s.input->pb->error != AVERROR_EOF)
          check(s.input->pb->error, "Read input");
        check(avcodec_send_packet(s.decoder, nullptr), "Drain decoder");
        s.draining = true;
        break;
      }
      check(r, "Read input (camera disconnected or stalled)");
      if (s.packet->stream_index == s.video) {
        if (s.packet->flags & AV_PKT_FLAG_CORRUPT)
          throw std::runtime_error("Read input: corrupt video packet");
        size_t matrix_size = 0;
        const auto *matrix =
            av_packet_get_side_data(s.packet, AV_PKT_DATA_DISPLAYMATRIX, &matrix_size);
        check_display_turn(s.turn, matrix, matrix_size);
        check(avcodec_send_packet(s.decoder, s.packet), "Submit compressed frame");
        break;
      }
      if (audio)
        audio(s.packet);
    }
  }
  return false;
}
struct Writer::Impl {
  AVFormatContext *output = nullptr;
  AVCodecContext *encoder = nullptr;
  AVFrame *frame = av_frame_alloc();
  AVPacket *packet = av_packet_alloc();
  SwsContext *sws = nullptr;
  AVIOContext *io = nullptr;
  Reader *reader = nullptr;
  std::map<int, int> mapping;
  std::map<int64_t, int64_t> durations;
  std::string name;
  std::filesystem::path destination, output_parent, temp;
  int fd = -1, parent_fd = -1;
  bool finished = false, overwrite = false, stdout_output = false;
  int64_t last_pts = AV_NOPTS_VALUE;
  ~Impl() {
    sws_freeContext(sws);
    av_frame_free(&frame);
    av_packet_free(&packet);
    avcodec_free_context(&encoder);
    if (io) {
      av_freep(&io->buffer);
      avio_context_free(&io);
    }
    if (output) {
      output->pb = nullptr;
      avformat_free_context(output);
    }
    remove_owned_stage();
    if (fd >= 0)
      close(fd);
    if (parent_fd >= 0)
      close(parent_fd);
  }
  static bool same_inode(const struct stat &a, const struct stat &b) {
    return a.st_dev == b.st_dev && a.st_ino == b.st_ino;
  }
  bool staged_name_is_ours() const {
    struct stat opened{}, named{};
    return !temp.empty() && fd >= 0 && parent_fd >= 0 && fstat(fd, &opened) == 0 &&
           fstatat(parent_fd, temp.c_str(), &named, AT_SYMLINK_NOFOLLOW) == 0 &&
           S_ISREG(named.st_mode) && same_inode(opened, named);
  }
  bool output_directory_unchanged() const {
    struct stat opened{}, named{};
    return fstat(parent_fd, &opened) == 0 && stat(output_parent.c_str(), &named) == 0 &&
           same_inode(opened, named);
  }
  void remove_owned_stage() {
    if (staged_name_is_ours())
      unlinkat(parent_fd, temp.c_str(), 0);
  }
#if LIBAVFORMAT_VERSION_MAJOR >= 61
  static int write_packet(void *o, const uint8_t *data, int n){
#else
  static int write_packet(void *o, uint8_t *data, int n) {
#endif
      auto &self = *static_cast<Impl *>(o);
  int done = 0;
  while (done < n) {
    auto r = write(self.fd, data + done, size_t(n - done));
    if (r < 0 && errno == EINTR && !interrupted)
      continue;
    if (r <= 0)
      return AVERROR(errno ? errno : EIO);
    done += int(r);
  }
  return done;
} static int64_t seek(void *o, int64_t offset, int whence) {
  auto &self = *static_cast<Impl *>(o);
  if (whence == AVSEEK_SIZE) {
    auto cur = lseek(self.fd, 0, SEEK_CUR);
    auto end = lseek(self.fd, 0, SEEK_END);
    lseek(self.fd, cur, SEEK_SET);
    return end;
  }
  auto r = lseek(self.fd, offset, whence & ~AVSEEK_FORCE);
  return r < 0 ? AVERROR(errno) : r;
}
void drain() {
  while (true) {
    int r = avcodec_receive_packet(encoder, packet);
    if (r == AVERROR(EAGAIN) || r == AVERROR_EOF)
      break;
    check(r, "Encode video");
    if (auto it = durations.find(packet->pts); it != durations.end()) {
      packet->duration = it->second;
      durations.erase(it);
    }
    av_packet_rescale_ts(packet, encoder->time_base, output->streams[0]->time_base);
    packet->stream_index = 0;
    check(av_interleaved_write_frame(output, packet), "Mux encoded video");
    av_packet_unref(packet);
  }
}
}; // namespace blurcam
Writer::Writer(const std::string &path, Reader &reader, const Config &c)
    : impl_(std::make_unique<Impl>()) {
  auto &s = *impl_;
  s.reader = &reader;
  s.overwrite = c.overwrite;
  s.stdout_output = path == "-";
  s.destination = path;
  if (!s.stdout_output && !c.overwrite && std::filesystem::exists(path))
    throw std::runtime_error("Output exists; use --overwrite explicitly");
  check(avformat_alloc_output_context2(&s.output, nullptr, s.stdout_output ? "matroska" : nullptr,
                                       s.stdout_output ? nullptr : path.c_str()),
        "Choose output container");
  if (!s.output)
    throw std::runtime_error("Unknown output extension (use .mp4, .mkv, .webm)");
  std::string name = c.codec;
  if (name == "auto")
    name = std::string(s.output->oformat->name) == "webm" ? "vp9" : "h264";
  std::map<std::string, std::string> codecs{
      {"h264", "libx264"}, {"h265", "libx265"}, {"vp9", "libvpx-vp9"}, {"av1", "libaom-av1"}};
  s.name = codecs.contains(name) ? codecs[name] : name;
  const auto *enc = avcodec_find_encoder_by_name(s.name.c_str());
  if (!enc)
    throw std::runtime_error("Encoder not built into FFmpeg: " + s.name);
  if (!avformat_query_codec(s.output->oformat, enc->id, FF_COMPLIANCE_NORMAL))
    throw std::runtime_error("Codec is incompatible with output container");
  s.encoder = avcodec_alloc_context3(enc);
  if (!s.encoder || !s.frame || !s.packet)
    throw std::bad_alloc();
  auto size = reader.size();
  s.encoder->width = size.width;
  s.encoder->height = size.height;
  s.encoder->pix_fmt = AV_PIX_FMT_YUV420P;
  if ((size.width % 2 || size.height % 2) && name != "ffv1")
    throw std::runtime_error(
        "4:2:0 encoding requires even dimensions; use --codec ffv1 with MKV for odd sizes");
  if (name == "ffv1")
    s.encoder->pix_fmt = AV_PIX_FMT_YUV444P;
  s.encoder->time_base = reader.timebase();
  s.encoder->framerate = reader.fps();
  s.encoder->sample_aspect_ratio = reader.sample_aspect_ratio();
  s.encoder->thread_count = c.threads;
  s.encoder->gop_size = 60;
  s.encoder->max_b_frames = 0;
  if (s.output->oformat->flags & AVFMT_GLOBALHEADER)
    s.encoder->flags |= AV_CODEC_FLAG_GLOBAL_HEADER;
  AVDictionary *options = nullptr;
  av_dict_set(&options, "crf", "18", 0);
  if (name == "h264" || name == "h265")
    av_dict_set(&options, "preset", "fast", 0);
  if (name == "vp9") {
    av_dict_set(&options, "deadline", "good", 0);
    av_dict_set(&options, "cpu-used", "4", 0);
    s.encoder->bit_rate = 0;
  }
  if (name.find("nvenc") != std::string::npos) {
    av_dict_set(&options, "preset", "p4", 0);
    av_dict_set(&options, "cq", "19", 0);
  }
  int r = avcodec_open2(s.encoder, enc, &options);
  av_dict_free(&options);
  check(r, "Open encoder (NVENC requires a working NVIDIA driver)");
  auto *video = avformat_new_stream(s.output, nullptr);
  if (!video)
    throw std::bad_alloc();
  check(avcodec_parameters_from_context(video->codecpar, s.encoder), "Create video stream");
  video->sample_aspect_ratio = s.encoder->sample_aspect_ratio;
  video->time_base = s.encoder->time_base;
  video->avg_frame_rate = reader.fps();
  for (unsigned i = 0; c.audio == "copy" && i < reader.format()->nb_streams; i++) {
    auto *in = reader.format()->streams[i];
    if (in->codecpar->codec_type != AVMEDIA_TYPE_AUDIO)
      continue;
    if (!avformat_query_codec(s.output->oformat, in->codecpar->codec_id, FF_COMPLIANCE_NORMAL))
      throw std::runtime_error("Audio codec cannot be copied into selected container. Choose MKV, "
                               "transcode audio first, or request --audio drop");
    auto *audio = avformat_new_stream(s.output, nullptr);
    if (!audio)
      throw std::bad_alloc();
    check(avcodec_parameters_copy(audio->codecpar, in->codecpar), "Copy audio parameters");
    audio->codecpar->codec_tag = 0;
    audio->time_base = in->time_base;
    if (c.metadata == "copy")
      check(av_dict_copy(&audio->metadata, in->metadata, 0), "Copy source audio stream tags");
    s.mapping[int(i)] = audio->index;
  }
  if (c.metadata == "copy") {
    check(av_dict_copy(&s.output->metadata, reader.format()->metadata, 0),
          "Copy source container tags");
    check(av_dict_set(&s.output->metadata, "rotate", nullptr, 0), "Drop baked orientation tag");
  }
  if (s.stdout_output) {
    s.fd = dup(STDOUT_FILENO);
  } else {
    s.output_parent = s.destination.parent_path();
    if (s.output_parent.empty())
      s.output_parent = ".";
    s.parent_fd = open(s.output_parent.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (s.parent_fd < 0)
      throw std::runtime_error("Cannot open output directory");
    // mkstemp has no dirfd form. On Linux this path stays pinned to the
    // opened directory, even when its original pathname is moved.
    std::string pattern = "/proc/self/fd/" + std::to_string(s.parent_fd) + "/.blurcam-XXXXXX";
    std::vector<char> p(pattern.begin(), pattern.end());
    p.push_back(0);
    s.fd = mkostemp(p.data(), O_CLOEXEC);
    if (s.fd >= 0)
      s.temp = std::filesystem::path(p.data()).filename();
  }
  if (s.fd < 0)
    throw std::runtime_error("Cannot create output: " + std::string(std::strerror(errno)));
  auto *buffer = static_cast<unsigned char *>(av_malloc(65536));
  if (!buffer)
    throw std::bad_alloc();
  s.io = avio_alloc_context(buffer, 65536, 1, &s, nullptr, Impl::write_packet,
                            s.stdout_output ? nullptr : Impl::seek);
  if (!s.io) {
    av_free(buffer);
    throw std::bad_alloc();
  }
  s.output->pb = s.io;
  s.output->flags |= AVFMT_FLAG_CUSTOM_IO;
  check(avformat_write_header(s.output, nullptr), "Write container header");
  s.frame->format = s.encoder->pix_fmt;
  s.frame->width = size.width;
  s.frame->height = size.height;
  s.frame->sample_aspect_ratio = video->sample_aspect_ratio;
  check(av_frame_get_buffer(s.frame, 32), "Allocate encoder frame");
  s.sws = sws_getContext(size.width, size.height, AV_PIX_FMT_BGR24, size.width, size.height,
                         s.encoder->pix_fmt, SWS_BILINEAR, nullptr, nullptr, nullptr);
  if (!s.sws)
    throw std::bad_alloc();
}
Writer::~Writer() = default;
const std::string &Writer::codec() const { return impl_->name; }
void Writer::video(const VideoFrame &f) {
  auto &s = *impl_;
  if (f.image.size() != cv::Size(s.encoder->width, s.encoder->height))
    throw std::runtime_error("Midstream resolution change; output cancelled safely");
  if (s.last_pts != AV_NOPTS_VALUE && f.pts <= s.last_pts)
    throw std::runtime_error("Non-monotonic video timestamps; refusing to desynchronize output");
  s.last_pts = f.pts;
  check(av_frame_make_writable(s.frame), "Reuse encoder buffer");
  const uint8_t *data[4] = {f.image.data, nullptr, nullptr, nullptr};
  int stride[4] = {int(f.image.step), 0, 0, 0};
  check(sws_scale(s.sws, data, stride, 0, f.image.rows, s.frame->data, s.frame->linesize),
        "Convert encoder colors");
  s.frame->pts = f.pts;
  s.frame->duration = f.duration;
  s.durations[f.pts] = f.duration;
  check(avcodec_send_frame(s.encoder, s.frame), "Submit encoder frame");
  s.drain();
}
size_t Writer::audio_streams() const { return impl_->mapping.size(); }
void Writer::audio(const AVPacket *packet) {
  auto &s = *impl_;
  auto it = s.mapping.find(packet->stream_index);
  if (it == s.mapping.end())
    return;
  // The muxer can accept a corrupt packet without preserving the demuxer's
  // warning flag. Only copy audio when the input has not reported damage.
  if (packet->flags & AV_PKT_FLAG_CORRUPT)
    throw std::runtime_error(
        "Read input: corrupt audio packet; export cancelled (use --audio drop to omit audio)");
  auto *p = av_packet_clone(packet);
  if (!p)
    throw std::bad_alloc();
  auto in = s.reader->format()->streams[packet->stream_index]->time_base;
  auto out = s.output->streams[it->second]->time_base;
  av_packet_rescale_ts(p, in, out);
  p->stream_index = it->second;
  p->pos = -1;
  int r = av_interleaved_write_frame(s.output, p);
  av_packet_free(&p);
  check(r, "Copy audio packet");
}
void Writer::finish() {
  auto &s = *impl_;
  check_export_cancelled();
  check(avcodec_send_frame(s.encoder, nullptr), "Flush encoder");
  s.drain();
  check_export_cancelled();
  check(av_write_trailer(s.output), "Finalize output");
  avio_flush(s.io);
  check_export_cancelled();
  check(s.io->error, "Flush output");
  if (!s.stdout_output) {
    const int sync_result = fsync(s.fd);
    // Finalization may take time after the last input frame. Check again
    // immediately before publication; unwinding removes only the staged file.
    check_export_cancelled();
    if (sync_result != 0)
      throw std::runtime_error("Cannot sync output");
    if (!s.output_directory_unchanged())
      throw std::runtime_error("output directory changed; export cancelled");
    if (!s.staged_name_is_ours())
      throw std::runtime_error("output staging file changed; export cancelled");
    check_export_cancelled();
    const auto name = s.destination.filename();
    if (s.overwrite) {
      if (renameat(s.parent_fd, s.temp.c_str(), s.parent_fd, name.c_str()) != 0)
        throw std::runtime_error("Cannot commit output");
      s.temp.clear();
    } else {
      // Link the original synchronized file descriptor, not a pathname
      // that could identify a different inode at the instant of publication.
      const std::string source = "/proc/self/fd/" + std::to_string(s.fd);
      if (linkat(AT_FDCWD, source.c_str(), s.parent_fd, name.c_str(), AT_SYMLINK_FOLLOW) != 0)
        throw std::runtime_error("Output appeared during processing; refusing overwrite");
      s.remove_owned_stage();
    }
  }
  s.finished = true;
}
void process_file(const std::string &input, const std::string &output, const Config &c,
                  bool privacy_audit, std::unique_ptr<Detector> detector) {
  if (!c.redaction_regions.empty() && output == "-")
    throw std::runtime_error("--redact-region requires a file output for atomic failure");
  if (privacy_audit && output == "-")
    throw std::runtime_error(
        "--privacy-audit requires file output; stdout carries the JSON report");
  if (input != "-" && output != "-" && std::filesystem::exists(output) &&
      std::filesystem::equivalent(input, output))
    throw std::runtime_error("Input and output must be different files");
  Pipeline pipeline(c, std::move(detector));
  Reader reader(input, c);
  Writer writer(output, reader, c);
  if (c.verbose)
    std::cerr << "Detector: YuNet / " << pipeline.backend()
              << "; decode: CPU; effects: CPU; encoder: " << writer.codec() << '\n';
  VideoFrame f;
  uint64_t frames = 0, uncertain = 0, full = 0, regional = 0;
  auto start = std::chrono::steady_clock::now();
  while (reader.next(f, [&](auto *p) { writer.audio(p); })) {
    const auto metrics = pipeline.process(f.image);
    // Apply after all tracking/debug rendering so nothing restores pixels here.
    apply_fixed_redactions(f.image, c.redaction_regions);
    check_export_cancelled();
    writer.video(f);
    frames++;
    if (privacy_audit) {
      uncertain += metrics.unsafe;
      full += metrics.safety_coverage == SafetyCoverage::FullFrame;
      regional += metrics.safety_coverage == SafetyCoverage::Region;
    }
  }
  check_export_cancelled();
  if (frames == 0)
    throw std::runtime_error("No decodable frames; output cancelled");
  writer.finish();
  if (privacy_audit) {
    std::cout << "{\"schema_version\":3,\"frames_processed\":" << frames
              << ",\"tracking_uncertain_frames\":" << uncertain
              << ",\"failsafe_enabled\":" << (c.privacy_failsafe ? "true" : "false")
              << ",\"failsafe_frames\":" << full + regional
              << ",\"full_frame_censor_frames\":" << full
              << ",\"regional_censor_frames\":" << regional
              << ",\"debug_overlay_enabled\":" << (c.debug ? "true" : "false")
              << ",\"audio_policy\":\"" << c.audio << '"' << ",\"metadata_policy\":\"" << c.metadata
              << '"' << ",\"output_audio_streams\":" << writer.audio_streams()
              << ",\"disclaimer\":\"Counts describe pipeline decisions, not verified anonymity. "
                 "Faces can be missed; copied audio is not anonymized.\"}\n"
              << std::flush;
    if (!std::cout)
      throw std::runtime_error(
          "Video export completed, but the privacy audit could not be written");
  }
  if (!c.quiet) {
    double seconds =
        std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
    std::cerr << "Processed " << frames << " frames, " << frames / seconds << " fps\n";
  }
}
} // namespace blurcam
