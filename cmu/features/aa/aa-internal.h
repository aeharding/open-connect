/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * Internal coordination between Android Auto touch (touch.c) and
 * Wireless Android Auto (wireless.c) inside the unified aa.so interposer.
 */
#ifndef OC_AA_INTERNAL_H
#define OC_AA_INTERNAL_H

#include <stddef.h>
#include <stdint.h>

#define OC_AAP_CBS_WORDS 19u

void oc_aa_zero(void *dst, size_t n);
void oc_aa_copy(void *dst, const void *src, size_t n);
size_t oc_aa_strlen(const char *s);
int oc_aa_streq(const char *a, const char *b);
void oc_aa_strlcpy(char *dst, const char *src, size_t cap);
size_t oc_aa_diag_str(char *dst, size_t cap, size_t pos, const char *s);
size_t oc_aa_diag_u32(char *dst, size_t cap, size_t pos, uint32_t v);
size_t oc_aa_diag_kv(char *dst, size_t cap, size_t pos, const char *k, uint32_t v);
int oc_aa_write_atomic_file(const char *tmp_path, const char *dst_path,
                            const char *buf, size_t len);

#if defined(OC_AA_TOUCH_HOST_TEST) && !defined(OC_AA_WIRELESS_HOST_TEST)
static inline void *oc_aa_wireless_wrap_cbs(void *cbs, void *buf[OC_AAP_CBS_WORDS],
                                            void **prev_cb_out) {
    (void)buf;
    if (prev_cb_out) *prev_cb_out = NULL;
    return cbs;
}
static inline void oc_aa_wireless_restore_cb(void *prev_cb) { (void)prev_cb; }
static inline void oc_aa_wireless_after_create(void *handle) { (void)handle; }
static inline void oc_aa_wireless_on_stop(void *handle) { (void)handle; }
static inline void oc_aa_wireless_before_destroy(void *handle) { (void)handle; }
#else
void *oc_aa_wireless_wrap_cbs(void *cbs, void *buf[OC_AAP_CBS_WORDS], void **prev_cb_out);
void oc_aa_wireless_restore_cb(void *prev_cb);
void oc_aa_wireless_after_create(void *handle);
void oc_aa_wireless_on_stop(void *handle);
void oc_aa_wireless_before_destroy(void *handle);
#endif

#if (defined(OC_AA_TOUCH_HOST_TEST) || defined(OC_AA_WIRELESS_HOST_TEST)) && !defined(OC_AA_HUD_HOST_TEST)
static inline int oc_aa_hud_enabled(void) { return 0; }
static inline void *oc_aa_hud_wrap_cbs(void *cbs, void *buf[OC_AAP_CBS_WORDS],
                                       void **prev_cb_out) {
    (void)buf;
    if (prev_cb_out) *prev_cb_out = NULL;
    return cbs;
}
static inline void oc_aa_hud_restore_cb(void *prev_cb) { (void)prev_cb; }
static inline void oc_aa_hud_after_create(void *handle) { (void)handle; }
static inline void oc_aa_hud_on_stop(void *handle) { (void)handle; }
static inline void oc_aa_hud_on_disconnect(void) {}
static inline void oc_aa_hud_before_destroy(void *handle) { (void)handle; }
#else
int oc_aa_hud_enabled(void);
void *oc_aa_hud_wrap_cbs(void *cbs, void *buf[OC_AAP_CBS_WORDS], void **prev_cb_out);
void oc_aa_hud_restore_cb(void *prev_cb);
void oc_aa_hud_after_create(void *handle);
void oc_aa_hud_on_stop(void *handle);
void oc_aa_hud_on_disconnect(void);
void oc_aa_hud_before_destroy(void *handle);
#endif

#endif
