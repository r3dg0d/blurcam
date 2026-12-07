// Test-only Linux interposer: pause successful staged-file fsync before control
// returns to the CLI. Never install this fixture with BlurCam.
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <dlfcn.h>
#include <fcntl.h>
#include <time.h>
#include <unistd.h>

extern "C" int fsync(int fd) {
  using Sync = int (*)(int);
  const auto real_sync = reinterpret_cast<Sync>(dlsym(RTLD_NEXT, "fsync"));
  if (!real_sync) {
    errno = ENOSYS;
    return -1;
  }
  const int result = real_sync(fd);
  const auto *ready = std::getenv("BLURCAM_TEST_SYNC_READY");
  const auto *resume = std::getenv("BLURCAM_TEST_SYNC_RESUME");
  if (result || !ready || !resume)
    return result;
  char link[64], target[4096];
  std::snprintf(link, sizeof(link), "/proc/self/fd/%d", fd);
  const auto size = readlink(link, target, sizeof(target) - 1);
  if (size < 0)
    return result;
  target[size] = '\0';
  const auto *base = std::strrchr(target, '/');
  if (!base || std::strncmp(base + 1, ".blurcam-", 9) != 0)
    return result;
  const int marker = open(ready, O_WRONLY | O_CREAT | O_EXCL, 0600);
  if (marker < 0)
    return -1;
  close(marker);
  for (int retry = 0; retry < 5000; retry++) {
    if (access(resume, F_OK) == 0)
      return result;
    const timespec delay{0, 2'000'000};
    nanosleep(&delay, nullptr);
  }
  errno = ETIMEDOUT;
  return -1;
}
