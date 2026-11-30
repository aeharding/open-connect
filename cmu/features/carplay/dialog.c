/* SPDX-License-Identifier: AGPL-3.0-or-later */
/*
 * Boot-scoped native NoteOnUseData / NoteOnUseDataWCP disclaimer bypass for
 * Mazda v74 jciCARPLAY (#300).
 *
 * Loaded directly by Service Manager in place of blmjcicarplay.so when
 * warning=1 (DT_NEEDED pulls in blmjcicarplay.so via
 * -rpath /tmp/open-connect/feature:/jci/carplay:/jci/lib so composed
 * CarPlay HD/enhanced blmjcicarplay.so takes precedence when present, and
 * sm_svclauncher resolves GetServiceInterfaces transparently).
 *
 * When /tmp/open-connect/feature/warning.on is present, intercepts ONLY
 * com.jci.carplay.DisplayDialogSignal with dialogType == 1 (NoteOnUseData /
 * NoteOnUseDataWCP), drops the HMI signal so Opera never flashes the dialog,
 * and asynchronously sends com.jci.carplay.DisplayDialogResponse((uint32 0))
 * (Always Enable) on /tmp/dbus_hmi_socket. CancelDialog (dialogType == 0)
 * and all other signals pass through untouched.
 *
 * ELF constraint for Mazda v74 glibc 2.13:
 *  - No __attribute__((constructor)) / .init_array, no static initialized
 *    pointer tables (DT_RELCOUNT == 0, zero R_ARM_RELATIVE), no __aeabi_*
 *    runtime helpers.
 */
#include <stddef.h>
#include <stdint.h>

#ifdef OC_CARPLAY_DIALOG_HOST_TEST
#include <pthread.h>
typedef pthread_mutex_t oc_dmutex_t;
typedef pthread_t oc_dthread_t;
extern int mock_warning_enabled(void);
extern void *mock_jcidbus_signal_create(const char *path, const char *iface, const char *name);
extern int mock_jcidbus_add_ui32_param(void *container, uint32_t val);
extern int mock_jcidbus_signal_send(void *conn, void *sig);
extern void mock_jcidbus_signal_free(void *sig);
extern int mock_send_carplay_agree(void);
#else
#define RTLD_NEXT ((void *)-1)
#define OC_O_RDONLY 0
#define OC_O_CLOEXEC 02000000
#define OC_PTHREAD_CREATE_DETACHED 1

typedef struct {
    long long opaque[16];
} oc_dmutex_t;

typedef struct {
    long long opaque[16];
} oc_dattr_t;

typedef unsigned long oc_dthread_t;

typedef struct DBusConnection DBusConnection;
typedef struct DBusMessage DBusMessage;

typedef struct {
    void *p[16];
} oc_dbus_error_t;

typedef struct {
    void *p[16];
    uint32_t u[16];
} oc_dbus_iter_t;

#define OC_DBUS_TYPE_UINT32 ((int)'u')
#define OC_DBUS_TYPE_STRUCT ((int)'r')

extern void *dlsym(void *handle, const char *symbol);
extern int open(const char *path, int flags, ...);
extern int close(int fd);
extern int pthread_mutex_init(oc_dmutex_t *m, const void *attr);
extern int pthread_mutex_lock(oc_dmutex_t *m);
extern int pthread_mutex_unlock(oc_dmutex_t *m);
extern oc_dthread_t pthread_self(void);
extern int pthread_equal(oc_dthread_t a, oc_dthread_t b);
extern int pthread_attr_init(oc_dattr_t *attr);
extern int pthread_attr_setdetachstate(oc_dattr_t *attr, int state);
extern int pthread_attr_destroy(oc_dattr_t *attr);
extern int pthread_create(oc_dthread_t *t, const oc_dattr_t *attr, void *(*fn)(void *), void *arg);

extern void dbus_error_init(oc_dbus_error_t *err);
extern void dbus_error_free(oc_dbus_error_t *err);
extern uint32_t dbus_error_is_set(const oc_dbus_error_t *err);
extern DBusConnection *dbus_connection_open_private(const char *addr, oc_dbus_error_t *err);
extern void dbus_connection_close(DBusConnection *conn);
extern void dbus_connection_unref(DBusConnection *conn);
extern DBusMessage *dbus_connection_send_with_reply_and_block(
    DBusConnection *conn, DBusMessage *msg, int timeout_ms, oc_dbus_error_t *err);
