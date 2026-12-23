// Stationary desk gyro-drift stabilization for Play For Dream MR (D3_4.7.0.190/191).
//
// While a headset rests motionless and unworn on a desk without SLAM visual lock
// (dark room / low-light / 3DoF IMU fallback), MEMS gyro bias drifts ~11-13 deg/min.
// Using the same TrackingRing::getRecenterPose / setRecenterPose formula already
// proven in controller.c:
//   H = inverse(R) * physical_head  =>  R_next = R_current * H_current * inverse(H_anchor)
//
// Safety invariants:
// 1. Never fires while a human is wearing the headset (real eye signal) or moving it
//    (!isHmdStill() or |angular| >= 0.025 rad/s).
// 2. Never fights an explicit user Recenter view or bridge-route mouse view-turn:
//    any external change to RecenterPose sets external_recenter_seen, backs off 1.0 s,
//    and re-anchors to the new pose.
// 3. Deadband (~0.05 deg) avoids writing RecenterPose at all in lit rooms where
//    visual tracking already holds jitter under ~0.02 deg.
// 4. Restores the exact baseline RecenterPose on Stop when we modified it and no
//    external recenter occurred.
#pragma once

#include <math.h>
#include <string.h>

namespace pfdm {

struct DriftStabilizer {
    static constexpr float kStillAngularMax = 0.025f;      // ~1.43 deg/s (>6x worst gyro bias, << head turn)
    static constexpr double kStillSettleSeconds = 1.5;     // continuous valid stillness before anchoring
    static constexpr double kExternalBackoffSeconds = 1.0; // hands-off after external recenter / mouse view
    static constexpr float kExternalRecenterTol = 1.9e-7f; // ~0.05 deg squared quaternion distance
    static constexpr float kDriftDeadband = 1.9e-7f;       // ~0.05 deg deadband (0 writes in lit room)
    static constexpr float kMaxSingleStepDrift = 7.6e-5f;  // ~0.50 deg/tick: larger jumps are wake/SLAM reloc, not drift

    bool has_baseline = false;
    bool has_anchor = false;
    bool has_prev_q = false;
    bool external_recenter_seen = false;
    double still_since = -1.0;
    double backoff_until = 0.0;
    unsigned corrections = 0;

    float baseline_recenter[7] = {0.f, 0.f, 0.f, 1.f, 0.f, 0.f, 0.f};
    float last_written_r[7] = {0.f, 0.f, 0.f, 1.f, 0.f, 0.f, 0.f};
    float anchor_q[4] = {0.f, 0.f, 0.f, 1.f};
    float prev_q[4] = {0.f, 0.f, 0.f, 1.f};

    static void quat_mul(const float a[4], const float b[4], float out[4]) {
        float t[4] = {
            a[3] * b[0] + a[0] * b[3] + a[1] * b[2] - a[2] * b[1],
            a[3] * b[1] - a[0] * b[2] + a[1] * b[3] + a[2] * b[0],
            a[3] * b[2] + a[0] * b[1] - a[1] * b[0] + a[2] * b[3],
            a[3] * b[3] - a[0] * b[0] - a[1] * b[1] - a[2] * b[2],
        };
        memcpy(out, t, sizeof(t));
    }

    static bool quat_unit(float q[4]) {
        float n = 0.f;
        for (int i = 0; i < 4; i++) {
            n += q[i] * q[i];
        }
        if (!isfinite(n) || n < 0.5f || n > 1.5f) {
            return false;
        }
        n = sqrtf(n);
        for (int i = 0; i < 4; i++) {
            q[i] /= n;
        }
        return true;
    }

    static float quat_sq_dist(const float a[4], const float b[4]) {
        float diff = 0.f, sum = 0.f;
        for (int i = 0; i < 4; i++) {
            float d = a[i] - b[i];
            float s = a[i] + b[i];
            diff += d * d;
            sum += s * s;
        }
        return diff < sum ? diff : sum;
    }

    static bool compute_recenter_for_anchor(const float r_current[7],
                                            const float current_q[4],
                                            const float anchor[4],
                                            float out_recenter[7]) {
        float inv_anchor[4] = {-anchor[0], -anchor[1], -anchor[2], anchor[3]};
        float tmp[4], next_q[4];
        quat_mul(r_current, current_q, tmp);
        quat_mul(tmp, inv_anchor, next_q);
        if (!quat_unit(next_q)) {
            return false;
        }
        memcpy(out_recenter, next_q, 16);
        memcpy(out_recenter + 4, r_current + 4, 12);
        return true;
    }

    bool update(double now_s,
                bool human_wearing,
                bool is_still,
                float ang_norm,
                const float current_q_in[4],
                const float recenter_in[7],
                float out_recenter[7]) {
        float current_q[4];
        float recenter[7];
        memcpy(current_q, current_q_in, sizeof(current_q));
        memcpy(recenter, recenter_in, sizeof(recenter));
        if (!quat_unit(current_q) || !quat_unit(recenter)) {
            return false;
        }
        if (!has_baseline) {
            memcpy(baseline_recenter, recenter, sizeof(baseline_recenter));
            memcpy(last_written_r, recenter, sizeof(last_written_r));
            has_baseline = true;
        }
        if (quat_sq_dist(recenter, last_written_r) > kExternalRecenterTol) {
            external_recenter_seen = true;
            memcpy(last_written_r, recenter, sizeof(last_written_r));
            backoff_until = now_s + kExternalBackoffSeconds;
            has_anchor = false;
            has_prev_q = false;
            still_since = -1.0;
            return false;
        }
        if (human_wearing || !is_still || !isfinite(ang_norm) || ang_norm >= kStillAngularMax || now_s < backoff_until) {
            has_anchor = false;
            has_prev_q = false;
            still_since = -1.0;
            return false;
        }
        bool jumped = has_prev_q && (quat_sq_dist(current_q, prev_q) > kMaxSingleStepDrift);
        memcpy(prev_q, current_q, sizeof(prev_q));
        has_prev_q = true;
        if (jumped) {
            // Sudden step jump (>0.5 deg in one tick) is wake gravity-init or SLAM relocalization, not gyro drift.
            has_anchor = false;
            still_since = now_s;
            return false;
        }
        if (still_since < 0.0) {
            still_since = now_s;
            return false;
        }
        if ((now_s - still_since) < kStillSettleSeconds) {
            return false;
        }
        if (!has_anchor) {
            memcpy(anchor_q, current_q, sizeof(anchor_q));
            has_anchor = true;
            return false;
        }
        if (quat_sq_dist(current_q, anchor_q) <= kDriftDeadband) {
            return false;
        }
        float next_r[7];
        if (!compute_recenter_for_anchor(recenter, current_q, anchor_q, next_r)) {
            return false;
        }
        if (quat_sq_dist(next_r, recenter) <= kDriftDeadband) {
            return false;
        }
        memcpy(last_written_r, next_r, sizeof(last_written_r));
        memcpy(prev_q, anchor_q, sizeof(prev_q));
        memcpy(out_recenter, next_r, sizeof(next_r));
        corrections++;
        return true;
    }

    bool should_restore_baseline() const {
        return has_baseline && corrections > 0 && !external_recenter_seen;
    }
};

}  // namespace pfdm
