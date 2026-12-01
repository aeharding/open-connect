/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * Shared Mazda v74 Active Driving Display (HUD) D-Bus wire helper.
 *
 * Verified directly against Mazda v74 stock binaries:
 *   - /jci/vbs/modules/libjcimod_navigation.so (VBS_NAVI_SetHUDDisplayMsgReq_svc
 *     0x4f00..0x502c, VBS_NAVI_TMC_SetHUD_Display_Msg2_svc, introspection XML)
 *   - /jci/navi/svcjcinavi.so (NAVI_SendHUDGuidaceDataToVBS 0x5b7dc..0x5c380,
 *     thUpdateGuidanceChangeToHUD 0x52fdc..0x53388)
 *   - /jci/nng/ux/jci_mazda_api.zip (NNGServerApi-DBUS.xml, eDirectionIconId,
 *     eRoundaboutIconRightId, eRoundaboutIconLeftId, diricon_000..054.bmp,
 *     roundabout_big00..11.bmp)
 *
 * Service bus: unix:path=/tmp/dbus_service_socket
 * Destination: com.jci.vbs.navi, path: /com/jci/vbs/navi
 *   1. com.jci.vbs.navi.SetHUDDisplayMsgReq  (uqyqyy)
 *      (nextManeuverInfo, distanceValue_x10, distanceUnit,
 *       displaySpeedLimit, displaySpeedUnit, text_ID3_syncBit)
 *   2. com.jci.vbs.navi.tmc.SetHUD_Display_Msg2  (sy)
 *      (guidancePointName, SyncBit)
 *
 * Monochrome blue flip-up HUD (!isJ78HUD) displays nextManeuverInfo +
 * distanceValue/10 + distanceUnit from SetHUDDisplayMsgReq; J78 color HUD
 * additionally displays guidancePointName matched by SyncBit (1..7).
 */
#ifndef OC_VBS_HUD_H
#define OC_VBS_HUD_H

#include <stddef.h>
#include <stdint.h>

/* Mazda HUD nextManeuverInfo icon IDs (verified from eDirectionIconId + diricon_000..054.bmp). */
enum {
    OC_HUD_ICON_NONE             = 0u,
    OC_HUD_ICON_STRAIGHT         = 1u,
    OC_HUD_ICON_TURN_LEFT        = 2u,
    OC_HUD_ICON_TURN_RIGHT       = 3u,
    OC_HUD_ICON_SLIGHT_LEFT      = 4u,
    OC_HUD_ICON_SLIGHT_RIGHT     = 5u,
    OC_HUD_ICON_ENTER_HWY        = 6u,
    OC_HUD_ICON_EXIT_HWY_RIGHT   = 7u,
    OC_HUD_ICON_DEST             = 8u,
    OC_HUD_ICON_SHARP_RIGHT      = 9u,
    OC_HUD_ICON_UTURN_RIGHT      = 10u,
    OC_HUD_ICON_SHARP_LEFT       = 11u,
    OC_HUD_ICON_WAYPOINT         = 12u,
    OC_HUD_ICON_UTURN_LEFT       = 13u,
    OC_HUD_ICON_FORK_RIGHT       = 14u,
    OC_HUD_ICON_FORK_LEFT        = 15u,
    OC_HUD_ICON_MERGE_LEFT       = 16u,
    OC_HUD_ICON_MERGE_RIGHT      = 17u,
    OC_HUD_ICON_FERRY_ENTER      = 18u,
    OC_HUD_ICON_FERRY_EXIT       = 19u,
    OC_HUD_ICON_ENTER_HWY_RIGHT  = 20u,
    OC_HUD_ICON_ENTER_HWY_LEFT   = 21u,
    OC_HUD_ICON_UTURN_LEFT_ALT   = 22u,
    OC_HUD_ICON_UTURN_RIGHT_ALT  = 23u,
    OC_HUD_ICON_MOTORWAY_ENTER   = 24u,
    OC_HUD_ICON_MOTORWAY_LEAVE   = 25u,
    OC_HUD_ICON_TRAIN_ENTER      = 26u,
    OC_HUD_ICON_TRAIN_EXIT       = 27u,
    OC_HUD_ICON_EXIT_HWY_LEFT    = 30u,
    OC_HUD_ICON_T_LEFT           = 31u,
    OC_HUD_ICON_T_RIGHT          = 32u,
    OC_HUD_ICON_DEST_LEFT        = 33u,
    OC_HUD_ICON_DEST_RIGHT       = 34u,
    OC_HUD_ICON_WAYPOINT_LEFT    = 35u,
    OC_HUD_ICON_WAYPOINT_RIGHT   = 36u,
    /* Roundabout RHT (CCW): 37 + k, k = ((angle_deg + 15) / 30) % 12 (0=6h, 3=3h, 6=12h, 9=9h). */
    OC_HUD_ICON_ROUNDABOUT_RHT_0 = 37u,
    /* Roundabout LHT (CW):  49 + k, k = ((angle_deg + 15) / 30) % 12 (0=6h, 3=9h, 6=12h, 9=3h). */
    OC_HUD_ICON_ROUNDABOUT_LHT_0 = 49u
};

