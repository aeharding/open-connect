/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * Boot-scoped blm_nms_svc interposer for independent Wireless Android Auto
 * (aa-wireless=1 with wireless=0) on Mazda v74.
 *
 * Loaded directly by Service Manager in place of /jci/nms/blm_nms.so
 * (DT_NEEDED pulls in blm_nms.so so sm_svclauncher resolves
 * GetServiceInterfaces transparently, identical to touch-disable.so and aa.so).
 *
 * When Wireless CarPlay is disabled (wireless=0), stock libjciuianetmgmt.so
 * treats wlan0 AP mode (mode == 2) as disallowed and immediately calls
 * BLM_NMS_WIFI_SetMode_Async(100, 0) upon receiving InterfaceWiFiModeChanged
 * with mode == 2, tearing down hostapd ~550 ms after it starts.
 *
 * Suppressing the D-Bus signal broadcast for mode == 2 keeps blm_nms/NMS
 * internal AP state and Wireless Android Auto intact while leaving Wi-Fi
 * Client/Off modes (0, 1) and stock Wireless CarPlay (wireless=1) untouched.
 *
 * ELF constraint for Mazda v74 glibc 2.13:
 *  - No __attribute__((constructor)) / .init_array, no static initialized
 *    pointer tables (DT_RELCOUNT == 0, zero R_ARM_RELATIVE), no __aeabi_*
 *    runtime helpers.
 */
#include <stdint.h>

#ifndef OC_AA_NMS_HOST_TEST
#define RTLD_NEXT ((void *)-1)
extern void *dlsym(void *handle, const char *symbol);
#else
extern int mock_blm_nms_wifi_mode_changed(void *conn, const char *dest,
                                          int32_t ifc_id, int32_t mode);
#endif

typedef int (*oc_blm_nms_mode_fn)(void *conn, const char *dest,
                                  int32_t ifc_id, int32_t mode);

#ifndef OC_AA_NMS_HOST_TEST
static oc_blm_nms_mode_fn g_real_wifi_mode_changed;
#endif

__attribute__((visibility("default")))
int BLM_NMS_InterfaceWiFiModeChanged(void *conn, const char *dest,
                                     int32_t ifc_id, int32_t mode) {
    if (mode == 2) {
        return 0;
    }
#ifdef OC_AA_NMS_HOST_TEST
    return mock_blm_nms_wifi_mode_changed(conn, dest, ifc_id, mode);
#else
    oc_blm_nms_mode_fn fn = __atomic_load_n(&g_real_wifi_mode_changed, __ATOMIC_ACQUIRE);
    if (!fn) {
        fn = (oc_blm_nms_mode_fn)dlsym(RTLD_NEXT, "BLM_NMS_InterfaceWiFiModeChanged");
        if (!fn) {
            return -1;
        }
        __atomic_store_n(&g_real_wifi_mode_changed, fn, __ATOMIC_RELEASE);
    }
    return fn(conn, dest, ifc_id, mode);
#endif
}
