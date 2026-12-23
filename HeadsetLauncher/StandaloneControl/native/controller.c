/* For firmware D3_4.7.0.190. Uses the vendor's shared ring API,
   in our own shell process. Does not attach to or modify another process. */
#include <dlfcn.h>
#include "controller_state.h"
#include "ring_repair.h"
#include <math.h>
#include <poll.h>
#include <signal.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
static volatile sig_atomic_t stopping;
static void stop(int s) {
  (void)s;
  stopping = 1;
}
typedef struct {
  float q[4], p[3], angular[3], linear[3], aa[3], la[3];
  uint32_t pad;
  uint64_t time;
  uint32_t flags, pad2;
} Pose;
typedef struct {
  Pose pose;
  unsigned char extra[184];
} Relative;
_Static_assert(sizeof(Pose) == 96, "pose ABI");
_Static_assert(sizeof(Relative) == 280, "relative ABI");
_Static_assert(offsetof(Pose, time) == 80, "timestamp ABI");
_Static_assert(offsetof(Pose, flags) == 88, "tracking flags ABI");
static void mul(const float *a, const float *b, float *q) {
  q[0] = a[3] * b[0] + a[0] * b[3] + a[1] * b[2] - a[2] * b[1];
  q[1] = a[3] * b[1] - a[0] * b[2] + a[1] * b[3] + a[2] * b[0];
  q[2] = a[3] * b[2] + a[0] * b[1] - a[1] * b[0] + a[2] * b[3];
  q[3] = a[3] * b[3] - a[0] * b[0] - a[1] * b[1] - a[2] * b[2];
}
static int unit(float *q) {
  float n = 0;
  for (int k = 0; k < 4; k++)
    n += q[k] * q[k];
  if (!isfinite(n) || n < 1e-12f)
    return 0;
  n = sqrtf(n);
  for (int k = 0; k < 4; k++)
    q[k] /= n;
  return 1;
}
typedef struct {
  float yaw, pitch, trigger, sx, sy, x, y, z;
  unsigned buttons;
} Input;
static int valid(Input *i) {
  float v[] = {i->yaw, i->pitch, i->trigger, i->sx, i->sy, i->x, i->y, i->z};
  for (unsigned n = 0; n < sizeof(v) / sizeof(v[0]); n++)
    if (!isfinite(v[n]))
      return 0;
  return fabsf(i->yaw) <= 180 && fabsf(i->pitch) <= 180 && i->trigger >= 0 &&
         i->trigger <= 1 && fabsf(i->sx) <= 1 && fabsf(i->sy) <= 1 &&
         fabsf(i->x) <= 2 && fabsf(i->y) <= 2 && fabsf(i->z) <= 2 &&
         i->buttons <= 4095;
}
int main(int argc, char **argv) {
  setbuf(stdout, NULL);
  signal(SIGPIPE, SIG_IGN);
  if (argc == 2 && !strcmp(argv[1], "--clock")) {
    struct timespec m, b;
    clock_gettime(CLOCK_MONOTONIC, &m);
    clock_gettime(CLOCK_BOOTTIME, &b);
    printf("CLOCK %llu %llu\n",
           (unsigned long long)m.tv_sec * 1000000000ULL + m.tv_nsec,
           (unsigned long long)b.tv_sec * 1000000000ULL + b.tv_nsec);
    return 0;
  }
  void *lib = dlopen("/system/lib64/libtrackingclient.so", RTLD_NOW);
  if (!lib) {
    fprintf(stderr, "%s\n", dlerror());
    return 2;
  }
  if (argc == 3 && !strcmp(argv[1], "--hands")) {
    if (strcmp(argv[2], "0") && strcmp(argv[2], "1"))
      return 2;
    int (*hands)(int, int) = dlsym(lib, "_Z21SetHandTrackingEnablebb");
    if (!hands)
      return 3;
    int rc = hands(atoi(argv[2]), 0);
    printf("HANDS rc=%d\n", rc);
    return rc ? 4 : 0;
  }
  int dual = 0;
  unsigned duration = 1800;
  for (int arg = 1; arg < argc; arg++) {
    if (!strcmp(argv[arg], "--dual"))
      dual = 1;
    else if (!strcmp(argv[arg], "--seconds") && arg + 1 < argc) {
      char *end;
      long n = strtol(argv[++arg], &end, 10);
      if (*end || n < 0 || n > 2400 || (n > 0 && n < 10))
        return 2;
      duration = (unsigned)n;
    } else
      return 2;
  }
  int (*conn)(void *) =
      dlsym(lib, "_Z26GetControllerConnectedInfoP26ControllerConnectedInfoTA_");
  int (*state)(int, void *) = dlsym(
      lib, "_Z18GetControllerState17ControllerNodeTA_P18ControllerStateTA_");
  void *ring = dlsym(lib, "_ZZN12TrackingRing4instEvE9sInstance");
  int (*gethead)(void *, void *) =
      dlsym(lib, "_ZN12TrackingRing11getHeadPoseEP20PoseStateRelativeTA_");
  int (*getpose)(void *, int, void *) =
      dlsym(lib, "_ZN12TrackingRing17getControllerPoseE17ControllerNodeTA_"
                 "P20PoseStateRelativeTA_");
  void (*saveconn)(void *, const void *) =
      dlsym(lib, "_ZN12TrackingRing27saveControllerConnectedInfoEPK26Controller"
                 "ConnectedInfoTA_");
  void (*savestate)(void *, int, const void *) =
      dlsym(lib, "_ZN12TrackingRing19saveControllerStateE17ControllerNodeTA_"
                 "PK18ControllerStateTA_");
  void (*savepose)(void *, int, const void *) =
      dlsym(lib, "_ZN12TrackingRing18saveControllerPoseE17ControllerNodeTA_"
                 "PK20PoseStateRelativeTA_");
  int (*active)(int, int) = dlsym(
      lib,
      "_ZN7android3yvr4misc25setControllerButtonActiveE17ControllerNodeTA_b");
  int (*getactive)(void) =
      dlsym(lib, "_ZN7android3yvr4misc29isRightControllerButtonActiveEv");
  if (!conn || !state || !ring || !gethead || !getpose || !saveconn ||
      !savestate || !savepose || !active || !getactive)
    return 3;
  for (int side = 0; side < 2; side++)
    if (pfdm_repair_pose_slot(ring, side) == 1)
      printf("RING_REPAIRED side=%d at start\n", side);
  uint8_t original_conn[8] = {0}, original_state[24] = {0},
          left_state[24] = {0};
  Relative left_pose = {0};
  Relative original_pose = {0};
  int connected_rc = conn(original_conn);
  int state_rc = state(1, original_state);
  if (connected_rc != 0 || state_rc != 0) {
    printf("RIGHT_BASELINE connected=%d state=%d\n", connected_rc, state_rc);
    return 4;
  }
  if (original_conn[0] || original_conn[1]) {
    // Controllers resting on their charger stay connected and commit only
    // untracked samples. Only a tracked, moving controller owns the ring.
    Relative first[2] = {0}, second[2] = {0};
    int first_rc[2], moving = 0;
    for (int side = 0; side < 2; side++)
      first_rc[side] = getpose(ring, side, &first[side]);
    usleep(400000);
    for (int side = 0; side < 2; side++) {
      int rc = getpose(ring, side, &second[side]);
      if (original_conn[side] &&
          (rc != first_rc[side] ||
           (!rc && (second[side].pose.flags & 3) == 3 &&
            memcmp(&first[side], &second[side], sizeof first[side]))))
        moving = 1;
    }
    if (moving) {
      puts("REFUSED physical controllers connected");
      return 5;
    }
    printf("BASELINE physical_connected=%d:%d idle=1\n", original_conn[0],
           original_conn[1]);
  }
  for (int side = 0; side < 2; side++)
    pfdm_repair_pose_slot(ring, side);
  int right_pose_rc = getpose(ring, 1, &original_pose);
  if (right_pose_rc != 0 && right_pose_rc != -1) {
    printf("RIGHT_BASELINE pose=%d\n", right_pose_rc);
    return 4;
  }
  if (right_pose_rc == -1) {
    // After a reboot neither physical controller may have a ring sample.
    // Like the left hand below, restore the disconnected baseline as an
    // untracked identity pose; do not require a physical controller first.
    memset(&original_pose, 0, sizeof original_pose);
    original_pose.pose.q[3] = 1;
    puts("BASELINE right_pose=absent restore=untracked_identity connected=0");
  }
  int (*leftactive)(void) =
      dlsym(lib, "_ZN7android3yvr4misc28isLeftControllerButtonActiveEv");
  int left_active = 0, left_type = 0;
  if (dual) {
    int sr = state(0, left_state), pr = getpose(ring, 0, &left_pose);
    if (!leftactive || sr || (pr != 0 && pr != -1)) {
      printf("LEFT_BASELINE active_symbol=%d state=%d pose=%d\n",
             leftactive != NULL, sr, pr);
      return 4;
    }
    if (pr == -1) {
      // A never-tracked, disconnected left controller has no ring sample.
      // Its inactive baseline is restored as an untracked identity pose.
      memset(&left_pose, 0, sizeof left_pose);
      left_pose.pose.q[3] = 1;
      puts("BASELINE left_pose=absent restore=untracked_identity connected=0");
    }
    left_active = leftactive();
  }
  int original_active = getactive();
  int (*gettype)(int, void *) = dlsym(
      lib,
      "_Z26GetConnectedControllerType17ControllerNodeTA_P16ControllerTypeTA");
  int (*settype)(int, int) =
      dlsym(lib, "_ZN7android3yvr4misc26setConnectedControllerTypeE17Controller"
                 "NodeTA_16ControllerTypeTA");
  if (!gettype || !settype)
    return 3;
  int original_type = 0;
  if (gettype(1, &original_type) != 0)
    return 4;
  if (dual && gettype(0, &left_type)) {
    puts("LEFT_BASELINE type failed");
    return 4;
  }
  if (dual)
    printf("BASELINE left_type=%d emulated_type=%d left_active=%d\n", left_type,
           original_type, left_active);
  printf("BASELINE type=%d\n", original_type);
  uint8_t connected[8];
  memcpy(connected, original_conn, 8);
  connected[1] = 1;
  if (dual)
    connected[0] = 1;
  int (*calc_head)(uint64_t, void *, int) =
      dlsym(lib, "_Z21GetCalculatedHeadPosemP12PoseStateTA_b");
  int (*pred_ctrl)(int, uint64_t, void *) =
      dlsym(lib, "_Z20GetPredictedCtrlPose17ControllerNodeTA_mP12PoseStateTA_");
  if (!calc_head || !pred_ctrl)
    return 6;
  int (*get_recenter)(void *, void *) =
      dlsym(lib, "_ZN12TrackingRing15getRecenterPoseEP15RecenterPoseTA_");
  void (*set_recenter)(void *, void *) =
      dlsym(lib, "_ZN12TrackingRing15setRecenterPoseEP9yvrPosef_");
  float recenter_baseline[16] = {0};
  int recenter_valid = dual && get_recenter && set_recenter &&
                       !get_recenter(ring, recenter_baseline);
  int view_changed = 0;
  float last_view_yaw = 0, last_view_pitch = 0,
        head_reference[4] = {0, 0, 0, 1};
  if (recenter_valid)
    printf("BASELINE recenter=%g,%g,%g,%g p=%g,%g,%g\n", recenter_baseline[0],
           recenter_baseline[1], recenter_baseline[2], recenter_baseline[3],
           recenter_baseline[4], recenter_baseline[5], recenter_baseline[6]);
  signal(SIGINT, stop);
  signal(SIGTERM, stop);
  signal(SIGHUP, stop);
  Relative seed = {0};
  seed.pose.q[3] = 1;
  seed.pose.flags = 0x1f;
  Relative hs = {0};
  if (gethead(ring, &hs) != 0)
    return 4;
  seed.pose.time = hs.pose.time;
  savepose(ring, 1, &seed);
  if (dual)
    savepose(ring, 0, &seed);
  saveconn(ring, connected);
  if (dual) {
    settype(0, original_type);
    active(0, 1);
  }
  usleep(20000);
  Relative latched[2] = {0};
  int have_latched[2] = {0};
  float published_position[2][3] = {{0}};
  int have_published_position[2] = {0};
  Input in[2] = {{.x = -.15f, .y = -.15f, .z = -.35f},
                 {.x = .15f, .y = -.15f, .z = -.35f}};
  Input previous[2] = {0};
  float yaw = 0, pitch = 0, trigger = 0, stick_x = 0, stick_y = 0;
  unsigned buttons = 0;
  char line[512];
  struct timespec began, now;
  clock_gettime(CLOCK_MONOTONIC, &began);
  double previous_tick = began.tv_sec + began.tv_nsec * 1e-9;
  puts("READY commands: yaw_degrees pitch_degrees trigger buttons; stop");
  for (unsigned frame = 0; !stopping; frame++) {
    clock_gettime(CLOCK_MONOTONIC, &now);
    double tick = now.tv_sec + now.tv_nsec * 1e-9;
    float elapsed = fmaxf(.001f, fminf(.1f, (float)(tick - previous_tick)));
    previous_tick = tick;
    int space_changed = 0;
    if (duration && now.tv_sec - began.tv_sec >= duration) {
      puts("DEADLINE");
      break;
    }
    struct pollfd f = {0, POLLIN, 0};
    if (poll(&f, 1, 0) > 0) {
      if (f.revents & (POLLHUP | POLLERR))
        break;
      if (f.revents & POLLIN) {
        if (!fgets(line, sizeof line, stdin))
          break;
        if (!strncmp(line, "stop", 4))
          break;
        if (dual && !strncmp(line, "duo ", 4)) {
          Input next[2] = {0};
          char tail;
          float vy = 0, vp = 0;
          int n = sscanf(
              line + 4,
              "%f %f %f %u %f %f %f %f %f %f %f %f %u %f %f %f %f %f %f %f %c",
              &next[0].yaw, &next[0].pitch, &next[0].trigger, &next[0].buttons,
              &next[0].sx, &next[0].sy, &next[0].x, &next[0].y, &next[0].z,
              &next[1].yaw, &next[1].pitch, &next[1].trigger, &next[1].buttons,
              &next[1].sx, &next[1].sy, &next[1].x, &next[1].y, &next[1].z, &vy,
              &vp, &tail);
          if ((n != 18 && n != 20) || !valid(&next[0]) || !valid(&next[1]) ||
              !isfinite(vy) || !isfinite(vp) || fabsf(vy) > 180 ||
              fabsf(vp) > 85) {
            puts("INVALID duo");
            continue;
          }
          if (n == 20) {
            if (!recenter_valid) {
              puts("INVALID no recenter baseline");
              continue;
            }
            float norm = 0;
            for (int k = 0; k < 4; k++)
              norm += recenter_baseline[k] * recenter_baseline[k];
            if (fabsf(norm - 1) > 0.1f) {
              puts("INVALID recenter quaternion");
              continue;
            }
            if (!view_changed) {
              Pose reference = {0};
              if (calc_head(0, &reference, 1)) {
                puts("INVALID head reference");
                continue;
              }
              memcpy(head_reference, reference.q, sizeof head_reference);
              printf("VIEW_REFERENCE %g,%g,%g,%g\n", head_reference[0],
                     head_reference[1], head_reference[2], head_reference[3]);
              puts("VIEW_CHANGED");
            }
            view_changed = 1;
            last_view_yaw = vy;
            last_view_pitch = vp;
          }
          memcpy(in, next, sizeof in);
          yaw = in[1].yaw;
          pitch = in[1].pitch;
          trigger = in[1].trigger;
          buttons = in[1].buttons;
          printf("COMMAND duo left=%u right=%u sticks=%g,%g;%g,%g\n",
                 in[0].buttons, in[1].buttons, in[0].sx, in[0].sy, in[1].sx,
                 in[1].sy);
        } else {
          float ny, np, nt, nx = 0, ns = 0;
          unsigned nb;
          char extra;
          int fields = sscanf(line, "%f %f %f %u %f %f %c", &ny, &np, &nt, &nb,
                              &nx, &ns, &extra);
          if ((fields != 4 && fields != 6) || !isfinite(ny) || !isfinite(np) ||
              !isfinite(nt) || !isfinite(nx) || !isfinite(ns) ||
              fabsf(ny) > 180 || fabsf(np) > 180 || nt < 0 || nt > 1 ||
              nb > 4095 || fabsf(nx) > 1 || fabsf(ns) > 1) {
            puts("INVALID");
            continue;
          }
          if ((trigger != 0 || buttons != 0) && (ny != yaw || np != pitch)) {
            puts("INVALID pose changed during press");
            continue;
          }
          if (trigger == 0 && buttons == 0 && nt == 0 && nb == 0)
            have_latched[1] = 0;
          yaw = ny;
          pitch = np;
          trigger = nt;
          buttons = nb;
          stick_x = nx;
          stick_y = ns;
          in[1].yaw = yaw;
          in[1].pitch = pitch;
          in[1].trigger = trigger;
          in[1].buttons = buttons;
          in[1].sx = stick_x;
          in[1].sy = stick_y;
          printf("COMMAND yaw=%g pitch=%g trigger=%g buttons=%u\n", yaw, pitch,
                 trigger, buttons);
        }
      }
    }
    Relative h = {0};
    gethead(ring, &h);
    if (view_changed) {
      // Desktop play: cancel the measured IMU drift while keeping the view
      // requested by the mouse. H = inverse(R) * physical_head, therefore
      // R_next = R_current * H_current * inverse(H_requested).
      Pose current = {0};
      float r[16] = {0};
      if (!calc_head(0, &current, 1) && !get_recenter(ring, r)) {
        float y = last_view_yaw * .00872664626f,
              x = last_view_pitch * .00872664626f;
        float yq[4] = {0, sinf(y), 0, cosf(y)},
              xq[4] = {sinf(x), 0, 0, cosf(x)}, delta[4], wanted[4], tmp[4],
              changed[7];
        mul(yq, xq, delta);
        mul(head_reference, delta, wanted);
        float inverse[4] = {-wanted[0], -wanted[1], -wanted[2], wanted[3]};
        memcpy(changed, r, sizeof changed);
        mul(r, current.q, tmp);
        mul(tmp, inverse, changed);
        float norm = 0;
        for (int k = 0; k < 4; k++)
          norm += changed[k] * changed[k];
        if (isfinite(norm) && norm > .5f && norm < 1.5f) {
          norm = sqrtf(norm);
          for (int k = 0; k < 4; k++)
            changed[k] /= norm;
          float difference = 0, opposite = 0;
          for (int k = 0; k < 4; k++) {
            float d = changed[k] - r[k], s = changed[k] + r[k];
            difference += d * d;
            opposite += s * s;
          }
          // 0.02 degree tolerance avoids rewriting the shared reference space
          // at 90 Hz for sub-pixel gyro noise. Mouse motion still updates it
          // immediately, while stationary desktop aim remains stable.
          if (fminf(difference, opposite) > 3.0461742e-8f) {
            set_recenter(ring, changed);
            have_latched[0] = have_latched[1] = 0;
            space_changed = 1;
          }
        }
      }
    }
    for (int side = dual ? 0 : 1; side < 2; side++) {
      Relative p = {0};
      p.pose = h.pose;
      Input *v = &in[side], *old = &previous[side];
      if (!have_latched[side] || v->yaw != old->yaw || v->pitch != old->pitch ||
          v->x != old->x || v->y != old->y || v->z != old->z) {
        Relative raw = {0};
        Pose output = {0}, head = {0};
        if (pfdm_repair_pose_slot(ring, side) == 1)
          printf("RING_REPAIRED side=%d before read\n", side);
        getpose(ring, side, &raw);
        pred_ctrl(side, 0, &output);
        calc_head(0, &head, 1);
        if (!unit(raw.pose.q) || !unit(output.q) || !unit(head.q)) {
          seed.pose.time = h.pose.time;
          savepose(ring, side, &seed);
          continue;
        }
        float y = v->yaw * .00872664626f, x = v->pitch * .00872664626f;
        float yq[4] = {0, sinf(y), 0, cosf(y)},
              xq[4] = {sinf(x), 0, 0, cosf(x)}, delta[4];
        // Firmware 190 uses different grip-axis corrections for each hand.
        // Measured from six independent raw/predicted pose pairs: left C is
        // (.5,-.5,-.5,.5), right C is (.5,.5,.5,.5). These are their inverses.
        float ci[4] = {-.5f, side ? -.5f : .5f, side ? -.5f : .5f, .5f},
              ri[4] = {-raw.pose.q[0], -raw.pose.q[1], -raw.pose.q[2],
                       raw.pose.q[3]},
              a[4], A[4], Ai[4], desired[4], tmp[4];
        mul(output.q, ci, a);
        mul(a, ri, A);
        unit(A);
        for (int k = 0; k < 4; k++)
          Ai[k] = k == 3 ? A[k] : -A[k];
        mul(yq, xq, delta);
        mul(head.q, delta, desired);
        unit(desired);
        mul(Ai, desired, tmp);
        mul(tmp, ci, p.pose.q);
        unit(p.pose.q);
        float rp[4] = {raw.pose.p[0], raw.pose.p[1], raw.pose.p[2], 0}, tp[4],
              wp[4];
        mul(A, rp, tp);
        mul(tp, Ai, wp);
        float off[4] = {v->x, v->y, v->z, 0},
              hi[4] = {-head.q[0], -head.q[1], -head.q[2], head.q[3]}, offw[4];
        mul(head.q, off, tp);
        mul(tp, hi, offw);
        float want[4] = {head.p[0] + offw[0] - (output.p[0] - wp[0]),
                         head.p[1] + offw[1] - (output.p[1] - wp[1]),
                         head.p[2] + offw[2] - (output.p[2] - wp[2]), 0};
        mul(Ai, want, tp);
        mul(tp, A, wp);
        memcpy(p.pose.p, wp, 12);
        if (!isfinite(p.pose.p[0]) || !isfinite(p.pose.p[1]) ||
            !isfinite(p.pose.p[2])) {
          printf("POSE_DISCARDED side=%d nonfinite position\n", side);
          seed.pose.time = h.pose.time;
          savepose(ring, side, &seed);
          continue;
        }
        latched[side] = p;
        have_latched[side] = 1;
        previous[side] = *v;
        if (frame % 120 == 0)
          printf("CALIB head=%g,%g,%g,%g output=%g,%g,%g,%g raw=%g,%g,%g,%g\n",
                 head.q[0], head.q[1], head.q[2], head.q[3], output.q[0],
                 output.q[1], output.q[2], output.q[3], p.pose.q[0],
                 p.pose.q[1], p.pose.q[2], p.pose.q[3]);
      }
      p = latched[side];
      p.pose.time = h.pose.time;
      memset(p.pose.angular, 0, 48);
      if (dual) {
        // Spatial hand gestures need continuous movement and its measured
        // velocity, rather than teleporting between samples with zero speed.
        // Recentring changes the coordinate space, not the physical gesture.
        if (!have_published_position[side] || space_changed) {
          memcpy(published_position[side], p.pose.p, 12);
          have_published_position[side] = 1;
        } else {
          float delta[3], distance = 0;
          for (int k = 0; k < 3; k++) {
            delta[k] = p.pose.p[k] - published_position[side][k];
            distance += delta[k] * delta[k];
          }
          distance = sqrtf(distance);
          float fraction = distance > 0 ? fminf(1, 3.f * elapsed / distance) : 0;
          for (int k = 0; k < 3; k++) {
            float step = delta[k] * fraction;
            p.pose.linear[k] = step / elapsed;
            published_position[side][k] += step;
            p.pose.p[k] = published_position[side][k];
          }
        }
      }
      p.pose.flags = 0x1f;
      // A head-relative ray, initially colocated with the gaze.
      unsigned char s[24] = {0};
      pfdm_controller_state(s, side, v->buttons, v->trigger, v->sx, v->sy, 0);
      if (pfdm_repair_pose_slot(ring, side) == 1)
        printf("RING_REPAIRED side=%d during\n", side);
      savepose(ring, side, &p);
      savestate(ring, side, s);
      saveconn(ring, connected);
      if ((side ? getactive() : leftactive()) != 1)
        active(side, 1);
      int current_type = original_type;
      if (!gettype(side, &current_type) && current_type != original_type)
        settype(side, original_type);
      if (frame % 120 == 0) {
        uint8_t c[8] = {0};
        conn(c);
        printf("LIVE right=%d q=%g,%g,%g,%g t=%llu\n", c[1], p.pose.q[0],
               p.pose.q[1], p.pose.q[2], p.pose.q[3],
               (unsigned long long)p.pose.time);
      }
    }
    usleep(11111);
  }
  // The ring's readers expect each new sample to be newer than the last. The
  // saved baseline carries the time it was first committed (0 when absent);
  // committing it unchanged after our newer samples left the left-controller
  // reader spinning until a reboot. Restore the baseline
  // pose and flags at the current head time instead.
  for (int side = 0; side < 2; side++)
    if (pfdm_repair_pose_slot(ring, side) == 1)
      printf("RING_REPAIRED side=%d at restore\n", side);
  Relative now_head = {0};
  if (!gethead(ring, &now_head)) {
    original_pose.pose.time = now_head.pose.time;
    left_pose.pose.time = now_head.pose.time;
  }
  savestate(ring, 1, original_state);
  savepose(ring, 1, &original_pose);
  saveconn(ring, original_conn);
  active(1, original_active);
  settype(1, original_type);
  if (view_changed) {
    float actual[16] = {0};
    set_recenter(ring, recenter_baseline);
    puts(!get_recenter(ring, actual) && !memcmp(actual, recenter_baseline, 28)
             ? "VIEW_RESTORED"
             : "VIEW_RESTORE_FAILED");
  }
  if (dual) {
    savestate(ring, 0, left_state);
    savepose(ring, 0, &left_pose);
    active(0, left_active);
    settype(0, left_type);
  }
  puts("RESTORED");
  return 0;
}
