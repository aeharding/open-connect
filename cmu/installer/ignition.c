/* SPDX-License-Identifier: AGPL-3.0-or-later
 * Native freestanding ACC ignition observer and passive diagnostic mark watcher.
 * ACC is a physical input: persist only a sustained OFF (>=3s) observed after
 * ON in this kernel; clear it if QuickStart resumes that same kernel.
 * When armed via root-owned 0600 /tmp/open-connect/diag-armed, passively watches
 * Commander evdev for a solo 2.5 s KEY_BACKSPACE hold and writes diag-mark.req.
 */
#include "core/oc-core.h"

#ifdef OC_HOST
#include <stdlib.h>
#endif

enum {
    OC_CHR=0020000,
    OC_EV_SYN=0,
    OC_SYN_DROPPED=3,
    OC_EV_KEY=1,
    OC_MARK_KEY=14u,
    OC_MARK_HOLD_MS=2500u,
    OC_MARK_COOLDOWN_MS=20000u,
    OC_KEY_MAX=768u
};

/* Linux ARMv7 32-bit evdev wire format (16 bytes). */
typedef struct {
    oc_u32 tv_sec;
    oc_u32 tv_usec;
    unsigned short type;
    unsigned short code;
    int value;
} OcInputEvent;
_Static_assert(sizeof(OcInputEvent)==16,"evdev 32-bit input_event layout");

typedef struct {
    int fd;
    unsigned down_count;
    int hold_active;
    int fired;
    int has_last_mark;
    oc_u64 hold_start_ms;
    oc_u64 last_mark_ms;
    unsigned hold_ms;
    unsigned cooldown_ms;
    oc_u8 keys[96]; /* 768-bit EV_KEY state bitmap (codes 0..767). */
    oc_u8 part[16];
    unsigned part_len;
} OcMark;

static int oc_ig_boot_id(int ram, long owner, long group, char out[37]) {
    OcMeta m;
    if (oc_metadata(ram,"boot-id",&m)<0 || (m.mode&OC_TYPE)!=0120000 ||
        m.size!=36 || m.uid!=(unsigned)owner || m.gid!=(unsigned)group) return 0;
    long n=oc_readlink(ram,"boot-id",out,36);
    if (n!=36) return 0;
    out[36]=0;
    return oc_uuid(out);
}

static int oc_ig_acc(int root) {
    char buf[8];
    if (oc_text(root,"sys/class/gpio/ACC_Sense/value",buf,sizeof buf,1)<0 || !oc_one_line(buf) || !buf[0] || buf[1]) return -1;
    return buf[0]=='1' ? 1 : (buf[0]=='0' ? 0 : -1);
}

static long oc_ig_open_lock(int ram, const char *name, unsigned opts, long owner, long group) {
    long fd=oc_openat(ram,name,opts,0600);
    OcMeta m;
    if (fd<0 || oc_stat((int)fd,&m)<0 || (m.mode&OC_TYPE)!=OC_REGULAR ||
        (m.mode&0077) || m.uid!=(unsigned)owner || m.gid!=(unsigned)group) {
        if (fd>=0) (void)oc_close((int)fd);
        return -1;
    }
    return fd;
}

static int oc_ig_armed(int ram, long owner, long group) {
    OcMeta m;
    return oc_metadata(ram,"diag-armed",&m)>=0 &&
           m.mode==(OC_REGULAR|0600) &&
           m.uid==(unsigned)owner && m.gid==(unsigned)group;
}

static int oc_ig_event_leaf(const char *s, unsigned n) {
    if (n<6u || n>9u || !oc_prefix(s,"event")) return 0;
    for (unsigned i=5u; i<n; ++i) {
        if (s[i]<'0' || s[i]>'9') return 0;
    }
    return 1;
}

static int oc_ig_open_dev_leaf(int idir, const char *name) {
    OcMeta m;
    if (oc_metadata(idir,name,&m)<0) return -1;
    char target[32];
    const char *leaf=name;
    if ((m.mode&OC_TYPE)==0120000) {
        if (m.size<6u || m.size>=sizeof target) return -1;
        long n=oc_readlink(idir,name,target,sizeof target-1u);
        if (n<6 || (oc_u64)n!=m.size) return -1;
        target[n]=0;
        const char *cand=target;
        unsigned clen=(unsigned)n;
        if (oc_prefix(cand,"/dev/input/")) {
            cand+=11u;
            clen-=11u;
        }
        if (!oc_ig_event_leaf(cand,clen)) return -1;
        leaf=cand;
    } else if ((m.mode&OC_TYPE)!=OC_CHR) {
        return -1;
    }
    long fd=oc_openat(idir,leaf,OC_READ,0);
    if (fd<0) return -1;
    OcMeta fm;
    if (oc_stat((int)fd,&fm)<0 || (fm.mode&OC_TYPE)!=OC_CHR) {
        (void)oc_close((int)fd);
        return -1;
    }
    return (int)fd;
}

