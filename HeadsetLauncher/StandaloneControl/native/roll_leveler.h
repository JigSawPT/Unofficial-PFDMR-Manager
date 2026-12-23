// Session-scoped headset horizon roll leveling for Play For Dream MR (D3_4.7.0.190/191).
//
// Modes:
//   0 = Off (default): no roll offset applied.
//   1 = Fixed: world-referenced roll `q_R = base_q * Q_z(-deg)` with 6DoF pivot
//       compensation at the anchor head position (tilts straight ahead by +deg;
//       turning 180 deg behind tilts the opposite way).
//   2 = Follow head: head-referenced roll `q_R = phys_q * Q_z(-deg) * inv(phys_q) * base_q`
//       with continuous 6DoF pivot compensation `p_R = phys_p - q_R * inv(base_q) * (phys_p - base_p)`
//       so `H_out = H_0 * Q_z(+deg)` and `P_out = P_0` (0.000 mm 6DoF shift across all yaws),
//       using a 0.20 deg / 0.5 mm deadband to avoid unnecessary ring-22 writes when still.
#pragma once

#include <math.h>
#include <string.h>

namespace pfdm {

enum class RollMode : int {
    kOff = 0,
    kFixed = 1,
    kFollowHead = 2,
};

struct RollLeveler {
    static constexpr float kPi = 3.14159265358979323846f;
    static constexpr float kFollowAngleDeadbandDeg = 0.20f;
    static constexpr float kFollowPosDeadbandMm = 0.50f;
    static constexpr float kWriteQuatDeadband = 3.0e-8f;  // ~0.02 deg squared quaternion distance
    static constexpr float kWritePosDeadbandSq = 4.0e-8f; // 0.2 mm squared position distance

    RollMode mode = RollMode::kOff;
    float degrees = 0.0f;

    bool config_dirty = false;
    bool has_fixed_anchor = false;
    bool has_follow_anchor = false;
    float fixed_anchor_p[3] = {0.f, 0.f, 0.f};
    float follow_anchor_q[4] = {0.f, 0.f, 0.f, 1.f};
    float follow_anchor_p[3] = {0.f, 0.f, 0.f};
    unsigned writes = 0;

    static void quat_mul(const float a[4], const float b[4], float out[4]) {
        float t[4] = {
            a[3] * b[0] + a[0] * b[3] + a[1] * b[2] - a[2] * b[1],
            a[3] * b[1] - a[0] * b[2] + a[1] * b[3] + a[2] * b[0],
            a[3] * b[2] + a[0] * b[1] - a[1] * b[0] + a[2] * b[3],
            a[3] * b[3] - a[0] * b[0] - a[1] * b[1] - a[2] * b[2],
        };
        memcpy(out, t, sizeof(t));
    }

    static void quat_inv(const float q[4], float out[4]) {
        out[0] = -q[0];
        out[1] = -q[1];
        out[2] = -q[2];
        out[3] = q[3];
    }

    [[nodiscard]] static bool quat_unit(float q[4]) {
        float n = q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3];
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

    static float quat_angle_deg(const float a[4], const float b[4]) {
        float dot = fabsf(a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3]);
        if (dot > 1.f) {
            dot = 1.f;
        }
        return 2.f * acosf(dot) * (180.0f / kPi);
    }

    static void quat_rotate_vec(const float q[4], const float v[3], float out[3]) {
        float vq[4] = {v[0], v[1], v[2], 0.f};
        float qi[4], tmp[4], res[4];
        quat_inv(q, qi);
        quat_mul(q, vq, tmp);
        quat_mul(tmp, qi, res);
        out[0] = res[0];
        out[1] = res[1];
        out[2] = res[2];
    }

    static float clamp_step_degrees(float deg) {
        if (!isfinite(deg)) {
            return 0.0f;
        }
        if (deg < -2.0f) {
            deg = -2.0f;
        } else if (deg > 2.0f) {
            deg = 2.0f;
        }
        return roundf(deg * 2.0f) * 0.5f;
    }

    bool active() const {
        return mode != RollMode::kOff && fabsf(degrees) >= 0.01f;
    }

