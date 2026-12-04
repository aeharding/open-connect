/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * Header-only fixed-point 50 Hz -> 60 Hz touch resampler (PWL-EMA + 60 Hz PLL).
 *
 * Shared by CarPlay (carplay-touch.so) and future Android Auto (aa.so) touch
 * interposers. Designed for freestanding ARMv7 (glibc 2.13, DT_RELCOUNT == 0,
 * no libm, no libgcc 64-bit shift/division helpers, no 64-bit libatomic calls).
 *
 * Algorithm (Piecewise-Linear Interpolation + Bounded Extrapolation):
 *   1. Maintains a 4-sample ring buffer of real hardware (t_us, x, y) points
 *      per finger slot, plus a lightly smoothed velocity (0.65*v_new + 0.35*v_prev).
 *   2. Evaluates at target time t_eval = now_us - latency_us:
 *      - If t_eval <= last.t_us: true piecewise-linear interpolation strictly
 *        between the two bracketing real samples (zero overshoot, zero filter lag).
 *      - If t_eval > last.t_us: bounded extrapolation capped to
 *        min(t_eval - last.t_us, max_pred_us, 0.6 * dt_last).
 *   3. Enforces a single general monotonicity invariant (Chromium rule):
 *      never emit a coordinate whose displacement from last_emit has a negative
 *      dot product with the latest real hardware chord (last - prev).
 *   4. Wait-free outlier-gated 60 Hz PLL locks onto incoming 14..19 ms video
 *      frames (ignoring idle screens and Wi-Fi retry bursts) to eliminate
 *      CMU-vs-phone crystal drift across the 60 Hz frame latch boundary.
 */
#ifndef OC_TOUCH_RESAMPLE_H
#define OC_TOUCH_RESAMPLE_H

#include <stddef.h>
#include <stdint.h>

#define OC_RS_HIST_CAP 4u
#define OC_RS_FRAME_US 16667ULL

static inline uint64_t oc_rs_udiv64_u32(uint64_t n, uint32_t d, uint32_t *rem_out) {
    uint64_t q = 0u;
    uint64_t r = 0u;
    if (d == 0u) {
        if (rem_out) *rem_out = 0u;
        return 0u;
    }
    /* Constant 1-bit shifts avoid __aeabi_llsr / __aeabi_llsl on freestanding ARMv7. */
    for (int i = 0; i < 64; ++i) {
        uint64_t bit = (n >> 63) & 1u;
        n <<= 1;
        r = (r << 1) | bit;
        q <<= 1;
        if (r >= (uint64_t)d) {
            r -= (uint64_t)d;
            q |= 1u;
        }
    }
    if (rem_out) *rem_out = (uint32_t)r;
    return q;
}

static inline int64_t oc_rs_sdiv64_u32(int64_t n, uint32_t d) {
    if (d == 0u) return 0;
    if (n < 0) {
        uint64_t un = (uint64_t)(-(n + 1)) + 1ULL;
        uint64_t q = oc_rs_udiv64_u32(un, d, NULL);
        if (q >= (1ULL << 63)) return (-9223372036854775807LL - 1LL);
        return -(int64_t)q;
    }
    return (int64_t)oc_rs_udiv64_u32((uint64_t)n, d, NULL);
}

/* Constant-shift arithmetic right shifts (truncating toward zero): zero UB, zero __aeabi_llsr. */
static inline int64_t oc_rs_sar4(int64_t v) {
    if (v >= 0) return (int64_t)((uint64_t)v >> 4);
    uint64_t uv = (uint64_t)(-(v + 1)) + 1ULL;
    return -(int64_t)(uv >> 4);
}

static inline int64_t oc_rs_sar8(int64_t v) {
    if (v >= 0) return (int64_t)((uint64_t)v >> 8);
    uint64_t uv = (uint64_t)(-(v + 1)) + 1ULL;
    return -(int64_t)(uv >> 8);
}

