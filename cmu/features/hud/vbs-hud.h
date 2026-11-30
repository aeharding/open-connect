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
    } else if (exit_num >= 1 && exit_num <= 4) {
        k = oc_hud_mod_u32((uint32_t)exit_num * 3u, 12u);
    }
    return (is_left_traffic ? OC_HUD_ICON_ROUNDABOUT_LHT_0 : OC_HUD_ICON_ROUNDABOUT_RHT_0) + k;
}

#endif
