"""Release ARM ELF hygiene and host behavioral tests for usbmgr.so (#340)."""

import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "cmu/features/usbmgr/prefer-wireless.c"
READELF = shutil.which("llvm-readelf") or (
    "/opt/homebrew/opt/llvm/bin/llvm-readelf"
    if Path("/opt/homebrew/opt/llvm/bin/llvm-readelf").exists()
    else None
)
LLD = shutil.which("ld.lld") or (
    "/opt/homebrew/opt/lld/bin/ld.lld"
    if Path("/opt/homebrew/opt/lld/bin/ld.lld").exists()
    else None
)

HOST_HARNESS = textwrap.dedent(
    r"""
    #include <assert.h>
    #include <errno.h>
    #include <pthread.h>
    #include <signal.h>
    #include <stddef.h>
    #include <stdint.h>
    #include <stdio.h>
    #include <stdlib.h>
    #include <string.h>
    #include <sys/stat.h>
    #include <unistd.h>

    #define OC_IFACE_PROBE 0
    #define OC_IFACE_PURE_MSC 1
    #define OC_IFACE_UNREADY -1
    #define OC_IFACE_MOCK_REAL -2

    struct udev { int dummy; };
    struct udev_monitor { int dummy; };
    struct udev_device {
        const char *syspath;
        const char *subsystem;
        const char *devtype;
        const char *action;
        const char *devnode;
        const char *vid;
        const char *pid;
        const char *serial;
        const char *devclass;
        struct udev_device *parent;
        int unref_count;
    };

    /* Functions under test (compiled from prefer-wireless.c with -DOC_USBMGR_HOST_TEST). */
    extern char *SerialID_BufGetWCP(
        char *buf,
        char *serial_id, uint32_t *serial_len,
        char *bt_mac, uint32_t *bt_mac_len,
        char *wf_mac, uint32_t *wf_mac_len,
        char *friendly_name, uint32_t *friendly_name_len,
        uint32_t *connect_mode, uint32_t *last_video,
        uint32_t *last_audio, uint32_t *connected_wcp);
    extern struct udev_device *udev_monitor_receive_device(struct udev_monitor *mon);
    extern struct udev_device *udev_device_new_from_syspath(struct udev *udev, const char *syspath);
    extern int oc_usbmgr_test_parse_getdents64(const uint8_t *dbuf, size_t dn,
                                               const char *usb_syspath);
    extern void oc_usbmgr_test_reset(void);

    typedef struct {
        int raw;        /* 1 = proto, 0 = short reply, -1 = open() errno, -2 = ioctl() errno */
        uint16_t proto;
        int err;
    } mock_aoa_step_t;

    static int g_flag_cp = 0;
    static int g_flag_aa = 0;
    static int g_flag_all = 0;
    static const char *g_cmdline = NULL;
    static size_t g_cmdline_len = 0;
    static mock_aoa_step_t g_aoa_default = {1, 0, 0};
    static mock_aoa_step_t g_aoa_seq[8];
    static int g_aoa_seq_len = 0;
    static int g_aoa_seq_idx = 0;
    static int g_aoa_calls = 0;
    static int g_iface_class = OC_IFACE_PROBE; /* OC_IFACE_MOCK_REAL -> real sysfs dir scan */
    static int g_usleep_calls = 0;
    static int g_wcp_force_null_at = -1;
    static int g_wcp_nul_len_macs = 0;
    static struct udev_device *g_next_dev = NULL;

    /* Optional real-pipe udev monitor queue for testing poll() loop across suppressed events. */
    typedef struct {
        struct udev_device *dev;
        int err;
    } mock_mon_item_t;
    static pthread_mutex_t g_mon_mu = PTHREAD_MUTEX_INITIALIZER;
    static int g_mon_fd = -1;
    static int g_mon_use_queue = 0;
    static mock_mon_item_t g_mon_q[64];
    static int g_mon_q_head = 0;
    static int g_mon_q_tail = 0;

    static void mon_queue_reset(int fd) {
        pthread_mutex_lock(&g_mon_mu);
        g_mon_fd = fd;
        g_mon_use_queue = (fd >= 0);
        g_mon_q_head = 0;
        g_mon_q_tail = 0;
        pthread_mutex_unlock(&g_mon_mu);
    }

    static void mon_queue_push(int write_fd, struct udev_device *dev, int err) {
        pthread_mutex_lock(&g_mon_mu);
        assert(g_mon_q_tail < 64);
        g_mon_q[g_mon_q_tail].dev = dev;
        g_mon_q[g_mon_q_tail].err = err;
        g_mon_q_tail++;
        pthread_mutex_unlock(&g_mon_mu);
        char b = 1;
        assert(write(write_fd, &b, 1) == 1);
    }

    typedef struct {
        int write_fd;
        struct udev_device *dev;
        unsigned delay_us;
    } mon_delayed_push_t;

    static void *mon_delayed_push_fn(void *arg) {
        mon_delayed_push_t *a = (mon_delayed_push_t *)arg;
        usleep(a->delay_us);
        mon_queue_push(a->write_fd, a->dev, 0);
        return NULL;
    }

    static void *mon_cancel_recv_fn(void *arg) {
        struct udev_monitor *mon = (struct udev_monitor *)arg;
        return (void *)udev_monitor_receive_device(mon);
    }

    static volatile sig_atomic_t g_sigusr1_seen = 0;
    static void mon_sigusr1_handler(int sig) {
        (void)sig;
        g_sigusr1_seen = 1;
    }

    typedef struct {
        pthread_t target;
        int write_fd;
        struct udev_device *dev;
        struct udev_device *sup_dev;
        int target_unrefs;
    } mon_eintr_arg_t;

    static void *mon_eintr_helper_fn(void *arg) {
        mon_eintr_arg_t *a = (mon_eintr_arg_t *)arg;
        for (int i = 0; i < 200; ++i) {
            if (__atomic_load_n(&a->sup_dev->unref_count, __ATOMIC_ACQUIRE) >= a->target_unrefs) {
                break;
            }
            usleep(1000u);
        }
        usleep(10000u);
        (void)pthread_kill(a->target, SIGUSR1);
        usleep(15000u);
        mon_queue_push(a->write_fd, a->dev, 0);
        return NULL;
    }

    static void set_aoa_proto(uint16_t proto) {
        g_aoa_seq_len = 0;
        g_aoa_seq_idx = 0;
        g_aoa_default.raw = 1;
        g_aoa_default.proto = proto;
        g_aoa_default.err = 0;
    }

    static void set_aoa_short_reply(void) {
        g_aoa_seq_len = 0;
        g_aoa_seq_idx = 0;
        g_aoa_default.raw = 0;
        g_aoa_default.proto = 0;
        g_aoa_default.err = 0;
    }

    static void set_aoa_open_err(int err) {
        g_aoa_seq_len = 0;
        g_aoa_seq_idx = 0;
        g_aoa_default.raw = -1;
        g_aoa_default.proto = 0;
        g_aoa_default.err = err;
    }

    static void set_aoa_ioctl_err(int err) {
        g_aoa_seq_len = 0;
        g_aoa_seq_idx = 0;
        g_aoa_default.raw = -2;
        g_aoa_default.proto = 0;
        g_aoa_default.err = err;
    }

    static void set_aoa_seq(const mock_aoa_step_t *steps, int count) {
        assert(count >= 0 && count <= 8);
        for (int i = 0; i < count; ++i) g_aoa_seq[i] = steps[i];
        g_aoa_seq_len = count;
        g_aoa_seq_idx = 0;
    }

    /* Syspath registry so mock udev_device_get_parent_with_subsystem_devtype()
     * genuinely calls the interposed udev_device_new_from_syspath(), matching real libudev. */
    #define MAX_MOCK_DEVS 32
    static struct udev_device *g_registry[MAX_MOCK_DEVS];
    static int g_registry_count = 0;

    static void register_dev(struct udev_device *d) {
        assert(g_registry_count < MAX_MOCK_DEVS);
        g_registry[g_registry_count++] = d;
    }

    static struct udev_device *lookup_dev(const char *syspath) {
        if (!syspath) return NULL;
        for (int i = 0; i < g_registry_count; ++i) {
            if (g_registry[i] && g_registry[i]->syspath &&
                strcmp(g_registry[i]->syspath, syspath) == 0) {
                return g_registry[i];
            }
        }
        return NULL;
    }

    /* Simulated 14-slot WCP table decoded by mock_SerialID_BufGetWCP. */
    typedef struct {
        const char *serial;
        const char *bt_mac;
        const char *wf_mac;
        uint32_t connected_wcp;
    } mock_wcp_slot_t;
    static mock_wcp_slot_t g_slots[14];
    static char g_wcp_buf[15];

    /* Optional callback invoked on the Nth oc_test_usleep to simulate async D-Bus arrival. */
    static void (*g_on_usleep)(int call_idx) = NULL;

    int oc_test_flag_cp(void) { return g_flag_cp; }
    int oc_test_flag_aa(void) { return g_flag_aa; }
    int oc_test_flag_all(void) { return g_flag_all; }
    size_t oc_test_read_cmdline(char *buf, size_t cap) {
        if (!g_cmdline || g_cmdline_len == 0) return 0;
        size_t n = g_cmdline_len < cap ? g_cmdline_len : cap;
        memcpy(buf, g_cmdline, n);
        return n;
    }
    int oc_test_probe_aoa(const char *devnode, uint16_t *proto_out, int *err_out) {
        (void)devnode;
        g_aoa_calls++;
        mock_aoa_step_t step = g_aoa_default;
        if (g_aoa_seq_len > 0) {
            int idx = g_aoa_seq_idx < g_aoa_seq_len ? g_aoa_seq_idx : g_aoa_seq_len - 1;
            step = g_aoa_seq[idx];
            g_aoa_seq_idx++;
        }
        *proto_out = step.proto;
        *err_out = step.err;
        return step.raw;
    }
    int oc_test_classify_interfaces(const char *syspath) {
        (void)syspath;
        return g_iface_class;
    }
    void oc_test_usleep(unsigned usec) {
        (void)usec;
        int call_idx = __atomic_add_fetch(&g_usleep_calls, 1, __ATOMIC_SEQ_CST);
        if (g_on_usleep) g_on_usleep(call_idx);
    }

    char *mock_SerialID_BufGetWCP(
        char *buf,
        char *serial_id, uint32_t *serial_len,
        char *bt_mac, uint32_t *bt_mac_len,
        char *wf_mac, uint32_t *wf_mac_len,
        char *friendly_name, uint32_t *friendly_name_len,
        uint32_t *connect_mode, uint32_t *last_video,
        uint32_t *last_audio, uint32_t *connected_wcp) {
        if (!buf) return NULL;
        ptrdiff_t idx = buf - g_wcp_buf;
        assert(idx >= 0 && idx < 14);
        if (g_wcp_force_null_at == (int)idx) {
            /* Simulate error leaving garbage in caller stack buffers. */
            strcpy(serial_id, "GARBAGE");
            *serial_len = 7;
            strcpy(bt_mac, "AA:BB:CC:DD:EE:FF");
            *bt_mac_len = 17;
            strcpy(wf_mac, "AA:BB:CC:DD:EE:FE");
            *wf_mac_len = 17;
            *connected_wcp = 1;
            return NULL;
        }
        mock_wcp_slot_t *s = &g_slots[idx];
        if (s->serial && s->serial[0]) {
            strncpy(serial_id, s->serial, 103);
            serial_id[103] = '\0';
            *serial_len = (uint32_t)strlen(serial_id);
        } else {
            serial_id[0] = '\0';
            *serial_len = 0;
        }
        if (s->bt_mac && s->bt_mac[0]) {
            strncpy(bt_mac, s->bt_mac, 19);
            bt_mac[19] = '\0';
            *bt_mac_len = (uint32_t)strlen(bt_mac);
        } else {
            bt_mac[0] = '\0';
            *bt_mac_len = g_wcp_nul_len_macs ? 1u : 0u;
        }
        if (s->wf_mac && s->wf_mac[0]) {
            strncpy(wf_mac, s->wf_mac, 19);
            wf_mac[19] = '\0';
            *wf_mac_len = (uint32_t)strlen(wf_mac);
        } else {
            wf_mac[0] = '\0';
            *wf_mac_len = g_wcp_nul_len_macs ? 1u : 0u;
        }
        friendly_name[0] = '\0';
        *friendly_name_len = 0;
        *connect_mode = 1;
        *last_video = 0;
        *last_audio = 0;
        *connected_wcp = s->connected_wcp;
        return buf + 1;
    }

    struct udev_device *mock_udev_monitor_receive_device(struct udev_monitor *mon) {
        (void)mon;
        pthread_mutex_lock(&g_mon_mu);
        if (!g_mon_use_queue) {
            pthread_mutex_unlock(&g_mon_mu);
            return g_next_dev;
        }
        int fd = g_mon_fd;
        if (g_mon_q_head >= g_mon_q_tail) {
            pthread_mutex_unlock(&g_mon_mu);
            errno = EAGAIN;
            return NULL;
        }
        mock_mon_item_t item = g_mon_q[g_mon_q_head++];
        pthread_mutex_unlock(&g_mon_mu);
        if (fd >= 0) {
            char b = 0;
            ssize_t r = read(fd, &b, 1);
            (void)r;
        }
        if (item.err) errno = item.err;
        return item.dev;
    }
    int udev_monitor_get_fd(struct udev_monitor *mon) {
        (void)mon;
        pthread_mutex_lock(&g_mon_mu);
        int fd = g_mon_fd;
        pthread_mutex_unlock(&g_mon_mu);
        return fd;
    }
    struct udev_device *mock_udev_device_new_from_syspath(struct udev *udev, const char *syspath) {
        (void)udev;
        struct udev_device *d = lookup_dev(syspath);
        return d ? d : g_next_dev;
    }
    struct udev_device *udev_device_unref(struct udev_device *dev) {
        if (dev) __atomic_add_fetch(&dev->unref_count, 1, __ATOMIC_RELAXED);
        return NULL;
    }
    const char *udev_device_get_syspath(struct udev_device *dev) { return dev ? dev->syspath : NULL; }
    const char *udev_device_get_subsystem(struct udev_device *dev) { return dev ? dev->subsystem : NULL; }
    const char *udev_device_get_devtype(struct udev_device *dev) { return dev ? dev->devtype : NULL; }
    const char *udev_device_get_action(struct udev_device *dev) { return dev ? dev->action : NULL; }
    const char *udev_device_get_devnode(struct udev_device *dev) { return dev ? dev->devnode : NULL; }
    const char *udev_device_get_sysattr_value(struct udev_device *dev, const char *attr) {
        if (!dev || !attr) return NULL;
        if (strcmp(attr, "idVendor") == 0) return dev->vid;
        if (strcmp(attr, "idProduct") == 0) return dev->pid;
        if (strcmp(attr, "serial") == 0) return dev->serial;
        if (strcmp(attr, "bDeviceClass") == 0) return dev->devclass;
        return NULL;
    }
    /* Realistic libudev parent lookup: walks ancestors via the INTERPOSED
     * udev_device_new_from_syspath(). If reentrancy is NOT guarded, suppressed
     * ancestors return NULL and get skipped straight to the parent hub! */
    struct udev_device *udev_device_get_parent_with_subsystem_devtype(
        struct udev_device *dev, const char *subsystem, const char *devtype) {
        struct udev_device *cur = dev ? dev->parent : NULL;
        while (cur) {
            struct udev_device *resolved = udev_device_new_from_syspath(NULL, cur->syspath);
            if (resolved) {
                int sub_ok = !subsystem || (resolved->subsystem && strcmp(resolved->subsystem, subsystem) == 0);
                int dt_ok = !devtype || (resolved->devtype && strcmp(resolved->devtype, devtype) == 0);
                if (sub_ok && dt_ok) return resolved;
            }
            cur = cur->parent;
        }
        return NULL;
    }

    static void deliver_wcp_table_n(int count) {
        char *cur = g_wcp_buf;
        for (int i = 0; i < count; ++i) {
            char sid[104], bmac[20], wmac[20], fname[256];
            uint32_t slen = 0, blen = 0, wlen = 0, flen = 0, cm = 0, lv = 0, la = 0, cw = 0;
            cur = SerialID_BufGetWCP(cur, sid, &slen, bmac, &blen, wmac, &wlen, fname, &flen, &cm, &lv, &la, &cw);
            if (!cur) break;
        }
    }

    static void deliver_wcp_table(void) { deliver_wcp_table_n(14); }

    static void async_deliver_on_3rd_wait(int call_idx) {
        if (call_idx == 3) {
            deliver_wcp_table();
        }
    }

    static void write_text_file(const char *path, const char *text) {
        FILE *f = fopen(path, "w");
        assert(f != NULL);
        fputs(text, f);
        fclose(f);
    }

    static const char *g_settle_iface_dir = NULL;
    static const char *g_settle_cls_text = NULL;
    static int g_settle_at_sleep = 0;

    static void settle_iface_on_sleep(int call_idx) {
        if (call_idx == g_settle_at_sleep && g_settle_iface_dir && g_settle_cls_text) {
            assert(mkdir(g_settle_iface_dir, 0700) == 0);
            char cls_path[360];
            snprintf(cls_path, sizeof(cls_path), "%s/bInterfaceClass", g_settle_iface_dir);
            write_text_file(cls_path, g_settle_cls_text);
        }
    }

    static size_t append_dirent64(uint8_t *buf, size_t pos, size_t cap,
                                  uint8_t dtype, const char *name) {
        size_t nlen = strlen(name);
        size_t raw = 19u + nlen + 1u;
        size_t reclen = (raw + 7u) & ~7u;
        assert(pos + reclen <= cap);
        memset(buf + pos, 0, reclen);
        buf[pos + 16u] = (uint8_t)(reclen & 0xffu);
        buf[pos + 17u] = (uint8_t)((reclen >> 8) & 0xffu);
        buf[pos + 18u] = dtype;
        memcpy(buf + pos + 19u, name, nlen + 1u);
        return pos + reclen;
    }

    /* Multithreaded coldplug 3-state wait harness (Finding #4). */
    static pthread_mutex_t g_mt_mu = PTHREAD_MUTEX_INITIALIZER;
    static pthread_cond_t g_mt_cv = PTHREAD_COND_INITIALIZER;
    static int g_mt_mode = 0;
    static pthread_t g_mt_leader_tid;
    static int g_mt_leader_in_sleep = 0;
    static int g_mt_follower_in_sleep = 0;
    static int g_mt_leader_sleeps = 0;
    static int g_mt_follower_sleeps = 0;
    static int g_mt_leader_done = 0;
    static int g_mt_release = 0;

    static void mt_on_usleep(int call_idx) {
        (void)call_idx;
        pthread_mutex_lock(&g_mt_mu);
        int is_leader = pthread_equal(pthread_self(), g_mt_leader_tid);
        if (is_leader) {
            g_mt_leader_sleeps++;
            if (!g_mt_leader_in_sleep) {
                g_mt_leader_in_sleep = 1;
                pthread_cond_broadcast(&g_mt_cv);
            }
            if (g_mt_mode == 1) {
                while (!g_mt_follower_in_sleep) {
                    pthread_cond_wait(&g_mt_cv, &g_mt_mu);
                }
                if (!g_mt_release) {
                    pthread_mutex_unlock(&g_mt_mu);
                    deliver_wcp_table();
                    pthread_mutex_lock(&g_mt_mu);
                    g_mt_release = 1;
                    pthread_cond_broadcast(&g_mt_cv);
                }
            } else if (g_mt_mode == 2) {
                while (!g_mt_follower_in_sleep) {
                    pthread_cond_wait(&g_mt_cv, &g_mt_mu);
                }
            }
        } else {
            g_mt_follower_sleeps++;
            if (!g_mt_follower_in_sleep) {
                g_mt_follower_in_sleep = 1;
                pthread_cond_broadcast(&g_mt_cv);
            }
            if (g_mt_mode == 1) {
                while (!g_mt_release) {
                    pthread_cond_wait(&g_mt_cv, &g_mt_mu);
                }
            } else if (g_mt_mode == 2) {
                while (!g_mt_leader_done) {
                    pthread_cond_wait(&g_mt_cv, &g_mt_mu);
                }
            }
        }
        pthread_mutex_unlock(&g_mt_mu);
    }

    typedef struct {
        struct udev *u;
        const char *syspath;
        struct udev_device *result;
        int is_leader;
    } mt_worker_arg_t;

    static void *mt_lookup_worker(void *arg) {
        mt_worker_arg_t *w = (mt_worker_arg_t *)arg;
        if (w->is_leader) {
            pthread_mutex_lock(&g_mt_mu);
            g_mt_leader_tid = pthread_self();
            pthread_mutex_unlock(&g_mt_mu);
        } else {
            pthread_mutex_lock(&g_mt_mu);
            while (!g_mt_leader_in_sleep) {
                pthread_cond_wait(&g_mt_cv, &g_mt_mu);
            }
            pthread_mutex_unlock(&g_mt_mu);
        }
        w->result = udev_device_new_from_syspath(w->u, w->syspath);
        if (w->is_leader) {
            pthread_mutex_lock(&g_mt_mu);
            g_mt_leader_done = 1;
            pthread_cond_broadcast(&g_mt_cv);
            pthread_mutex_unlock(&g_mt_mu);
        }
        return NULL;
    }

    static void reset_all(int cp, int aa) {
        oc_usbmgr_test_reset();
        g_flag_cp = cp;
        g_flag_aa = aa;
        g_cmdline = NULL;
        g_cmdline_len = 0;
        set_aoa_proto(0);
        g_aoa_calls = 0;
        g_iface_class = OC_IFACE_PROBE;
        g_usleep_calls = 0;
        g_wcp_force_null_at = -1;
        g_wcp_nul_len_macs = 0;
        g_on_usleep = NULL;
        g_settle_iface_dir = NULL;
        g_settle_cls_text = NULL;
        g_settle_at_sleep = 0;
        g_mt_mode = 0;
        g_mt_leader_in_sleep = 0;
        g_mt_follower_in_sleep = 0;
        g_mt_leader_sleeps = 0;
        g_mt_follower_sleeps = 0;
        g_mt_leader_done = 0;
        g_mt_release = 0;
        g_next_dev = NULL;
        g_registry_count = 0;
        memset(g_slots, 0, sizeof(g_slots));
    }

    int main(int argc, char **argv) {
        assert(argc == 2);
        const char *sysfs_tmp = argv[1];
        struct udev u = {0};
        struct udev_monitor m = {0};

        struct udev_device root_hub = {
            .syspath = "/sys/devices/platform/fsl-ehci.0/usb1",
            .subsystem = "usb", .devtype = "usb_device", .action = NULL,
            .vid = "1d6b", .pid = "0002", .devclass = "09",
        };
        struct udev_device parent_hub = {
            .syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1",
            .subsystem = "usb", .devtype = "usb_device", .action = NULL,
            .vid = "0508", .pid = "b002", .devclass = "09", .parent = &root_hub,
        };

        /* 1. Paired WCP iPhone suppressed (incl. post-2018 hyphenated UDID);
         *    wired-only & unpaired guest iPhones pass through. */
        reset_all(1, 0);
        g_slots[0].serial = "4aa23c7224012d49991cabaf0ba031c4b6a70dc9";
        g_slots[0].bt_mac = "58:E2:8F:45:90:A9";
        g_slots[0].wf_mac = "58:E2:8F:45:90:A8";
        g_slots[0].connected_wcp = 0;
        g_slots[1].serial = "wiredonly0000000000000000000000000000000";
        g_slots[1].connected_wcp = 0;
        g_slots[2].serial = "00008110-001234567890ABCD"; /* post-2018 hyphenated UDID */
        g_slots[2].bt_mac = "AA:BB:CC:DD:EE:01";
        g_slots[2].wf_mac = "AA:BB:CC:DD:EE:02";
        g_wcp_nul_len_macs = 1; /* NUL-inclusive len=1 for empty MACs must NOT mark wired-only as WCP! */
        deliver_wcp_table();

        struct udev_device iphone_a = {
            .syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.1",
            .subsystem = "usb", .devtype = "usb_device", .action = "add",
            .devnode = "/dev/bus/usb/001/010",
            .vid = "05ac", .pid = "12a8",
            .serial = "4AA23C7224012D49991CABAF0BA031C4B6A70DC9",
            .devclass = "00", .parent = &parent_hub,
        };
        struct udev_device iphone_a_iface = {
            .syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.1/1-1.1:1.3",
            .subsystem = "usb", .devtype = "usb_interface", .action = "add",
            .parent = &iphone_a,
        };
        struct udev_device iphone_a_hid = {
            .syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.1/1-1.1:1.3/hidraw/hidraw0",
            .subsystem = "hidraw", .devtype = NULL, .action = "add",
            .parent = &iphone_a_iface,
        };
        register_dev(&root_hub);
        register_dev(&parent_hub);
        register_dev(&iphone_a);
        register_dev(&iphone_a_iface);
        register_dev(&iphone_a_hid);

        /* Enumerate root_hub (1d6b) and parent_hub (0508:b002, class 09) FIRST, matching real
         * CUDevEnumerator boot order! Neither hub may poison g_allowed for downstream phones! */
        assert(udev_device_new_from_syspath(&u, root_hub.syspath) == &root_hub);
        assert(udev_device_new_from_syspath(&u, parent_hub.syspath) == &parent_hub);

        /* Coldplug CHILD-BEFORE-PARENT order: exercises PLT reentrancy guard in
         * udev_device_get_parent_with_subsystem_devtype() -> udev_device_new_from_syspath()
         * AND proves enumerated ancestor hubs do NOT short-circuit child suppression! */
        iphone_a_hid.action = NULL;
        iphone_a_hid.unref_count = 0;
        assert(udev_device_new_from_syspath(&u, iphone_a_hid.syspath) == NULL);
        assert(iphone_a_hid.unref_count == 1);
        assert(iphone_a.unref_count == 0); /* parent lookup must NOT unref/corrupt iphone_a */

        /* Root attach + child hotplug suppressed. */
        iphone_a.action = "add";
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(iphone_a.unref_count == 1);
        iphone_a_hid.action = "add";
        iphone_a_hid.unref_count = 0;
        g_next_dev = &iphone_a_hid;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(iphone_a_hid.unref_count == 1);

        /* Post-2018 unhyphenated USB serial matches hyphenated WCP UDID. */
        struct udev_device iphone_modern = iphone_a;
        iphone_modern.serial = "00008110001234567890abcd";
        iphone_modern.unref_count = 0;
        g_next_dev = &iphone_modern;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(iphone_modern.unref_count == 1);

        /* Plugging guest iPhone B on SAME port 1-1.1 (even if remove missed) passes through! */
        struct udev_device iphone_b = {
            .syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.1",
            .subsystem = "usb", .devtype = "usb_device", .action = "add",
            .devnode = "/dev/bus/usb/001/011",
            .vid = "05ac", .pid = "12a8",
            .serial = "guest00000000000000000000000000000000000",
            .devclass = "00", .parent = &parent_hub,
        };
        g_next_dev = &iphone_b;
        assert(udev_monitor_receive_device(&m) == &iphone_b);
        assert(iphone_b.unref_count == 0);

        /* Wired-only iPhone (NUL-len=1 empty MACs, connectedWCP=0) passes through! */
        struct udev_device iphone_wired_only = iphone_b;
        iphone_wired_only.serial = "wiredonly0000000000000000000000000000000";
        g_next_dev = &iphone_wired_only;
        assert(udev_monitor_receive_device(&m) == &iphone_wired_only);

        /* 1b. SerialID_BufGetWCP error (NULL) & interrupted partial scan must NOT wipe valid table! */
        g_wcp_force_null_at = 0;
        deliver_wcp_table();
        g_wcp_force_null_at = -1;
        /* Interrupted 5-slot scan with empty slots must NOT commit partial table! */
        mock_wcp_slot_t saved_slot0 = g_slots[0];
        memset(g_slots, 0, sizeof(g_slots));
        deliver_wcp_table_n(5);
        /* iPhone A MUST still be suppressed (prior committed table preserved)! */
        iphone_a.action = "add";
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(iphone_a.unref_count == 1);
        g_slots[0] = saved_slot0;

        /* Child remove then parent remove both suppressed & cleared; next remove passes through. */
        iphone_a_hid.action = "remove";
        iphone_a_hid.unref_count = 0;
        g_next_dev = &iphone_a_hid;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(iphone_a_hid.unref_count == 1);
        iphone_a.action = "remove";
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(iphone_a.unref_count == 1);
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_monitor_receive_device(&m) == &iphone_a);

        /* Full 14-slot unpairing refresh allows iPhone A wired CarPlay again. */
        memset(g_slots, 0, sizeof(g_slots));
        deliver_wcp_table();
        iphone_a.action = "add";
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_monitor_receive_device(&m) == &iphone_a);
        assert(iphone_a.unref_count == 0);

        /* 2. Coldplug race: iPhone A child arrives BEFORE first SerialID_BufGetWCP -> still waits once! */
        reset_all(1, 0);
        register_dev(&root_hub);
        register_dev(&parent_hub);
        register_dev(&iphone_a);
        register_dev(&iphone_a_iface);
        register_dev(&iphone_a_hid);
        assert(udev_device_new_from_syspath(&u, root_hub.syspath) == &root_hub);
        assert(udev_device_new_from_syspath(&u, parent_hub.syspath) == &parent_hub);
        g_slots[0].serial = "4aa23c7224012d49991cabaf0ba031c4b6a70dc9";
        g_slots[0].connected_wcp = 1;
        g_on_usleep = async_deliver_on_3rd_wait;
        iphone_a_hid.action = NULL;
        iphone_a_hid.unref_count = 0;
        assert(udev_device_new_from_syspath(&u, iphone_a_hid.syspath) == NULL);
        assert(g_usleep_calls == 3);
        assert(iphone_a_hid.unref_count == 1);

        /* 2b. One-shot coldplug wait exhaustion with g_wcp_loaded==0 must fail open
         *     WITHOUT sleeping again AND WITHOUT swallowing remove once exposed! */
        reset_all(1, 0);
        register_dev(&parent_hub);
        register_dev(&iphone_a);
        register_dev(&iphone_a_iface);
        register_dev(&iphone_a_hid);
        iphone_a.action = "add";
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_monitor_receive_device(&m) == &iphone_a);
        assert(g_usleep_calls == 75);
        /* Child event and second attach must NOT sleep again while g_wcp_loaded==0. */
        iphone_a_hid.action = "add";
        iphone_a_hid.unref_count = 0;
        g_next_dev = &iphone_a_hid;
        assert(udev_monitor_receive_device(&m) == &iphone_a_hid);
        assert(g_usleep_calls == 75);
        iphone_a.action = "add";
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_monitor_receive_device(&m) == &iphone_a);
        assert(g_usleep_calls == 75);
        /* Once SerialID_BufGetWCP delivers iPhone A as paired, this ALREADY-EXPOSED
         * physical plug session finishes cleanly so remove is NEVER swallowed! */
        g_slots[0].serial = "4aa23c7224012d49991cabaf0ba031c4b6a70dc9";
        g_slots[0].bt_mac = "58:E2:8F:45:90:A9";
        g_slots[0].wf_mac = "58:E2:8F:45:90:A8";
        deliver_wcp_table();
        iphone_a_hid.action = "add";
        iphone_a_hid.unref_count = 0;
        g_next_dev = &iphone_a_hid;
        assert(udev_monitor_receive_device(&m) == &iphone_a_hid);
        assert(g_usleep_calls == 75);
        iphone_a_hid.action = "remove";
        g_next_dev = &iphone_a_hid;
        assert(udev_monitor_receive_device(&m) == &iphone_a_hid);
        iphone_a.action = "remove";
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_monitor_receive_device(&m) == &iphone_a);
        assert(iphone_a.unref_count == 0);
        /* Next physical attach suppresses cleanly from add through remove! */
        iphone_a.action = "add";
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(iphone_a.unref_count == 1);
        iphone_a_hid.action = "add";
        iphone_a_hid.unref_count = 0;
        g_next_dev = &iphone_a_hid;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(iphone_a_hid.unref_count == 1);
        iphone_a.action = "remove";
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(iphone_a.unref_count == 1);

        /* 2b-child: Coldplug child-before-parent wait exhaustion does NOT expose root or
         * poison g_allowed; once WCP loads, root coldplug lookup suppresses immediately! */
        reset_all(1, 0);
        register_dev(&parent_hub);
        register_dev(&iphone_a);
        register_dev(&iphone_a_iface);
        register_dev(&iphone_a_hid);
        iphone_a_hid.action = NULL;
        iphone_a_hid.unref_count = 0;
        assert(udev_device_new_from_syspath(&u, iphone_a_hid.syspath) == &iphone_a_hid);
        assert(g_usleep_calls == 75);
        g_slots[0].serial = "4aa23c7224012d49991cabaf0ba031c4b6a70dc9";
        g_slots[0].bt_mac = "58:E2:8F:45:90:A9";
        g_slots[0].wf_mac = "58:E2:8F:45:90:A8";
        deliver_wcp_table();
        iphone_a.action = NULL;
        iphone_a.unref_count = 0;
        assert(udev_device_new_from_syspath(&u, iphone_a.syspath) == NULL);
        assert(iphone_a.unref_count == 1);
        assert(g_usleep_calls == 75);
        iphone_a.action = "remove";
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(iphone_a.unref_count == 1);

        /* 2c. Mid-drive WCP pairing: active exposed plug session MUST deliver remove cleanly
         *     (never phantom-stick DeviceIAP2), then NEXT attach suppresses from add..remove! */
        reset_all(1, 0);
        deliver_wcp_table(); /* g_wcp_loaded==1, 0 paired devices */
        struct udev_device iphone_b_hid = {
            .syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.1/1-1.1:1.3/hidraw/hidraw1",
            .subsystem = "hidraw", .devtype = NULL, .action = "add",
            .parent = &iphone_b,
        };
        register_dev(&parent_hub);
        register_dev(&iphone_b);
        register_dev(&iphone_b_hid);
        iphone_b.action = "add";
        iphone_b.unref_count = 0;
        g_next_dev = &iphone_b;
        assert(udev_monitor_receive_device(&m) == &iphone_b);
        /* Unpaired while g_wcp_loaded==1 -> cached in g_allowed & g_exposed; child passes. */
        iphone_b_hid.action = "add";
        iphone_b_hid.unref_count = 0;
        g_next_dev = &iphone_b_hid;
        assert(udev_monitor_receive_device(&m) == &iphone_b_hid);
        /* Pair iphone_b mid-drive -> commits WCP table & clears g_allowed, keeps g_exposed! */
        g_slots[0].serial = "guest00000000000000000000000000000000000";
        g_slots[0].bt_mac = "11:22:33:44:55:66";
        g_slots[0].wf_mac = "11:22:33:44:55:67";
        deliver_wcp_table();
        /* Active plug session finishes cleanly (change, child, syspath, and remove pass)! */
        iphone_b.action = "change";
        iphone_b.unref_count = 0;
        g_next_dev = &iphone_b;
        assert(udev_monitor_receive_device(&m) == &iphone_b);
        iphone_b_hid.action = "add";
        iphone_b_hid.unref_count = 0;
        g_next_dev = &iphone_b_hid;
        assert(udev_monitor_receive_device(&m) == &iphone_b_hid);
        iphone_b.action = NULL;
        iphone_b.unref_count = 0;
        assert(udev_device_new_from_syspath(&u, iphone_b.syspath) == &iphone_b);
        iphone_b_hid.action = "remove";
        g_next_dev = &iphone_b_hid;
        assert(udev_monitor_receive_device(&m) == &iphone_b_hid);
        iphone_b.action = "remove";
        iphone_b.unref_count = 0;
        g_next_dev = &iphone_b;
        assert(udev_monitor_receive_device(&m) == &iphone_b);
        assert(iphone_b.unref_count == 0);
        /* Next physical attach suppresses cleanly from add through remove! */
        iphone_b.action = "add";
        iphone_b.unref_count = 0;
        g_next_dev = &iphone_b;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(iphone_b.unref_count == 1);
        iphone_b_hid.action = "add";
        iphone_b_hid.unref_count = 0;
        g_next_dev = &iphone_b_hid;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(iphone_b_hid.unref_count == 1);
        iphone_b.action = "remove";
        iphone_b.unref_count = 0;
        g_next_dev = &iphone_b;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(iphone_b.unref_count == 1);
        iphone_b.action = "add";

        /* 2c-child: Unpaired coldplug child cached in g_allowed (root NOT exposed yet) ->
         * mid-drive WCP commit clears g_allowed so root lookup suppresses immediately! */
        reset_all(1, 0);
        deliver_wcp_table(); /* 0 paired */
        register_dev(&parent_hub);
        register_dev(&iphone_b);
        register_dev(&iphone_b_hid);
        iphone_b_hid.action = NULL;
        assert(udev_device_new_from_syspath(&u, iphone_b_hid.syspath) == &iphone_b_hid);
        g_slots[0].serial = "guest00000000000000000000000000000000000";
        g_slots[0].bt_mac = "11:22:33:44:55:66";
        g_slots[0].wf_mac = "11:22:33:44:55:67";
        deliver_wcp_table();
        iphone_b.action = NULL;
        iphone_b.unref_count = 0;
        assert(udev_device_new_from_syspath(&u, iphone_b.syspath) == NULL);
        assert(iphone_b.unref_count == 1);
        iphone_b.action = "add";

        /* 2d. 3-state atomic coldplug wait (Finding #4): concurrent threads wait until
         *     g_wcp_loaded==1 || state==DONE without extending the single 1.5 s deadline! */
        struct udev_device iphone_mt1 = iphone_a;
        iphone_mt1.syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.1";
        iphone_mt1.action = NULL;
        struct udev_device iphone_mt2 = iphone_a;
        iphone_mt2.syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.2";
        iphone_mt2.action = NULL;
        struct udev_device iphone_mt3 = iphone_a;
        iphone_mt3.syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.3";
        iphone_mt3.action = NULL;

        /* 2d-hit: WCP arrives mid-wait -> BOTH leader and concurrent follower suppress! */
        reset_all(1, 0);
        register_dev(&parent_hub);
        register_dev(&iphone_mt1);
        register_dev(&iphone_mt2);
        iphone_mt1.unref_count = 0;
        iphone_mt2.unref_count = 0;
        g_slots[0].serial = "4aa23c7224012d49991cabaf0ba031c4b6a70dc9";
        g_slots[0].connected_wcp = 1;
        g_mt_mode = 1;
        g_on_usleep = mt_on_usleep;
        mt_worker_arg_t w1 = {&u, iphone_mt1.syspath, NULL, 1};
        mt_worker_arg_t w2 = {&u, iphone_mt2.syspath, NULL, 0};
        pthread_t t1, t2;
        assert(pthread_create(&t1, NULL, mt_lookup_worker, &w1) == 0);
        assert(pthread_create(&t2, NULL, mt_lookup_worker, &w2) == 0);
        assert(pthread_join(t1, NULL) == 0);
        assert(pthread_join(t2, NULL) == 0);
        assert(w1.result == NULL && w2.result == NULL);
        assert(iphone_mt1.unref_count == 1 && iphone_mt2.unref_count == 1);
        assert(g_mt_leader_sleeps == 1 && g_mt_follower_sleeps == 1);

        /* 2d-timeout: WCP never arrives -> follower joins leader, wakes as soon as leader
         * sets DONE (1 sleep, NOT 75 extra), and 3rd thread sleeps 0 times! */
        reset_all(1, 0);
        register_dev(&parent_hub);
        register_dev(&iphone_mt1);
        register_dev(&iphone_mt2);
        register_dev(&iphone_mt3);
        iphone_mt1.unref_count = 0;
        iphone_mt2.unref_count = 0;
        g_mt_mode = 2;
        g_on_usleep = mt_on_usleep;
        w1 = (mt_worker_arg_t){&u, iphone_mt1.syspath, NULL, 1};
        w2 = (mt_worker_arg_t){&u, iphone_mt2.syspath, NULL, 0};
        assert(pthread_create(&t1, NULL, mt_lookup_worker, &w1) == 0);
        assert(pthread_create(&t2, NULL, mt_lookup_worker, &w2) == 0);
        assert(pthread_join(t1, NULL) == 0);
        assert(pthread_join(t2, NULL) == 0);
        assert(w1.result == &iphone_mt1 && w2.result == &iphone_mt2);
        assert(g_mt_leader_sleeps == 75);
        assert(g_mt_follower_sleeps == 1);
        assert(g_usleep_calls == 76);
        g_on_usleep = NULL;
        assert(udev_device_new_from_syspath(&u, iphone_mt3.syspath) == &iphone_mt3);
        assert(g_usleep_calls == 76);
        iphone_mt1.action = "remove";
        g_next_dev = &iphone_mt1;
        assert(udev_monitor_receive_device(&m) == &iphone_mt1);
        iphone_mt2.action = "remove";
        g_next_dev = &iphone_mt2;
        assert(udev_monitor_receive_device(&m) == &iphone_mt2);

        /* 3. Factory-WCP mode: cp flag off, '-a wcp' in /proc/self/cmdline -> coldplug waits too! */
        reset_all(0, 0);
        static const char wcp_cmdline[] =
            "/jci/sm/sm_svclauncher\0-l\0jciUSBMGR\0/tmp/open-connect/feature/usbmgr.so\0""0\0-a\0wcp\0";
        g_cmdline = wcp_cmdline;
        g_cmdline_len = sizeof(wcp_cmdline) - 1;
        g_slots[0].serial = "4aa23c7224012d49991cabaf0ba031c4b6a70dc9";
        g_slots[0].connected_wcp = 1;
        g_on_usleep = async_deliver_on_3rd_wait;
        iphone_a.action = NULL;
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_device_new_from_syspath(&u, iphone_a.syspath) == NULL);
        assert(g_usleep_calls == 3);
        assert(iphone_a.unref_count == 1);

        /* Non-WCP cmdline (no '-a wcp') does NOT enable CP wait when cp flag is off. */
        reset_all(0, 1);
        static const char non_wcp_cmdline[] =
            "/jci/sm/sm_svclauncher\0-l\0jciUSBMGR\0/tmp/open-connect/feature/usbmgr.so\0""0\0";
        g_cmdline = non_wcp_cmdline;
        g_cmdline_len = sizeof(non_wcp_cmdline) - 1;
        iphone_a.action = NULL;
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_device_new_from_syspath(&u, iphone_a.syspath) == &iphone_a);
        assert(g_usleep_calls == 0);

        /* 4. Apple USB Ethernet Adapter (05ac:1402) is NEVER suppressed or AOA-probed. */
        reset_all(1, 1);
        set_aoa_proto(2);
        struct udev_device apple_eth = {
            .syspath = "/sys/devices/platform/fsl-ehci.1/usb2/2-1/2-1.3",
            .subsystem = "usb", .devtype = "usb_device", .action = "add",
            .devnode = "/dev/bus/usb/002/004",
            .vid = "05ac", .pid = "1402", .serial = "3A7287", .devclass = "ff",
        };
        g_next_dev = &apple_eth;
        assert(udev_monitor_receive_device(&m) == &apple_eth);
        assert(g_aoa_calls == 0);

        /* 5. Android AOA protocol strictness (only v1 and v2 accepted; EPIPE, short reply,
         *    0, 3, 0x1234, 0xffff are definite non-AOA with zero retries). */
        reset_all(0, 1);
        struct udev_device pixel = {
            .syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.1",
            .subsystem = "usb", .devtype = "usb_device", .action = "add",
            .devnode = "/dev/bus/usb/001/006",
            .vid = "18d1", .pid = "4ee7", .serial = "31311JEHN16502", .devclass = "00",
            .parent = &parent_hub,
        };
        struct udev_device pixel_iface = {
            .syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.1/1-1.1:1.0",
            .subsystem = "usb", .devtype = "usb_interface", .action = "add",
            .parent = &pixel,
        };
        /* Definite EPIPE STALL -> 1 probe, 0 retries/sleeps. */
        set_aoa_ioctl_err(EPIPE);
        g_aoa_calls = 0;
        g_usleep_calls = 0;
        pixel.unref_count = 0;
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == &pixel);
        assert(g_aoa_calls == 1);
        assert(g_usleep_calls == 0);
        /* Short (<2 B) control reply -> 1 probe, 0 retries/sleeps. */
        set_aoa_short_reply();
        g_aoa_calls = 0;
        g_usleep_calls = 0;
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == &pixel);
        assert(g_aoa_calls == 1);
        assert(g_usleep_calls == 0);
        const uint16_t bad_protos[] = {0, 3, 0x1234, 0xffff};
        for (int i = 0; i < 4; ++i) {
            set_aoa_proto(bad_protos[i]);
            g_aoa_calls = 0;
            g_usleep_calls = 0;
            pixel.unref_count = 0;
            g_next_dev = &pixel;
            assert(udev_monitor_receive_device(&m) == &pixel);
            assert(g_aoa_calls == 1);
            assert(g_usleep_calls == 0);
        }
        for (uint16_t v = 1; v <= 2; ++v) {
            set_aoa_proto(v);
            g_aoa_calls = 0;
            g_usleep_calls = 0;
            pixel.unref_count = 0;
            g_next_dev = &pixel;
            assert(udev_monitor_receive_device(&m) == NULL);
            assert(g_aoa_calls == 1);
            assert(g_usleep_calls == 0);
            assert(pixel.unref_count == 1);
        }

        /* Already-AOA Android device (18d1:2d01) suppressed without probing AOA_GET_PROTOCOL. */
        g_aoa_calls = 0;
        set_aoa_proto(0);
        pixel.pid = "2d01";
        pixel.unref_count = 0;
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(g_aoa_calls == 0);
        assert(pixel.unref_count == 1);
        pixel.pid = "4ee7";

        /* 5b. Negative-verdict cache: definite non-AOA (EPIPE STALL) probed ONCE on attach,
         *     0 times on children/change, and re-probed cleanly after remove! */
        struct udev_device non_aoa = {
            .syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.3",
            .subsystem = "usb", .devtype = "usb_device", .action = "add",
            .devnode = "/dev/bus/usb/001/008",
            .vid = "0403", .pid = "6001", .serial = "A9048JM0", .devclass = "00",
            .parent = &parent_hub,
        };
        struct udev_device non_aoa_tty = {
            .syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.3/1-1.3:1.0/ttyUSB0",
            .subsystem = "tty", .devtype = NULL, .action = "add",
            .parent = &non_aoa,
        };
        register_dev(&root_hub);
        register_dev(&parent_hub);
        register_dev(&non_aoa);
        register_dev(&non_aoa_tty);
        assert(udev_device_new_from_syspath(&u, root_hub.syspath) == &root_hub);
        assert(udev_device_new_from_syspath(&u, parent_hub.syspath) == &parent_hub);
        g_aoa_calls = 0;
        g_usleep_calls = 0;
        set_aoa_ioctl_err(EPIPE);
        g_next_dev = &non_aoa;
        assert(udev_monitor_receive_device(&m) == &non_aoa);
        assert(g_aoa_calls == 1);
        assert(g_usleep_calls == 0);
        /* Child tty, root change, and repeated coldplug syspath lookup hit g_allowed -> 0 extra probes! */
        g_next_dev = &non_aoa_tty;
        assert(udev_monitor_receive_device(&m) == &non_aoa_tty);
        assert(g_aoa_calls == 1);
        non_aoa.action = "change";
        g_next_dev = &non_aoa;
        assert(udev_monitor_receive_device(&m) == &non_aoa);
        assert(g_aoa_calls == 1);
        non_aoa.action = NULL;
        assert(udev_device_new_from_syspath(&u, non_aoa.syspath) == &non_aoa);
        assert(g_aoa_calls == 1);
        /* Remove clears g_allowed; new device on same port re-probes freshly! */
        non_aoa.action = "remove";
        g_next_dev = &non_aoa;
        assert(udev_monitor_receive_device(&m) == &non_aoa);
        non_aoa.action = "add";
        set_aoa_proto(2);
        g_next_dev = &non_aoa;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(g_aoa_calls == 2);

        /* 5c. Hard-bounded transient AOA probe retries & per-device cap (Findings #1, #2, #5):
         *     - Fast transient errors (open ENOENT/ENXIO/EINTR/EBUSY/EAGAIN, ioctl EINTR/EBUSY/EAGAIN)
         *       retry briefly (<= 2 x 20 ms).
         *     - Slow ioctl ETIMEDOUT returns immediately (0 in-event retries/sleeps).
         *     - Per-device transient failure budget caps retries at 2 -> fails open into g_allowed.
         *     - Exposed root add NEVER swallows remove! */
        struct udev_device pixel_iface1 = {
            .syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.1/1-1.1:1.1",
            .subsystem = "usb", .devtype = "usb_interface", .action = "add",
            .parent = &pixel,
        };
        struct udev_device pixel_hid = {
            .syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.1/1-1.1:1.1/hidraw/hidraw2",
            .subsystem = "hidraw", .devtype = NULL, .action = "add",
            .parent = &pixel_iface1,
        };
        struct udev_device pixel_tty = {
            .syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.1/1-1.1:1.0/ttyUSB0",
            .subsystem = "tty", .devtype = NULL, .action = "add",
            .parent = &pixel_iface,
        };
        reset_all(0, 1);
        register_dev(&parent_hub);
        register_dev(&pixel);
        register_dev(&pixel_iface);
        register_dev(&pixel_iface1);
        register_dev(&pixel_hid);
        register_dev(&pixel_tty);

        /* Case 5c-1: open() ENOENT recovers on retry #2 -> suppressed on initial usb_device add! */
        const mock_aoa_step_t enoent_then_ok[] = {
            {-1, 0, ENOENT},
            {1, 2, 0},
        };
        set_aoa_seq(enoent_then_ok, 2);
        g_aoa_calls = 0;
        g_usleep_calls = 0;
        pixel.action = "add";
        pixel.unref_count = 0;
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(g_aoa_calls == 2);
        assert(g_usleep_calls == 1);
        assert(pixel.unref_count == 1);
        pixel.action = "remove";
        pixel.unref_count = 0;
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(pixel.unref_count == 1);
        pixel.action = "add";

        /* Case 5c-2: open() ENXIO + ioctl() EINTR recovers on retry #3 -> suppressed immediately! */
        const mock_aoa_step_t enxio_eintr_ok[] = {
            {-1, 0, ENXIO},
            {-2, 0, EINTR},
            {1, 1, 0},
        };
        set_aoa_seq(enxio_eintr_ok, 3);
        g_aoa_calls = 0;
        g_usleep_calls = 0;
        pixel.unref_count = 0;
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(g_aoa_calls == 3);
        assert(g_usleep_calls == 2);
        assert(pixel.unref_count == 1);
        pixel.action = "remove";
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == NULL);
        pixel.action = "add";

        /* Case 5c-2b: open() ENOENT then ioctl() ETIMEDOUT -> stops IMMEDIATELY on ETIMEDOUT
         * (never multiplies 200 ms timeout!), exposed root delivers remove cleanly! */
        reset_all(0, 1);
        register_dev(&parent_hub);
        register_dev(&pixel);
        const mock_aoa_step_t enoent_then_timeout[] = {
            {-1, 0, ENOENT},
            {-2, 0, ETIMEDOUT},
            {1, 2, 0},
        };
        set_aoa_seq(enoent_then_timeout, 3);
        g_aoa_calls = 0;
        g_usleep_calls = 0;
        pixel.action = "add";
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == &pixel);
        assert(g_aoa_calls == 2);
        assert(g_usleep_calls == 1);
        pixel.action = "remove";
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == &pixel);
        pixel.action = "add";

        /* Case 5c-3a: Hotplug persistent ETIMEDOUT -> 1 probe (0 sleeps!), exposed session
         * finishes cleanly with 0 extra probes, and remove is NEVER swallowed! */
        reset_all(0, 1);
        register_dev(&parent_hub);
        register_dev(&pixel);
        register_dev(&pixel_iface);
        register_dev(&pixel_iface1);
        register_dev(&pixel_hid);
        set_aoa_ioctl_err(ETIMEDOUT);
        g_aoa_calls = 0;
        g_usleep_calls = 0;
        pixel.action = "add";
        pixel.unref_count = 0;
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == &pixel);
        assert(g_aoa_calls == 1);
        assert(g_usleep_calls == 0);
        /* Child events during active exposed session pass cleanly with 0 extra probes,
         * even if AOA v2 later answers -> remove MUST NOT be swallowed! */
        set_aoa_proto(2);
        pixel_iface.action = "add";
        g_next_dev = &pixel_iface;
        assert(udev_monitor_receive_device(&m) == &pixel_iface);
        pixel_iface1.action = "add";
        g_next_dev = &pixel_iface1;
        assert(udev_monitor_receive_device(&m) == &pixel_iface1);
        pixel_hid.action = "add";
        g_next_dev = &pixel_hid;
        assert(udev_monitor_receive_device(&m) == &pixel_hid);
        assert(g_aoa_calls == 1);
        assert(g_usleep_calls == 0);
        pixel.action = "remove";
        pixel.unref_count = 0;
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == &pixel);
        assert(pixel.unref_count == 0);
        /* Next fresh attach suppresses cleanly from add through remove! */
        pixel.action = "add";
        pixel.unref_count = 0;
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(g_aoa_calls == 2);
        assert(pixel.unref_count == 1);
        pixel.action = "remove";
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == NULL);
        pixel.action = "add";

        /* Case 5c-3b: Coldplug child-before-parent persistent ETIMEDOUT across multiple child
         * interfaces/nodes -> bounded per-device retry budget (2) fails open into g_allowed
         * (<= 400 ms total, never 640 ms x N), and root remove passes cleanly! */
        reset_all(0, 1);
        register_dev(&parent_hub);
        register_dev(&pixel);
        register_dev(&pixel_iface);
        register_dev(&pixel_iface1);
        register_dev(&pixel_hid);
        register_dev(&pixel_tty);
        set_aoa_ioctl_err(ETIMEDOUT);
        g_aoa_calls = 0;
        g_usleep_calls = 0;
        pixel.action = NULL;
        pixel_iface.action = NULL;
        pixel_iface1.action = NULL;
        pixel_hid.action = NULL;
        pixel_tty.action = NULL;
        assert(udev_device_new_from_syspath(&u, pixel_iface.syspath) == &pixel_iface);
        assert(g_aoa_calls == 1);
        assert(g_usleep_calls == 0);
        assert(udev_device_new_from_syspath(&u, pixel_iface1.syspath) == &pixel_iface1);
        assert(g_aoa_calls == 2);
        assert(g_usleep_calls == 0);
        /* Budget (2) exhausted -> cached in g_allowed: remaining children & root do 0 probes! */
        assert(udev_device_new_from_syspath(&u, pixel_hid.syspath) == &pixel_hid);
        assert(udev_device_new_from_syspath(&u, pixel_tty.syspath) == &pixel_tty);
        assert(udev_device_new_from_syspath(&u, pixel.syspath) == &pixel);
        assert(g_aoa_calls == 2);
        assert(g_usleep_calls == 0);
        pixel.action = "remove";
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == &pixel);
        /* Remove cleared g_allowed & fail budget -> fresh attach re-probes & suppresses! */
        set_aoa_proto(2);
        pixel.action = "add";
        pixel.unref_count = 0;
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(g_aoa_calls == 3);
        assert(pixel.unref_count == 1);

        /* Case 5c-3c: Coldplug child-before-parent transient ETIMEDOUT recovering on 2nd child
         * (before root was ever exposed!) suppresses cleanly from child through root & remove! */
        reset_all(0, 1);
        register_dev(&parent_hub);
        register_dev(&pixel);
        register_dev(&pixel_iface);
        register_dev(&pixel_iface1);
        set_aoa_ioctl_err(ETIMEDOUT);
        g_aoa_calls = 0;
        g_usleep_calls = 0;
        pixel.action = NULL;
        pixel_iface.action = NULL;
        pixel_iface1.action = NULL;
        assert(udev_device_new_from_syspath(&u, pixel_iface.syspath) == &pixel_iface);
        assert(g_aoa_calls == 1);
        assert(g_usleep_calls == 0);
        set_aoa_proto(2);
        pixel_iface1.unref_count = 0;
        assert(udev_device_new_from_syspath(&u, pixel_iface1.syspath) == NULL);
        assert(g_aoa_calls == 2);
        assert(pixel_iface1.unref_count == 1);
        pixel.unref_count = 0;
        assert(udev_device_new_from_syspath(&u, pixel.syspath) == NULL);
        assert(pixel.unref_count == 1);
        pixel.action = "remove";
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == NULL);
        pixel.action = "add";
        pixel_iface.action = "add";
        pixel_iface1.action = "add";

        /* Case 5c-4: Persistent open() ENOENT and ioctl() EBUSY retry 2 x 20 ms per event,
         * cap at budget 2 across coldplug children, and never swallow remove when exposed! */
        const int persist_open_or_ioctl[2][2] = {{-1, ENOENT}, {-2, EBUSY}};
        for (int i = 0; i < 2; ++i) {
            /* Hotplug exposed path: 3 calls / 2 sleeps, exposed -> remove passes! */
            reset_all(0, 1);
            register_dev(&parent_hub);
            register_dev(&pixel);
            register_dev(&pixel_iface);
            if (persist_open_or_ioctl[i][0] == -1) {
                set_aoa_open_err(persist_open_or_ioctl[i][1]);
            } else {
                set_aoa_ioctl_err(persist_open_or_ioctl[i][1]);
            }
            g_aoa_calls = 0;
            g_usleep_calls = 0;
            pixel.action = "add";
            g_next_dev = &pixel;
            assert(udev_monitor_receive_device(&m) == &pixel);
            assert(g_aoa_calls == 3);
            assert(g_usleep_calls == 2);
            set_aoa_proto(1);
            pixel_iface.action = "add";
            g_next_dev = &pixel_iface;
            assert(udev_monitor_receive_device(&m) == &pixel_iface);
            assert(g_aoa_calls == 3);
            pixel.action = "remove";
            g_next_dev = &pixel;
            assert(udev_monitor_receive_device(&m) == &pixel);

            /* Coldplug child-before-parent: bounded to 2 transient failures -> g_allowed! */
            reset_all(0, 1);
            register_dev(&parent_hub);
            register_dev(&pixel);
            register_dev(&pixel_iface);
            register_dev(&pixel_iface1);
            register_dev(&pixel_hid);
            if (persist_open_or_ioctl[i][0] == -1) {
                set_aoa_open_err(persist_open_or_ioctl[i][1]);
            } else {
                set_aoa_ioctl_err(persist_open_or_ioctl[i][1]);
            }
            g_aoa_calls = 0;
            g_usleep_calls = 0;
            pixel.action = NULL;
            pixel_iface.action = NULL;
            pixel_iface1.action = NULL;
            pixel_hid.action = NULL;
            assert(udev_device_new_from_syspath(&u, pixel_iface.syspath) == &pixel_iface);
            assert(g_aoa_calls == 3 && g_usleep_calls == 2);
            assert(udev_device_new_from_syspath(&u, pixel_iface1.syspath) == &pixel_iface1);
            assert(g_aoa_calls == 6 && g_usleep_calls == 4);
            assert(udev_device_new_from_syspath(&u, pixel_hid.syspath) == &pixel_hid);
            assert(udev_device_new_from_syspath(&u, pixel.syspath) == &pixel);
            assert(g_aoa_calls == 6 && g_usleep_calls == 4);
            pixel.action = "remove";
            g_next_dev = &pixel;
            assert(udev_monitor_receive_device(&m) == &pixel);
            pixel.action = "add";
            pixel_iface.action = "add";
            pixel_iface1.action = "add";
            pixel_hid.action = "add";
        }

        /* Case 5c-5: devnode == NULL -> returns transient immediately (0 calls, 0 sleeps).
         * Hotplug exposed delivers remove; coldplug child-first does NOT poison g_allowed! */
        reset_all(0, 1);
        register_dev(&parent_hub);
        register_dev(&pixel);
        register_dev(&pixel_iface);
        set_aoa_proto(2);
        pixel.devnode = NULL;
        pixel.action = "add";
        g_aoa_calls = 0;
        g_usleep_calls = 0;
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == &pixel);
        assert(g_aoa_calls == 0 && g_usleep_calls == 0);
        pixel.devnode = "/dev/bus/usb/001/006";
        pixel.action = "remove";
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == &pixel);

        reset_all(0, 1);
        register_dev(&parent_hub);
        register_dev(&pixel);
        register_dev(&pixel_iface);
        register_dev(&pixel_iface1);
        set_aoa_proto(2);
        pixel.devnode = NULL;
        pixel.action = NULL;
        pixel_iface.action = NULL;
        pixel_iface1.action = NULL;
        g_aoa_calls = 0;
        g_usleep_calls = 0;
        assert(udev_device_new_from_syspath(&u, pixel_iface.syspath) == &pixel_iface);
        assert(g_aoa_calls == 0 && g_usleep_calls == 0);
        pixel.devnode = "/dev/bus/usb/001/006";
        pixel_iface1.unref_count = 0;
        assert(udev_device_new_from_syspath(&u, pixel_iface1.syspath) == NULL);
        assert(g_aoa_calls == 1);
        assert(pixel_iface1.unref_count == 1);
        pixel.action = "remove";
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == NULL);
        pixel.action = "add";
        pixel_iface.action = "add";
        pixel_iface1.action = "add";

        /* 6. Real filesystem interface scan: pure MSC (ignoring legacy ':' entries),
         *    composite CD-ROM+MTP, OC_IFACE_UNREADY brief is_fresh_root retry, remove safety,
         *    and direct ARMv7 getdents64 buffer parser & sysfs hardening (Findings #2, #3, #5, #7)! */
        char msc_dir[256], msc_if[300], msc_cls[320];
        char msc_legacy_dir[300], msc_legacy_lnk[300], msc_other_dir[300], msc_reg_file[300];
        char non_msc_dir[256], non_msc_if[300], non_msc_cls[320];
        snprintf(msc_dir, sizeof(msc_dir), "%s/1-1.4", sysfs_tmp);
        snprintf(msc_if, sizeof(msc_if), "%s/1-1.4:1.0", msc_dir);
        snprintf(msc_cls, sizeof(msc_cls), "%s/bInterfaceClass", msc_if);
        snprintf(msc_legacy_dir, sizeof(msc_legacy_dir), "%s/usb_device:usbdev1.2", msc_dir);
        snprintf(msc_legacy_lnk, sizeof(msc_legacy_lnk), "%s/usb_endpoint:usbdev1.2_ep00", msc_dir);
        snprintf(msc_other_dir, sizeof(msc_other_dir), "%s/foo:bar", msc_dir);
        snprintf(msc_reg_file, sizeof(msc_reg_file), "%s/1-1.4:notadir", msc_dir);
        assert(mkdir(msc_dir, 0700) == 0 && mkdir(msc_if, 0700) == 0);
        assert(mkdir(msc_legacy_dir, 0700) == 0 && mkdir(msc_other_dir, 0700) == 0);
        assert(symlink(msc_if, msc_legacy_lnk) == 0);
        write_text_file(msc_reg_file, "ignore\n");
        write_text_file(msc_cls, "08\n");

        snprintf(non_msc_dir, sizeof(non_msc_dir), "%s/1-1.5", sysfs_tmp);
        snprintf(non_msc_if, sizeof(non_msc_if), "%s/1-1.5:1.0", non_msc_dir);
        snprintf(non_msc_cls, sizeof(non_msc_cls), "%s/bInterfaceClass", non_msc_if);
        assert(mkdir(non_msc_dir, 0700) == 0 && mkdir(non_msc_if, 0700) == 0);
        write_text_file(non_msc_cls, "ff\n");

        reset_all(0, 1);
        g_iface_class = OC_IFACE_MOCK_REAL; /* Use real directory scan! */
        set_aoa_proto(2);
        struct udev_device flash = {
            .syspath = msc_dir,
            .subsystem = "usb", .devtype = "usb_device", .action = "add",
            .devnode = "/dev/bus/usb/001/009",
            .vid = "0781", .pid = "5583", .serial = "SANDISK123", .devclass = "00",
        };
        /* Non-interface ':' entries ('usb_device:usbdev1.2', 'usb_endpoint:...', 'foo:bar',
         * and non-dir '1-1.4:notadir') MUST be ignored so flash drive classifies PURE_MSC! */
        g_usleep_calls = 0;
        g_next_dev = &flash;
        assert(udev_monitor_receive_device(&m) == &flash);
        assert(g_aoa_calls == 0);
        assert(g_usleep_calls == 0);
        flash.action = "remove";
        g_next_dev = &flash;
        assert(udev_monitor_receive_device(&m) == &flash);
        flash.action = "add";

        struct udev_device android_real_dir = flash;
        android_real_dir.syspath = non_msc_dir;
        android_real_dir.vid = "18d1";
        android_real_dir.pid = "4ee7";
        g_next_dev = &android_real_dir;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(g_aoa_calls == 1);

        /* 6b. Composite Android phone exposing virtual CD-ROM (08) + MTP (06) or vendor (ff)
         *     MUST still be probed and suppressed, while pure multi-interface MSC (08+08) skips! */
        char comp_mtp_dir[256], comp_mtp_if0[300], comp_mtp_if1[300], pbuf[340];
        snprintf(comp_mtp_dir, sizeof(comp_mtp_dir), "%s/1-1.10", sysfs_tmp);
        snprintf(comp_mtp_if0, sizeof(comp_mtp_if0), "%s/1-1.10:1.0", comp_mtp_dir);
        snprintf(comp_mtp_if1, sizeof(comp_mtp_if1), "%s/1-1.10:1.1", comp_mtp_dir);
        assert(mkdir(comp_mtp_dir, 0700) == 0);
        assert(mkdir(comp_mtp_if0, 0700) == 0 && mkdir(comp_mtp_if1, 0700) == 0);
        snprintf(pbuf, sizeof(pbuf), "%s/bInterfaceClass", comp_mtp_if0);
        write_text_file(pbuf, "08\n");
        snprintf(pbuf, sizeof(pbuf), "%s/bInterfaceClass", comp_mtp_if1);
        write_text_file(pbuf, "06\n");

        g_aoa_calls = 0;
        struct udev_device composite_phone = flash;
        composite_phone.syspath = comp_mtp_dir;
        composite_phone.vid = "2a70";
        composite_phone.pid = "9011";
        composite_phone.unref_count = 0;
        g_next_dev = &composite_phone;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(g_aoa_calls == 1);
        assert(composite_phone.unref_count == 1);

        char dual_msc_dir[256], dual_msc_if0[300], dual_msc_if1[300];
        snprintf(dual_msc_dir, sizeof(dual_msc_dir), "%s/1-1.11", sysfs_tmp);
        snprintf(dual_msc_if0, sizeof(dual_msc_if0), "%s/1-1.11:1.0", dual_msc_dir);
        snprintf(dual_msc_if1, sizeof(dual_msc_if1), "%s/1-1.11:1.1", dual_msc_dir);
        assert(mkdir(dual_msc_dir, 0700) == 0);
        assert(mkdir(dual_msc_if0, 0700) == 0 && mkdir(dual_msc_if1, 0700) == 0);
        snprintf(pbuf, sizeof(pbuf), "%s/bNumInterfaces", dual_msc_dir);
        write_text_file(pbuf, " 2\n");
        snprintf(pbuf, sizeof(pbuf), "%s/bInterfaceClass", dual_msc_if0);
        write_text_file(pbuf, "08\n");
        snprintf(pbuf, sizeof(pbuf), "%s/bInterfaceClass", dual_msc_if1);
        write_text_file(pbuf, "08\n");

        g_aoa_calls = 0;
        struct udev_device dual_msc = flash;
        dual_msc.syspath = dual_msc_dir;
        dual_msc.unref_count = 0;
        g_next_dev = &dual_msc;
        assert(udev_monitor_receive_device(&m) == &dual_msc);
        assert(g_aoa_calls == 0);

        /* Composite phone staying OC_IFACE_UNREADY past brief 3 x 15 ms retry window:
         * fails open without probing, active exposed session delivers remove cleanly,
         * and NEXT attach (once settled) suppresses cleanly from add through remove! */
        char mid_dir[256], mid_if0[300], mid_if1[300];
        snprintf(mid_dir, sizeof(mid_dir), "%s/1-1.12", sysfs_tmp);
        snprintf(mid_if0, sizeof(mid_if0), "%s/1-1.12:1.0", mid_dir);
        snprintf(mid_if1, sizeof(mid_if1), "%s/1-1.12:1.1", mid_dir);
        assert(mkdir(mid_dir, 0700) == 0 && mkdir(mid_if0, 0700) == 0);
        snprintf(pbuf, sizeof(pbuf), "%s/bNumInterfaces", mid_dir);
        write_text_file(pbuf, " 2\n");
        snprintf(pbuf, sizeof(pbuf), "%s/bInterfaceClass", mid_if0);
        write_text_file(pbuf, "08\n");

        struct udev_device mid_dev = flash;
        mid_dev.syspath = mid_dir;
        mid_dev.vid = "2717";
        mid_dev.pid = "ff48";
        mid_dev.parent = &parent_hub;
        struct udev_device mid_iface1 = {
            .syspath = mid_if1,
            .subsystem = "usb", .devtype = "usb_interface", .action = "add",
            .parent = &mid_dev,
        };
        register_dev(&parent_hub);
        register_dev(&mid_dev);
        register_dev(&mid_iface1);
        g_aoa_calls = 0;
        g_usleep_calls = 0;
        g_next_dev = &mid_dev;
        assert(udev_monitor_receive_device(&m) == &mid_dev);
        assert(g_aoa_calls == 0);
        assert(g_usleep_calls == 3);
        assert(mkdir(mid_if1, 0700) == 0);
        snprintf(pbuf, sizeof(pbuf), "%s/bInterfaceClass", mid_if1);
        write_text_file(pbuf, "ff\n");
        /* Active exposed plug session passes child & remove cleanly (never swallowed)! */
        g_next_dev = &mid_iface1;
        assert(udev_monitor_receive_device(&m) == &mid_iface1);
        mid_dev.action = "remove";
        mid_dev.unref_count = 0;
        g_next_dev = &mid_dev;
        assert(udev_monitor_receive_device(&m) == &mid_dev);
        assert(mid_dev.unref_count == 0);
        /* Next fresh attach suppresses cleanly on add AND remove! */
        mid_dev.action = "add";
        mid_dev.unref_count = 0;
        g_next_dev = &mid_dev;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(g_aoa_calls == 1);
        assert(mid_dev.unref_count == 1);
        mid_dev.action = "remove";
        g_next_dev = &mid_dev;
        assert(udev_monitor_receive_device(&m) == NULL);

        /* 6c. OC_IFACE_UNREADY settling WITHIN brief is_fresh_root retry window (<= 3 x 15 ms):
         *     both pure-MSC flash drive and Android phone get clean verdicts ON usb_device add! */
        char race_flash_dir[256], race_flash_if0[300];
        snprintf(race_flash_dir, sizeof(race_flash_dir), "%s/1-1.8", sysfs_tmp);
        snprintf(race_flash_if0, sizeof(race_flash_if0), "%s/1-1.8:1.0", race_flash_dir);
        assert(mkdir(race_flash_dir, 0700) == 0);

        struct udev_device race_flash = flash;
        race_flash.syspath = race_flash_dir;
        race_flash.parent = &parent_hub;
        struct udev_device race_flash_iface = {
            .syspath = race_flash_if0,
            .subsystem = "usb", .devtype = "usb_interface", .action = "add",
            .parent = &race_flash,
        };
        register_dev(&race_flash);
        register_dev(&race_flash_iface);
        g_aoa_calls = 0;
        g_usleep_calls = 0;
        g_settle_iface_dir = race_flash_if0;
        g_settle_cls_text = "08\n";
        g_settle_at_sleep = 1;
        g_on_usleep = settle_iface_on_sleep;
        g_next_dev = &race_flash;
        assert(udev_monitor_receive_device(&m) == &race_flash);
        assert(g_aoa_calls == 0);
        assert(g_usleep_calls == 1);
        g_on_usleep = NULL;
        g_next_dev = &race_flash_iface;
        assert(udev_monitor_receive_device(&m) == &race_flash_iface);
        assert(g_aoa_calls == 0);
        race_flash.action = "remove";
        g_next_dev = &race_flash;
        assert(udev_monitor_receive_device(&m) == &race_flash);

        /* Android phone starting at 0 interfaces settles on sleep #2 -> SUPPRESSED ON usb_device add! */
        char race_phone_dir[256], race_phone_if0[300], race_phone_if1[300];
        snprintf(race_phone_dir, sizeof(race_phone_dir), "%s/1-1.9", sysfs_tmp);
        snprintf(race_phone_if0, sizeof(race_phone_if0), "%s/1-1.9:1.0", race_phone_dir);
        snprintf(race_phone_if1, sizeof(race_phone_if1), "%s/1-1.9:1.1", race_phone_dir);
        assert(mkdir(race_phone_dir, 0700) == 0);

        struct udev_device race_phone = flash;
        race_phone.syspath = race_phone_dir;
        race_phone.vid = "18d1";
        race_phone.pid = "4ee7";
        race_phone.parent = &parent_hub;
        struct udev_device race_phone_iface0 = {
            .syspath = race_phone_if0,
            .subsystem = "usb", .devtype = "usb_interface", .action = "add",
            .parent = &race_phone,
        };
        struct udev_device race_phone_iface1 = {
            .syspath = race_phone_if1,
            .subsystem = "usb", .devtype = "usb_interface", .action = "add",
            .parent = &race_phone,
        };
        register_dev(&race_phone);
        register_dev(&race_phone_iface0);
        register_dev(&race_phone_iface1);
        g_aoa_calls = 0;
        g_usleep_calls = 0;
        g_settle_iface_dir = race_phone_if0;
        g_settle_cls_text = "ff\n";
        g_settle_at_sleep = 2;
        g_on_usleep = settle_iface_on_sleep;
        race_phone.unref_count = 0;
        g_next_dev = &race_phone;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(g_usleep_calls == 2);
        assert(g_aoa_calls == 1);
        assert(race_phone.unref_count == 1);
        g_on_usleep = NULL;
        /* Child interfaces and remove all hit g_suppressed cleanly with 0 extra probes! */
        race_phone_iface0.unref_count = 0;
        g_next_dev = &race_phone_iface0;
        assert(udev_monitor_receive_device(&m) == NULL);
        race_phone_iface1.unref_count = 0;
        g_next_dev = &race_phone_iface1;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(g_aoa_calls == 1);
        assert(race_phone_iface0.unref_count == 1 && race_phone_iface1.unref_count == 1);
        race_phone.action = "remove";
        race_phone.unref_count = 0;
        g_next_dev = &race_phone;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(race_phone.unref_count == 1);

        /* 6c-coldplug: Child-before-parent OC_IFACE_UNREADY does 0 sleeps, does NOT poison
         * g_allowed, and suppresses once interfaces settle (before root is ever exposed)! */
        char cp_mid_dir[256], cp_mid_if0[300], cp_mid_if1[300];
        snprintf(cp_mid_dir, sizeof(cp_mid_dir), "%s/1-1.13", sysfs_tmp);
        snprintf(cp_mid_if0, sizeof(cp_mid_if0), "%s/1-1.13:1.0", cp_mid_dir);
        snprintf(cp_mid_if1, sizeof(cp_mid_if1), "%s/1-1.13:1.1", cp_mid_dir);
        assert(mkdir(cp_mid_dir, 0700) == 0 && mkdir(cp_mid_if0, 0700) == 0);
        snprintf(pbuf, sizeof(pbuf), "%s/bNumInterfaces", cp_mid_dir);
        write_text_file(pbuf, " 2\n");
        snprintf(pbuf, sizeof(pbuf), "%s/bInterfaceClass", cp_mid_if0);
        write_text_file(pbuf, "08\n");

        struct udev_device cp_mid_dev = flash;
        cp_mid_dev.syspath = cp_mid_dir;
        cp_mid_dev.vid = "2717";
        cp_mid_dev.pid = "ff48";
        cp_mid_dev.action = NULL;
        cp_mid_dev.parent = &parent_hub;
        struct udev_device cp_mid_iface0 = {
            .syspath = cp_mid_if0,
            .subsystem = "usb", .devtype = "usb_interface", .action = NULL,
            .parent = &cp_mid_dev,
        };
        struct udev_device cp_mid_iface1 = {
            .syspath = cp_mid_if1,
            .subsystem = "usb", .devtype = "usb_interface", .action = NULL,
            .parent = &cp_mid_dev,
        };
        register_dev(&cp_mid_dev);
        register_dev(&cp_mid_iface0);
        register_dev(&cp_mid_iface1);
        g_aoa_calls = 0;
        g_usleep_calls = 0;
        assert(udev_device_new_from_syspath(&u, cp_mid_iface0.syspath) == &cp_mid_iface0);
        assert(g_aoa_calls == 0 && g_usleep_calls == 0);
        assert(mkdir(cp_mid_if1, 0700) == 0);
        snprintf(pbuf, sizeof(pbuf), "%s/bInterfaceClass", cp_mid_if1);
        write_text_file(pbuf, "ff\n");
        cp_mid_iface1.unref_count = 0;
        assert(udev_device_new_from_syspath(&u, cp_mid_iface1.syspath) == NULL);
        assert(g_aoa_calls == 1 && cp_mid_iface1.unref_count == 1);
        cp_mid_dev.unref_count = 0;
        assert(udev_device_new_from_syspath(&u, cp_mid_dev.syspath) == NULL);
        assert(cp_mid_dev.unref_count == 1);
        cp_mid_dev.action = "remove";
        g_next_dev = &cp_mid_dev;
        assert(udev_monitor_receive_device(&m) == NULL);

        /* 6d. Direct ARMv7 getdents64 buffer parser & sysfs trailing-char hardening (Findings #3 & #7). */
        uint8_t gd_buf[256];
        size_t gd_len = 0;
        gd_len = append_dirent64(gd_buf, gd_len, sizeof(gd_buf), 4u /* DT_DIR */, ".");
        gd_len = append_dirent64(gd_buf, gd_len, sizeof(gd_buf), 4u /* DT_DIR */, "usb_device:usbdev1.2");
        gd_len = append_dirent64(gd_buf, gd_len, sizeof(gd_buf), 10u /* DT_LNK */, "1-1.4:1.1");
        gd_len = append_dirent64(gd_buf, gd_len, sizeof(gd_buf), 4u /* DT_DIR */, "1-1.4:1.0");
        assert(oc_usbmgr_test_parse_getdents64(gd_buf, gd_len, msc_dir) == OC_IFACE_PURE_MSC);

        /* DT_UNKNOWN (0) is also accepted for valid "<devname>:" interface entries. */
        gd_len = append_dirent64(gd_buf, 0, sizeof(gd_buf), 0u /* DT_UNKNOWN */, "1-1.4:1.0");
        assert(oc_usbmgr_test_parse_getdents64(gd_buf, gd_len, msc_dir) == OC_IFACE_PURE_MSC);

        /* Malformed getdents64 records MUST set read_err -> OC_IFACE_UNREADY! */
        uint8_t bad_reclen[32];
        memset(bad_reclen, 0, sizeof(bad_reclen));
        bad_reclen[16] = 16u; /* reclen < 20 */
        assert(oc_usbmgr_test_parse_getdents64(bad_reclen, sizeof(bad_reclen), msc_dir) == OC_IFACE_UNREADY);

        uint8_t overrun_buf[32];
        gd_len = append_dirent64(overrun_buf, 0, sizeof(overrun_buf), 4u, "1-1.4:1.0");
        overrun_buf[16] = (uint8_t)(gd_len + 8u); /* pos + reclen > dn */
        assert(oc_usbmgr_test_parse_getdents64(overrun_buf, gd_len, msc_dir) == OC_IFACE_UNREADY);

        /* Valid entry followed by truncated <20 B tail -> OC_IFACE_UNREADY! */
        uint8_t tail_buf[64];
        gd_len = append_dirent64(tail_buf, 0, sizeof(tail_buf), 4u, "1-1.4:1.0");
        memset(tail_buf + gd_len, 0, 8u);
        assert(oc_usbmgr_test_parse_getdents64(tail_buf, gd_len + 8u, msc_dir) == OC_IFACE_UNREADY);

        /* Unterminated d_name (no NUL within reclen - 19) -> OC_IFACE_UNREADY! */
        uint8_t nonul_buf[32];
        memset(nonul_buf, 'x', sizeof(nonul_buf));
        nonul_buf[16] = 24u;
        nonul_buf[17] = 0u;
        nonul_buf[18] = 4u;
        assert(oc_usbmgr_test_parse_getdents64(nonul_buf, 24u, msc_dir) == OC_IFACE_UNREADY);

        /* Malformed bInterfaceClass ("08x\n", "080\n") -> OC_IFACE_UNREADY; malformed
         * bNumInterfaces (" 2x\n") ignored cleanly instead of misparsing as 2! */
        char bad_attr_dir[256], bad_attr_if0[300];
        snprintf(bad_attr_dir, sizeof(bad_attr_dir), "%s/1-1.14", sysfs_tmp);
        snprintf(bad_attr_if0, sizeof(bad_attr_if0), "%s/1-1.14:1.0", bad_attr_dir);
        assert(mkdir(bad_attr_dir, 0700) == 0 && mkdir(bad_attr_if0, 0700) == 0);
        snprintf(pbuf, sizeof(pbuf), "%s/bInterfaceClass", bad_attr_if0);
        write_text_file(pbuf, "08x\n");
        gd_len = append_dirent64(gd_buf, 0, sizeof(gd_buf), 4u, "1-1.14:1.0");
        assert(oc_usbmgr_test_parse_getdents64(gd_buf, gd_len, bad_attr_dir) == OC_IFACE_UNREADY);
        write_text_file(pbuf, "080\n");
        assert(oc_usbmgr_test_parse_getdents64(gd_buf, gd_len, bad_attr_dir) == OC_IFACE_UNREADY);
        write_text_file(pbuf, "08\n");
        snprintf(pbuf, sizeof(pbuf), "%s/bNumInterfaces", bad_attr_dir);
        write_text_file(pbuf, " 2x\n");
        assert(oc_usbmgr_test_parse_getdents64(gd_buf, gd_len, bad_attr_dir) == OC_IFACE_PURE_MSC);

        /* 7. Hubs, root hubs, Mazda hub, Microchip bridge/SD reader NEVER probed or suppressed. */
        g_iface_class = OC_IFACE_PROBE;
        set_aoa_proto(2);
        const char *exempt_vids[] = {"1d6b", "0508", "0424"};
        for (int i = 0; i < 3; ++i) {
            struct udev_device ex = flash;
            ex.syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.6";
            ex.vid = exempt_vids[i];
            g_aoa_calls = 0;
            g_next_dev = &ex;
            assert(udev_monitor_receive_device(&m) == &ex);
            assert(g_aoa_calls == 0);
        }
        struct udev_device hub = flash;
        hub.syspath = "/sys/devices/platform/fsl-ehci.0/usb1/1-1/1-1.7";
        hub.vid = "1234";
        hub.devclass = "09";
        g_aoa_calls = 0;
        g_next_dev = &hub;
        assert(udev_monitor_receive_device(&m) == &hub);
        assert(g_aoa_calls == 0);

        /* 8. 8-slot g_suppressed ring wrap & oversized syspath rejection. */
        reset_all(0, 1);
        set_aoa_proto(2);
        char paths[9][64];
        for (int i = 0; i < 9; ++i) {
            snprintf(paths[i], sizeof(paths[i]), "/sys/devices/usb1/1-1/1-1.%d", i + 1);
            struct udev_device d = {
                .syspath = paths[i], .subsystem = "usb", .devtype = "usb_device",
                .action = "add", .devnode = "/dev/bus/usb/001/020",
                .vid = "18d1", .pid = "4ee7", .devclass = "00",
            };
            g_next_dev = &d;
            assert(udev_monitor_receive_device(&m) == NULL);
        }
        /* Slots 1..8 (indices 1..8) remain cached on remove; evicted slot 0 passes through. */
        struct udev_device rem0 = { .syspath = paths[0], .action = "remove" };
        g_next_dev = &rem0;
        assert(udev_monitor_receive_device(&m) == &rem0);
        struct udev_device rem8 = { .syspath = paths[8], .action = "remove" };
        g_next_dev = &rem8;
        assert(udev_monitor_receive_device(&m) == NULL);
        /* Oversized (>= 256 B) syspath is still suppressed on add but never truncated into cache. */
        char huge_path[270];
        memset(huge_path, 'a', sizeof(huge_path) - 1);
        huge_path[0] = '/';
        huge_path[sizeof(huge_path) - 1] = '\0';
        struct udev_device huge_dev = {
            .syspath = huge_path, .subsystem = "usb", .devtype = "usb_device",
            .action = "add", .devnode = "/dev/bus/usb/001/021",
            .vid = "18d1", .pid = "2d01", .devclass = "00",
        };
        g_next_dev = &huge_dev;
        assert(udev_monitor_receive_device(&m) == NULL);
        huge_dev.action = "remove";
        g_next_dev = &huge_dev;
        assert(udev_monitor_receive_device(&m) == &huge_dev);

        /* 9. Mode isolation: aa_on=1 & cp_on=0 -> iPhone passes; cp_on=1 & aa_on=0 -> Android passes. */
        reset_all(0, 1);
        set_aoa_proto(2);
        iphone_a.action = "add";
        iphone_a.unref_count = 0;
        g_next_dev = &iphone_a;
        assert(udev_monitor_receive_device(&m) == &iphone_a);
        assert(g_aoa_calls == 0);

        /* 9b. Finding #6: !cp_active Apple mobile child lookup -> subsequent WCP table
         *     arrival clears g_allowed and activates suppression for unexposed root! */
        reset_all(0, 1);
        register_dev(&parent_hub);
        register_dev(&iphone_a);
        register_dev(&iphone_a_iface);
        register_dev(&iphone_a_hid);
        iphone_a_hid.action = NULL;
        assert(udev_device_new_from_syspath(&u, iphone_a_hid.syspath) == &iphone_a_hid);
        g_slots[0].serial = "4aa23c7224012d49991cabaf0ba031c4b6a70dc9";
        g_slots[0].connected_wcp = 1;
        deliver_wcp_table();
        iphone_a.action = NULL;
        iphone_a.unref_count = 0;
        assert(udev_device_new_from_syspath(&u, iphone_a.syspath) == NULL);
        assert(iphone_a.unref_count == 1);

        reset_all(1, 0);
        set_aoa_proto(2);
        pixel.pid = "4ee7";
        pixel.unref_count = 0;
        g_next_dev = &pixel;
        assert(udev_monitor_receive_device(&m) == &pixel);
        assert(g_aoa_calls == 0);

        /* ---- Wireless-only mode (prefer-wireless=2 / prefer-wireless-all.on) ---- */
        oc_usbmgr_test_reset();
        g_flag_cp = 0;
        g_flag_aa = 0;
        g_flag_all = 1;
        g_cmdline = NULL;
        g_cmdline_len = 0;
        g_usleep_calls = 0;
        g_aoa_calls = 0;
        g_iface_class = OC_IFACE_PROBE;
        set_aoa_proto(2);

        /* Guest iPhone (never in WCP table, even with NULL serial) blocked with zero WCP wait! */
        struct udev_device guest_no_ser = {
            .syspath = "/sys/devices/platform/usb/1-1.1",
            .subsystem = "usb",
            .devtype = "usb_device",
            .action = "add",
            .devnode = "/dev/bus/usb/001/030",
            .vid = "05ac",
            .pid = "12a8",
            .serial = NULL,
            .devclass = "00",
        };
        g_next_dev = &guest_no_ser;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(guest_no_ser.unref_count == 1);
        assert(g_usleep_calls == 0);

        /* Child interface of suppressed guest iPhone is also suppressed in mode 2. */
        struct udev_device guest_child = {
            .syspath = "/sys/devices/platform/usb/1-1.1/1-1.1:1.0",
            .subsystem = "usb",
            .devtype = "usb_interface",
            .action = "add",
            .parent = &guest_no_ser,
        };
        g_next_dev = &guest_child;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(guest_child.unref_count == 1);

        /* Remove event for suppressed guest iPhone is suppressed and clears table entry. */
        guest_no_ser.action = "remove";
        guest_no_ser.unref_count = 0;
        g_next_dev = &guest_no_ser;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(guest_no_ser.unref_count == 1);

        /* Coldplug (action == NULL via udev_device_new_from_syspath) blocks guest iPhone with zero WCP wait. */
        struct udev_device guest_cold = {
            .syspath = "/sys/devices/platform/usb/1-1.6",
            .subsystem = "usb",
            .devtype = "usb_device",
            .action = NULL,
            .devnode = "/dev/bus/usb/001/035",
            .vid = "05ac",
            .pid = "12a8",
            .serial = NULL,
            .devclass = "00",
        };
        g_next_dev = &guest_cold;
        assert(udev_device_new_from_syspath(&u, guest_cold.syspath) == NULL);
        assert(guest_cold.unref_count == 1);
        assert(g_usleep_calls == 0);

        /* Already-AOA Android device (18d1:2d01) blocked in mode 2 with zero AOA control probe. */
        struct udev_device aoa_all = {
            .syspath = "/sys/devices/platform/usb/1-1.7",
            .subsystem = "usb",
            .devtype = "usb_device",
            .action = "add",
            .devnode = "/dev/bus/usb/001/036",
            .vid = "18d1",
            .pid = "2d01",
            .serial = "AOA123",
            .devclass = "00",
        };
        g_aoa_calls = 0;
        g_next_dev = &aoa_all;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(aoa_all.unref_count == 1);
        assert(g_aoa_calls == 0);

        /* Apple USB Ethernet Adapter (05ac:1402) STILL passes through! */
        struct udev_device apple_eth_all = {
            .syspath = "/sys/devices/platform/usb/1-1.2",
            .subsystem = "usb",
            .devtype = "usb_device",
            .action = "add",
            .devnode = "/dev/bus/usb/001/031",
            .vid = "05ac",
            .pid = "1402",
            .serial = "ETH123",
            .devclass = "00",
        };
        g_next_dev = &apple_eth_all;
        assert(udev_monitor_receive_device(&m) == &apple_eth_all);
        assert(apple_eth_all.unref_count == 0);

        /* Android AOA phone blocked even though aa_en == 0! */
        struct udev_device guest_android = {
            .syspath = "/sys/devices/platform/usb/1-1.3",
            .subsystem = "usb",
            .devtype = "usb_device",
            .action = "add",
            .devnode = "/dev/bus/usb/001/032",
            .vid = "18d1",
            .pid = "4ee7",
            .serial = "AND123",
            .devclass = "00",
        };
        g_next_dev = &guest_android;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(guest_android.unref_count == 1);
        assert(g_aoa_calls == 1);

        /* Pure MSC USB flash drive STILL passes through with zero AOA probe! */
        g_iface_class = OC_IFACE_PURE_MSC;
        g_aoa_calls = 0;
        struct udev_device flash_all = {
            .syspath = "/sys/devices/platform/usb/1-1.4",
            .subsystem = "usb",
            .devtype = "usb_device",
            .action = "add",
            .devnode = "/dev/bus/usb/001/033",
            .vid = "0781",
            .pid = "5581",
            .serial = "FLASH1",
            .devclass = "00",
        };
        g_next_dev = &flash_all;
        assert(udev_monitor_receive_device(&m) == &flash_all);
        assert(flash_all.unref_count == 0);
        assert(g_aoa_calls == 0);

        /* USB hub & Microchip bridge STILL pass through! */
        struct udev_device mchp_all = {
            .syspath = "/sys/devices/platform/usb/1-1.5",
            .subsystem = "usb",
            .devtype = "usb_device",
            .action = "add",
            .devnode = "/dev/bus/usb/001/034",
            .vid = "0424",
            .pid = "2530",
            .serial = NULL,
            .devclass = "00",
        };
        g_next_dev = &mchp_all;
        assert(udev_monitor_receive_device(&m) == &mchp_all);

        /* =====================================================================
         * Test 27: udev_monitor_receive_device() NEVER returns NULL after
         * suppressing a phone (would kill svcjciusbmgr.so CUDevMonitor::run()!).
         * ===================================================================== */
        /* 27a: Cold-boot race — 1-1.1 (suppressed iPhone) arrives BEFORE
         *      2-1.1 (Media Reader) and 2-1.3 (Apple USB Ethernet 05ac:1402).
         *      Both non-phone devices MUST be delivered with zero NULL returns. */
        reset_all(0, 0);
        g_flag_all = 1;
        g_iface_class = OC_IFACE_PURE_MSC;
        struct udev_device race_iphone = {
            .syspath = "/sys/devices/platform/usb/1-1/1-1.1",
            .subsystem = "usb",
            .devtype = "usb_device",
            .action = "add",
            .devnode = "/dev/bus/usb/001/003",
            .vid = "05ac",
            .pid = "12a8",
            .serial = "deadbeef00001111222233334444555566667777",
            .devclass = "00",
        };
        struct udev_device race_reader = {
            .syspath = "/sys/devices/platform/usb/2-1/2-1.1",
            .subsystem = "usb",
            .devtype = "usb_device",
            .action = "add",
            .devnode = "/dev/bus/usb/002/003",
            .vid = "0424",
            .pid = "4063",
            .serial = "READER1",
            .devclass = "00",
        };
        struct udev_device race_eth = {
            .syspath = "/sys/devices/platform/usb/2-1/2-1.3",
            .subsystem = "usb",
            .devtype = "usb_device",
            .action = "add",
            .devnode = "/dev/bus/usb/002/004",
            .vid = "05ac",
            .pid = "1402",
            .serial = "ETH001",
            .devclass = "00",
        };
        int mon_pipe[2];
        assert(pipe(mon_pipe) == 0);
        mon_queue_reset(mon_pipe[0]);
        mon_queue_push(mon_pipe[1], &race_iphone, 0);
        mon_queue_push(mon_pipe[1], &race_reader, 0);
        mon_queue_push(mon_pipe[1], &race_eth, 0);
        assert(udev_monitor_receive_device(&m) == &race_reader);
        assert(race_iphone.unref_count == 1);
        assert(race_reader.unref_count == 0);
        assert(udev_monitor_receive_device(&m) == &race_eth);
        assert(race_eth.unref_count == 0);

        /* 27b: Blocking poll() wakeup + intermediate libudev-filtered NULLs
         *      (errno=0 and errno=EAGAIN) while waiting for the next real device. */
        mon_queue_push(mon_pipe[1], &race_iphone, 0);
        mon_queue_push(mon_pipe[1], NULL, 0);
        mon_queue_push(mon_pipe[1], NULL, EAGAIN);
        mon_delayed_push_t dpush = {
            .write_fd = mon_pipe[1],
            .dev = &race_eth,
            .delay_us = 30000u,
        };
        pthread_t push_thr;
        assert(pthread_create(&push_thr, NULL, mon_delayed_push_fn, &dpush) == 0);
        assert(udev_monitor_receive_device(&m) == &race_eth);
        assert(pthread_join(push_thr, NULL) == 0);
        assert(race_iphone.unref_count == 2);

        /* 27c: Initial unsuppressed NULL preserves stock libudev behavior immediately. */
        mon_queue_push(mon_pipe[1], NULL, 0);
        assert(udev_monitor_receive_device(&m) == NULL);

        /* 27d: Fatal errors after suppression (ENOMEM, 8x EIO) exit cleanly, while
         *      err_streak resets on benign EAGAIN and single ENOBUFS recovers. */
        mon_queue_push(mon_pipe[1], &race_iphone, 0);
        mon_queue_push(mon_pipe[1], NULL, ENOMEM);
        assert(udev_monitor_receive_device(&m) == NULL);

        mon_queue_push(mon_pipe[1], &race_iphone, 0);
        for (int k = 0; k < 7; ++k) mon_queue_push(mon_pipe[1], NULL, EIO);
        mon_queue_push(mon_pipe[1], NULL, EAGAIN); /* resets err_streak to 0 */
        for (int k = 0; k < 7; ++k) mon_queue_push(mon_pipe[1], NULL, ENOBUFS);
        mon_queue_push(mon_pipe[1], &race_eth, 0);
        assert(udev_monitor_receive_device(&m) == &race_eth);

        mon_queue_push(mon_pipe[1], &race_iphone, 0);
        for (int k = 0; k < 8; ++k) mon_queue_push(mon_pipe[1], NULL, EIO);
        assert(udev_monitor_receive_device(&m) == NULL);

        /* 27e: EINTR interrupting poll() retries cleanly until real device arrives. */
        {
            struct sigaction sa, old_sa;
            memset(&sa, 0, sizeof(sa));
            sa.sa_handler = mon_sigusr1_handler;
            sigemptyset(&sa.sa_mask);
            sa.sa_flags = 0; /* no SA_RESTART -> poll() returns EINTR */
            assert(sigaction(SIGUSR1, &sa, &old_sa) == 0);
            g_sigusr1_seen = 0;
            int prev_unref = __atomic_load_n(&race_iphone.unref_count, __ATOMIC_ACQUIRE);
            mon_queue_push(mon_pipe[1], &race_iphone, 0);
            mon_eintr_arg_t earg = {
                .target = pthread_self(),
                .write_fd = mon_pipe[1],
                .dev = &race_reader,
                .sup_dev = &race_iphone,
                .target_unrefs = prev_unref + 1,
            };
            pthread_t eintr_thr;
            assert(pthread_create(&eintr_thr, NULL, mon_eintr_helper_fn, &earg) == 0);
            assert(udev_monitor_receive_device(&m) == &race_reader);
            assert(pthread_join(eintr_thr, NULL) == 0);
            assert(g_sigusr1_seen == 1);
            assert(sigaction(SIGUSR1, &old_sa, NULL) == 0);
        }

        /* 27f: pthread_cancel() responsiveness (CUDevMonitor::stop()) while parked in poll().
         *      Wait deterministically for suppression to finish before cancelling. */
        {
            int prev_unref = __atomic_load_n(&race_iphone.unref_count, __ATOMIC_ACQUIRE);
            mon_queue_push(mon_pipe[1], &race_iphone, 0);
            pthread_t cancel_thr;
            assert(pthread_create(&cancel_thr, NULL, mon_cancel_recv_fn, &m) == 0);
            for (int i = 0; i < 200; ++i) {
                if (__atomic_load_n(&race_iphone.unref_count, __ATOMIC_ACQUIRE) >= prev_unref + 1) {
                    break;
                }
                usleep(1000u);
            }
            assert(__atomic_load_n(&race_iphone.unref_count, __ATOMIC_ACQUIRE) == prev_unref + 1);
            usleep(10000u);
            assert(pthread_cancel(cancel_thr) == 0);
            void *cancel_ret = NULL;
            assert(pthread_join(cancel_thr, &cancel_ret) == 0);
            assert(cancel_ret == PTHREAD_CANCELED);
        }

        /* 27g: POLLHUP | POLLIN drains a final non-suppressed device before returning NULL. */
        mon_queue_push(mon_pipe[1], &race_iphone, 0);
        mon_queue_push(mon_pipe[1], &race_eth, 0);
        close(mon_pipe[1]);
        assert(udev_monitor_receive_device(&m) == &race_eth);
        assert(udev_monitor_receive_device(&m) == NULL);
        close(mon_pipe[0]);

        /* 27h: Closed pipe with only a suppressed event exits cleanly with NULL on POLLHUP. */
        assert(pipe(mon_pipe) == 0);
        mon_queue_reset(mon_pipe[0]);
        mon_queue_push(mon_pipe[1], &race_iphone, 0);
        close(mon_pipe[1]);
        assert(udev_monitor_receive_device(&m) == NULL);
        close(mon_pipe[0]);
        mon_queue_reset(-1);

        printf("ALL_USBMGR_TESTS_OK\n");
        return 0;
    }
    """
)


