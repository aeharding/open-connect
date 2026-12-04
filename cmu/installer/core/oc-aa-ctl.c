/* SPDX-License-Identifier: AGPL-3.0-or-later
 * Lock-free, zero-flash-write D-Bus control bridge for the native
 * Settings -> Devices -> Android Auto menu (#322).
 *
 * Linked only into the installed localhost api binary (not install/boot-select).
 * Invokes Mazda's stock /usr/bin/dbus-send and /usr/bin/dbus-monitor directly
 * via execve with bounded deadlines and zero shell interpolation.
 */
#include "oc-core.h"

#ifdef OC_HOST
#include <stdlib.h>
#endif

typedef struct {
    unsigned id;
    int wcp;
    char mac[18];
    char name[128];
} OcAaDev;

/* aa_mon_buf holds up to ~12 dbus-monitor hex-dump records (Mazda's BT stack
 * caps paired devices at 7). */
static char aa_out_buf[2048];
static char aa_mon_buf[12288];
static oc_u8 aa_raw_buf[4096];

static const char *aa_dbus_send_path(void) {
#ifdef OC_HOST
    const char *p = getenv("OC_HOST_DBUS_SEND");
    if (p && *p) return p;
#endif
    return "/usr/bin/dbus-send";
}

static const char *aa_dbus_monitor_path(void) {
#ifdef OC_HOST
    const char *p = getenv("OC_HOST_DBUS_MONITOR");
    if (p && *p) return p;
#endif
    return "/usr/bin/dbus-monitor";
}

static unsigned aa_poll_ms(void) {
#ifdef OC_HOST
    const char *p = getenv("OC_HOST_POLL_MS");
    if (p && *p) {
        unsigned v = 0;
        for (; *p >= '0' && *p <= '9' && v < 1000u; ++p) v = v * 10u + (unsigned)(*p - '0');
        if (!*p && v >= 1u && v <= 500u) return v;
    }
#endif
    return 500u;
}

static int aa_write(const char *s) { return oc_write_all(1, s, oc_length(s)); }

static int aa_write_json_str(const char *s) {
    static const char hex[] = "0123456789abcdef";
    char buf[128];
    unsigned n = 0;
    buf[n++] = '"';
    for (; *s; ++s) {
        if (n + 6u >= sizeof buf) {
            if (!oc_write_all(1, buf, n)) return 0;
            n = 0;
        }
        unsigned char c = (unsigned char)*s;
        if (c == '"' || c == '\\') {
            buf[n++] = '\\';
            buf[n++] = (char)c;
        } else if (c < 0x20u) {
            buf[n++] = '\\'; buf[n++] = 'u'; buf[n++] = '0'; buf[n++] = '0';
            buf[n++] = hex[(c >> 4) & 0xfu];
            buf[n++] = hex[c & 0xfu];
        } else {
            buf[n++] = (char)c;
        }
    }
    buf[n++] = '"';
    return oc_write_all(1, buf, n);
}

static int aa_dbus_send_to(const char *bus, const char *dest, const char *path,
                           const char *method, const char *arg1, const char *arg2,
                           const char *timeout_arg, char *out, unsigned out_cap) {
    const char *prog = aa_dbus_send_path();
    char *argv[10];
    unsigned n = 0;
    argv[n++] = (char *)prog;
    argv[n++] = (char *)bus;
    argv[n++] = "--print-reply";
    argv[n++] = (char *)timeout_arg;
    argv[n++] = (char *)dest;
    argv[n++] = (char *)path;
    argv[n++] = (char *)method;
    if (arg1) argv[n++] = (char *)arg1;
    if (arg2) argv[n++] = (char *)arg2;
    argv[n] = 0;
    return oc_run_cmd(prog, argv, -1, out, out_cap, -1) == 0;
}

static int aa_dbus_send(const char *bus, const char *dest, const char *path,
                        const char *method, const char *arg1, const char *arg2,
                        char *out, unsigned out_cap) {
    return aa_dbus_send_to(bus, dest, path, method, arg1, arg2,
                           "--reply-timeout=1500", out, out_cap);
}