extern DBusMessage *dbus_message_new_method_call(
    const char *dest, const char *path, const char *iface, const char *method);
extern void dbus_message_unref(DBusMessage *msg);
extern void dbus_message_iter_init_append(DBusMessage *msg, oc_dbus_iter_t *iter);
extern uint32_t dbus_message_iter_open_container(
    oc_dbus_iter_t *iter, int type, const char *sig, oc_dbus_iter_t *sub);
extern uint32_t dbus_message_iter_close_container(oc_dbus_iter_t *iter, oc_dbus_iter_t *sub);
extern uint32_t dbus_message_iter_append_basic(oc_dbus_iter_t *iter, int type, const void *val);
#endif

static int str_eq(const char *a, const char *b) {
    if (!a || !b) return 0;
    while (*a && *b) {
        if (*a != *b) return 0;
        ++a;
        ++b;
    }
    return *a == *b;
}

static int warning_enabled(void) {
#ifdef OC_CARPLAY_DIALOG_HOST_TEST
    return mock_warning_enabled() ? 1 : 0;
#else
    static int cached;
    int v = __atomic_load_n(&cached, __ATOMIC_ACQUIRE);
    if (v != 0) return v > 0 ? 1 : 0;
    static const char kFlag[] = "/tmp/open-connect/feature/warning.on";
    int fd = open(kFlag, OC_O_RDONLY | OC_O_CLOEXEC, 0);
    if (fd >= 0) {
        close(fd);
        __atomic_store_n(&cached, 1, __ATOMIC_RELEASE);
        return 1;
    }
    __atomic_store_n(&cached, -1, __ATOMIC_RELEASE);
    return 0;
#endif
}

typedef struct {
    int used;
    int has_type;
    uint32_t dialog_type;
    oc_dthread_t tid;
    void *sig;
} oc_cp_dlg_slot_t;

#define OC_CP_DLG_SLOTS 4

static int g_dlg_sync_state;
static oc_dmutex_t g_dlg_lock;
static oc_cp_dlg_slot_t g_dlg_slots[OC_CP_DLG_SLOTS];