/*
 * Wait-free 60 Hz video-frame PLL:
 *  - writer_lock serializes overlapping video threads via non-blocking try-lock.
 *  - ARMv7 SMP-safe seqlock: writer places an explicit RELEASE fence between
 *    storing odd seq and writing anchor_lo/anchor_hi; reader places an explicit
 *    ACQUIRE fence between reading anchor_lo/anchor_hi and loading s2.
 *  - reset_gen increments by 2 (always even), while locked_gen stores (rgen | 1u)
 *    (always odd, never 0), eliminating sentinel collision on 32-bit wraparound.
 */
typedef struct {
    uint32_t seq;
    uint32_t anchor_lo;
    uint32_t anchor_hi;
    uint32_t locked_gen; /* 0 = unlocked, else (reset_gen | 1u) */
    uint32_t reset_gen;  /* always even: 0, 2, 4, ... */
    uint32_t writer_lock;
    uint32_t obs_gen;    /* protected by writer_lock */
    uint64_t prev_vf_us; /* protected by writer_lock */
    uint8_t has_prev;    /* protected by writer_lock */
} oc_rs_pll_t;

static inline void oc_rs_pll_reset(oc_rs_pll_t *pll) {
    (void)__atomic_add_fetch(&pll->reset_gen, 2u, __ATOMIC_RELEASE);
}

static inline int oc_rs_pll_is_locked(const oc_rs_pll_t *pll) {
    uint32_t rgen = __atomic_load_n(&pll->reset_gen, __ATOMIC_ACQUIRE);
    uint32_t lgen = __atomic_load_n(&pll->locked_gen, __ATOMIC_ACQUIRE);
    return (lgen == (rgen | 1u)) ? 1 : 0;
}

static inline void oc_rs_pll_observe_frame(oc_rs_pll_t *pll, uint64_t now_us) {
    if (__atomic_exchange_n(&pll->writer_lock, 1u, __ATOMIC_ACQUIRE) != 0u) {
        return;
    }
    uint32_t rgen = __atomic_load_n(&pll->reset_gen, __ATOMIC_ACQUIRE);
    if (!pll->has_prev || pll->obs_gen != rgen) {
        pll->obs_gen = rgen;
        pll->prev_vf_us = now_us;
        pll->has_prev = 1u;
        __atomic_store_n(&pll->writer_lock, 0u, __ATOMIC_RELEASE);
        return;
    }
    uint64_t prev = pll->prev_vf_us;
    pll->prev_vf_us = now_us;
    if (now_us <= prev) {
        __atomic_store_n(&pll->writer_lock, 0u, __ATOMIC_RELEASE);
        return;
    }
    uint64_t dt = now_us - prev;
    /* Lock only on clean 60 Hz inter-frame gaps (14..19 ms); ignore idle & Wi-Fi bursts. */
    if (dt < 14000ULL || dt > 19000ULL) {
        __atomic_store_n(&pll->writer_lock, 0u, __ATOMIC_RELEASE);
        return;
    }

    uint32_t target_lgen = rgen | 1u;
    uint64_t anchor;
    if (__atomic_load_n(&pll->locked_gen, __ATOMIC_RELAXED) != target_lgen) {
        anchor = now_us;
    } else {
        uint32_t lo = __atomic_load_n(&pll->anchor_lo, __ATOMIC_RELAXED);
        uint32_t hi = __atomic_load_n(&pll->anchor_hi, __ATOMIC_RELAXED);
        anchor = ((uint64_t)hi << 32) | (uint64_t)lo;
        if (now_us > anchor) {
            uint64_t diff = now_us - anchor;
            uint64_t steps = oc_rs_udiv64_u32(diff + 8333ULL, (uint32_t)OC_RS_FRAME_US, NULL);
            anchor += steps * OC_RS_FRAME_US;
        }
        int64_t err = (int64_t)now_us - (int64_t)anchor;
        if (err > 2500) err = 2500;
        else if (err < -2500) err = -2500;
        int64_t adj = oc_rs_sar4(err);
        if (adj >= 0) anchor += (uint64_t)adj;
        else if (anchor > (uint64_t)(-adj)) anchor -= (uint64_t)(-adj);
    }

    uint32_t seq = __atomic_load_n(&pll->seq, __ATOMIC_RELAXED);
    __atomic_store_n(&pll->seq, seq + 1u, __ATOMIC_RELAXED);
    __atomic_thread_fence(__ATOMIC_RELEASE);
    __atomic_store_n(&pll->anchor_lo, (uint32_t)(anchor & 0xffffffffu), __ATOMIC_RELAXED);
    __atomic_store_n(&pll->anchor_hi, (uint32_t)(anchor >> 32), __ATOMIC_RELAXED);
    __atomic_store_n(&pll->seq, seq + 2u, __ATOMIC_RELEASE);
    __atomic_store_n(&pll->locked_gen, target_lgen, __ATOMIC_RELEASE);
    __atomic_store_n(&pll->writer_lock, 0u, __ATOMIC_RELEASE);
}