static int oc_ig_open_input(int root) {
#ifdef OC_HOST
    const char *env_in=getenv("OC_HOST_MARK_INPUT");
    if (env_in && *env_in) {
        long fd=oc_openat(OC_CWD,env_in,OC_READ,0);
        if (fd<0) return -1;
        OcMeta fm;
        if (oc_stat((int)fd,&fm)<0 || (fm.mode&OC_TYPE)==OC_DIR) {
            (void)oc_close((int)fd);
            return -1;
        }
        return (int)fd;
    }
#endif
    long idir=oc_beneath(root,"dev/input",OC_DIRECTORY,0);
    if (idir<0) return -1;
    int fd=oc_ig_open_dev_leaf((int)idir,"keyboard0");
    if (fd<0) fd=oc_ig_open_dev_leaf((int)idir,"filtered-keyboard0");
    (void)oc_close((int)idir);
    return fd;
}

static void oc_mark_reset_keys(OcMark *mk) {
    for (unsigned i=0; i<sizeof mk->keys; ++i) mk->keys[i]=0;
    mk->down_count=0;
    mk->hold_active=0;
    mk->fired=0;
}

static void oc_mark_close(OcMark *mk) {
    if (mk->fd>=0) { (void)oc_close(mk->fd); mk->fd=-1; }
    mk->part_len=0;
    oc_mark_reset_keys(mk);
}

static void oc_ig_write_mark(int ram, oc_u64 now_ms) {
    long fd=oc_openat(ram,"diag-mark.req",OC_WRITE|OC_CREATE|OC_EXCLUSIVE,0600);
    if (fd<0) return; /* Ignore -EEXIST (pending request) and any non-fatal error. */
    char buf[32];
    oc_u64_dec(now_ms,buf);
    unsigned n=oc_length(buf);
    buf[n++]='\n';
    (void)oc_mode((int)fd,0600);
    (void)oc_write_all((int)fd,buf,n);
    (void)oc_close((int)fd);
}

static void oc_mark_event(OcMark *mk, const OcInputEvent *ev, oc_u64 now) {
    if (ev->type==OC_EV_SYN && ev->code==OC_SYN_DROPPED) {
        oc_mark_reset_keys(mk);
        return;
    }
    if (ev->type!=OC_EV_KEY || ev->value==2 || ev->code>=OC_KEY_MAX) return;
    unsigned byte=ev->code>>3, bit=1u<<(ev->code&7u);
    if (ev->value==1) {
        if (!(mk->keys[byte]&bit)) {
            mk->keys[byte]|=(oc_u8)bit;
            ++mk->down_count;
            if (ev->code==OC_MARK_KEY && mk->down_count==1u) {
                mk->hold_active=1;
                mk->hold_start_ms=now;
                mk->fired=0;
            } else {
                mk->hold_active=0;
            }
        } else if (ev->code!=OC_MARK_KEY) {
            mk->hold_active=0;
        }
    } else if (ev->value==0) {
        if (mk->keys[byte]&bit) {
            mk->keys[byte]&=(oc_u8)~bit;
            if (mk->down_count>0u) --mk->down_count;
        }
        if (ev->code==OC_MARK_KEY) {
            mk->hold_active=0;
            mk->fired=0;
        }
    }
}

static unsigned oc_mark_drain(OcMark *mk, oc_u64 now) {
    unsigned drained=0;
    while (mk->fd>=0 && drained<64u) {
        oc_u8 buf[16u*16u+16u];
        for (unsigned i=0; i<mk->part_len; ++i) buf[i]=mk->part[i];
        unsigned want=(64u-drained)<<4;
        if (want>16u*16u) want=16u*16u;
        long n=oc_read(mk->fd,buf+mk->part_len,want);
        if (n==-4) continue;
        if (n<0) {
            if (oc_is_wouldblock(n)) break;
            oc_mark_close(mk);
            break;
        }
        if (n==0) {
            oc_mark_close(mk);
            break;
        }
        unsigned total=mk->part_len+(unsigned)n;
        unsigned count=total>>4;
        for (unsigned i=0; i<count; ++i) {
            OcInputEvent ev;
            const oc_u8 *p=buf+(i<<4);
            for (unsigned j=0; j<sizeof ev; ++j) ((oc_u8 *)&ev)[j]=p[j];
            oc_mark_event(mk,&ev,now);
            ++drained;
        }
        mk->part_len=total&15u;
        for (unsigned i=0; i<mk->part_len; ++i) mk->part[i]=buf[(count<<4)+i];
    }
    return drained;
}

