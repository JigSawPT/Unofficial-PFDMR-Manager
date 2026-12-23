// Session-scoped HMD presence keeper for Play For Dream MR (D3_4.7.0.190/191).
//
// Presence: While a desktop Manager session holds a resting headset awake
// without being worn, EyeStateMonitor clears Mount state to 0 after ~0.8 s when
// TrackingRing key 13 (EyePoseStateTA_) reports no valid eyes. This helper patches
// only committed payload slots of ring 13 according to PresencePolicy, leaving ring
// counters untouched and leaving real human eye gaze untouched.
#include <dlfcn.h>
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

#include "presence_policy.h"

namespace {

constexpr size_t kEyeSlotBytes = 640;
constexpr unsigned kEyeRingSlots = 128;
constexpr int kEyeRingKey = 13;
constexpr double kKeepaliveTimeoutSeconds = 15.0;
constexpr const char* kOwnedPrefix = "/data/local/tmp/pfdm-presence-";

volatile sig_atomic_t g_stop = 0;
unsigned char* g_ring = nullptr;
unsigned char* g_ring13 = nullptr;
unsigned char g_saved[kEyeRingSlots][kEyeSlotBytes];
unsigned char g_last[kEyeRingSlots][kEyeSlotBytes];
bool g_changed[kEyeRingSlots] = {};
const char* g_self_path = nullptr;
std::string g_stdin_buf;

pfdm::PresencePolicy g_policy;

void handle_signal(int) {
    g_stop = 1;
}

uint64_t boottime_ns() {
    timespec t{};
    clock_gettime(CLOCK_BOOTTIME, &t);
    return static_cast<uint64_t>(t.tv_sec) * 1000000000ULL + static_cast<uint64_t>(t.tv_nsec);
}

void restore_slots() {
    if (!g_ring13) {
        return;
    }
    for (unsigned i = 0; i < kEyeRingSlots; i++) {
        if (!g_changed[i]) {
            continue;
        }
        unsigned char* slot = g_ring13 + 16 + i * kEyeSlotBytes;
        if (memcmp(slot, g_last[i], kEyeSlotBytes) == 0) {
            memcpy(slot, g_saved[i], kEyeSlotBytes);
        }
        g_changed[i] = false;
    }
}

void cleanup_self() {
    if (g_self_path && strncmp(g_self_path, kOwnedPrefix, strlen(kOwnedPrefix)) == 0) {
        unlink(g_self_path);
    }
}

bool parent_alive(double* last_io, double elapsed_s) {
    pollfd input{0, POLLIN, 0};
    int ready = poll(&input, 1, 0);
    if (ready > 0) {
        if (input.revents & (POLLHUP | POLLERR | POLLNVAL)) {
            return false;
        }
        char chunk[256];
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
            int pause_opt = 0, blinks_opt = 0;
            if (sscanf(line.c_str(), "OPTIONS pause=%d blinks=%d", &pause_opt, &blinks_opt) == 2) {
                g_policy.set_options(pause_opt != 0, blinks_opt != 0);
            }
        }
        if (g_stdin_buf.size() > 512) {
            return false;
        }
    }
    return (elapsed_s - *last_io) < kKeepaliveTimeoutSeconds;
}

void init_synthetic_eye(unsigned char* out) {
    memset(out, 0, kEyeSlotBytes);
    uint64_t valid = 3;
    memcpy(out + 0x08, &valid, sizeof(valid));   // combined gaze origin + direction valid
    memcpy(out + 0x10, &valid, sizeof(valid));   // left eye valid
    memcpy(out + 0x110, &valid, sizeof(valid));  // right eye valid
    float left_origin[3] = {-0.032f, 0.0f, 0.0f};
    float right_origin[3] = {0.032f, 0.0f, 0.0f};
    float forward_dir[3] = {0.0f, 0.0f, -1.0f};
    memcpy(out + 0x20, left_origin, sizeof(left_origin));
    memcpy(out + 0x30, forward_dir, sizeof(forward_dir));
    memcpy(out + 0x120, right_origin, sizeof(right_origin));
    memcpy(out + 0x130, forward_dir, sizeof(forward_dir));
    memcpy(out + 0x220, forward_dir, sizeof(forward_dir));
}