static inline int oc_rs_pll_read_anchor(const oc_rs_pll_t *pll, uint64_t *anchor_out) {
    uint32_t rgen = __atomic_load_n(&pll->reset_gen, __ATOMIC_ACQUIRE);
    uint32_t lgen = __atomic_load_n(&pll->locked_gen, __ATOMIC_ACQUIRE);
    if (lgen != (rgen | 1u)) return 0;
    for (int tries = 0; tries < 8; ++tries) {
        uint32_t s1 = __atomic_load_n(&pll->seq, __ATOMIC_ACQUIRE);
        if (s1 & 1u) continue;
        uint32_t lo = __atomic_load_n(&pll->anchor_lo, __ATOMIC_RELAXED);
        uint32_t hi = __atomic_load_n(&pll->anchor_hi, __ATOMIC_RELAXED);
        __atomic_thread_fence(__ATOMIC_ACQUIRE);
        uint32_t s2 = __atomic_load_n(&pll->seq, __ATOMIC_RELAXED);
        if (s1 == s2) {
            if (__atomic_load_n(&pll->reset_gen, __ATOMIC_ACQUIRE) != rgen) return 0;
            *anchor_out = ((uint64_t)hi << 32) | (uint64_t)lo;
            return 1;
        }
    }
    return 0;
}

static inline uint64_t oc_rs_pll_next_tick_us(const oc_rs_pll_t *pll,
                                              uint64_t now_us,
                                              uint64_t min_gap_us,
                                              uint32_t phase_us) {
    uint64_t anchor = 0u;
    if (oc_rs_pll_read_anchor(pll, &anchor)) {
        uint64_t min_us = now_us + min_gap_us;
        uint64_t base = anchor + (uint64_t)phase_us;
        if (base >= min_us) {
            uint64_t back = oc_rs_udiv64_u32(base - min_us, (uint32_t)OC_RS_FRAME_US, NULL);
            base -= back * OC_RS_FRAME_US;
            if (base < min_us) base += OC_RS_FRAME_US;
            return base;
        }
        uint64_t diff = min_us - base;
        uint64_t steps = oc_rs_udiv64_u32(diff + (OC_RS_FRAME_US - 1ULL),
                                          (uint32_t)OC_RS_FRAME_US, NULL);
        return base + steps * OC_RS_FRAME_US;
    }
    /* Unlocked fallback: true 60 Hz pacing from now_us (never add min_gap_us). */
    return now_us + OC_RS_FRAME_US;
}

typedef struct {
    uint64_t t_us[OC_RS_HIST_CAP];
    uint16_t x[OC_RS_HIST_CAP];
    uint16_t y[OC_RS_HIST_CAP];
    uint8_t count;
    uint8_t head; /* index of most recent sample when count > 0 */
    int32_t vx_q12; /* Q12 units per ms */
    int32_t vy_q12; /* Q12 units per ms */
    uint16_t emit_x;
    uint16_t emit_y;
    uint8_t active;
    uint8_t moved;
    uint8_t has_emitted;
    uint8_t dirty; /* 1 while a newer hardware sample has not yet been emitted */
} oc_rs_finger_t;

static inline uint32_t oc_rs_hist_idx(const oc_rs_finger_t *f, uint32_t back) {
    /* back = 0 -> latest, back = 1 -> previous, etc. */
    return ((uint32_t)f->head + OC_RS_HIST_CAP - (back & (OC_RS_HIST_CAP - 1u))) &
           (OC_RS_HIST_CAP - 1u);
}