static int aa_dbus_signal(const char *action, unsigned dev_id, const char *mac) {
    const char *prog = aa_dbus_send_path();
    char act_arg[32], id_num[24], id_arg[32], mac_arg[32];
    if (!oc_join(act_arg, sizeof act_arg, "string:", action)) return 0;
    oc_u64_dec((oc_u64)dev_id, id_num);
    if (!oc_join(id_arg, sizeof id_arg, "uint32:", id_num)) return 0;
    if (!oc_join(mac_arg, sizeof mac_arg, "string:", mac ? mac : "")) return 0;
    char *argv[] = {
        (char *)prog,
        "--address=unix:path=/tmp/dbus_service_socket",
        "--type=signal",
        "/com/jci/aapa",
        "com.jci.aapa.OpenConnectCtl",
        act_arg,
        id_arg,
        mac_arg,
        0
    };
    return oc_run_cmd(prog, argv, -1, 0, 0, -1) == 0;
}

/* True if p starts a line (after optional leading spaces/tabs) with tok.
 * Anchoring prevents phone names inside quoted `string "..."` payloads from
 * spoofing D-Bus type tokens such as `boolean false` or `int32 1`. */
static int aa_line_match(const char *buf, const char *p, const char *tok) {
    if (!oc_prefix(p, tok)) return 0;
    const char *q = p;
    while (q > buf && (q[-1] == ' ' || q[-1] == '\t')) --q;
    return q == buf || q[-1] == '\n' || q[-1] == '\r';
}

static int aa_tok_end(char c) {
    return c == '\0' || c == '\n' || c == '\r' || c == ' ' || c == '\t';
}

static int aa_find_bool_tri(const char *buf) {
    for (const char *s = buf; *s; ++s) {
        if (aa_line_match(buf, s, "boolean ")) {
            const char *v = s + 8;
            if (oc_prefix(v, "true") && aa_tok_end(v[4])) return 1;
            if (oc_prefix(v, "false") && aa_tok_end(v[5])) return 0;
            return -1;
        }
    }
    return -1;
}

static int aa_query_aa_active_to(const char *timeout_arg) {
    aa_out_buf[0] = 0;
    if (!aa_dbus_send_to("--address=unix:path=/tmp/dbus_hmi_socket",
                         "--dest=com.jci.aapa", "/com/jci/aapa",
                         "com.jci.aapa.GetStatusMenuInfo", 0, 0,
                         timeout_arg, aa_out_buf, sizeof aa_out_buf))
        return -1;
    return aa_find_bool_tri(aa_out_buf);
}

static int aa_query_aa_active(void) {
    return aa_query_aa_active_to("--reply-timeout=1500");
}

static int aa_ctl_try_lock(const char *token_path, int *fd_out) {
    *fd_out = -1;
    if (!token_path || !token_path[0]) return 1;
    char dir[512], lpath[512];
    const char *leaf = 0;
    if (!oc_split_parent_leaf(token_path, dir, sizeof dir, &leaf)) return -1;
    if (!oc_join(lpath, sizeof lpath, dir, "/aa-ctl.lock")) return -1;
    long fd = oc_openat(OC_CWD, lpath, OC_WRITE | OC_CREATE | OC_BLOCKING, 0600);
    if (fd < 0) return -1;
    long lr = oc_lock((int)fd);
    if (lr < 0) {
        (void)oc_close((int)fd);
        return oc_is_wouldblock(lr) ? 0 : -1;
    }
    *fd_out = (int)fd;
    return 1;
}

static void aa_ctl_unlock(int fd) {
    if (fd >= 0) {
        (void)oc_unlock(fd);
        (void)oc_close(fd);
    }
}

static int aa_query_carplay_active(void) {
    aa_out_buf[0] = 0;
    if (!aa_dbus_send("--address=unix:path=/tmp/dbus_service_socket",
                      "--dest=com.jci.carplay", "/com/jci/carplay",
                      "com.jci.carplay.GetConnectDeviceInfo", 0, 0,
                      aa_out_buf, sizeof aa_out_buf))
        return -1;
    /* GetConnectDeviceInfo returns ((su)(ssuusss)bb); the first line-anchored
     * boolean is isActiveCPSession (preceding string fields are quoted). */
    return aa_find_bool_tri(aa_out_buf);
}