bool has_real_eye_signal(const unsigned char* sample) {
    uint64_t f0 = 0, fl = 0, fr = 0;
    memcpy(&f0, sample + 0x08, sizeof(f0));
    memcpy(&fl, sample + 0x10, sizeof(fl));
    memcpy(&fr, sample + 0x110, sizeof(fr));
    return ((f0 & 3ULL) != 0ULL) || ((fl & 3ULL) != 0ULL) || ((fr & 3ULL) != 0ULL);
}

// Report removal after confirmed wear even when synthetic eyes keep the app mounted.
// Only a session with pause enabled forwards these events to the lease.
bool g_removed = false;

// Test of the take-off path with nobody wearing the headset: a file holding N seconds (1-120) makes the policy count
// N seconds of worn headset while synthetic eyes keep Mount state on, then the normal take-off follows. Read and
// removed by this helper (shell uid); anyone who can write it already has the headset's shell.
constexpr const char* kSimulateWearPath = "/data/local/tmp/pfdm-presence-simulate-wear";
double g_simulate_until = -1.0;
double g_simulate_checked = -1.0;

void check_simulated_wear(double elapsed_s) {
    if (elapsed_s - g_simulate_checked < 0.25) {
        return;
    }
    g_simulate_checked = elapsed_s;
    FILE* f = fopen(kSimulateWearPath, "r");
    if (!f) {
        return;
    }
    int seconds = 0;
    if (fscanf(f, "%d", &seconds) != 1) {
        seconds = 0;
    }
    fclose(f);
    unlink(kSimulateWearPath);
    if (seconds < 1 || seconds > 120) {
        printf("PRESENCE_SIMULATED_WEAR rejected=%d\n", seconds);
        return;
    }
    g_simulate_until = elapsed_s + seconds;
    printf("PRESENCE_SIMULATED_WEAR seconds=%d\n", seconds);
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

    if (argc != 3 && argc != 5) {
        cleanup_self();
        return 2;
    }
    char* end = nullptr;
    long max_seconds = strtol(argv[1], &end, 10);
    if (!end || *end || (max_seconds != 0 && (max_seconds < 10 || max_seconds > 7200))) {
        cleanup_self();
        return 2;
    }
    if (argc == 5) {
        if ((strcmp(argv[3], "0") != 0 && strcmp(argv[3], "1") != 0) ||
            (strcmp(argv[4], "0") != 0 && strcmp(argv[4], "1") != 0)) {
            cleanup_self();
            return 2;
        }
        g_policy.set_options(argv[3][0] == '1', argv[4][0] == '1');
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
            restore_slots();
            cleanup_self();
        }
    } guard;

    void* lib = dlopen("/system/lib64/libtrackingclient.so", RTLD_NOW);
    if (!lib) {
        puts("PRESENCE_UNAVAILABLE reason=dlopen");
        return 3;
    }
    auto get_eye = reinterpret_cast<int (*)(long, void*)>(dlsym(lib, "_Z12GetEyeDataETlP15EyePoseStateTA_"));
    auto conn = reinterpret_cast<int (*)(void*)>(dlsym(lib, "_Z26GetControllerConnectedInfoP26ControllerConnectedInfoTA_"));
    g_ring = reinterpret_cast<unsigned char*>(dlsym(lib, "_ZZN12TrackingRing4instEvE9sInstance"));
    if (!g_ring || !conn) {
        puts("PRESENCE_UNAVAILABLE reason=symbols");
        return 3;
    }
    unsigned char connected[64] = {};
    if (conn(connected) != 0 || !(g_ring[0x50] & 1U)) {
        puts("PRESENCE_UNAVAILABLE reason=ring_init");
        return 4;
    }
    if (get_eye) {
        unsigned char scratch[kEyeSlotBytes] = {};
        get_eye(0, scratch);
    }

    using Map = std::unordered_map<int, std::unique_ptr<unsigned char>>;
    auto& rings = *reinterpret_cast<Map*>(g_ring + 0x28);
    auto it = rings.find(kEyeRingKey);
    if (it == rings.end() || !it->second) {
        puts("PRESENCE_UNAVAILABLE reason=ring13_missing");
        return 4;
    }
    g_ring13 = *reinterpret_cast<unsigned char**>(it->second.get() + 8);
    if (!g_ring13) {
        puts("PRESENCE_UNAVAILABLE reason=ring13_null");
        return 4;
    }

    unsigned char synth[kEyeSlotBytes];
    init_synthetic_eye(synth);

    printf("PRESENCE_READY ring=13 payloads_only=1 counters_untouched=1 human_eyes_preserved=1 pause_on_remove=%d pass_blinks=%d\n",
           g_policy.pause_on_take_off ? 1 : 0, g_policy.pass_eye_blinks ? 1 : 0);
    uint64_t t0 = boottime_ns();
    double last_io = 0.0;
    unsigned prev_e = 0;
    unsigned writes = 0;
    bool was_in_blink_grace = false;

    while (!g_stop) {
        uint64_t now_ns = boottime_ns();
        double elapsed = static_cast<double>(now_ns - t0) * 1e-9;
        if (max_seconds > 0 && elapsed >= static_cast<double>(max_seconds)) {
            break;
        }
        if (!parent_alive(&last_io, elapsed)) {
            break;
        }
        check_simulated_wear(elapsed);
        bool simulated_wear = elapsed < g_simulate_until;
        unsigned e = __atomic_load_n(reinterpret_cast<unsigned*>(g_ring13 + 12), __ATOMIC_ACQUIRE);
        unsigned s = __atomic_load_n(reinterpret_cast<unsigned*>(g_ring13 + 8), __ATOMIC_ACQUIRE);
        bool in_blink_grace = g_policy.pass_eye_blinks && g_policy.last_real_eye_s >= 0.0 &&
                              (elapsed - g_policy.last_real_eye_s) < pfdm::PresencePolicy::kBlinkGraceSeconds;
        if (was_in_blink_grace && !in_blink_grace && !g_policy.pause_on_take_off) {
            prev_e = 0;  // Immediately patch recent non-eye slots when blink grace expires without pause-on-remove.
        }
        was_in_blink_grace = in_blink_grace;
        if (e > 0 && e != prev_e && (e - s) <= kEyeRingSlots) {
            unsigned avail = e - s;
            unsigned delta = (prev_e == 0 || e < prev_e) ? 4U : (e - prev_e);
            if (delta > 4U) {
                delta = 4U;
            }
            if (delta > avail) {
                delta = avail;
            }
            prev_e = e;
            for (unsigned back = delta; back >= 1U; back--) {
                unsigned idx = (e - back) & (kEyeRingSlots - 1U);
                unsigned char* slot = g_ring13 + 16 + idx * kEyeSlotBytes;
                unsigned char cur[kEyeSlotBytes];
                memcpy(cur, slot, kEyeSlotBytes);
                if (g_changed[idx] && memcmp(cur, g_last[idx], kEyeSlotBytes) == 0) {
                    continue;
                }
                bool real_eye = has_real_eye_signal(cur);
                bool write_eyes;
                if (simulated_wear && !real_eye) {
                    g_policy.should_write_synthetic(elapsed, true);  // counted as worn; the eyes are still written
                    write_eyes = true;
                } else {
                    write_eyes = g_policy.should_write_synthetic(elapsed, real_eye);
                }
                if ((real_eye || simulated_wear) && g_removed && g_policy.ever_worn) {
                    g_removed = false;
                    printf("PRESENCE_WORN\n");
                }
                if (g_policy.ever_worn && !g_removed &&
                    elapsed - g_policy.last_real_eye_s >= pfdm::PresencePolicy::kBlinkGraceSeconds) {
                    g_removed = true;
                    printf("PRESENCE_REMOVED\n");
                }
                if (!write_eyes) {
                    g_changed[idx] = false;
                    continue;
                }
                memcpy(g_saved[idx], cur, kEyeSlotBytes);
                uint64_t slot_ts = 0;
                memcpy(&slot_ts, cur, sizeof(slot_ts));
                uint64_t out_ts = (slot_ts <= now_ns && (now_ns - slot_ts) < 500000000ULL) ? slot_ts : now_ns;
                memcpy(synth, &out_ts, sizeof(out_ts));
                if (__atomic_load_n(reinterpret_cast<unsigned*>(g_ring13 + 12), __ATOMIC_ACQUIRE) != e) {
                    continue;
                }
                memcpy(slot, synth, kEyeSlotBytes);
                memcpy(g_last[idx], synth, kEyeSlotBytes);
                g_changed[idx] = true;
                writes++;
            }
        }
        usleep(2000);
    }

    restore_slots();
    alarm(0);
    printf("PRESENCE_RESTORED writes=%u skipped_human=%u skipped_blink=%u paused_removed=%u counters_untouched=1\n",
           writes, g_policy.skipped_human, g_policy.skipped_blink, g_policy.paused_removed);
    return 0;
}