static inline void oc_rs_finger_push(oc_rs_finger_t *f, uint16_t x, uint16_t y, uint64_t t_us) {
    if (f->count == 0u) {
        f->head = 0u;
        f->count = 1u;
    } else {
        f->head = (uint8_t)((f->head + 1u) & (OC_RS_HIST_CAP - 1u));
        if (f->count < OC_RS_HIST_CAP) f->count++;
    }
    f->t_us[f->head] = t_us;
    f->x[f->head] = x;
    f->y[f->head] = y;
}

static inline void oc_rs_finger_down(oc_rs_finger_t *f, uint16_t x, uint16_t y, uint64_t now_us) {
    f->count = 0u;
    f->head = 0u;
    oc_rs_finger_push(f, x, y, now_us);
    f->vx_q12 = 0;
    f->vy_q12 = 0;
    f->emit_x = x;
    f->emit_y = y;
    f->active = 1u;
    f->moved = 0u;
    f->has_emitted = 1u;
    f->dirty = 0u;
}

/*
 * Feed a real hardware MOVE into the per-finger resampler.
 * Returns 1 if this is a fresh start-of-motion (caller should emit immediately
 * for 0 ms drag-start latency), 0 otherwise.
 */
static inline int oc_rs_finger_move(oc_rs_finger_t *f, uint16_t x, uint16_t y, uint64_t now_us) {
    if (!f->active || f->count == 0u) {
        oc_rs_finger_down(f, x, y, now_us);
        return 0;
    }
    uint32_t last_i = f->head;
    uint16_t lx = f->x[last_i];
    uint16_t ly = f->y[last_i];
    uint64_t lt = f->t_us[last_i];

    /* Stationary pre-move repeats: refresh anchor timestamp without polluting history. */
    if (!f->moved && x == lx && y == ly) {
        f->t_us[last_i] = now_us;
        return 0;
    }

    /*
     * Stationary mid-drag repeats: immediately zero velocity so extrapolation
     * cannot drift forward past the resting finger, while keeping the prior
     * hardware chord intact so monotonicity prevents any backward snap.
     */
    if (f->moved && x == lx && y == ly) {
        f->vx_q12 = 0;
        f->vy_q12 = 0;
        return 0;
    }

    int64_t dt_us = (now_us > lt) ? (int64_t)(now_us - lt) : 0;
    if (!f->moved) {
        f->moved = 1u;
        if (dt_us >= 2000 && dt_us <= 35000) {
            f->vx_q12 = (int32_t)oc_rs_sdiv64_u32(
                (int64_t)((int32_t)x - (int32_t)lx) * 4096000LL, (uint32_t)dt_us);
            f->vy_q12 = (int32_t)oc_rs_sdiv64_u32(
                (int64_t)((int32_t)y - (int32_t)ly) * 4096000LL, (uint32_t)dt_us);
            oc_rs_finger_push(f, x, y, now_us);
        } else {
            /* Long rest (>35 ms) before moving: re-anchor cleanly at first movement. */
            f->count = 0u;
            oc_rs_finger_push(f, x, y, now_us);
            f->vx_q12 = 0;
            f->vy_q12 = 0;
        }
        f->dirty = 1u;
        return 1;
    }

    if (dt_us < 2000) {
        /*
         * Back-to-back queued evdev reads after a brief stall: preserve the
         * newest coordinate in place without dividing by a near-zero dt.
         */
        f->x[last_i] = x;
        f->y[last_i] = y;
        if (now_us > lt) f->t_us[last_i] = now_us;
        f->dirty = 1u;
        return 0;
    }
    if (dt_us > 60000) {
        /* Resumed after >60 ms hold: re-anchor without wild velocity spike. */
        f->count = 0u;
        oc_rs_finger_push(f, x, y, now_us);
        f->vx_q12 = 0;
        f->vy_q12 = 0;
        f->dirty = 1u;
        return 1;
    }

    int32_t vx = (int32_t)oc_rs_sdiv64_u32(
        (int64_t)((int32_t)x - (int32_t)lx) * 4096000LL, (uint32_t)dt_us);
    int32_t vy = (int32_t)oc_rs_sdiv64_u32(
        (int64_t)((int32_t)y - (int32_t)ly) * 4096000LL, (uint32_t)dt_us);
    if (f->count < 2u || dt_us > 50000) {
        f->vx_q12 = vx;
        f->vy_q12 = vy;
    } else {
        /* 0.65 * v_new + 0.35 * v_prev: smooths 2-sample scan wobble without lagging flicks. */
        f->vx_q12 = (int32_t)oc_rs_sar8(166LL * (int64_t)vx + 90LL * (int64_t)f->vx_q12);
        f->vy_q12 = (int32_t)oc_rs_sar8(166LL * (int64_t)vy + 90LL * (int64_t)f->vy_q12);
    }
    oc_rs_finger_push(f, x, y, now_us);
    f->dirty = 1u;
    return 0;
}