DIAG_HARNESS = textwrap.dedent(
    r"""
    #include <assert.h>
    #include <errno.h>
    #include <pthread.h>
    #include <signal.h>
    #include <stddef.h>
    #include <stdint.h>
    #include <stdio.h>
    #include <stdlib.h>
    #include <string.h>
    #include <sys/stat.h>
    #include <unistd.h>

    #define OC_IFACE_PROBE 0
    #define OC_IFACE_PURE_MSC 1
    #define OC_IFACE_UNREADY -1
    #define OC_IFACE_MOCK_REAL -2

    struct udev { int dummy; };
    struct udev_monitor { int dummy; };
    struct udev_device {
        const char *syspath;
        const char *subsystem;
        const char *devtype;
        const char *action;
        const char *devnode;
        const char *vid;
        const char *pid;
        const char *serial;
        const char *devclass;
        struct udev_device *parent;
        int unref_count;
    };

    extern char *SerialID_BufGetWCP(
        char *buf,
        char *serial_id, uint32_t *serial_len,
        char *bt_mac, uint32_t *bt_mac_len,
        char *wf_mac, uint32_t *wf_mac_len,
        char *friendly_name, uint32_t *friendly_name_len,
        uint32_t *connect_mode, uint32_t *last_video,
        uint32_t *last_audio, uint32_t *connected_wcp);
    extern struct udev_device *udev_monitor_receive_device(struct udev_monitor *mon);
    extern struct udev_device *udev_device_new_from_syspath(struct udev *udev, const char *syspath);
    extern void oc_usbmgr_test_reset(void);
    extern void oc_usbmgr_test_set_diag_paths(const char *path, const char *tmp_path);
    extern uint32_t oc_usbmgr_test_diag_writes(void);
    extern size_t oc_usbmgr_test_format_max(char buf[512]);

    static pthread_mutex_t g_mock_mu = PTHREAD_MUTEX_INITIALIZER;
    static int g_flag_cp = 1;
    static int g_flag_aa = 1;
    static int g_flag_all = 0;
    static int g_aoa_raw = 1;
    static uint16_t g_aoa_proto = 2;
    static int g_aoa_err = 0;
    static int g_iface_mode = OC_IFACE_PROBE;
    static int g_iface_unready_left = 0;
    static struct udev_device *g_next_dev = NULL;
    static void (*g_on_usleep)(int call_idx) = NULL;
    static int g_usleep_calls = 0;

    #define MAX_REG 64
    static struct udev_device *g_reg[MAX_REG];
    static int g_reg_n = 0;

    typedef struct {
        const char *serial;
        const char *bt_mac;
        const char *wf_mac;
        uint32_t connected_wcp;
    } mock_wcp_slot_t;
    static mock_wcp_slot_t g_slots[14];
    static char g_wcp_buf[15];

    static void reg_dev(struct udev_device *d) {
        pthread_mutex_lock(&g_mock_mu);
        assert(g_reg_n < MAX_REG);
        g_reg[g_reg_n++] = d;
        pthread_mutex_unlock(&g_mock_mu);
    }

    int oc_test_flag_cp(void) { return __atomic_load_n(&g_flag_cp, __ATOMIC_ACQUIRE); }
    int oc_test_flag_aa(void) { return __atomic_load_n(&g_flag_aa, __ATOMIC_ACQUIRE); }
    int oc_test_flag_all(void) { return __atomic_load_n(&g_flag_all, __ATOMIC_ACQUIRE); }
    size_t oc_test_read_cmdline(char *buf, size_t cap) { (void)buf; (void)cap; return 0; }
    int oc_test_probe_aoa(const char *devnode, uint16_t *proto_out, int *err_out) {
        (void)devnode;
        pthread_mutex_lock(&g_mock_mu);
        int raw = g_aoa_raw;
        *proto_out = g_aoa_proto;
        *err_out = g_aoa_err;
        pthread_mutex_unlock(&g_mock_mu);
        return raw;
    }
    int oc_test_classify_interfaces(const char *syspath) {
        (void)syspath;
        pthread_mutex_lock(&g_mock_mu);
        int res = g_iface_mode;
        if (g_iface_unready_left > 0) {
            g_iface_unready_left--;
            res = OC_IFACE_UNREADY;
        }
        pthread_mutex_unlock(&g_mock_mu);
        return res;
    }
    void oc_test_usleep(unsigned usec) {
        (void)usec;
        int idx = __atomic_add_fetch(&g_usleep_calls, 1, __ATOMIC_ACQ_REL);
        void (*cb)(int) = __atomic_load_n(&g_on_usleep, __ATOMIC_ACQUIRE);
        if (cb) cb(idx);
    }

    char *mock_SerialID_BufGetWCP(
        char *buf,
        char *serial_id, uint32_t *serial_len,
        char *bt_mac, uint32_t *bt_mac_len,
        char *wf_mac, uint32_t *wf_mac_len,
        char *friendly_name, uint32_t *friendly_name_len,
        uint32_t *connect_mode, uint32_t *last_video,
        uint32_t *last_audio, uint32_t *connected_wcp) {
        if (!buf) return NULL;
        ptrdiff_t idx = buf - g_wcp_buf;
        assert(idx >= 0 && idx < 14);
        pthread_mutex_lock(&g_mock_mu);
        mock_wcp_slot_t s = g_slots[idx];
        pthread_mutex_unlock(&g_mock_mu);
        if (s.serial && s.serial[0]) {
            strncpy(serial_id, s.serial, 103);
            serial_id[103] = '\0';
            *serial_len = (uint32_t)strlen(serial_id);
        } else {
            serial_id[0] = '\0';
            *serial_len = 0;
        }
        if (s.bt_mac && s.bt_mac[0]) {
            strncpy(bt_mac, s.bt_mac, 19);
            bt_mac[19] = '\0';
            *bt_mac_len = (uint32_t)strlen(bt_mac);
        } else {
            bt_mac[0] = '\0';
            *bt_mac_len = 0;
        }
        if (s.wf_mac && s.wf_mac[0]) {
            strncpy(wf_mac, s.wf_mac, 19);
            wf_mac[19] = '\0';
            *wf_mac_len = (uint32_t)strlen(wf_mac);
        } else {
            wf_mac[0] = '\0';
            *wf_mac_len = 0;
        }
        friendly_name[0] = '\0';
        *friendly_name_len = 0;
        *connect_mode = 1;
        *last_video = 0;
        *last_audio = 0;
        *connected_wcp = s.connected_wcp;
        return buf + 1;
    }

    struct udev_device *mock_udev_monitor_receive_device(struct udev_monitor *mon) {
        (void)mon;
        pthread_mutex_lock(&g_mock_mu);
        struct udev_device *d = g_next_dev;
        pthread_mutex_unlock(&g_mock_mu);
        return d;
    }
    int udev_monitor_get_fd(struct udev_monitor *mon) {
        (void)mon;
        return -1;
    }
    struct udev_device *mock_udev_device_new_from_syspath(struct udev *udev, const char *syspath) {
        (void)udev;
        pthread_mutex_lock(&g_mock_mu);
        struct udev_device *found = NULL;
        for (int i = 0; i < g_reg_n; ++i) {
            if (g_reg[i] && g_reg[i]->syspath && syspath && strcmp(g_reg[i]->syspath, syspath) == 0) {
                found = g_reg[i];
                break;
            }
        }
        if (!found) found = g_next_dev;
        pthread_mutex_unlock(&g_mock_mu);
        return found;
    }
    struct udev_device *udev_device_unref(struct udev_device *dev) {
        if (dev) __atomic_add_fetch(&dev->unref_count, 1, __ATOMIC_RELAXED);
        return NULL;
    }
    const char *udev_device_get_syspath(struct udev_device *dev) { return dev ? dev->syspath : NULL; }
    const char *udev_device_get_subsystem(struct udev_device *dev) { return dev ? dev->subsystem : NULL; }
    const char *udev_device_get_devtype(struct udev_device *dev) { return dev ? dev->devtype : NULL; }
    const char *udev_device_get_action(struct udev_device *dev) { return dev ? dev->action : NULL; }
    const char *udev_device_get_devnode(struct udev_device *dev) { return dev ? dev->devnode : NULL; }
    const char *udev_device_get_sysattr_value(struct udev_device *dev, const char *attr) {
        if (!dev || !attr) return NULL;
        if (strcmp(attr, "idVendor") == 0) return dev->vid;
        if (strcmp(attr, "idProduct") == 0) return dev->pid;
        if (strcmp(attr, "serial") == 0) return dev->serial;
        if (strcmp(attr, "bDeviceClass") == 0) return dev->devclass;
        return NULL;
    }
    struct udev_device *udev_device_get_parent_with_subsystem_devtype(
        struct udev_device *dev, const char *subsystem, const char *devtype) {
        struct udev_device *cur = dev ? dev->parent : NULL;
        while (cur) {
            struct udev_device *res = udev_device_new_from_syspath(NULL, cur->syspath);
            if (res) {
                int s_ok = !subsystem || (res->subsystem && strcmp(res->subsystem, subsystem) == 0);
                int d_ok = !devtype || (res->devtype && strcmp(res->devtype, devtype) == 0);
                if (s_ok && d_ok) return res;
            }
            cur = cur->parent;
        }
        return NULL;
    }

    static void deliver_wcp_table(void) {
        char *cur = g_wcp_buf;
        for (int i = 0; i < 14; ++i) {
            char sid[104], bmac[20], wmac[20], fname[256];
            uint32_t slen = 0, blen = 0, wlen = 0, flen = 0, cm = 0, lv = 0, la = 0, cw = 0;
            cur = SerialID_BufGetWCP(cur, sid, &slen, bmac, &blen, wmac, &wlen, fname, &flen,
                                     &cm, &lv, &la, &cw);
            assert(cur != NULL);
        }
    }

    static void deliver_on_3rd_wait(int idx) {
        if (idx == 3) deliver_wcp_table();
    }

    static void read_file_str(const char *path, char *buf, size_t cap) {
        FILE *f = fopen(path, "rb");
        assert(f != NULL);
        size_t n = fread(buf, 1, cap - 1, f);
        buf[n] = '\0';
        fclose(f);
    }

    static long parse_i32_field(const char *text, const char *key) {
        char pat[32];
        snprintf(pat, sizeof(pat), "%s=", key);
        const char *p = strstr(text, pat);
        if (!p) {
            fprintf(stderr, "missing field '%s' in: %s\n", key, text);
            assert(0);
        }
        p += strlen(pat);
        char *end = NULL;
        long v = strtol(p, &end, 10);
        assert(end != p);
        return v;
    }

    static uint32_t parse_u32_field(const char *text, const char *key) {
        char pat[32];
        snprintf(pat, sizeof(pat), "%s=", key);
        const char *p = strstr(text, pat);
        if (!p) {
            fprintf(stderr, "missing field '%s' in: %s\n", key, text);
            assert(0);
        }
        p += strlen(pat);
        char *end = NULL;
        unsigned long v = strtoul(p, &end, 10);
        assert(end != p && (*end == ' ' || *end == '\n' || *end == '\0'));
        return (uint32_t)v;
    }

    typedef struct {
        int tid;
        struct udev *u;
        struct udev_device *dev;
    } tsan_worker_t;

    static void *tsan_worker_fn(void *arg) {
        tsan_worker_t *w = (tsan_worker_t *)arg;
        for (int i = 0; i < 20; ++i) {
            if (w->tid == 0 && (i % 5) == 0) {
                deliver_wcp_table();
            } else {
                (void)udev_device_new_from_syspath(w->u, w->dev->syspath);
            }
            usleep(1000);
        }
        return NULL;
    }

    int main(int argc, char **argv) {
        assert(argc == 3);
        const char *dir = argv[1];
        const char *mode = argv[2];
        char diag_path[256], diag_tmp[256], buf[1024];
        snprintf(diag_path, sizeof(diag_path), "%s/usbmgr.diag", dir);
        snprintf(diag_tmp, sizeof(diag_tmp), "%s/usbmgr.diag.tmp", dir);

        struct udev u = {0};
        struct udev_monitor m = {0};

        if (strcmp(mode, "tsan") == 0) {
            oc_usbmgr_test_reset();
            oc_usbmgr_test_set_diag_paths(diag_path, diag_tmp);
            g_flag_cp = 1;
            g_flag_aa = 1;
            g_slots[0].serial = "4aa23c7224012d49991cabaf0ba031c4b6a70dc9";
            g_slots[0].bt_mac = "58:E2:8F:45:90:A9";
            g_slots[0].wf_mac = "58:E2:8F:45:90:A8";
            g_slots[0].connected_wcp = 1;

            struct udev_device devs[4] = {
                {
                    .syspath = "/sys/devices/usb1/1-1/1-1.1", .subsystem = "usb",
                    .devtype = "usb_device", .action = "add", .devnode = "/dev/bus/usb/001/002",
                    .vid = "05ac", .pid = "12a8", .serial = "4aa23c7224012d49991cabaf0ba031c4b6a70dc9",
                    .devclass = "00",
                },
                {
                    .syspath = "/sys/devices/usb1/1-1/1-1.2", .subsystem = "usb",
                    .devtype = "usb_device", .action = "add", .devnode = "/dev/bus/usb/001/003",
                    .vid = "05ac", .pid = "12a8", .serial = "guest1234567890",
                    .devclass = "00",
                },
                {
                    .syspath = "/sys/devices/usb1/1-1/1-1.3", .subsystem = "usb",
                    .devtype = "usb_device", .action = "add", .devnode = "/dev/bus/usb/001/004",
                    .vid = "18d1", .pid = "4ee7", .devclass = "00",
                },
                {
                    .syspath = "/sys/devices/usb1/1-1/1-1.4", .subsystem = "usb",
                    .devtype = "usb_device", .action = "add", .devnode = "/dev/bus/usb/001/005",
                    .vid = "18d1", .pid = "2d01", .devclass = "00",
                },
            };
            for (int i = 0; i < 4; ++i) reg_dev(&devs[i]);

            pthread_t thrs[4];
            tsan_worker_t args[4];
            for (int i = 0; i < 4; ++i) {
                args[i].tid = i;
                args[i].u = &u;
                args[i].dev = &devs[i];
                assert(pthread_create(&thrs[i], NULL, tsan_worker_fn, &args[i]) == 0);
            }
            for (int i = 0; i < 4; ++i) assert(pthread_join(thrs[i], NULL) == 0);

            /* Final forced commit guarantees latest counters are flushed atomically. */
            deliver_wcp_table();
            assert(access(diag_path, F_OK) == 0);
            assert(access(diag_tmp, F_OK) != 0);
            read_file_str(diag_path, buf, sizeof(buf));
            assert(strlen(buf) <= 511u);
            assert(parse_i32_field(buf, "cp_en") == 1);
            assert(parse_i32_field(buf, "aa_en") == 1);
            assert(parse_i32_field(buf, "blk_all") == 0);
            assert(parse_i32_field(buf, "wcp_loaded") == 1);
            assert(parse_i32_field(buf, "wcp_cnt") == 1);
            assert(parse_i32_field(buf, "sup_aa") >= 40);
            assert(parse_i32_field(buf, "aoa_ok") >= 20);
            assert(parse_i32_field(buf, "alw") >= 20);
            assert(parse_i32_field(buf, "exp_cnt") == 1);
            assert(parse_u32_field(buf, "ts_ms") > 0u);

            /* Mode-2 (blk_all=1) concurrent TSan pass: guest iPhone + Android blocked, Ethernet allowed. */
            oc_usbmgr_test_reset();
            oc_usbmgr_test_set_diag_paths(diag_path, diag_tmp);
            g_flag_cp = 0;
            g_flag_aa = 0;
            g_flag_all = 1;
            devs[0].serial = NULL;
            devs[1].pid = "1402"; /* Apple USB Ethernet allowed */
            for (int i = 0; i < 4; ++i) {
                assert(pthread_create(&thrs[i], NULL, tsan_worker_fn, &args[i]) == 0);
            }
            for (int i = 0; i < 4; ++i) assert(pthread_join(thrs[i], NULL) == 0);
            deliver_wcp_table();
            read_file_str(diag_path, buf, sizeof(buf));
            assert(parse_i32_field(buf, "cp_en") == 0);
            assert(parse_i32_field(buf, "aa_en") == 0);
            assert(parse_i32_field(buf, "blk_all") == 1);
            assert(parse_i32_field(buf, "sup_aa") >= 40);
            assert(parse_i32_field(buf, "alw") >= 20);
            puts("USBMGR_DIAG_TSAN_OK");
            return 0;
        }

        /* 1. Worst-case formatted string length must be strictly <= 511 B. */
        char max_buf[512];
        size_t max_len = oc_usbmgr_test_format_max(max_buf);
        assert(max_len > 0u && max_len <= 511u);
        assert(max_buf[max_len - 1u] == '\n');
        assert(strstr(max_buf, "aoa_errno=-2147483648 exp_cnt=8 ts_ms=4294967295\n") != NULL);

        /* 2. O_NOFOLLOW symlink rejection on .tmp must never overwrite target canary. */
        oc_usbmgr_test_reset();
        char canary[256];
        snprintf(canary, sizeof(canary), "%s/canary.txt", dir);
        {
            FILE *f = fopen(canary, "wb");
            assert(f != NULL);
            fputs("CANARY_INTACT", f);
            fclose(f);
        }
        assert(symlink(canary, diag_tmp) == 0);
        oc_usbmgr_test_set_diag_paths(diag_path, diag_tmp);
        deliver_wcp_table();
        assert(oc_usbmgr_test_diag_writes() == 0u);
        read_file_str(canary, buf, sizeof(buf));
        assert(strcmp(buf, "CANARY_INTACT") == 0);
        assert(unlink(diag_tmp) == 0);

        /* 3. Exact accuracy for all 14 fields across coldplug wait, CP/AA suppression,
         *    MSC skip, zero_if retry, AOA ok/err/errno, and exp_cnt add/remove. */
        oc_usbmgr_test_reset();
        oc_usbmgr_test_set_diag_paths(diag_path, diag_tmp);
        g_flag_cp = 1;
        g_flag_aa = 1;
        g_usleep_calls = 0;
        g_slots[0].serial = "4aa23c7224012d49991cabaf0ba031c4b6a70dc9";
        g_slots[0].bt_mac = "58:E2:8F:45:90:A9";
        g_slots[0].wf_mac = "58:E2:8F:45:90:A8";
        g_slots[1].serial = "00008110-001234567890ABCD";
        g_slots[1].connected_wcp = 1;
        g_on_usleep = deliver_on_3rd_wait;

        struct udev_device iphone_paired = {
            .syspath = "/sys/devices/usb1/1-1/1-1.1", .subsystem = "usb",
            .devtype = "usb_device", .action = "add", .devnode = "/dev/bus/usb/001/010",
            .vid = "05ac", .pid = "12a8", .serial = "4AA23C7224012D49991CABAF0BA031C4B6A70DC9",
            .devclass = "00",
        };
        g_next_dev = &iphone_paired;
        assert(udev_monitor_receive_device(&m) == NULL);
        g_on_usleep = NULL;
        assert(access(diag_path, F_OK) == 0);
        assert(access(diag_tmp, F_OK) != 0);
        read_file_str(diag_path, buf, sizeof(buf));
        assert(parse_i32_field(buf, "cp_en") == 1);
        assert(parse_i32_field(buf, "aa_en") == 1);
        assert(parse_i32_field(buf, "wcp_loaded") == 1);
        assert(parse_i32_field(buf, "wcp_cnt") == 2);
        assert(parse_i32_field(buf, "wait_iters") == 3);
        assert(parse_i32_field(buf, "sup_cp") == 1);
        assert(parse_i32_field(buf, "exp_cnt") == 0);
        uint32_t ts_first = parse_u32_field(buf, "ts_ms");
        assert(ts_first > 0u);

        /* Guest iPhone allowed -> alw=1, exp_cnt=1; remove -> exp_cnt=0. */
        struct udev_device iphone_guest = iphone_paired;
        iphone_guest.syspath = "/sys/devices/usb1/1-1/1-1.2";
        iphone_guest.serial = "guest0000000000000";
        g_next_dev = &iphone_guest;
        assert(udev_monitor_receive_device(&m) == &iphone_guest);
        read_file_str(diag_path, buf, sizeof(buf));
        assert(parse_i32_field(buf, "alw") == 1);
        assert(parse_i32_field(buf, "exp_cnt") == 1);

        iphone_guest.action = "remove";
        g_next_dev = &iphone_guest;
        assert(udev_monitor_receive_device(&m) == &iphone_guest);
        read_file_str(diag_path, buf, sizeof(buf));
        assert(parse_i32_field(buf, "exp_cnt") == 0);

        /* Pure MSC flash drive -> msc_skip=1, alw=2, exp_cnt=1; remove -> exp_cnt=0. */
        g_iface_mode = OC_IFACE_PURE_MSC;
        struct udev_device flash = {
            .syspath = "/sys/devices/usb1/1-1/1-1.3", .subsystem = "usb",
            .devtype = "usb_device", .action = "add", .devnode = "/dev/bus/usb/001/011",
            .vid = "0781", .pid = "5583", .devclass = "00",
        };
        g_next_dev = &flash;
        assert(udev_monitor_receive_device(&m) == &flash);
        read_file_str(diag_path, buf, sizeof(buf));
        assert(parse_i32_field(buf, "msc_skip") == 1);
        assert(parse_i32_field(buf, "alw") == 2);
        assert(parse_i32_field(buf, "exp_cnt") == 1);
        flash.action = "remove";
        g_next_dev = &flash;
        assert(udev_monitor_receive_device(&m) == &flash);

        /* Zero-interface race settling on retry -> zero_if=1, aoa_ok=1, sup_aa=1. */
        g_iface_mode = OC_IFACE_PROBE;
        g_iface_unready_left = 2;
        g_aoa_raw = 1;
        g_aoa_proto = 2;
        g_aoa_err = 0;
        struct udev_device android = {
            .syspath = "/sys/devices/usb1/1-1/1-1.4", .subsystem = "usb",
            .devtype = "usb_device", .action = "add", .devnode = "/dev/bus/usb/001/012",
            .vid = "18d1", .pid = "4ee7", .devclass = "00",
        };
        g_next_dev = &android;
        assert(udev_monitor_receive_device(&m) == NULL);

        /* Already-AOA PID (18d1:2d01) -> sup_aa=2 without probing. */
        struct udev_device aoa_dev = android;
        aoa_dev.syspath = "/sys/devices/usb1/1-1/1-1.5";
        aoa_dev.pid = "2d01";
        g_next_dev = &aoa_dev;
        assert(udev_monitor_receive_device(&m) == NULL);

        /* Refill token bucket before checking AOA error cases so every flush lands immediately. */
        usleep(180000);

        /* AOA open EACCES -> aoa_err=1, aoa_errno=EACCES, alw=3. */
        g_aoa_raw = -1;
        g_aoa_err = EACCES;
        struct udev_device err_dev = android;
        err_dev.syspath = "/sys/devices/usb1/1-1/1-1.6";
        g_next_dev = &err_dev;
        assert(udev_monitor_receive_device(&m) == &err_dev);
        read_file_str(diag_path, buf, sizeof(buf));
        assert(parse_i32_field(buf, "aoa_err") == 1);
        assert(parse_i32_field(buf, "aoa_errno") == EACCES);
        assert(parse_i32_field(buf, "alw") == 3);

        /* AOA ioctl ETIMEDOUT -> aoa_err=2, aoa_errno=ETIMEDOUT, alw=4. */
        g_aoa_raw = -2;
        g_aoa_err = ETIMEDOUT;
        err_dev.syspath = "/sys/devices/usb1/1-1/1-1.7";
        g_next_dev = &err_dev;
        assert(udev_monitor_receive_device(&m) == &err_dev);
        read_file_str(diag_path, buf, sizeof(buf));
        assert(parse_i32_field(buf, "aoa_err") == 2);
        assert(parse_i32_field(buf, "aoa_errno") == ETIMEDOUT);
        assert(parse_i32_field(buf, "alw") == 4);

        /* Benign non-AOA EP0 STALL (EPIPE) must NOT increment aoa_err or clobber aoa_errno. */
        g_aoa_raw = -2;
        g_aoa_err = EPIPE;
        err_dev.syspath = "/sys/devices/usb1/1-1/1-1.8";
        g_next_dev = &err_dev;
        assert(udev_monitor_receive_device(&m) == &err_dev);
        read_file_str(diag_path, buf, sizeof(buf));
        assert(parse_i32_field(buf, "aoa_err") == 2);
        assert(parse_i32_field(buf, "aoa_errno") == ETIMEDOUT);
        assert(parse_i32_field(buf, "alw") == 5);
        assert(parse_i32_field(buf, "exp_cnt") == 3);

        /* Clean non-AOA proto=0 keeps aoa_errno sticky at ETIMEDOUT and does NOT bump aoa_err. */
        g_aoa_raw = 1;
        g_aoa_proto = 0;
        g_aoa_err = 0;
        err_dev.syspath = "/sys/devices/usb1/1-1/1-1.9";
        g_next_dev = &err_dev;
        assert(udev_monitor_receive_device(&m) == &err_dev);
        read_file_str(diag_path, buf, sizeof(buf));
        assert(strlen(buf) <= 511u);
        assert(access(diag_tmp, F_OK) != 0);
        assert(parse_i32_field(buf, "zero_if") == 1);
        assert(parse_i32_field(buf, "aoa_ok") == 1);
        assert(parse_i32_field(buf, "sup_aa") == 2);
        assert(parse_i32_field(buf, "aoa_err") == 2);
        assert(parse_i32_field(buf, "aoa_errno") == ETIMEDOUT);
        assert(parse_i32_field(buf, "alw") == 6);
        assert(parse_i32_field(buf, "exp_cnt") == 4);
        uint32_t ts_mid = parse_u32_field(buf, "ts_ms");
        assert(ts_mid > 0u);
        assert((int32_t)(ts_mid - ts_first) >= 0);

        /* 4. Hotplug burst throttling: 20 back-to-back attaches must cap diag writes <= BURST,
         *    then after refill window expires the next attach flushes the updated count. */
        oc_usbmgr_test_reset();
        oc_usbmgr_test_set_diag_paths(diag_path, diag_tmp);
        g_flag_cp = 0;
        g_flag_aa = 1;
        char bpaths[22][64];
        for (int i = 0; i < 20; ++i) {
            snprintf(bpaths[i], sizeof(bpaths[i]), "/sys/devices/usb1/1-1/1-2.%d", i + 1);
            struct udev_device bd = {
                .syspath = bpaths[i], .subsystem = "usb", .devtype = "usb_device",
                .action = "add", .devnode = "/dev/bus/usb/001/030",
                .vid = "18d1", .pid = "2d01", .devclass = "00",
            };
            g_next_dev = &bd;
            assert(udev_monitor_receive_device(&m) == NULL);
        }
        uint32_t burst_writes = oc_usbmgr_test_diag_writes();
        /* 1 forced init_flags write + at most OC_USBMGR_DIAG_BURST (4 in test) burst writes. */
        assert(burst_writes >= 2u && burst_writes <= 6u);
        usleep(80000); /* refill > 1 token (REFILL_MS=40 ms in test) */
        snprintf(bpaths[20], sizeof(bpaths[20]), "/sys/devices/usb1/1-1/1-2.21");
        struct udev_device bd21 = {
            .syspath = bpaths[20], .subsystem = "usb", .devtype = "usb_device",
            .action = "add", .devnode = "/dev/bus/usb/001/031",
            .vid = "18d1", .pid = "2d01", .devclass = "00",
        };
        g_next_dev = &bd21;
        assert(udev_monitor_receive_device(&m) == NULL);
        assert(oc_usbmgr_test_diag_writes() == burst_writes + 1u);
        read_file_str(diag_path, buf, sizeof(buf));
        assert(parse_i32_field(buf, "sup_aa") == 21);
        uint32_t ts_last = parse_u32_field(buf, "ts_ms");
        assert(ts_last > 0u);
        assert((int32_t)(ts_last - ts_mid) >= 0);

        /* 5. Mode-2 (blk_all=1) diag verification: cp_en=0 aa_en=0 blk_all=1,
         *    blocks guest iPhone & Android while allowing Apple USB Ethernet. */
        oc_usbmgr_test_reset();
        oc_usbmgr_test_set_diag_paths(diag_path, diag_tmp);
        g_flag_cp = 0;
        g_flag_aa = 0;
        g_flag_all = 1;
        g_iface_mode = OC_IFACE_PROBE;
        g_aoa_raw = 1;
        g_aoa_proto = 2;
        g_aoa_err = 0;
        struct udev_device m2_iphone = {
            .syspath = "/sys/devices/usb1/1-1/1-3.1", .subsystem = "usb",
            .devtype = "usb_device", .action = "add", .devnode = "/dev/bus/usb/001/040",
            .vid = "05ac", .pid = "12a8", .serial = NULL, .devclass = "00",
        };
        g_next_dev = &m2_iphone;
        assert(udev_monitor_receive_device(&m) == NULL);
        struct udev_device m2_android = {
            .syspath = "/sys/devices/usb1/1-1/1-3.2", .subsystem = "usb",
            .devtype = "usb_device", .action = "add", .devnode = "/dev/bus/usb/001/041",
            .vid = "18d1", .pid = "4ee7", .devclass = "00",
        };
        g_next_dev = &m2_android;
        assert(udev_monitor_receive_device(&m) == NULL);
        struct udev_device m2_eth = {
            .syspath = "/sys/devices/usb1/1-1/1-3.3", .subsystem = "usb",
            .devtype = "usb_device", .action = "add", .devnode = "/dev/bus/usb/001/042",
            .vid = "05ac", .pid = "1402", .serial = "ETH", .devclass = "00",
        };
        g_next_dev = &m2_eth;
        assert(udev_monitor_receive_device(&m) == &m2_eth);
        read_file_str(diag_path, buf, sizeof(buf));
        assert(parse_i32_field(buf, "cp_en") == 0);
        assert(parse_i32_field(buf, "aa_en") == 0);
        assert(parse_i32_field(buf, "blk_all") == 1);
        assert(parse_i32_field(buf, "sup_cp") == 1);
        assert(parse_i32_field(buf, "sup_aa") == 1);
        assert(parse_i32_field(buf, "alw") == 1);
        g_flag_all = 0;

        /* 6. Unwritable diag path fails silently without affecting suppression. */
        oc_usbmgr_test_set_diag_paths("/nonexistent_oc_usb_dir/usbmgr.diag",
                                      "/nonexistent_oc_usb_dir/usbmgr.diag.tmp");
        g_next_dev = &bd21;
        assert(udev_monitor_receive_device(&m) == NULL);
        oc_usbmgr_test_set_diag_paths(NULL, NULL);

        puts("USBMGR_DIAG_ASAN_OK");
        return 0;
    }
    """
)