/* Mazda HUD ManeuverDistanceUnit enum (verified from NNGServerApi-DBUS.xml & sc_GetJCIUnit). */
enum {
    OC_HUD_UNIT_NONE = 0u,
    OC_HUD_UNIT_M    = 1u,
    OC_HUD_UNIT_MI   = 2u,
    OC_HUD_UNIT_KM   = 3u,
    OC_HUD_UNIT_YD   = 4u,
    OC_HUD_UNIT_FT   = 5u
};

#define OC_HUD_STREET_CAP 64u

typedef struct {
    uint32_t maneuver;
    uint16_t dist_tenths;
    uint8_t dist_unit;
    uint8_t sync_bit;
    char street[OC_HUD_STREET_CAP];
} oc_hud_frame_t;

/* Exact unsigned 32-bit division without libgcc __aeabi_uidiv helpers. */
static inline uint32_t oc_hud_div_u32(uint32_t n, uint32_t d) {
    if (d == 0u) return 0u;
    if (d >= 0x80000000u) return (n >= d) ? 1u : 0u;
    uint32_t q = 0u;
    uint32_t r = 0u;
    for (int bit = 31; bit >= 0; --bit) {
        r = (r << 1) | ((n >> bit) & 1u);
        if (r >= d) {
            r -= d;
            q |= (1u << bit);
        }
    }
    return q;
}

static inline uint32_t oc_hud_mod_u32(uint32_t n, uint32_t d) {
    if (d == 0u) return 0u;
    uint32_t q = oc_hud_div_u32(n, d);
    return n - q * d;
}

/* Compute Mazda HUD roundabout icon ID (37..48 RHT CCW, 49..60 LHT CW). */
static inline uint32_t oc_hud_roundabout_icon(int is_left_traffic, int32_t angle_deg,
                                              int32_t exit_num) {
    uint32_t k = 6u; /* 12 o'clock (straight through) default */
    if (angle_deg > 0 && angle_deg <= 360) {
        uint32_t adj = (uint32_t)angle_deg + 15u;
        k = oc_hud_mod_u32(oc_hud_div_u32(adj, 30u), 12u);
    } else if (exit_num >= 1) {
        k = (exit_num <= 3) ? ((uint32_t)exit_num * 3u) : 0u;
    }
    return (is_left_traffic ? OC_HUD_ICON_ROUNDABOUT_LHT_0 : OC_HUD_ICON_ROUNDABOUT_RHT_0) + k;
}

/*
 * Copy a bounded, RFC 3629 + libdbus-1 valid UTF-8 street name into dst.
 * Replaces ASCII line/tab controls with a single collapsed space, strips other
 * ASCII control bytes, skips invalid/overlong/surrogate/noncharacter sequences,
 * and truncates cleanly at a UTF-8 codepoint boundary <= OC_HUD_STREET_CAP - 1
 * so libdbus-1 DBUS_TYPE_STRING validation can never abort or drop the socket.
 */