static inline int oc_rs_finger_is_streaming(const oc_rs_finger_t *f, uint64_t now_us) {
    if (!f->active || !f->moved || f->count < 2u) return 0;
    uint64_t lt = f->t_us[f->head];
    return (now_us >= lt && (now_us - lt) <= 23000ULL);
}

static inline void oc_rs_eval_pwl_raw(const oc_rs_finger_t *f, uint64_t now_us,
                                      int32_t latency_us, int32_t max_pred_us,
                                      int32_t *out_xq12, int32_t *out_yq12) {
    uint32_t last_i = f->head;
    uint64_t t_last = f->t_us[last_i];
    int64_t t_eval = (int64_t)now_us - (int64_t)latency_us;

    if (f->count < 2u) {
        *out_xq12 = (int32_t)f->x[last_i] * 4096;
        *out_yq12 = (int32_t)f->y[last_i] * 4096;
        return;
    }

    /* Case 1: True piecewise-linear interpolation strictly between two real samples. */
    if (t_eval <= (int64_t)t_last) {
        for (uint32_t b = 0u; b + 1u < (uint32_t)f->count; ++b) {
            uint32_t i1 = oc_rs_hist_idx(f, b);
            uint32_t i0 = oc_rs_hist_idx(f, b + 1u);
            uint64_t t0 = f->t_us[i0];
            uint64_t t1 = f->t_us[i1];
            if (t_eval >= (int64_t)t0 && t_eval <= (int64_t)t1 &&
                t1 > t0 && (t1 - t0) <= 1000000ULL) {
                int64_t dt = (int64_t)(t1 - t0);
                int64_t u_us = t_eval - (int64_t)t0;
                int64_t dx = (int64_t)((int32_t)f->x[i1] - (int32_t)f->x[i0]) * 4096LL;
                int64_t dy = (int64_t)((int32_t)f->y[i1] - (int32_t)f->y[i0]) * 4096LL;
                *out_xq12 = (int32_t)f->x[i0] * 4096 +
                            (int32_t)oc_rs_sdiv64_u32(dx * u_us, (uint32_t)dt);
                *out_yq12 = (int32_t)f->y[i0] * 4096 +
                            (int32_t)oc_rs_sdiv64_u32(dy * u_us, (uint32_t)dt);
                return;
            }
        }
        uint32_t oldest = oc_rs_hist_idx(f, (uint32_t)f->count - 1u);
        *out_xq12 = (int32_t)f->x[oldest] * 4096;
        *out_yq12 = (int32_t)f->y[oldest] * 4096;
        return;
    }

    /* Case 2: Bounded extrapolation capped to min(max_pred_us, 0.6 * dt_last). */
    uint32_t prev_i = oc_rs_hist_idx(f, 1u);
    int64_t dt_last = (t_last > f->t_us[prev_i]) ? (int64_t)(t_last - f->t_us[prev_i]) : 20000;
    int64_t pred_us = t_eval - (int64_t)t_last;
    int64_t frac_cap = oc_rs_sdiv64_u32(dt_last * 3LL, 5u);
    int64_t cap = (max_pred_us > 0) ? (int64_t)max_pred_us : 0;
    if (pred_us > cap) pred_us = cap;
    if (pred_us > frac_cap) pred_us = frac_cap;
    if (pred_us < 0) pred_us = 0;

    *out_xq12 = (int32_t)f->x[last_i] * 4096 +
                (int32_t)oc_rs_sdiv64_u32((int64_t)f->vx_q12 * pred_us, 1000u);
    *out_yq12 = (int32_t)f->y[last_i] * 4096 +
                (int32_t)oc_rs_sdiv64_u32((int64_t)f->vy_q12 * pred_us, 1000u);
}