static unsigned aa_query_hfp_dev_id(void) {
    aa_out_buf[0] = 0;
    if (!aa_dbus_send("--address=unix:path=/tmp/dbus_hmi_socket",
                      "--dest=com.jci.bca", "/com/jci/bca",
                      "com.jci.bca.QueryConnectStatus", "uint32:1", 0,
                      aa_out_buf, sizeof aa_out_buf))
        return 0;
    oc_u64 vals[4] = {0, 0, 0, 0};
    int negs[4] = {0, 0, 0, 0};
    unsigned found = 0;
    const char *p = aa_out_buf;
    while (*p && found < 4u) {
        if (aa_line_match(aa_out_buf, p, "int32 ")) {
            p += 6;
            int neg = 0;
            if (*p == '-') { neg = 1; ++p; }
            if (*p >= '0' && *p <= '9') {
                oc_u64 v = 0;
                while (*p >= '0' && *p <= '9') {
                    if (v < 0x100000000ULL) v = v * 10ULL + (oc_u64)(*p - '0');
                    ++p;
                }
                vals[found] = v;
                negs[found] = neg;
                ++found;
            }
        } else {
            ++p;
        }
    }
    if (found == 4u && !negs[0] && !negs[1] && !negs[2] && !negs[3] &&
        vals[0] == 1ULL && vals[1] == 3ULL && vals[3] == 100ULL &&
        vals[2] > 0ULL && vals[2] < 100ULL) {
        return (unsigned)vals[2];
    }
    return 0;
}