static inline void oc_hud_copy_utf8(char dst[OC_HUD_STREET_CAP], const char *src, uint32_t len) {
    size_t out = 0u;
    const size_t max_out = OC_HUD_STREET_CAP - 1u;
    if (src && len > 0u) {
        size_t lim = (len < (OC_HUD_STREET_CAP * 4u)) ? (size_t)len : (OC_HUD_STREET_CAP * 4u);
        size_t pos = 0u;
        int pending_sp = 0;
        while (pos < lim) {
            uint8_t b0 = (uint8_t)src[pos];
            if (b0 == 0u) break;

            if (b0 < 0x80u) {
                ++pos;
                if (b0 == (uint8_t)'\r' || b0 == (uint8_t)'\n' || b0 == (uint8_t)'\t') {
                    if (out > 0u) pending_sp = 1;
                    continue;
                }
                if (b0 < 0x20u || b0 == 0x7fu) continue;
                size_t need_sp =
                    (pending_sp && b0 != (uint8_t)' ' && out > 0u && dst[out - 1u] != ' ') ? 1u
                                                                                           : 0u;
                if (out + need_sp + 1u > max_out) break;
                if (need_sp) dst[out++] = ' ';
                pending_sp = 0;
                dst[out++] = (char)b0;
                continue;
            }

            size_t seq_len = 0u;
            if (b0 >= 0xC2u && b0 <= 0xDFu) {
                if (pos + 1u < lim) {
                    uint8_t b1 = (uint8_t)src[pos + 1u];
                    if ((b1 & 0xC0u) == 0x80u) seq_len = 2u;
                }
            } else if (b0 >= 0xE0u && b0 <= 0xEFu) {
                if (pos + 2u < lim) {
                    uint8_t b1 = (uint8_t)src[pos + 1u];
                    uint8_t b2 = (uint8_t)src[pos + 2u];
                    if ((b1 & 0xC0u) == 0x80u && (b2 & 0xC0u) == 0x80u) {
                        uint32_t cp = ((uint32_t)(b0 & 0x0Fu) << 12) |
                                      ((uint32_t)(b1 & 0x3Fu) << 6) |
                                      (uint32_t)(b2 & 0x3Fu);
                        if (cp >= 0x800u && !(cp >= 0xD800u && cp <= 0xDFFFu) &&
                            !(cp >= 0xFDD0u && cp <= 0xFDEFu) && (cp & 0xFFFEu) != 0xFFFEu) {
                            seq_len = 3u;
                        }
                    }
                }
            } else if (b0 >= 0xF0u && b0 <= 0xF4u) {
                if (pos + 3u < lim) {
                    uint8_t b1 = (uint8_t)src[pos + 1u];
                    uint8_t b2 = (uint8_t)src[pos + 2u];
                    uint8_t b3 = (uint8_t)src[pos + 3u];
                    if ((b1 & 0xC0u) == 0x80u && (b2 & 0xC0u) == 0x80u &&
                        (b3 & 0xC0u) == 0x80u) {
                        uint32_t cp = ((uint32_t)(b0 & 0x07u) << 18) |
                                      ((uint32_t)(b1 & 0x3Fu) << 12) |
                                      ((uint32_t)(b2 & 0x3Fu) << 6) |
                                      (uint32_t)(b3 & 0x3Fu);
                        if (cp >= 0x10000u && cp <= 0x10FFFFu && (cp & 0xFFFEu) != 0xFFFEu) {
                            seq_len = 4u;
                        }
                    }
                }
            }

            if (seq_len == 0u) {
                ++pos;
                continue;
            }
            size_t need_sp = (pending_sp && out > 0u && dst[out - 1u] != ' ') ? 1u : 0u;
            if (out + need_sp + seq_len > max_out) break;
            if (need_sp) dst[out++] = ' ';
            pending_sp = 0;
            for (size_t k = 0u; k < seq_len; ++k) {
                dst[out++] = src[pos + k];
            }
            pos += seq_len;
        }
    }
    dst[out] = '\0';
}

/* Tiny no-division / no-libc ASCII formatters for /tmp/open-connect/hud-*.diag. */
static inline void oc_hud_buf_str(char *buf, size_t cap, size_t *pos, const char *s) {
    while (*s && *pos + 1u < cap) {
        buf[(*pos)++] = *s++;
    }
    if (*pos < cap) buf[*pos] = '\0';
}

static inline void oc_hud_buf_u32(char *buf, size_t cap, size_t *pos, uint32_t v) {
    char tmp[12];
    size_t n = 0u;
    do {
        uint32_t q = oc_hud_div_u32(v, 10u);
        tmp[n++] = (char)('0' + (v - q * 10u));
        v = q;
    } while (v != 0u && n < sizeof(tmp));
    while (n > 0u && *pos + 1u < cap) {
        buf[(*pos)++] = tmp[--n];
    }
    if (*pos < cap) buf[*pos] = '\0';
}

static inline void oc_hud_buf_i32(char *buf, size_t cap, size_t *pos, int32_t v) {
    uint32_t mag;
    if (v < 0) {
        if (*pos + 1u < cap) buf[(*pos)++] = '-';
        mag = (uint32_t)(-(v + 1)) + 1u;
    } else {
        mag = (uint32_t)v;
    }
    oc_hud_buf_u32(buf, cap, pos, mag);
}

static inline void oc_hud_buf_hex(char *buf, size_t cap, size_t *pos, uint32_t v) {
    char tmp[8];
    size_t n = 0u;
    do {
        uint32_t nib = v & 0xfu;
        tmp[n++] = (char)(nib < 10u ? ('0' + nib) : ('a' + (nib - 10u)));
        v >>= 4;
    } while (v != 0u && n < sizeof(tmp));
    oc_hud_buf_str(buf, cap, pos, "0x");
    while (n > 0u && *pos + 1u < cap) {
        buf[(*pos)++] = tmp[--n];
    }
    if (*pos < cap) buf[*pos] = '\0';
}

#endif