static inline uint16_t oc_rs_round_q12_clamp(int32_t vq12, uint16_t max_v) {
    if (vq12 <= 0) return 0u;
    uint32_t rounded = ((uint32_t)vq12 + 2048u) >> 12;
    return (rounded > (uint32_t)max_v) ? max_v : (uint16_t)rounded;
}

/*
 * Evaluate resampled (out_x, out_y) for a 60 Hz tick with the single general
 * monotonicity invariant (never reverse against the latest real hardware chord).
 */
static inline void oc_rs_finger_eval(const oc_rs_finger_t *f, uint64_t now_us,
                                     int32_t latency_us, int32_t max_pred_us,
                                     uint16_t max_x, uint16_t max_y,
                                     uint16_t *out_x, uint16_t *out_y) {
    int32_t xq12 = 0, yq12 = 0;
    oc_rs_eval_pwl_raw(f, now_us, latency_us, max_pred_us, &xq12, &yq12);

    if (f->has_emitted && f->count >= 2u) {
        uint32_t last_i = f->head;
        uint32_t prev_i = oc_rs_hist_idx(f, 1u);
        int64_t rdx = (int64_t)((int32_t)f->x[last_i] - (int32_t)f->x[prev_i]);
        int64_t rdy = (int64_t)((int32_t)f->y[last_i] - (int32_t)f->y[prev_i]);
        int64_t cdx = (int64_t)xq12 - ((int64_t)f->emit_x * 4096LL);
        int64_t cdy = (int64_t)yq12 - ((int64_t)f->emit_y * 4096LL);
        if (cdx * rdx + cdy * rdy < 0) {
            *out_x = f->emit_x;
            *out_y = f->emit_y;
            return;
        }
    }

    *out_x = oc_rs_round_q12_clamp(xq12, max_x);
    *out_y = oc_rs_round_q12_clamp(yq12, max_y);
}

/*
 * Velocity-consistent, monotonicity-safe UP coordinate resolution.
 */
static inline void oc_rs_finger_up(const oc_rs_finger_t *f, uint16_t raw_x, uint16_t raw_y,
                                   uint64_t now_us, int32_t latency_us, int32_t max_pred_us,
                                   uint16_t max_x, uint16_t max_y,
                                   uint16_t *out_x, uint16_t *out_y) {
    if (!f->active || !f->has_emitted || f->count < 2u) {
        *out_x = raw_x;
        *out_y = raw_y;
        return;
    }
    uint32_t last_i = f->head;
    uint64_t t_last = f->t_us[last_i];
    uint16_t cx = raw_x;
    uint16_t cy = raw_y;
    if (raw_x == f->x[last_i] && raw_y == f->y[last_i]) {
        if (now_us >= t_last && (now_us - t_last) <= 24000ULL) {
            oc_rs_finger_eval(f, now_us, latency_us, max_pred_us, max_x, max_y, &cx, &cy);
            *out_x = cx;
            *out_y = cy;
            return;
        }
        *out_x = f->emit_x;
        *out_y = f->emit_y;
        return;
    }
    uint32_t prev_i = oc_rs_hist_idx(f, 1u);
    int64_t rdx = (int64_t)((int32_t)f->x[last_i] - (int32_t)f->x[prev_i]);
    int64_t rdy = (int64_t)((int32_t)f->y[last_i] - (int32_t)f->y[prev_i]);
    int64_t cdx = (int64_t)((int32_t)cx - (int32_t)f->emit_x);
    int64_t cdy = (int64_t)((int32_t)cy - (int32_t)f->emit_y);
    if (cdx * rdx + cdy * rdy < 0) {
        *out_x = f->emit_x;
        *out_y = f->emit_y;
        return;
    }
    *out_x = cx;
    *out_y = cy;
}

#endif /* OC_TOUCH_RESAMPLE_H */
