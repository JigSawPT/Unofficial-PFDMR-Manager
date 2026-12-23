#pragma once

// D3_4.7.0.191 DataSetModule, 0x106524..0x106564 and 0x106618..0x106640:
// a battery packet saves ControllerState (stride 24, level at +20, charge at +21).
// The payload publisher owns only the first 20 bytes. Never advance an index here.
static inline unsigned charge_index(const unsigned char *ring, unsigned offset) {
    return __atomic_load_n(reinterpret_cast<const unsigned *>(ring + offset), __ATOMIC_ACQUIRE);
}

static inline const unsigned char *charge_slot(const unsigned char *ring, unsigned end) {
    return ring + 16 + ((end - 1) & 7) * 24;
}

static inline bool controller_charging(const unsigned char *ring) {
    if (!ring) return false;
    unsigned end = charge_index(ring, 12), count = end - charge_index(ring, 8);
    if (!end || !count || count > 8) return false;
    auto slot = charge_slot(ring, end);
    unsigned char charging = __atomic_load_n(&slot[21], __ATOMIC_RELAXED);
    unsigned char level = __atomic_load_n(&slot[20], __ATOMIC_RELAXED);
    __atomic_thread_fence(__ATOMIC_ACQUIRE);
    return charging == 1 && level <= 100 && charge_index(ring, 12) == end;
}

static inline bool battery_increment(const unsigned char *ring, unsigned before, unsigned after) {
    if (!ring || !before || after - before != 1 || !after) return false;
    unsigned count = after - charge_index(ring, 8);
    if (count < 2 || count > 8 || charge_index(ring, 12) != after) return false;
    auto old = charge_slot(ring, before), next = charge_slot(ring, after);
    unsigned char old_c = __atomic_load_n(&old[21], __ATOMIC_RELAXED);
    unsigned char next_c = __atomic_load_n(&next[21], __ATOMIC_RELAXED);
    unsigned char old_l = __atomic_load_n(&old[20], __ATOMIC_RELAXED);
    unsigned char next_l = __atomic_load_n(&next[20], __ATOMIC_RELAXED);
    __atomic_thread_fence(__ATOMIC_ACQUIRE);
    return old_c == 1 && next_c == 1 && old_l < next_l && next_l <= 100
           && charge_index(ring, 12) == after;
}

// Recheck charge even if the baseline already includes the unplug. The helper
// takes a new baseline after connecting the virtual side. Only this local
// counter is updated, never the ring's. Other firmware keeps the old rule.
static inline bool state_moved(const unsigned char *ring, unsigned end,
                               unsigned &baseline, bool adopted_on_191) {
    if (!adopted_on_191) return end != baseline;
    if (!controller_charging(ring)) return true;
    if (end == baseline) return false;
    if (!battery_increment(ring, baseline, end)) return true;
    baseline = end;
    return false;
}

// A resting controller on its charger commits 0 poses in 250-500 ms (or at most an occasional
// single pose every few minutes). A controller replugged while still awake streams ~350 Hz
// (17 commits per 50 ms: +84 in 250 ms, +70 in 200 ms), which
// fights simulated-payload and makes SpatialHome hover-vibrate nonstop. Allow occasional resting
// poses (<= 2 in 500 ms) while rejecting/aborting any active physical pose stream (>= 3 in one
// 50 ms step, or >= 4 within 500 ms). Keeps baseline unchanged on true so logs show before>after.
struct PoseActivity {
    unsigned window_commits = 0;
    unsigned window_steps = 0;
    void reset() { window_commits = 0; window_steps = 0; }
};

static inline bool adopted_pose_active(unsigned end, unsigned &baseline, PoseActivity &activity) {
    unsigned delta = end - baseline;
    if (delta >= 3u) return true;
    unsigned next_commits = activity.window_commits + delta;
    if (next_commits >= 4u) return true;
    baseline = end;
    activity.window_commits = next_commits;
    activity.window_steps++;
    if (activity.window_steps >= 10u) activity.reset();
    return false;
}