static void oc_mark_check_timer(OcMark *mk, int ram, long owner, long group, oc_u64 now) {
    if (!mk->hold_active || mk->fired || mk->down_count!=1u) return;
    if (now<mk->hold_start_ms || now-mk->hold_start_ms<(oc_u64)mk->hold_ms) return;
    /* Drain any queued release, chord key, SYN_DROPPED, or EOF before firing. */
    if (mk->fd>=0 && oc_mark_drain(mk,now)>=64u) return;
    if (mk->fd<0 || !mk->hold_active || mk->fired || mk->down_count!=1u) return;
    if (now<mk->hold_start_ms || now-mk->hold_start_ms<(oc_u64)mk->hold_ms) return;
    if (!oc_ig_armed(ram,owner,group)) {
        oc_mark_close(mk);
        return;
    }
    mk->fired=1;
    mk->hold_active=0;
    if (!mk->has_last_mark ||
        (now>=mk->last_mark_ms && now-mk->last_mark_ms>=(oc_u64)mk->cooldown_ms)) {
        mk->last_mark_ms=now;
        mk->has_last_mark=1;
        oc_ig_write_mark(ram,now);
    }
}

/* Returns 1 to continue, 0 to exit cleanly (boot-id removed), -1 to exit with error. */
static int oc_ig_acc_step(int root, int ram, long owner, long group, const char boot[37],
                          int *seen_on, int *off_samples, const char **recorded) {
    OcMeta bm;
    if (oc_metadata(ram,"boot-id",&bm)<0 || (bm.mode&OC_TYPE)!=0120000) return 0;
    int acc=oc_ig_acc(root);
    if (acc<0) return -1;
    const char *wanted=0;
    if (acc==1) {
        *seen_on=1; *off_samples=0; wanted="-";
    } else {
        if (!*seen_on || (*off_samples<3 && ++(*off_samples)<3)) return 1;
        wanted=boot;
    }
    if (oc_equal(wanted,*recorded)) return 1;

    long lfd=oc_ig_open_lock(ram,"lock",OC_RW,owner,group);
    if (lfd<0) return -1;
    long tr=oc_lock((int)lfd);
    if (tr<0) {
        (void)oc_close((int)lfd);
        return oc_is_wouldblock(tr)?1:-1;
    }

    char cur_boot[37], rec_buf[1024], *rec[13];
    int data=oc_open_data_dir(root);
    int ok=data>=0 && oc_ig_boot_id(ram,owner,group,cur_boot) && oc_equal(cur_boot,boot) &&
        oc_record_read_any(data,owner,group,rec_buf,sizeof rec_buf,rec) && oc_equal(rec[11],boot);
    int active=ok && oc_equal(rec[1],"active");
    int retry=ok && rec[6][0]!='-';
    if (active && !oc_equal(rec[10],wanted)) {
        rec[10]=(char *)wanted;
        if (!oc_record_write_atomic(root,data,rec,0)) active=0;
    }
    int keep=active||retry;
    if (data>=0 && oc_close(data)<0) keep=0;
    if (oc_close((int)lfd)<0) keep=0;
    if (!keep) return -1;
    if (active) *recorded=wanted;
    return 1;
}