static void ensure_dlg_lock(void) {
    if (__atomic_load_n(&g_dlg_sync_state, __ATOMIC_ACQUIRE) == 2) return;
    int expected = 0;
    if (__atomic_compare_exchange_n(&g_dlg_sync_state, &expected, 1, 0,
                                    __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        pthread_mutex_init(&g_dlg_lock, NULL);
        __atomic_store_n(&g_dlg_sync_state, 2, __ATOMIC_RELEASE);
        return;
    }
    while (__atomic_load_n(&g_dlg_sync_state, __ATOMIC_ACQUIRE) != 2) {
        __asm__ volatile("" ::: "memory");
    }
}

static void track_signal(void *sig) {
    ensure_dlg_lock();
    oc_dthread_t self = pthread_self();
    pthread_mutex_lock(&g_dlg_lock);
    int free_idx = -1;
    for (int i = 0; i < OC_CP_DLG_SLOTS; ++i) {
        if (g_dlg_slots[i].used && pthread_equal(g_dlg_slots[i].tid, self)) {
            g_dlg_slots[i].sig = sig;
            g_dlg_slots[i].has_type = 0;
            g_dlg_slots[i].dialog_type = 0;
            pthread_mutex_unlock(&g_dlg_lock);
            return;
        }
        if (!g_dlg_slots[i].used && free_idx < 0) free_idx = i;
    }
    if (free_idx >= 0) {
        g_dlg_slots[free_idx].used = 1;
        g_dlg_slots[free_idx].has_type = 0;
        g_dlg_slots[free_idx].dialog_type = 0;
        g_dlg_slots[free_idx].tid = self;
        g_dlg_slots[free_idx].sig = sig;
    }
    pthread_mutex_unlock(&g_dlg_lock);
}

static void record_dialog_type(uint32_t val) {
    if (__atomic_load_n(&g_dlg_sync_state, __ATOMIC_ACQUIRE) != 2) return;
    oc_dthread_t self = pthread_self();
    pthread_mutex_lock(&g_dlg_lock);
    for (int i = 0; i < OC_CP_DLG_SLOTS; ++i) {
        if (g_dlg_slots[i].used && !g_dlg_slots[i].has_type &&
            pthread_equal(g_dlg_slots[i].tid, self)) {
            g_dlg_slots[i].dialog_type = val;
            g_dlg_slots[i].has_type = 1;
            break;
        }
    }
    pthread_mutex_unlock(&g_dlg_lock);
}

static int take_signal(void *sig, uint32_t *dialog_type_out) {
    if (__atomic_load_n(&g_dlg_sync_state, __ATOMIC_ACQUIRE) != 2) return 0;
    int found = 0;
    pthread_mutex_lock(&g_dlg_lock);
    for (int i = 0; i < OC_CP_DLG_SLOTS; ++i) {
        if (g_dlg_slots[i].used && g_dlg_slots[i].sig == sig) {
            if (g_dlg_slots[i].has_type) {
                found = 1;
                if (dialog_type_out) *dialog_type_out = g_dlg_slots[i].dialog_type;
            }
            g_dlg_slots[i].used = 0;
            g_dlg_slots[i].sig = NULL;
            g_dlg_slots[i].has_type = 0;
            g_dlg_slots[i].dialog_type = 0;
            break;
        }
    }
    pthread_mutex_unlock(&g_dlg_lock);
    return found;
}

static void drop_signal(void *sig) {
    if (!sig || __atomic_load_n(&g_dlg_sync_state, __ATOMIC_ACQUIRE) != 2) return;
    pthread_mutex_lock(&g_dlg_lock);
    for (int i = 0; i < OC_CP_DLG_SLOTS; ++i) {
        if (g_dlg_slots[i].used && g_dlg_slots[i].sig == sig) {
            g_dlg_slots[i].used = 0;
            g_dlg_slots[i].sig = NULL;
            g_dlg_slots[i].has_type = 0;
            g_dlg_slots[i].dialog_type = 0;
            break;
        }
    }
    pthread_mutex_unlock(&g_dlg_lock);
}

#ifndef OC_CARPLAY_DIALOG_HOST_TEST
static void *carplay_agree_thread(void *arg) {
    (void)arg;
    static const char kHmiBus[] = "unix:path=/tmp/dbus_hmi_socket";
    static const char kDbusName[] = "org.freedesktop.DBus";
    static const char kDbusPath[] = "/org/freedesktop/DBus";
    static const char kHello[] = "Hello";
    static const char kDest[] = "com.jci.carplay";
    static const char kPath[] = "/com/jci/carplay";
    static const char kMethod[] = "DisplayDialogResponse";

    oc_dbus_error_t err;
    dbus_error_init(&err);
    DBusConnection *conn = dbus_connection_open_private(kHmiBus, &err);
    if (!conn || dbus_error_is_set(&err)) {
        dbus_error_free(&err);
        if (conn) {
            dbus_connection_close(conn);
            dbus_connection_unref(conn);
        }
        return NULL;
    }
    dbus_error_free(&err);

    DBusMessage *hello = dbus_message_new_method_call(kDbusName, kDbusPath, kDbusName, kHello);
    if (hello) {
        dbus_error_init(&err);
        DBusMessage *hrep = dbus_connection_send_with_reply_and_block(conn, hello, 1000, &err);
        dbus_message_unref(hello);
        int ok = (hrep != NULL && !dbus_error_is_set(&err));
        dbus_error_free(&err);
        if (hrep) dbus_message_unref(hrep);

        if (ok) {
            DBusMessage *msg = dbus_message_new_method_call(kDest, kPath, kDest, kMethod);
            if (msg) {
                oc_dbus_iter_t it, st;
                uint32_t always_enable = 0u;
                dbus_message_iter_init_append(msg, &it);
                if (dbus_message_iter_open_container(&it, OC_DBUS_TYPE_STRUCT, NULL, &st)) {
                    (void)dbus_message_iter_append_basic(&st, OC_DBUS_TYPE_UINT32, &always_enable);
                    (void)dbus_message_iter_close_container(&it, &st);
                    dbus_error_init(&err);
                    DBusMessage *rep =
                        dbus_connection_send_with_reply_and_block(conn, msg, 1500, &err);
                    dbus_error_free(&err);
                    if (rep) dbus_message_unref(rep);
                }
                dbus_message_unref(msg);
            }
        }
    }

    dbus_connection_close(conn);
    dbus_connection_unref(conn);
    return NULL;
}
#endif

static int spawn_carplay_agree(void) {
#ifdef OC_CARPLAY_DIALOG_HOST_TEST
    return mock_send_carplay_agree() ? 1 : 0;
#else
    oc_dattr_t attr;
    if (pthread_attr_init(&attr) != 0) return 0;
    (void)pthread_attr_setdetachstate(&attr, OC_PTHREAD_CREATE_DETACHED);
    oc_dthread_t tid = 0;
    int rc = pthread_create(&tid, &attr, carplay_agree_thread, NULL);
    (void)pthread_attr_destroy(&attr);
    return rc == 0 ? 1 : 0;
#endif
}

typedef void *(*oc_sig_create_fn)(const char *, const char *, const char *);
typedef int (*oc_add_ui32_fn)(void *, uint32_t);
typedef int (*oc_sig_send_fn)(void *, void *);
typedef void (*oc_sig_free_fn)(void *);

#ifndef OC_CARPLAY_DIALOG_HOST_TEST
static oc_sig_create_fn g_real_sig_create;
static oc_add_ui32_fn g_real_add_ui32;
static oc_sig_send_fn g_real_sig_send;
static oc_sig_free_fn g_real_sig_free;
#endif

__attribute__((visibility("default")))
void *JCIDBUS_signal_create(const char *path, const char *iface, const char *name) {
    void *sig = NULL;
#ifdef OC_CARPLAY_DIALOG_HOST_TEST
    sig = mock_jcidbus_signal_create(path, iface, name);
#else
    oc_sig_create_fn fn = __atomic_load_n(&g_real_sig_create, __ATOMIC_ACQUIRE);
    if (!fn) {
        fn = (oc_sig_create_fn)dlsym(RTLD_NEXT, "JCIDBUS_signal_create");
        if (!fn) return NULL;
        __atomic_store_n(&g_real_sig_create, fn, __ATOMIC_RELEASE);
    }
    sig = fn(path, iface, name);
#endif
    static const char kIface[] = "com.jci.carplay";
    static const char kName[] = "DisplayDialogSignal";
    if (sig && warning_enabled() && str_eq(iface, kIface) && str_eq(name, kName)) {
        track_signal(sig);
    }
    return sig;
}

__attribute__((visibility("default")))
int JCIDBUS_add_ui32_param(void *container, uint32_t val) {
    record_dialog_type(val);
#ifdef OC_CARPLAY_DIALOG_HOST_TEST
    return mock_jcidbus_add_ui32_param(container, val);
#else
    oc_add_ui32_fn fn = __atomic_load_n(&g_real_add_ui32, __ATOMIC_ACQUIRE);
    if (!fn) {
        fn = (oc_add_ui32_fn)dlsym(RTLD_NEXT, "JCIDBUS_add_ui32_param");
        if (!fn) return -1;
        __atomic_store_n(&g_real_add_ui32, fn, __ATOMIC_RELEASE);
    }
    return fn(container, val);
#endif
}

__attribute__((visibility("default")))
int JCIDBUS_signal_send(void *conn, void *sig) {
    uint32_t dialog_type = 0u;
    if (sig && take_signal(sig, &dialog_type) && dialog_type == 1u) {
        if (spawn_carplay_agree()) {
            return 0;
        }
    }
#ifdef OC_CARPLAY_DIALOG_HOST_TEST
    return mock_jcidbus_signal_send(conn, sig);
#else
    oc_sig_send_fn fn = __atomic_load_n(&g_real_sig_send, __ATOMIC_ACQUIRE);
    if (!fn) {
        fn = (oc_sig_send_fn)dlsym(RTLD_NEXT, "JCIDBUS_signal_send");
        if (!fn) return -1;
        __atomic_store_n(&g_real_sig_send, fn, __ATOMIC_RELEASE);
    }
    return fn(conn, sig);
#endif
}

__attribute__((visibility("default")))
void JCIDBUS_signal_free(void *sig) {
    drop_signal(sig);
#ifdef OC_CARPLAY_DIALOG_HOST_TEST
    mock_jcidbus_signal_free(sig);
#else
    oc_sig_free_fn fn = __atomic_load_n(&g_real_sig_free, __ATOMIC_ACQUIRE);
    if (!fn) {
        fn = (oc_sig_free_fn)dlsym(RTLD_NEXT, "JCIDBUS_signal_free");
        if (!fn) return;
        __atomic_store_n(&g_real_sig_free, fn, __ATOMIC_RELEASE);
    }
    fn(sig);
#endif
}