static int aa_hex_nibble(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

/* Returns device count (>= 0) on a complete AvailablePairedListResp, or -1 if
 * the response is missing or truncated. */
static int aa_parse_paired_resp(const char *text, OcAaDev *devs, unsigned max_devs) {
    const char *p = text;
    oc_u64 declared = 0;
    int have_cnt = 0;
    int have_arr = 0;
    while (*p && !oc_prefix(p, "AvailablePairedListResp")) ++p;
    if (!*p) return -1;
    while (*p) {
        if (!have_cnt && aa_line_match(text, p, "uint32 ")) {
            p += 7;
            if (*p >= '0' && *p <= '9') {
                while (*p >= '0' && *p <= '9') {
                    if (declared < 1000ULL) declared = declared * 10ULL + (oc_u64)(*p - '0');
                    ++p;
                }
                have_cnt = 1;
            }
        } else if (aa_line_match(text, p, "array of bytes [")) {
            p += 16;
            have_arr = 1;
            break;
        } else {
            ++p;
        }
    }
    if (!have_cnt || !have_arr) return -1;

    unsigned raw_len = 0;
    int closed = 0;
    while (*p) {
        while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') ++p;
        if (!*p) break;
        if (*p == ']') { closed = 1; break; }
        int hi = aa_hex_nibble(p[0]);
        int lo = p[1] ? aa_hex_nibble(p[1]) : -1;
        if (hi < 0 || lo < 0) return -1;
        if (raw_len < sizeof aa_raw_buf) {
            aa_raw_buf[raw_len++] = (oc_u8)((hi << 4) | lo);
        }
        p += 2;
    }
    if (!closed) return -1;

    static const char hexu[] = "0123456789ABCDEF";
    unsigned out_n = 0;
    for (unsigned i = 0, off = 0; (oc_u64)i < declared && off + 276u <= raw_len && out_n < max_devs;
         ++i, off += 276u) {
        const oc_u8 *rec = aa_raw_buf + off;
        unsigned id = (unsigned)rec[256] | ((unsigned)rec[257] << 8) |
                      ((unsigned)rec[258] << 16) | ((unsigned)rec[259] << 24);
        if (id == 0u || id >= 100u) continue;
        unsigned wcp = (unsigned)rec[264] | ((unsigned)rec[265] << 8) |
                       ((unsigned)rec[266] << 16) | ((unsigned)rec[267] << 24);
        OcAaDev *d = &devs[out_n++];
        d->id = id;
        d->wcp = wcp ? 1 : 0;
        for (unsigned b = 0; b < 6u; ++b) {
            d->mac[b * 3u] = hexu[(rec[b] >> 4) & 0xfu];
            d->mac[b * 3u + 1u] = hexu[rec[b] & 0xfu];
            if (b < 5u) d->mac[b * 3u + 2u] = ':';
        }
        d->mac[17] = 0;
        unsigned nl = 0;
        int truncated = 0;
        for (unsigned k = 0; k < 250u; ++k) {
            unsigned char ch = rec[6u + k];
            if (ch == 0u) break;
            if (ch < 0x20u || ch == 0x7fu) continue;
            if (nl + 1u >= sizeof d->name) { truncated = 1; break; }
            d->name[nl++] = (char)ch;
        }
        if (truncated && nl > 0u) {
            /* Back off any incomplete trailing UTF-8 multi-byte sequence. */
            unsigned j = nl;
            while (j > 0u && (((unsigned char)d->name[j - 1u] & 0xc0u) == 0x80u)) --j;
            if (j > 0u) {
                unsigned char lead = (unsigned char)d->name[j - 1u];
                unsigned need = 1u;
                if ((lead & 0xe0u) == 0xc0u) need = 2u;
                else if ((lead & 0xf0u) == 0xe0u) need = 3u;
                else if ((lead & 0xf8u) == 0xf0u) need = 4u;
                if (need > 1u && (nl - (j - 1u)) < need) nl = j - 1u;
            }
        }
        d->name[nl] = 0;
    }
    return (int)out_n;
}

static int aa_fetch_paired(OcAaDev *devs, unsigned max_devs) {
    int pfd[2] = {-1, -1};
    if (oc_pipe_cloexec(pfd) < 0) return -1;
    long pid = oc_fork();
    if (pid < 0) {
        (void)oc_close(pfd[0]);
        (void)oc_close(pfd[1]);
        return -1;
    }
    if (pid == 0) {
        (void)oc_watch_parent();
        (void)oc_close(pfd[0]);
        if (oc_dup2(pfd[1], 1) < 0) oc_exit(127);
        if (pfd[1] != 1) (void)oc_close(pfd[1]);
        long din = oc_openat(OC_CWD, "/dev/null", OC_READ | OC_BLOCKING, 0);
        if (din < 0 || (din != 0 && oc_dup2((int)din, 0) < 0)) oc_exit(127);
        if (din > 2) (void)oc_close((int)din);
        long derr = oc_openat(OC_CWD, "/dev/null", OC_WRITE | OC_BLOCKING, 0);
        if (derr < 0 || (derr != 2 && oc_dup2((int)derr, 2) < 0)) oc_exit(127);
        if (derr > 2) (void)oc_close((int)derr);
        const char *mon = aa_dbus_monitor_path();
        char *argv[] = {
            (char *)mon,
            "--address",
            "unix:path=/tmp/dbus_hmi_socket",
            "type='signal',interface='com.jci.bca',member='AvailablePairedListResp'",
            0
        };
        static char *const env[] = { "PATH=/usr/bin:/bin", "LC_ALL=C", 0 };
        (void)oc_execve(mon, argv, env);
        oc_exit(127);
    }
    (void)oc_close(pfd[1]);

    /* Wait up to 500 ms for dbus-monitor to attach (NameAcquired banner) before
     * requesting AvailablePairedDeviceList. */
    unsigned used = 0;
    aa_mon_buf[0] = 0;
    for (unsigned ready_iter = 0; ready_iter < 10u && used + 1u < sizeof aa_mon_buf; ++ready_iter) {
        int pr = oc_poll_in(pfd[0], 50);
        if (pr < 0) break;
        if (pr == 0) continue;
        long r = oc_read(pfd[0], aa_mon_buf + used, sizeof aa_mon_buf - 1u - used);
        if (r == -4) continue;
        if (r <= 0) break;
        used += (unsigned)r;
        aa_mon_buf[used] = 0;
        break;
    }

    int sent = aa_dbus_send("--address=unix:path=/tmp/dbus_hmi_socket",
                            "--dest=com.jci.bca", "/com/jci/bca",
                            "com.jci.bca.AvailablePairedDeviceList", 0, 0,
                            aa_out_buf, sizeof aa_out_buf);
    if (sent) {
        int done = 0;
        for (unsigned iter = 0; iter < 24u && !done; ++iter) {
            const char *arr = 0;
            for (const char *q = aa_mon_buf; *q; ++q) {
                if (aa_line_match(aa_mon_buf, q, "array of bytes [")) { arr = q + 16; break; }
            }
            if (arr) {
                for (const char *q = arr; *q; ++q) {
                    if (*q == ']') { done = 1; break; }
                }
            }
            if (done || used + 1u >= sizeof aa_mon_buf) break;
            int pr = oc_poll_in(pfd[0], 50);
            if (pr <= 0) {
                if (pr < 0) break;
                continue;
            }
            long r = oc_read(pfd[0], aa_mon_buf + used, sizeof aa_mon_buf - 1u - used);
            if (r == -4) continue;
            if (r <= 0) break;
            used += (unsigned)r;
            aa_mon_buf[used] = 0;
        }
    }

    (void)oc_kill_sig((int)pid, 9);
    int st = 0;
    (void)oc_waitpid_sync((int)pid, &st);
    (void)oc_close(pfd[0]);
    if (!sent) return -1;
    return aa_parse_paired_resp(aa_mon_buf, devs, max_devs);
}

int oc_aa_ctl_handle(const char *session_dir, const char *action, const char *id_str) {
    if (oc_equal(action, "devices")) {
        OcAaDev devs[12];
        int count = aa_fetch_paired(devs, 12u);
        if (count < 0) return aa_write("{\"ok\":false,\"error\":\"query_failed\"}\n");
        int aa_active = aa_query_aa_active() == 1 ? 1 : 0;
        int cp_active = aa_query_carplay_active() == 1 ? 1 : 0;
        unsigned hfp_id = aa_query_hfp_dev_id();
        char num[24];

        if (!aa_write("{\"ok\":true,\"aaActive\":") ||
            !aa_write(aa_active ? "true" : "false") ||
            !aa_write(",\"carplayActive\":") ||
            !aa_write(cp_active ? "true" : "false") ||
            !aa_write(",\"hfpDeviceId\":")) return 0;
        oc_u64_dec((oc_u64)hfp_id, num);
        if (!aa_write(num) || !aa_write(",\"devices\":[")) return 0;
        for (unsigned i = 0; i < (unsigned)count; ++i) {
            if (i && !aa_write(",")) return 0;
            oc_u64_dec((oc_u64)devs[i].id, num);
            int conn = (aa_active && hfp_id == devs[i].id) ? 1 : 0;
            if (!aa_write("{\"id\":") || !aa_write(num) ||
                !aa_write(",\"name\":") || !aa_write_json_str(devs[i].name) ||
                !aa_write(",\"mac\":") || !aa_write_json_str(devs[i].mac) ||
                !aa_write(",\"wcp\":") || !aa_write(devs[i].wcp ? "true" : "false") ||
                !aa_write(",\"connected\":") || !aa_write(conn ? "true" : "false") ||
                !aa_write("}")) return 0;
        }
        return aa_write("]}\n");
    }

    oc_u64 id = 0;
    if (!oc_decimal(id_str, &id) || id == 0u || id >= 100u) {
        return aa_write("{\"ok\":false,\"error\":\"invalid_device\"}\n");
    }
    char uarg[24], num[24];
    oc_u64_dec(id, num);
    if (!oc_join(uarg, sizeof uarg, "uint32:", num)) {
        return aa_write("{\"ok\":false,\"error\":\"invalid_device\"}\n");
    }

    if (oc_equal(action, "disconnect")) {
        /* Single-flight lock prevents racing concurrent connect/disconnect calls. */
        int lock_fd = -1;
        int lrc = aa_ctl_try_lock(session_dir, &lock_fd);
        if (lrc <= 0) {
            return aa_write(lrc == 0 ? "{\"ok\":false,\"error\":\"busy\"}\n"
                                     : "{\"ok\":false,\"error\":\"disconnect_failed\"}\n");
        }
        /* Tear down only AA projection via OpenConnectCtl("disconnect") so
         * wireless.c closes TCP :5277 / 0xaa02 and latches manual-disconnect
         * hold WITHOUT calling jciBCA.DisconnectAll (which would drop active
         * Bluetooth HFP phone calls). Sleep-then-poll within 8 s XHR budget
         * (4 x (<=150 ms sleep + 800 ms D-Bus timeout) <= 3.8 s). */
        int sig_ok = aa_dbus_signal("disconnect", (unsigned)id, "");
        if (!sig_ok) {
            aa_ctl_unlock(lock_fd);
            return aa_write("{\"ok\":false,\"error\":\"disconnect_failed\"}\n");
        }
        unsigned poll_ms = aa_poll_ms();
        if (poll_ms > 150u) poll_ms = 150u;
        int torn_down = 0;
        int saw_active = 0;
        for (unsigned t = 0; t < 4u; ++t) {
            oc_sleep_ms(poll_ms);
            int act = aa_query_aa_active_to("--reply-timeout=800");
            if (act == 0) { torn_down = 1; break; }
            if (act == 1) saw_active = 1;
        }
        aa_ctl_unlock(lock_fd);
        if (!torn_down) {
            return aa_write(saw_active ? "{\"ok\":false,\"error\":\"disconnect_timeout\"}\n"
                                       : "{\"ok\":false,\"error\":\"disconnect_failed\"}\n");
        }
        return aa_write("{\"ok\":true,\"id\":") && aa_write(num) && aa_write("}\n");
    }

    if (oc_equal(action, "connect")) {
        int lock_fd = -1;
        int lrc = aa_ctl_try_lock(session_dir, &lock_fd);
        if (lrc <= 0) {
            return aa_write(lrc == 0 ? "{\"ok\":false,\"error\":\"busy\"}\n"
                                     : "{\"ok\":false,\"error\":\"connect_failed\"}\n");
        }
        int ret = 0;
        unsigned retry_ms = aa_poll_ms();
        if (retry_ms > 150u) retry_ms = 150u;

        char target_mac[18];
        target_mac[0] = 0;
        OcAaDev devs[12];
        int pcnt = aa_fetch_paired(devs, 12u);
        if (pcnt < 0) {
            oc_sleep_ms(retry_ms);
            pcnt = aa_fetch_paired(devs, 12u);
        }
        if (pcnt < 0) {
            ret = aa_write("{\"ok\":false,\"error\":\"query_failed\"}\n");
            goto conn_out;
        }
        for (int i = 0; i < pcnt; ++i) {
            if (devs[i].id == (unsigned)id) {
                (void)oc_join(target_mac, sizeof target_mac, "", devs[i].mac);
                break;
            }
        }
        if (!target_mac[0]) {
            ret = aa_write("{\"ok\":false,\"error\":\"invalid_device\"}\n");
            goto conn_out;
        }

        int cp_rc = aa_query_carplay_active();
        if (cp_rc < 0) {
            oc_sleep_ms(retry_ms);
            cp_rc = aa_query_carplay_active();
        }
        if (cp_rc < 0) {
            ret = aa_write("{\"ok\":false,\"error\":\"query_failed\"}\n");
            goto conn_out;
        }
        int cp_active = cp_rc == 1 ? 1 : 0;
        int aa_active = aa_query_aa_active() == 1 ? 1 : 0;
        unsigned hfp_id = aa_query_hfp_dev_id();
        int switched = 0;

        if (oc_poll_hup(1)) goto conn_out;

        if (cp_active) {
            /* Official Mazda CarPlay -> AA handoff: triggers AAPA_DisconnectCP
             * -> libjciuiaandroidauto.so -> CARPLAY_SuspendSession. */
            (void)aa_dbus_send("--address=unix:path=/tmp/dbus_hmi_socket",
                               "--dest=com.jci.aapa", "/com/jci/aapa",
                               "com.jci.aapa.NotifyTerminateCPAndLaunchAADialogResult",
                               "boolean:true", 0, aa_out_buf, sizeof aa_out_buf);
            int cp_stopped = 0;
            for (unsigned t = 0; t < 14u; ++t) {
                if (oc_poll_hup(1)) goto conn_out;
                oc_sleep_ms(250u);
                if (oc_poll_hup(1)) goto conn_out;
                if (aa_query_carplay_active() == 0) { cp_stopped = 1; break; }
            }
            if (!cp_stopped) {
                ret = aa_write("{\"ok\":false,\"error\":\"carplay_active\"}\n");
                goto conn_out;
            }
            oc_sleep_ms(500u);
            if (oc_poll_hup(1)) goto conn_out;
            /* Re-query HFP in case another phone's HFP remains active after CarPlay stops. */
            hfp_id = aa_query_hfp_dev_id();
            if (hfp_id != 0u && hfp_id != (unsigned)id) {
                (void)aa_dbus_send("--address=unix:path=/tmp/dbus_hmi_socket",
                                   "--dest=com.jci.bca", "/com/jci/bca",
                                   "com.jci.bca.DisconnectAll", 0, 0,
                                   aa_out_buf, sizeof aa_out_buf);
                oc_sleep_ms(800u);
                hfp_id = 0u;
            }
            switched = 1;
        } else if (aa_active && hfp_id != (unsigned)id) {
            (void)aa_dbus_signal("disconnect", hfp_id, "");
            (void)aa_dbus_send("--address=unix:path=/tmp/dbus_hmi_socket",
                               "--dest=com.jci.bca", "/com/jci/bca",
                               "com.jci.bca.DisconnectAll", 0, 0,
                               aa_out_buf, sizeof aa_out_buf);
            oc_sleep_ms(1200u);
            hfp_id = 0u;
            switched = 1;
        } else if (hfp_id != 0u && hfp_id != (unsigned)id) {
            (void)aa_dbus_send("--address=unix:path=/tmp/dbus_hmi_socket",
                               "--dest=com.jci.bca", "/com/jci/bca",
                               "com.jci.bca.DisconnectAll", 0, 0,
                               aa_out_buf, sizeof aa_out_buf);
            oc_sleep_ms(1000u);
            hfp_id = 0u;
            switched = 1;
        }

        if (oc_poll_hup(1)) goto conn_out;

        if (hfp_id != (unsigned)id) {
            int ok = aa_dbus_send("--address=unix:path=/tmp/dbus_hmi_socket",
                                  "--dest=com.jci.bca", "/com/jci/bca",
                                  "com.jci.bca.ConnectRequestHfpAndAvp", uarg, 0,
                                  aa_out_buf, sizeof aa_out_buf);
            if (!ok) {
                ret = aa_write("{\"ok\":false,\"error\":\"connect_failed\"}\n");
                goto conn_out;
            }
            /* Wait for HFP to reach Connected before releasing wireless.c's yield
             * cooldown; otherwise an early TCP :5277 reconnect triggers
             * AAPA_BTPairingRequest while HFP is still Connecting, causing jciBCA
             * to cancel HFP connect and enter PairingDiscoverable.
             * With wlan0 AP active under WL1285Q Soft Gemini BT/Wi-Fi coex,
             * ConnectRequestHfpAndAvp -> Handsfree Pass Thru takes ~5-6 s live
             * (5.98 s measured on CarPlay -> AA switch); 24 x 500 ms = 12 s gives
             * ~2x headroom while halving dbus-send spawn load and fitting cleanly
             * inside runtime.js's 28 s XHR budget. */
            int hfp_ready = 0;
            unsigned poll_ms = aa_poll_ms();
            for (unsigned t = 0; t < 24u; ++t) {
                if (oc_poll_hup(1)) goto conn_out;
                oc_sleep_ms(poll_ms);
                if (oc_poll_hup(1)) goto conn_out;
                if (aa_query_hfp_dev_id() == (unsigned)id) { hfp_ready = 1; break; }
            }
            if (!hfp_ready) {
                ret = aa_write("{\"ok\":false,\"error\":\"hfp_timeout\"}\n");
                goto conn_out;
            }
        }

        if (oc_poll_hup(1)) goto conn_out;

        if (!aa_dbus_signal("connect", (unsigned)id, target_mac)) {
            ret = aa_write("{\"ok\":false,\"error\":\"signal_failed\"}\n");
            goto conn_out;
        }
        ret = aa_write("{\"ok\":true,\"id\":") && aa_write(num) &&
              aa_write(",\"switched\":") && aa_write(switched ? "true" : "false") &&
              aa_write("}\n");
    conn_out:
        aa_ctl_unlock(lock_fd);
        return ret;
    }

    return aa_write("{\"ok\":false,\"error\":\"invalid_request\"}\n");
}
