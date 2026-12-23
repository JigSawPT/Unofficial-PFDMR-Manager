// Session-scoped view helper: stationary desk drift stabilizer and
// horizon roll leveler (Off / Fixed / Follow head) for Play For Dream MR (D3_4.7.0.190/191).
//
// Runs independently of presence-keeper. Shares one clean RecenterPose baseline so
// DriftStabilizer and RollLeveler compose without fighting each other or external
// Recenter view / mouse view-turn, and restores the exact un-rolled baseline on Stop.
#include <dirent.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <math.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/system_properties.h>
#include <time.h>
#include <unistd.h>
#include <memory>
#include <string>
#include <unordered_map>

#include "drift_stabilizer.h"
#include "roll_leveler.h"

namespace {

constexpr size_t kEyeSlotBytes = 640;
constexpr unsigned kEyeRingSlots = 128;
constexpr int kEyeRingKey = 13;
constexpr double kKeepaliveTimeoutSeconds = 15.0;
constexpr double kHumanEyeHoldoffSeconds = 2.0;
constexpr const char* kOwnedPrefix = "/data/local/tmp/pfdm-view-";

struct PoseState {
    float q[4], p[3], angular[3], linear[3], aa[3], la[3];
    uint32_t pad;
    uint64_t time;
    uint32_t flags, pad2;
};
static_assert(sizeof(PoseState) == 96, "PoseState ABI");

using GetRecenterFn = int (*)(void*, void*);
using SetRecenterFn = void (*)(void*, void*);

volatile sig_atomic_t g_stop = 0;
unsigned char* g_ring = nullptr;
const unsigned char* g_ring13 = nullptr;
const char* g_self_path = nullptr;
std::string g_stdin_buf;

struct ViewTurn {
    static constexpr float kPi = 3.14159265358979323846f;
    static constexpr float kAnchorAngleDeadbandDeg = 0.20f;
    static constexpr float kAnchorPosDeadbandMm = 0.50f;

    float yaw_deg = 0.0f;
    float pitch_deg = 0.0f;
    bool dirty = false;
    bool has_anchor = false;
    float anchor_q[4] = {0.f, 0.f, 0.f, 1.f};
    float anchor_p[3] = {0.f, 0.f, 0.f};
    unsigned writes = 0;

    bool active() const {
        return fabsf(yaw_deg) >= 0.01f || fabsf(pitch_deg) >= 0.01f;
    }

    void set_target(float next_yaw, float next_pitch) {
        if (!isfinite(next_yaw) || !isfinite(next_pitch)) {
            return;
        }
        while (next_yaw > 180.0f) next_yaw -= 360.0f;
        while (next_yaw < -180.0f) next_yaw += 360.0f;
        if (next_pitch < -85.0f) next_pitch = -85.0f;
        if (next_pitch > 85.0f) next_pitch = 85.0f;
        if (fabsf(next_yaw - yaw_deg) > 1e-4f || fabsf(next_pitch - pitch_deg) > 1e-4f) {
            yaw_deg = next_yaw;
            pitch_deg = next_pitch;
            dirty = true;
            if (!active()) {
                has_anchor = false;
            }
        }
    }

    void reset() {
        yaw_deg = 0.0f;
        pitch_deg = 0.0f;
        dirty = false;
        has_anchor = false;
    }