static int oc_ignition_main(int argc, char **argv) {
    if (argc>2) return 1;
    const char *root_path=oc_root_path();
    long owner=oc_owner(), group=oc_group();
    unsigned sleep_ms=1000;
    OcMark mk={0};
    mk.fd=-1;
    mk.hold_ms=OC_MARK_HOLD_MS;
    mk.cooldown_ms=OC_MARK_COOLDOWN_MS;
#ifdef OC_HOST
    const char *ms_env=getenv("OC_HOST_IGNITION_SLEEP_MS");
    if (ms_env && *ms_env) {
        oc_u64 v=0;
        if (oc_decimal(ms_env,&v) && v>=1 && v<=5000) sleep_ms=(unsigned)v;
    }
    const char *hold_env=getenv("OC_HOST_MARK_HOLD_MS");
    if (hold_env && *hold_env) {
        oc_u64 v=0;
        if (oc_decimal(hold_env,&v) && v>=1 && v<=60000) mk.hold_ms=(unsigned)v;
    }
    const char *cd_env=getenv("OC_HOST_MARK_COOLDOWN_MS");
    if (cd_env && *cd_env) {
        oc_u64 v=0;
        if (oc_decimal(cd_env,&v) && v<=600000) mk.cooldown_ms=(unsigned)v;
    }
#endif
    int root=(int)oc_openat(OC_CWD,root_path,OC_DIRECTORY,0), ram=-1, rc=1;
    long ig_lock=-1;
    if (root<0) return 1;
    ram=oc_open_ram_dir(root);
    char boot[37];
    if (ram<0 || !oc_ig_boot_id(ram,owner,group,boot) || (argc==2 && !oc_equal(argv[1],boot))) goto out;

    /* One observer per kernel, independent of USB or listener readiness. */
    ig_lock=oc_ig_open_lock(ram,"ignition.lock",OC_RW|OC_CREATE,owner,group);
    if (ig_lock<0) goto out;
    long lr=oc_lock((int)ig_lock);
    if (lr<0) { rc=oc_is_wouldblock(lr)?0:1; goto out; }

    int seen_on=0, off_samples=0;
    rc=0;
    const char *recorded="-";
    oc_u64 now=0, next_acc_ms=0;
    int have_mono=oc_mono_ms(&now);
    next_acc_ms=now;
    for (;;) {
        if (!have_mono || now>=next_acc_ms) {
            int step=oc_ig_acc_step(root,ram,owner,group,boot,&seen_on,&off_samples,&recorded);
            if (step<=0) { rc=(step<0)?1:0; break; }
            have_mono=oc_mono_ms(&now);
            if (!have_mono) {
                oc_mark_close(&mk);
                oc_sleep_ms(sleep_ms);
                continue;
            }
            next_acc_ms=now+(oc_u64)sleep_ms;
            if (!oc_ig_armed(ram,owner,group)) {
                oc_mark_close(&mk);
            } else if (mk.fd<0) {
                mk.fd=oc_ig_open_input(root);
            }
        }

        oc_mark_check_timer(&mk,ram,owner,group,now);
        if (now>=next_acc_ms) continue;
        oc_u64 rem=next_acc_ms-now;
        if (mk.hold_active && !mk.fired && mk.fd>=0) {
            oc_u64 elapsed=(now>=mk.hold_start_ms)?(now-mk.hold_start_ms):0;
            oc_u64 hrem=(elapsed>=(oc_u64)mk.hold_ms)?0:((oc_u64)mk.hold_ms-elapsed);
            if (hrem<rem) rem=hrem;
        }
        unsigned wait_ms=(rem>(oc_u64)sleep_ms)?sleep_ms:(unsigned)rem;
        if (mk.fd<0) {
            if (wait_ms>0u) oc_sleep_ms(wait_ms);
            have_mono=oc_mono_ms(&now);
            continue;
        }
        int pr=oc_poll_in(mk.fd,(int)wait_ms);
        have_mono=oc_mono_ms(&now);
        if (pr>0 && have_mono) {
            unsigned drained=oc_mark_drain(&mk,now);
            oc_mark_check_timer(&mk,ram,owner,group,now);
            if (drained>=64u) {
                have_mono=oc_mono_ms(&now);
                if (have_mono && now<next_acc_ms) {
                    oc_u64 r2=next_acc_ms-now;
                    oc_sleep_ms(r2<5u?(unsigned)r2:5u);
                    have_mono=oc_mono_ms(&now);
                }
            }
        } else if (pr<0) {
            oc_mark_close(&mk);
        }
    }
out:
    oc_mark_close(&mk);
    if (ig_lock>=0) (void)oc_close((int)ig_lock);
    if (ram>=0) (void)oc_close(ram);
    (void)oc_close(root);
    return rc;
}

#ifdef OC_HOST
int main(int argc, char **argv) { return oc_ignition_main(argc,argv); }
#else
int entry(int argc, char **argv) { return oc_ignition_main(argc,argv); }
__asm__(
    ".text\n"
    ".arm\n"
    ".global _start\n"
    ".type _start,%function\n"
    "_start:\n"
    "ldr r0,[sp]\n"
    "add r1,sp,#4\n"
    "bic sp,sp,#7\n"
    "bl entry\n"
    "mov r7,#1\n"
    "svc 0\n"
);
#endif
