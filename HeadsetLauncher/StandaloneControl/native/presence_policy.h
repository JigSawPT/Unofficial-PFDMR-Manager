// Session-scoped HMD presence policy for TrackingRing key 13 (EyePoseStateTA_).
//
// Decides, on each newly committed eye-tracking sample, whether an unworn/closed-eye
// slot (`real_eye == false`) should be replaced with synthetic open eyes or left as-is:
// - Real human eyes (`real_eye == true`) are NEVER overwritten.
// - Before the headset has been worn in this session (`!ever_worn`), missing-eye slots
//   are replaced with synthetic open eyes so apps stay mounted while the headset rests.
// - Once a person wears the headset (`>= 0.20 s` of continuous real eye signal):
//   * Within the blink window (`< 0.45 s` since last real eye, safely below
//     EyeStateMonitor's ~0.785 s unmount debounce):
//     - `pass_eye_blinks == true` leaves closed-eye slots untouched so blinks reach apps;
//     - `pass_eye_blinks == false` (default) replaces them with open eyes.
//   * After the blink window (`>= 0.45 s` without eyes, i.e. headset taken off):
//     - `pause_on_take_off == true` stops writing synthetic eyes so EyeStateMonitor
//       clears Mount state to 0 and pauses apps as usual;
//     - `pause_on_take_off == false` (default) resumes synthetic open eyes before
//       EyeStateMonitor's ~0.785 s cutoff so apps keep running on the desk.
#pragma once

namespace pfdm {

struct PresencePolicy {
    static constexpr double kWearConfirmSeconds = 0.20;
    static constexpr double kBlinkGraceSeconds = 0.45;

    bool pause_on_take_off = false;
    bool pass_eye_blinks = false;

    bool ever_worn = false;
    double wear_streak_start = -1.0;
    double last_real_eye_s = -10.0;

    unsigned skipped_human = 0;
    unsigned skipped_blink = 0;
    unsigned paused_removed = 0;

    void set_options(bool pause_remove, bool pass_blinks) {
        pause_on_take_off = pause_remove;
        pass_eye_blinks = pass_blinks;
    }

    bool should_write_synthetic(double elapsed_s, bool real_eye) {
        if (real_eye) {
            if (wear_streak_start < 0.0) {
                wear_streak_start = elapsed_s;
            } else if ((elapsed_s - wear_streak_start) >= kWearConfirmSeconds) {
                ever_worn = true;
            }
            last_real_eye_s = elapsed_s;
            skipped_human++;
            return false;
        }
        wear_streak_start = -1.0;
        double since_eye = (last_real_eye_s >= 0.0) ? (elapsed_s - last_real_eye_s) : 1e9;
        if (!ever_worn) {
            if (pass_eye_blinks && since_eye < kBlinkGraceSeconds) {
                skipped_blink++;
                return false;
            }
            return true;
        }
        if (since_eye < kBlinkGraceSeconds) {
            if (pass_eye_blinks) {
                skipped_blink++;
                return false;
            }
            return true;
        }
        if (pause_on_take_off) {
            paused_removed++;
            return false;
        }
        return true;
    }
};

}  // namespace pfdm
