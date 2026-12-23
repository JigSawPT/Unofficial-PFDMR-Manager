// Read-only Android display-0 preview. No input, settings, window or GPU hooks.
// screencap raw -> left eye -> sample /3 -> rotate CCW -> JPEG on the headset.
#define STB_IMAGE_WRITE_IMPLEMENTATION
#include "../third_party/stb_image_write.h"
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <time.h>
#include <unistd.h>

enum {
  SOURCE_W = 7104,
  SOURCE_H = 3840,
  EYE_W = 3552,
  SCALE = 3,
  VIEW_W = 1280,
  VIEW_H = 1184,
  MAX_JPEG = 16 * 1024 * 1024
};
static volatile sig_atomic_t stopping;
static void stop(int sig) {
  (void)sig;
  stopping = 1;
}
static uint64_t boottime(void) {
  struct timespec t;
  clock_gettime(CLOCK_BOOTTIME, &t);
  return (uint64_t)t.tv_sec * 1000000000ULL + t.tv_nsec;
}
typedef struct {
  unsigned char *data;
  size_t length, capacity;
  int failed;
} Buffer;
static void append(void *context, void *data, int count) {
  Buffer *b = context;
  if (count < 0 || b->failed || b->length + (size_t)count > MAX_JPEG) {
    b->failed = 1;
    return;
  }
  size_t size = b->length + (size_t)count;
  if (size > b->capacity) {
    size_t cap = b->capacity ? b->capacity : 65536;
    while (cap < size)
      cap *= 2;
    void *p = realloc(b->data, cap);
    if (!p) {
      b->failed = 1;
      return;
    }
    b->data = p;
    b->capacity = cap;
  }
  memcpy(b->data + b->length, data, (size_t)count);
  b->length = size;
}
static int read_full(FILE *f, void *data, size_t bytes) {
  return fread(data, 1, bytes, f) == bytes;
}
static int capture(unsigned char *view, unsigned char *row) {
  FILE *f = popen("/system/bin/screencap", "r");
  if (!f)
    return 0;
  uint32_t h[4];
  int ok = read_full(f, h, sizeof h);
  if (!ok || h[0] != SOURCE_W || h[1] != SOURCE_H || (h[2] != 1 && h[2] != 2)) {
    fprintf(stderr, "Unexpected screencap raster/format\n");
    pclose(f);
    return 0;
  }
  for (int y = 0; y < SOURCE_H; y++) {
    if (!read_full(f, row, SOURCE_W * 4)) {
      ok = 0;
      break;
    }
    if (y % SCALE)
      continue;
    for (int x = 0; x < EYE_W; x += SCALE) {
      size_t target =
          ((size_t)(VIEW_H - 1 - x / SCALE) * VIEW_W + y / SCALE) * 3;
      memcpy(view + target, row + x * 4, 3);
    }
  }
  if (pclose(f) != 0)
    ok = 0;
  return ok;
}
int main(int argc, char **argv) {
  int once = argc == 2 && !strcmp(argv[1], "--once");
  if (!once &&
      (argc != 3 || strcmp(argv[1], "--stream") || strlen(argv[2]) != 32 ||
       strspn(argv[2], "0123456789abcdef") != 32)) {
    fprintf(stderr, "--once or --stream TOKEN required\n");
    return 2;
  }
  signal(SIGINT, stop);
  signal(SIGTERM, stop);
  signal(SIGHUP, stop);
  unsigned char *view = malloc(VIEW_W * VIEW_H * 3),
                *row = malloc(SOURCE_W * 4);
  if (!view || !row) {
    free(view);
    free(row);
    return 3;
  }
  if (!once) {
    const char magic[8] = {'P', 'F', 'D', 'M', 'V', '0', '1', 0};
    uint32_t dimensions[2] = {VIEW_W, VIEW_H};
    uint32_t pid = (uint32_t)getpid();
    fwrite(magic, 1, 8, stdout);
    fwrite(dimensions, 4, 2, stdout);
    fwrite(&pid, 4, 1, stdout);
    fflush(stdout);
  }
  uint64_t began = boottime();
  unsigned frames = 0;
  int rc = 0;
  Buffer jpeg = {0};
  while (!stopping && boottime() - began < 1800ULL * 1000000000ULL) {
    uint64_t captured = boottime();
    if (!capture(view, row)) {
      rc = 4;
      break;
    }
    jpeg.length = 0;
    jpeg.failed = 0;
    if (!stbi_write_jpg_to_func(append, &jpeg, VIEW_W, VIEW_H, 3, view, 75) ||
        jpeg.failed) {
      rc = 5;
      break;
    }
    if (!once) {
      uint32_t length = (uint32_t)jpeg.length;
      fwrite(&length, 4, 1, stdout);
      fwrite(&captured, 8, 1, stdout);
    }
    if (fwrite(jpeg.data, 1, jpeg.length, stdout) != jpeg.length ||
        fflush(stdout)) {
      rc = 6;
      break;
    }
    frames++;
    if (once)
      break;
    usleep(50000);
  }
  fprintf(stderr, "PFDM_PREVIEW frames=%u elapsed_ms=%llu rc=%d\n", frames,
          (unsigned long long)((boottime() - began) / 1000000ULL), rc);
  free(jpeg.data);
  free(view);
  free(row);
  return rc;
}