@unittest.skipUnless(shutil.which("clang"), "Clang required")
class UsbmgrPreferWirelessTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name).resolve()

    def test_host_behavior(self):
        harness = self.folder / "harness.c"
        harness.write_text(HOST_HARNESS)
        sysfs_dir = self.folder / "sysfs"
        sysfs_dir.mkdir()
        exe = self.folder / "test_usbmgr"
        cmd = [
            "clang",
            "-O1",
            "-g",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fsanitize=address,undefined",
            "-DOC_USBMGR_HOST_TEST",
            str(SRC),
            str(harness),
            "-lpthread",
            "-o",
            str(exe),
        ]
        if sys.platform == "darwin":
            cmd.append("-fno-omit-frame-pointer")
        subprocess.run(
            cmd,
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        res = subprocess.run(
            [str(exe), str(sysfs_dir)], check=True, capture_output=True, text=True, timeout=15
        )
        self.assertIn("ALL_USBMGR_TESTS_OK", res.stdout)

    def test_host_diag_asan_ubsan(self):
        harness = self.folder / "diag_harness.c"
        harness.write_text(DIAG_HARNESS)
        exe = self.folder / "test_usbmgr_diag_asan"
        cmd = [
            "clang",
            "-O1",
            "-g",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fsanitize=address,undefined",
            "-DOC_USBMGR_HOST_TEST",
            "-DOC_USBMGR_DIAG_BURST=4u",
            "-DOC_USBMGR_DIAG_REFILL_MS=40u",
            str(SRC),
            str(harness),
            "-lpthread",
            "-o",
            str(exe),
        ]
        if sys.platform == "darwin":
            cmd.append("-fno-omit-frame-pointer")
        subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=30)
        res = subprocess.run(
            [str(exe), str(self.folder), "asan"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(res.stdout.strip(), "USBMGR_DIAG_ASAN_OK")

    def test_host_diag_tsan(self):
        harness = self.folder / "diag_harness_tsan.c"
        harness.write_text(DIAG_HARNESS)
        exe = self.folder / "test_usbmgr_diag_tsan"
        cmd = [
            "clang",
            "-O1",
            "-g",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fsanitize=thread",
            "-DOC_USBMGR_HOST_TEST",
            str(SRC),
            str(harness),
            "-lpthread",
            "-o",
            str(exe),
        ]
        subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=30)
        res = subprocess.run(
            [str(exe), str(self.folder), "tsan"],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(res.stdout.strip(), "USBMGR_DIAG_TSAN_OK")

    @unittest.skipUnless(READELF and LLD, "LLVM tools required")
    def test_arm_elf_hygiene(self):
        out = self.folder / "build"
        subprocess.run(
            ["make", f"OUT={out}", str(out / "usbmgr.so")],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        dso = out / "usbmgr.so"
        self.assertTrue(dso.is_file())
        self.assertLessEqual(dso.stat().st_size, 16384)
        info = subprocess.run(
            [READELF, "-h", "-d", "-r", "-S", "-u", "--dyn-syms", str(dso)],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout
        self.assertIn("DYN (Shared object file)", info)
        self.assertIn("ARM", info)
        for lib in (
            "svcjciusbmgr.so",
            "libudev.so.0",
            "libjcisettings_client.so",
            "libdl.so.2",
            "libpthread.so.0",
            "libc.so.6",
        ):
            self.assertIn(f"Shared library: [{lib}]", info)
        self.assertIn("Library rpath: [/jci/usbmgr:/jci/lib:/usr/lib]", info)
        self.assertNotIn("R_ARM_RELATIVE", info)
        self.assertNotIn("RELCOUNT", info)
        self.assertNotIn(".init_array", info)
        # Allow ARM EHABI unwind personality symbols (__aeabi_unwind_cpp_pr[01])
        # needed for pthread_cancel() unwinding through poll(), while forbidding
        # all runtime math/memory __aeabi_* helpers.
        aeabi_syms = set(re.findall(r"__aeabi_[A-Za-z0-9_]+", info))
        self.assertTrue(
            aeabi_syms <= {"__aeabi_unwind_cpp_pr0", "__aeabi_unwind_cpp_pr1"},
            f"unexpected __aeabi_* symbols: {sorted(aeabi_syms)}",
        )
        self.assertNotIn("__atomic_", info)
        for sym in (
            "SerialID_BufGetWCP",
            "udev_monitor_receive_device",
            "udev_device_new_from_syspath",
        ):
            self.assertRegex(info, rf"\bFUNC\s+GLOBAL\s+DEFAULT\s+\d+\s+{re.escape(sym)}\b")
        # udev_monitor_receive_device parks in poll() under CUDevMonitor::stop()
        # pthread_cancel(); verify its .ARM.exidx entry is Compact, not CantUnwind.
        m_addr = re.search(
            r"\d+:\s+([0-9a-f]+)\s+\d+\s+FUNC\s+GLOBAL\s+DEFAULT\s+\d+\s+udev_monitor_receive_device\b",
            info,
        )
        self.assertIsNotNone(m_addr)
        m_entry = re.search(
            r"FunctionAddress: 0x"
            + f"{int(m_addr.group(1), 16):X}"
            + r"\n(.*?)(?=\n      Entry|\n    \])",
            info,
            re.S,
        )
        self.assertIsNotNone(m_entry)
        self.assertIn("Model: Compact", m_entry.group(1))
        self.assertNotIn("CantUnwind", m_entry.group(1))


if __name__ == "__main__":
    unittest.main()