    void compute_base(const float base_r[7],
                      const float phys_q[4],
                      const float phys_p[3],
                      float out_r[7]) {
        if (!active()) {
            memcpy(out_r, base_r, 28);
            dirty = false;
            return;
        }
        float dp_mm = 1000.0f * sqrtf(
            (phys_p[0] - anchor_p[0]) * (phys_p[0] - anchor_p[0]) +
            (phys_p[1] - anchor_p[1]) * (phys_p[1] - anchor_p[1]) +
            (phys_p[2] - anchor_p[2]) * (phys_p[2] - anchor_p[2]));
        if (!has_anchor || dirty ||
            pfdm::RollLeveler::quat_angle_deg(phys_q, anchor_q) >= kAnchorAngleDeadbandDeg ||
            dp_mm >= kAnchorPosDeadbandMm) {
            memcpy(anchor_q, phys_q, 16);
            memcpy(anchor_p, phys_p, 12);
            has_anchor = true;
        }
        // World-vertical yaw (+Y): H_yaw = Q_y(+yaw) * inv(base_q) * q_phys => R_yaw = base_q * Q_y(-yaw).
        float y_rad = -yaw_deg * (kPi / 180.0f);
        float qy[4] = {0.f, sinf(y_rad * 0.5f), 0.f, cosf(y_rad * 0.5f)};
        float q_yaw[4];
        pfdm::RollLeveler::quat_mul(base_r, qy, q_yaw);
        if (!pfdm::RollLeveler::quat_unit(q_yaw)) {
            memcpy(out_r, base_r, 28);
            dirty = false;
            return;
        }

        float next_q[4];
        if (fabsf(pitch_deg) >= 0.01f) {
            // Head-local pitch (+X): H_out = Q_y(+yaw) * H_unturned * Q_x(+pitch)
            // => R_next = anchor_q * Q_x(-pitch) * inv(anchor_q) * base_q * Q_y(-yaw).
            float p_rad = -pitch_deg * (kPi / 180.0f);
            float qx[4] = {sinf(p_rad * 0.5f), 0.f, 0.f, cosf(p_rad * 0.5f)};
            float anchor_inv[4], t1[4], t2[4];
            pfdm::RollLeveler::quat_inv(anchor_q, anchor_inv);
            pfdm::RollLeveler::quat_mul(anchor_q, qx, t1);
            pfdm::RollLeveler::quat_mul(t1, anchor_inv, t2);
            pfdm::RollLeveler::quat_mul(t2, q_yaw, next_q);
            if (!pfdm::RollLeveler::quat_unit(next_q)) {
                memcpy(out_r, base_r, 28);
                dirty = false;
                return;
            }
        } else {
            memcpy(next_q, q_yaw, 16);
        }
        memcpy(out_r, next_q, 16);
        pfdm::RollLeveler::compensate_pivot(base_r, next_q, anchor_p, out_r + 4);
        dirty = false;
    }
};

pfdm::DriftStabilizer g_drift;
pfdm::RollLeveler g_roll;
ViewTurn g_turn;
GetRecenterFn g_get_recenter = nullptr;
SetRecenterFn g_set_recenter = nullptr;

bool g_drift_enabled = true;
bool g_has_initial = false;
bool g_ever_wrote = false;
bool g_external_recenter_seen = false;
bool g_restored_once = false;
int g_restore_ok = 1;

float g_initial_recenter[16] = {};
float g_unrolled_base[16] = {};
float g_last_written_total[16] = {};

void handle_signal(int) {
    g_stop = 1;
}

uint64_t boottime_ns() {
    timespec t{};
    clock_gettime(CLOCK_BOOTTIME, &t);
    return static_cast<uint64_t>(t.tv_sec) * 1000000000ULL + static_cast<uint64_t>(t.tv_nsec);
}

void init_synthetic_eye_template(unsigned char* out) {
    memset(out, 0, kEyeSlotBytes);
    uint64_t valid = 3;
    memcpy(out + 0x08, &valid, sizeof(valid));
    memcpy(out + 0x10, &valid, sizeof(valid));
    memcpy(out + 0x110, &valid, sizeof(valid));
    float left_origin[3] = {-0.032f, 0.0f, 0.0f};
    float right_origin[3] = {0.032f, 0.0f, 0.0f};
    float forward_dir[3] = {0.0f, 0.0f, -1.0f};
    memcpy(out + 0x20, left_origin, sizeof(left_origin));
    memcpy(out + 0x30, forward_dir, sizeof(forward_dir));
    memcpy(out + 0x120, right_origin, sizeof(right_origin));
    memcpy(out + 0x130, forward_dir, sizeof(forward_dir));
    memcpy(out + 0x220, forward_dir, sizeof(forward_dir));
}

bool is_real_human_eye(const unsigned char* sample, const unsigned char* synth_ref) {
    uint64_t f0 = 0, fl = 0, fr = 0;
    memcpy(&f0, sample + 0x08, sizeof(f0));
    memcpy(&fl, sample + 0x10, sizeof(fl));
    memcpy(&fr, sample + 0x110, sizeof(fr));
    bool valid = ((f0 & 3ULL) != 0ULL) || ((fl & 3ULL) != 0ULL) || ((fr & 3ULL) != 0ULL);
    if (!valid) {
        return false;
    }
    return memcmp(sample + 8, synth_ref + 8, kEyeSlotBytes - 8) != 0;
}

bool reconstruct_phys(const float cur_r[7], const PoseState& calc, float q_phys[4], float p_phys[3]) {
    float rq[4] = {cur_r[0], cur_r[1], cur_r[2], cur_r[3]};
    float hq[4] = {calc.q[0], calc.q[1], calc.q[2], calc.q[3]};
    if (!pfdm::RollLeveler::quat_unit(rq) || !pfdm::RollLeveler::quat_unit(hq)) {
        return false;
    }
    pfdm::RollLeveler::quat_mul(rq, hq, q_phys);
    if (!pfdm::RollLeveler::quat_unit(q_phys)) {
        return false;
    }
    float rot_hp[3];
    pfdm::RollLeveler::quat_rotate_vec(rq, calc.p, rot_hp);
    p_phys[0] = cur_r[4] + rot_hp[0];
    p_phys[1] = cur_r[5] + rot_hp[1];
    p_phys[2] = cur_r[6] + rot_hp[2];
    return true;
}

void restore_recenter() {
    if (g_restored_once) {
        return;
    }
    g_restored_once = true;
    if (g_ring && g_get_recenter && g_set_recenter && g_has_initial && g_ever_wrote) {
        const float* target = g_external_recenter_seen ? g_unrolled_base : g_initial_recenter;
        g_set_recenter(g_ring, const_cast<float*>(target));
        float actual[16] = {};
        g_restore_ok = (g_get_recenter(g_ring, actual) == 0 &&
                        memcmp(actual, target, 28) == 0) ? 1 : 0;
    } else {
        g_restore_ok = 1;
    }
}

void cleanup_self() {
    if (g_self_path && strncmp(g_self_path, kOwnedPrefix, strlen(kOwnedPrefix)) == 0) {
        unlink(g_self_path);
    }
}

// True while another view-keeper runs: the headset app's own copy (pfdm-view-hub-N) or a session's. Measured on the headset:
// with Level headset view on, a session opened while the headset was awake ran beside the app's copy
// for up to 2 seconds; each took the other's write for a new view and added its own level on top (12, 42, -168 degrees),
// and the view stayed turned after both had stopped. A one-time pose reading (`pose`) writes nothing and does not count.
bool other_view_keeper_running() {
    DIR* proc = opendir("/proc");
    if (!proc) {
        return false;
    }
    const long self = static_cast<long>(getpid());
    bool found = false;
    while (dirent* entry = readdir(proc)) {
        char* end = nullptr;
        long pid = strtol(entry->d_name, &end, 10);
        if (pid <= 0 || !end || *end || pid == self) {
            continue;
        }
        char path[64];
        snprintf(path, sizeof(path), "/proc/%ld/cmdline", pid);
        int fd = open(path, O_RDONLY | O_CLOEXEC);
        if (fd < 0) {
            continue;
        }
        char args[256] = {};
        ssize_t got = read(fd, args, sizeof(args) - 2);
        close(fd);
        if (got <= 0) {
            continue;
        }
        const char* slash = strrchr(args, '/');
        const char* name = slash ? slash + 1 : args;
        if (strncmp(name, "pfdm-view-", 10) == 0 && strcmp(args + strlen(args) + 1, "pose") != 0) {
            found = true;
            break;
        }
    }
    closedir(proc);
    return found;
}

bool parse_roll_mode(int code, pfdm::RollMode* out) {
    if (code == 0) { *out = pfdm::RollMode::kOff; return true; }
    if (code == 1) { *out = pfdm::RollMode::kFixed; return true; }
    if (code == 2) { *out = pfdm::RollMode::kFollowHead; return true; }
    return false;
}

bool parent_alive(double* last_io, double elapsed_s, int wait_ms) {
    pollfd input{0, POLLIN, 0};
    int ready = poll(&input, 1, wait_ms);
    for (int drain = 0; ready > 0 && drain < 16; drain++) {
        if (input.revents & (POLLHUP | POLLERR | POLLNVAL)) {
            return false;
        }
        char chunk[512];
        ssize_t got = read(0, chunk, sizeof(chunk));
        if (got <= 0) {
            return false;
        }
        *last_io = elapsed_s;
        g_stdin_buf.append(chunk, static_cast<size_t>(got));
        size_t nl = 0;
        while ((nl = g_stdin_buf.find('\n')) != std::string::npos) {
            std::string line = g_stdin_buf.substr(0, nl);
            g_stdin_buf.erase(0, nl + 1);
            if (!line.empty() && line.back() == '\r') {
                line.pop_back();
            }
            if (line == "STOP") {
                return false;
            }
            int drift_opt = 0, roll_code = 0;
            float roll_deg = 0.0f, look_yaw = 0.0f, look_pitch = 0.0f;
            if (sscanf(line.c_str(), "CONFIG drift=%d roll_mode=%d roll_deg=%f", &drift_opt, &roll_code, &roll_deg) == 3) {
                g_drift_enabled = (drift_opt != 0);
                pfdm::RollMode rm = pfdm::RollMode::kOff;
                if (parse_roll_mode(roll_code, &rm)) {
                    g_roll.set_config(rm, roll_deg);
                }
            } else if (sscanf(line.c_str(), "DRIFT enabled=%d", &drift_opt) == 1) {
                g_drift_enabled = (drift_opt != 0);
            } else if (sscanf(line.c_str(), "ROLL mode=%d deg=%f", &roll_code, &roll_deg) == 2) {
                pfdm::RollMode rm = pfdm::RollMode::kOff;
                if (parse_roll_mode(roll_code, &rm)) {
                    g_roll.set_config(rm, roll_deg);
                }
            } else if (sscanf(line.c_str(), "LOOK yaw=%f pitch=%f", &look_yaw, &look_pitch) == 2) {
                g_turn.set_target(look_yaw, look_pitch);
            }
        }
        if (g_stdin_buf.size() > 4096) {
            return false;
        }
        ready = poll(&input, 1, 0);
    }
    return (elapsed_s - *last_io) < kKeepaliveTimeoutSeconds;
}

}  // namespace

