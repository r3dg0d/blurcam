// Test-only demux boundary fixture: mark a midstream audio packet corrupt.
extern "C" {
#include <libavformat/avformat.h>
}
#include <dlfcn.h>

extern "C" int av_read_frame(AVFormatContext *context, AVPacket *packet) {
  using ReadFrame = int (*)(AVFormatContext *, AVPacket *);
  const auto real = reinterpret_cast<ReadFrame>(dlsym(RTLD_NEXT, "av_read_frame"));
  if (!real)
    return AVERROR_EXTERNAL;
  const int status = real(context, packet);
  static unsigned audio_packets = 0;
  if (status == 0 && packet->stream_index == 2 &&
      packet->stream_index < static_cast<int>(context->nb_streams) &&
      context->streams[packet->stream_index]->codecpar->codec_type == AVMEDIA_TYPE_AUDIO &&
      ++audio_packets == 4)
    packet->flags |= AV_PKT_FLAG_CORRUPT;
  return status;
}