    void set_config(RollMode next_mode, float next_deg) {
        float snapped = clamp_step_degrees(next_deg);
        if (next_mode != mode || fabsf(snapped - degrees) > 0.01f) {
            if (next_mode != mode) {
                has_fixed_anchor = false;
                has_follow_anchor = false;
            }
            mode = next_mode;
            degrees = snapped;
            config_dirty = true;
        }
    }

    static void compensate_pivot(const float base_r[7],
                                 const float next_q[4],
                                 const float pivot_p[3],
                                 float out_p[3]) {
        float base_inv[4], dq[4], dp[3] = {
            pivot_p[0] - base_r[4],
            pivot_p[1] - base_r[5],
            pivot_p[2] - base_r[6],
        }, rot_dp[3];
        quat_inv(base_r, base_inv);
        quat_mul(next_q, base_inv, dq);
        if (!quat_unit(dq)) {
            memcpy(out_p, base_r + 4, 12);
            return;
        }
        quat_rotate_vec(dq, dp, rot_dp);
        out_p[0] = pivot_p[0] - rot_dp[0];
        out_p[1] = pivot_p[1] - rot_dp[1];
        out_p[2] = pivot_p[2] - rot_dp[2];
    }

    void compute_target(const float base_r[7],
                        const float phys_q[4],
                        const float phys_p[3],
                        float out_r[7]) {
        if (!active()) {
            memcpy(out_r, base_r, 28);
            config_dirty = false;
            return;
        }
        float rad = -degrees * (kPi / 180.0f);
        float qz[4] = {0.f, 0.f, sinf(rad * 0.5f), cosf(rad * 0.5f)};
        if (mode == RollMode::kFixed) {
            if (!has_fixed_anchor) {
                memcpy(fixed_anchor_p, phys_p, 12);
                has_fixed_anchor = true;
            }
            float next_q[4];
            quat_mul(base_r, qz, next_q);
            if (!quat_unit(next_q)) {
                memcpy(out_r, base_r, 28);
                config_dirty = false;
                return;
            }
            memcpy(out_r, next_q, 16);
            compensate_pivot(base_r, next_q, fixed_anchor_p, out_r + 4);
            config_dirty = false;
            return;
        }

        // kFollowHead
        float phys_u[4] = {phys_q[0], phys_q[1], phys_q[2], phys_q[3]};
        if (!quat_unit(phys_u)) {
            memcpy(out_r, base_r, 28);
            return;
        }
        float dp_mm = 1000.0f * sqrtf(
            (phys_p[0] - follow_anchor_p[0]) * (phys_p[0] - follow_anchor_p[0]) +
            (phys_p[1] - follow_anchor_p[1]) * (phys_p[1] - follow_anchor_p[1]) +
            (phys_p[2] - follow_anchor_p[2]) * (phys_p[2] - follow_anchor_p[2]));
        if (!has_follow_anchor || config_dirty ||
            quat_angle_deg(phys_u, follow_anchor_q) >= kFollowAngleDeadbandDeg ||
            dp_mm >= kFollowPosDeadbandMm) {
            memcpy(follow_anchor_q, phys_u, 16);
            memcpy(follow_anchor_p, phys_p, 12);
            has_follow_anchor = true;
            config_dirty = false;
        }
        float phys_inv[4], t1[4], t2[4], next_q[4];
        quat_inv(follow_anchor_q, phys_inv);
        quat_mul(follow_anchor_q, qz, t1);
        quat_mul(t1, phys_inv, t2);
        quat_mul(t2, base_r, next_q);
        if (!quat_unit(next_q)) {
            memcpy(out_r, base_r, 28);
            return;
        }
        memcpy(out_r, next_q, 16);
        compensate_pivot(base_r, next_q, follow_anchor_p, out_r + 4);
    }

    static bool differs_meaningfully(const float a[7], const float b[7], bool exact_match_needed) {
        if (exact_match_needed) {
            return memcmp(a, b, 28) != 0;
        }
        if (quat_sq_dist(a, b) > kWriteQuatDeadband) {
            return true;
        }
        float dx = a[4] - b[4], dy = a[5] - b[5], dz = a[6] - b[6];
        return (dx * dx + dy * dy + dz * dz) > kWritePosDeadbandSq;
    }
};

}  // namespace pfdm