int main(int argc, char** argv) {
    setbuf(stdout, nullptr);
    g_self_path = argc > 0 ? argv[0] : nullptr;
    signal(SIGTERM, handle_signal);
    signal(SIGINT, handle_signal);
    signal(SIGHUP, handle_signal);
    signal(SIGALRM, handle_signal);
    signal(SIGPIPE, SIG_IGN);

    // One reading of the head pose, for Straighten picture: `view-keeper pose <serial>` prints
    // "POSE pose:[x,y,z,w] flags=N" from the tracking library and exits. Read only: it writes no recenter pose and
    // replaces the runtime dump that Straighten picture used during sessions.
    if (argc == 3 && strcmp(argv[1], "pose") == 0) {
        char pose_serial[PROP_VALUE_MAX] = {};
        __system_property_get("ro.serialno", pose_serial);
        if (getuid() != 2000 || strcmp(pose_serial, argv[2]) != 0) {
            cleanup_self();
            return 2;
        }
        void* pose_lib = dlopen("/system/lib64/libtrackingclient.so", RTLD_NOW);
        auto pose_conn = pose_lib ? reinterpret_cast<int (*)(void*)>(dlsym(pose_lib, "_Z26GetControllerConnectedInfoP26ControllerConnectedInfoTA_")) : nullptr;
        auto pose_head = pose_lib ? reinterpret_cast<int (*)(uint64_t, void*, int)>(dlsym(pose_lib, "_Z21GetCalculatedHeadPosemP12PoseStateTA_b")) : nullptr;
        unsigned char pose_connected[64] = {};
        PoseState pose{};
        if (!pose_conn || !pose_head || pose_conn(pose_connected) != 0 || pose_head(0, &pose, 1) != 0) {
            puts("POSE_UNAVAILABLE");
            cleanup_self();
            return 3;
        }
        printf("POSE pose:[%.6f,%.6f,%.6f,%.6f] flags=%u\n", pose.q[0], pose.q[1], pose.q[2], pose.q[3], pose.flags);
        cleanup_self();
        return 0;
    }
    if (argc != 3 && argc != 4 && argc != 6) {
        cleanup_self();
        return 2;
    }
    char* end = nullptr;
    long max_seconds = strtol(argv[1], &end, 10);
    if (!end || *end || (max_seconds != 0 && (max_seconds < 10 || max_seconds > 7200))) {
        cleanup_self();
        return 2;
    }
    if (argc >= 4) {
        if (strcmp(argv[3], "0") != 0 && strcmp(argv[3], "1") != 0) {
            cleanup_self();
            return 2;
        }
        g_drift_enabled = (argv[3][0] == '1');
    }
    if (argc == 6) {
        char* rend = nullptr;
        long rcode = strtol(argv[4], &rend, 10);
        pfdm::RollMode rm = pfdm::RollMode::kOff;
        if (!rend || *rend || !parse_roll_mode(static_cast<int>(rcode), &rm)) {
            cleanup_self();
            return 2;
        }
        char* dend = nullptr;
        float rdeg = strtof(argv[5], &dend);
        if (!dend || *dend || !isfinite(rdeg) || fabsf(rdeg) > 2.01f) {
            cleanup_self();
            return 2;
        }
        g_roll.set_config(rm, rdeg);
    }

    char serial[PROP_VALUE_MAX] = {};
    __system_property_get("ro.serialno", serial);
    if (getuid() != 2000 || strcmp(serial, argv[2]) != 0) {
        cleanup_self();
        return 2;
    }
    if (max_seconds > 0) {
        alarm(static_cast<unsigned>(max_seconds) + 15U);
    }

    struct Guard {
        ~Guard() {
            restore_recenter();
            cleanup_self();
        }
    } guard;

    void* lib = dlopen("/system/lib64/libtrackingclient.so", RTLD_NOW);
    if (!lib) {
        puts("VIEW_UNAVAILABLE reason=dlopen");
        return 3;
    }
    auto get_eye = reinterpret_cast<int (*)(long, void*)>(dlsym(lib, "_Z12GetEyeDataETlP15EyePoseStateTA_"));
    auto conn = reinterpret_cast<int (*)(void*)>(dlsym(lib, "_Z26GetControllerConnectedInfoP26ControllerConnectedInfoTA_"));
    auto calc_head = reinterpret_cast<int (*)(uint64_t, void*, int)>(dlsym(lib, "_Z21GetCalculatedHeadPosemP12PoseStateTA_b"));
    auto is_still = reinterpret_cast<bool (*)()>(dlsym(lib, "_ZN7android3yvr4misc10isHmdStillEv"));
    g_get_recenter = reinterpret_cast<GetRecenterFn>(dlsym(lib, "_ZN12TrackingRing15getRecenterPoseEP15RecenterPoseTA_"));
    g_set_recenter = reinterpret_cast<SetRecenterFn>(dlsym(lib, "_ZN12TrackingRing15setRecenterPoseEP9yvrPosef_"));
    g_ring = reinterpret_cast<unsigned char*>(dlsym(lib, "_ZZN12TrackingRing4instEvE9sInstance"));
    if (!g_ring || !conn || !calc_head || !is_still || !g_get_recenter || !g_set_recenter) {
        puts("VIEW_UNAVAILABLE reason=symbols");
        return 3;
    }
    unsigned char connected[64] = {};
    if (conn(connected) != 0 || !(g_ring[0x50] & 1U)) {
        puts("VIEW_UNAVAILABLE reason=ring_init");
        return 4;
    }
    if (get_eye) {
        unsigned char scratch[kEyeSlotBytes] = {};
        get_eye(0, scratch);
    }
    using Map = std::unordered_map<int, std::unique_ptr<unsigned char>>;
    auto& rings = *reinterpret_cast<Map*>(g_ring + 0x28);
    auto it = rings.find(kEyeRingKey);
    if (it != rings.end() && it->second) {
        g_ring13 = *reinterpret_cast<const unsigned char**>(it->second.get() + 8);
    }

    unsigned char synth_ref[kEyeSlotBytes];
    init_synthetic_eye_template(synth_ref);

    printf("VIEW_READY drift_stabilizer=%d roll_mode=%d roll_deg=%.1f\n",
           g_drift_enabled ? 1 : 0, static_cast<int>(g_roll.mode), g_roll.degrees);
    uint64_t t0 = boottime_ns();
    double last_io = 0.0;
    double last_human_eye = -10.0;
    unsigned tick = 0;
    bool alone = false;

    while (!g_stop) {
        uint64_t now_ns = boottime_ns();
        double elapsed = static_cast<double>(now_ns - t0) * 1e-9;
        if (max_seconds > 0 && elapsed >= static_cast<double>(max_seconds)) {
            break;
        }
        int wait_ms = (tick == 0U) ? 0
            : ((g_roll.mode == pfdm::RollMode::kFollowHead && g_roll.active()) || g_turn.active() ? 4 : 20);
        if (!parent_alive(&last_io, elapsed, wait_ms)) {
            break;
        }
        // The base view is read only once the other copy has put its own back and ended; until then nothing is written.
        if (!alone) {
            if ((tick % 5U) == 0U && !other_view_keeper_running()) {
                alone = true;
                printf("VIEW_ALONE after=%.2f\n", elapsed);
            } else {
                tick++;
                continue;
            }
        }
        if (g_ring13 && (tick % 4U) == 0U) {
            unsigned e = __atomic_load_n(reinterpret_cast<const unsigned*>(g_ring13 + 12), __ATOMIC_ACQUIRE);
            unsigned s = __atomic_load_n(reinterpret_cast<const unsigned*>(g_ring13 + 8), __ATOMIC_ACQUIRE);
            if (e > 0 && (e - s) <= kEyeRingSlots) {
                unsigned idx = (e - 1U) & (kEyeRingSlots - 1U);
                unsigned char cur[kEyeSlotBytes];
                memcpy(cur, g_ring13 + 16 + idx * kEyeSlotBytes, kEyeSlotBytes);
                if (is_real_human_eye(cur, synth_ref)) {
                    last_human_eye = elapsed;
                }
            }
        }

        if (g_drift_enabled || g_roll.active() || g_roll.config_dirty || g_turn.active() || g_turn.dirty) {
            PoseState head{};
            float recenter[16] = {};
            if (calc_head(0, &head, 1) == 0 && g_get_recenter(g_ring, recenter) == 0) {
                bool orientation_valid = (head.flags & 2U) != 0U;
                float qnorm = head.q[0]*head.q[0] + head.q[1]*head.q[1] + head.q[2]*head.q[2] + head.q[3]*head.q[3];
                if (orientation_valid && qnorm > 0.8f) {
                    if (!g_has_initial) {
                        memcpy(g_initial_recenter, recenter, sizeof(g_initial_recenter));
                        memcpy(g_unrolled_base, recenter, sizeof(g_unrolled_base));
                        memcpy(g_last_written_total, recenter, sizeof(g_last_written_total));
                        memcpy(g_drift.baseline_recenter, recenter, 28);
                        memcpy(g_drift.last_written_r, recenter, 28);
                        g_drift.has_baseline = true;
                        g_has_initial = true;
                    }

                    // Detect external recenter (Recenter view, Home reset, or bridge mouse view-turn)
                    if (pfdm::DriftStabilizer::quat_sq_dist(recenter, g_last_written_total) >
                        pfdm::DriftStabilizer::kExternalRecenterTol) {
                        g_external_recenter_seen = true;
                        g_drift.external_recenter_seen = true;
                        memcpy(g_unrolled_base, recenter, sizeof(g_unrolled_base));
                        memcpy(g_last_written_total, recenter, sizeof(g_last_written_total));
                        memcpy(g_drift.last_written_r, recenter, 28);
                        g_drift.backoff_until = elapsed + pfdm::DriftStabilizer::kExternalBackoffSeconds;
                        g_drift.has_anchor = false;
                        g_drift.has_prev_q = false;
                        g_drift.still_since = -1.0;
                        g_turn.reset();
                        g_roll.has_fixed_anchor = false;
                        g_roll.has_follow_anchor = false;
                        g_roll.config_dirty = true;
                    }

                    float phys_q[4], phys_p[3];
                    if (!reconstruct_phys(recenter, head, phys_q, phys_p)) {
                        tick++;
                        continue;
                    }

                    if (g_drift_enabled && (tick % 5U) == 0U) {
                        float base_inv[4], unrolled_hq[4];
                        pfdm::RollLeveler::quat_inv(g_unrolled_base, base_inv);
                        pfdm::RollLeveler::quat_mul(base_inv, phys_q, unrolled_hq);
                        if (pfdm::RollLeveler::quat_unit(unrolled_hq)) {
                            bool human_wearing = (elapsed - last_human_eye) < kHumanEyeHoldoffSeconds;
                            bool still = is_still();
                            float ang_norm = sqrtf(head.angular[0] * head.angular[0] +
                                                   head.angular[1] * head.angular[1] +
                                                   head.angular[2] * head.angular[2]);
                            float next_base[7] = {};
                            if (g_drift.update(elapsed, human_wearing, still, ang_norm, unrolled_hq, g_unrolled_base, next_base)) {
                                memcpy(g_unrolled_base, next_base, 28);
                            }
                        }
                    }

                    float turned_base[16] = {};
                    memcpy(turned_base, g_unrolled_base, sizeof(turned_base));
                    g_turn.compute_base(g_unrolled_base, phys_q, phys_p, turned_base);

                    float target_total[16] = {};
                    memcpy(target_total, turned_base, sizeof(target_total));
                    bool want_exact_unrolled = !g_roll.active() && !g_turn.active();
                    g_roll.compute_target(turned_base, phys_q, phys_p, target_total);

                    if (pfdm::RollLeveler::differs_meaningfully(target_total, g_last_written_total, want_exact_unrolled)) {
                        g_set_recenter(g_ring, target_total);
                        memcpy(g_last_written_total, target_total, sizeof(g_last_written_total));
                        g_ever_wrote = true;
                        if (g_turn.active()) {
                            g_turn.writes++;
                        }
                        if (g_roll.active()) {
                            g_roll.writes++;
                        }
                    }
                }
            }
        }
        tick++;
    }

    restore_recenter();
    alarm(0);
    printf("VIEW_TURN_RESTORED yaw=%.1f pitch=%.1f writes=%u restored=%d\n",
           g_turn.yaw_deg, g_turn.pitch_deg, g_turn.writes, g_restore_ok);
    printf("ROLL_RESTORED mode=%d deg=%.1f writes=%u restored=%d\n",
           static_cast<int>(g_roll.mode), g_roll.degrees, g_roll.writes, g_restore_ok);
    printf("DRIFT_RESTORED corrections=%u restored=%d external_recenter=%d\n",
           g_drift.corrections, g_restore_ok, g_external_recenter_seen ? 1 : 0);
    return 0;
}
