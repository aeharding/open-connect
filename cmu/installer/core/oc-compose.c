/* SPDX-License-Identifier: AGPL-3.0-or-later
 * Native cold USB installer and firmware composer: originals backup, package
 * save, ELF/XML/HTML/SM/autostart composition, dependency capture, and full
 * transactional install/upgrade/reinstall.
 */
#include "oc-core.h"
#ifdef OC_HOST
#include <stdlib.h>
#endif

static struct {
    char io[32768];
    char line[4096];
    char out[4608];
    char mf[8192];
    char cat[16384];
    char names[80][64];
} cm;

static __attribute__((noinline)) int cerr(const char **out, const char *e) { *out=e; return 0; }

/* ---------- Originals & stock dependency verification ---------- */
static const char *oc_orig_pin(int idx) {
    if (idx==0) return oc_pin_digest("originals/autostart",oc_orig_autostart_digest);
    char k[48];
    if (!oc_join(k,sizeof k,"root/",oc_root_names[idx-1])) return oc_root_digests[idx-1];
    return oc_pin_digest(k,oc_root_digests[idx-1]);
}

static const char *oc_orig_name(int idx) { return idx==0 ? "autostart" : oc_root_names[idx-1]; }
static const char *oc_orig_path(int idx) { return idx==0 ? "/usr/bin/autostart" : oc_root_paths[idx-1]; }

static int oc_originals_verify(int data_fd) {
    int orig=oc_open_private(data_fd,"originals");
    if (orig<0) return 0;
    int ok=1;
    for (int i=0; ok && i<11; ++i)
        ok=oc_verify_file_sha(orig,oc_orig_name(i),oc_orig_pin(i),33554432);
    if (oc_close(orig)<0) ok=0;
    return ok;
}

static int oc_originals_save(int root, int data_fd, const char **err_out) {
    if (!oc_absent_at(data_fd,"originals"))
        return oc_originals_verify(data_fd) ? 1 : cerr(err_out,"originals_changed");
    char nonce[33], wleaf[48];
    if (!oc_random(root,nonce) || !oc_join(wleaf,sizeof wleaf,".originals-",nonce) ||
        oc_mkdir(data_fd,wleaf,0700)<0) return cerr(err_out,"backup_create_failed");
    int wfd=oc_open_private(data_fd,wleaf);
    if (wfd<0) { oc_rm_subdir(data_fd,wleaf); return cerr(err_out,"backup_create_failed"); }
    int ok=1;
    for (int i=0; ok && i<11; ++i) {
        const char *pin=oc_orig_pin(i);
        const char *rp=oc_orig_path(i)+1;
        long sfd=oc_beneath(root,rp,OC_READ,0);
        long dfd=sfd>=0 ? oc_openat(wfd,oc_orig_name(i),OC_WRITE|OC_CREATE|OC_EXCLUSIVE,0600) : -1;
        char dig[65]; OcMeta sm={0};
        int hr=(sfd>=0 && dfd>=0) ? oc_hash_copy((int)sfd,(int)dfd,33554432,dig,&sm) : OC_COPY_SOURCE;
        ok=sfd>=0 && dfd>=0 && hr==OC_COPY_OK &&
            oc_equal(dig,pin) && oc_mode((int)dfd,0600)>=0 && oc_sync((int)dfd)>=0;
        if (sfd>=0 && oc_close((int)sfd)<0) ok=0;
        if (dfd>=0 && oc_close((int)dfd)<0) ok=0;
        if (ok) ok=oc_verify_file_sha(wfd,oc_orig_name(i),pin,33554432);
        if (!ok) oc_diag_set("originals_save",oc_orig_path(i),
                             sfd==-2?"missing":(hr==OC_COPY_OK?"sha256_mismatch":"copy_failed"),
                             pin,hr==OC_COPY_OK?dig:0);
    }
    if (ok) ok=oc_sync(wfd)>=0;
    if (oc_close(wfd)<0) ok=0;
    if (!ok) { oc_rm_subdir(data_fd,wleaf); return cerr(err_out,"backup_failed"); }
    if (oc_rename(data_fd,wleaf,"originals")<0 || oc_sync(data_fd)<0) {
        oc_rm_subdir(data_fd,wleaf); return cerr(err_out,"backup_publish_failed");
    }
    return oc_originals_verify(data_fd) ? 1 : cerr(err_out,"originals_changed");
}

static int oc_stock_dependencies_ok(int root, OcRegion region) {
    if (!oc_region_name(region)) return 0;
    for (unsigned i=0; i<19; ++i) {
        char k[48], dig[65]; OcMeta m={0};
        const char *base_dig=oc_root_digest_for(region,i);
        if (!base_dig || !oc_join(k,sizeof k,"root/",oc_root_names[i])) return 0;
        const char *pin=oc_pin_digest(k,base_dig);
        long fd=oc_beneath(root,oc_root_paths[i]+1,OC_READ,0);
        int hr=fd>=0 ? oc_hash_copy((int)fd,-1,33554432,dig,&m) : OC_COPY_SOURCE;
        int ok=fd>=0 && hr==OC_COPY_OK && oc_equal(dig,pin);
        if (fd>=0 && oc_close((int)fd)<0) ok=0;
        if (!ok) {
            oc_diag_set("stock_dependencies",oc_root_paths[i],
                        fd==-2?"missing":(hr==OC_COPY_OK?"sha256_mismatch":"unreadable"),
                        pin,hr==OC_COPY_OK?dig:0);
            return 0;
        }
    }
    return 1;
}

static int oc_verify_dir_manifest(int dir, OcManifest *mf, char *buf, unsigned cap) {
    if (oc_text(dir,"files.sha256",buf,cap,0)<=0 || !oc_manifest(buf,mf,0)) return 0;
    for (unsigned i=0; i<mf->count; ++i)
        if (!oc_verify_file_sha(dir,mf->rows[i].name,mf->rows[i].digest,33554432)) return 0;
    return 1;
}

static int oc_open_pkg_reuse_verified(int data_fd, const char *old_pkg,
                                      char *buf, unsigned cap, OcManifest *mf) {
    int pdir=oc_open_pkg_verified(data_fd,old_pkg,buf,cap,mf);
    if (pdir<0) return -1;
    if (!oc_members(pdir,mf,1)) { (void)oc_close(pdir); return -1; }
    for (unsigned i=0; i<mf->count; ++i) {
        if (!oc_verify_file_sha(pdir,mf->rows[i].name,mf->rows[i].digest,33554432)) {
            (void)oc_close(pdir); return -1;
        }
    }
    return pdir;
}

/* ---------- Package save ---------- */
static int oc_package_save(int root, int data_fd, const char *session_dir, const char *old_pkg,
                           char pkg_out[65], const char **err_out) {
    long sdir=oc_openat(OC_CWD,session_dir,OC_DIRECTORY,0);
    if (sdir<0) return cerr(err_out,"damaged_source_package");
    OcManifest smf;
    if (!oc_verify_dir_manifest((int)sdir,&smf,cm.mf,sizeof cm.mf)) {
        (void)oc_close((int)sdir); return cerr(err_out,"damaged_source_package");
    }
    int pkgs=oc_open_private(data_fd,"packages");
    if (pkgs<0) { (void)oc_close((int)sdir); return cerr(err_out,"package_create_failed"); }
    int old_pdir=-1;
    OcManifest old_pmf;
    if (old_pkg && oc_hex(old_pkg,64)) {
        old_pdir=oc_open_pkg_reuse_verified(data_fd,old_pkg,cm.cat,sizeof cm.cat,&old_pmf);
        /* Pre-fix boot-select compatibility: only link against old_pkg when boot-select matches. */
        const char *new_bs=oc_digest(&smf,"boot-select");
        const char *old_bs=old_pdir>=0 ? oc_digest(&old_pmf,"boot-select") : 0;
        if (old_pdir>=0 && (!new_bs || !old_bs || !oc_equal(new_bs,old_bs))) {
            (void)oc_close(old_pdir); old_pdir=-1;
        }
    }
    char nonce[33], wleaf[48];
    if (!oc_random(root,nonce) || !oc_join(wleaf,sizeof wleaf,".new-",nonce) ||
        oc_mkdir(pkgs,wleaf,0700)<0) {
        if (old_pdir>=0) (void)oc_close(old_pdir);
        (void)oc_close(pkgs); (void)oc_close((int)sdir); return cerr(err_out,"package_create_failed");
    }
    int wfd=oc_open_private(pkgs,wleaf);
    long mfd=wfd>=0 ? oc_openat(wfd,"files.sha256",OC_WRITE|OC_CREATE|OC_EXCLUSIVE,0600) : -1;
    int ok=wfd>=0 && mfd>=0;
    long owner=oc_owner(), group=oc_group();
    OcHash mh; oc_hash_init(&mh);
    for (unsigned i=0; ok && i<smf.count; ++i) {
        const char *nm=smf.rows[i].name;
        if (oc_equal(nm,"INSTANCE")) continue;
        unsigned mode=(oc_equal(nm,"api")||oc_equal(nm,"flush")||oc_equal(nm,"boot-select")||
                       oc_equal(nm,"ignition")||oc_equal(nm,"install")) ? 0700 : 0600;
        char dig[65], row[160];
        int linked=0;
        if (old_pdir>=0) {
            const char *od=oc_digest(&old_pmf,nm);
            OcMeta om={0};
            if (od && oc_equal(od,smf.rows[i].digest) &&
                oc_metadata(old_pdir,nm,&om)>=0 && (om.mode&OC_TYPE)==OC_REGULAR &&
                (om.mode&07777u)==mode && om.uid==(unsigned)owner && om.gid==(unsigned)group &&
                oc_link(old_pdir,nm,wfd,nm)==0) {
                linked=1;
            }
        }
        if (linked) {
            ok=oc_join4(row,sizeof row,smf.rows[i].digest,"  ",nm,"\n") &&
                oc_write_all((int)mfd,row,oc_length(row));
        } else {
            ok=oc_copy_file_at((int)sdir,nm,wfd,nm,mode,1,1,dig) && oc_equal(dig,smf.rows[i].digest) &&
                oc_join4(row,sizeof row,dig,"  ",nm,"\n") && oc_write_all((int)mfd,row,oc_length(row));
        }
        if (ok) oc_hash_add(&mh,row,oc_length(row));
    }
    if (old_pdir>=0) (void)oc_close(old_pdir);
    (void)oc_close((int)sdir);
    if (ok) {
        char inst[33], inst_ln[35], idig[65], row[160]; OcMeta im={0};
        ok=oc_random(root,inst) && oc_join(inst_ln,sizeof inst_ln,inst,"\n") &&
            oc_new_text(wfd,"INSTANCE",inst_ln,0600);
        long ifd=ok?oc_openat(wfd,"INSTANCE",OC_READ,0):-1;
        if (ok) ok=ifd>=0 && oc_hash_copy((int)ifd,-1,64,idig,&im)==OC_COPY_OK && oc_sync((int)ifd)>=0;
        if (ifd>=0 && oc_close((int)ifd)<0) ok=0;
        if (ok) ok=oc_join(row,sizeof row,idig,"  INSTANCE\n") && oc_write_all((int)mfd,row,oc_length(row));
        if (ok) oc_hash_add(&mh,row,oc_length(row));
    }
    char pkg_id[65]; pkg_id[0]=0;
    if (ok) {
        oc_hash_finish(&mh,pkg_id);
        ok=oc_mode((int)mfd,0600)>=0 && oc_sync((int)mfd)>=0;
    }
    if (mfd>=0 && oc_close((int)mfd)<0) ok=0;
    if (ok && wfd>=0) ok=oc_sync(wfd)>=0;
    if (wfd>=0 && oc_close(wfd)<0) ok=0;
    if (!ok) { oc_rm_subdir(pkgs,wleaf); (void)oc_close(pkgs); return cerr(err_out,"package_failed"); }
    if (!oc_absent_at(pkgs,pkg_id)) {
        oc_rm_subdir(pkgs,wleaf); (void)oc_close(pkgs); return cerr(err_out,"package_collision");
    }
    ok=oc_rename(pkgs,wleaf,pkg_id)>=0 && oc_sync(pkgs)>=0;
    if (!ok) oc_rm_subdir(pkgs,wleaf);
    if (oc_close(pkgs)<0) ok=0;
    if (!ok) return cerr(err_out,"package_publish_failed");
    return oc_join(pkg_out,65,"",pkg_id) ? 1 : cerr(err_out,"package_failed");
}

/* ---------- Binary patching helpers ---------- */
static int oc_copy_exact_bytes(int sfd, int dfd, unsigned count) {
    unsigned left=count;
    while (left) {
        unsigned chunk=left<sizeof cm.io ? left : (unsigned)sizeof cm.io;
        long r=oc_read(sfd,cm.io,chunk);
        if (r==-4) continue;
        if (r<=0) return 0;
        if (!oc_write_all(dfd,cm.io,(unsigned)r)) return 0;
        left-=(unsigned)r;
    }
    return 1;
}

static int oc_patch_blob_at(int out_fd, unsigned out_size, int pkg_fd, const char *blob_name,
                            unsigned offset, unsigned exact_len, unsigned max_len) {
    long bfd=oc_openat(pkg_fd,blob_name,OC_READ,0);
    if (bfd<0) return 0;
    OcMeta bm={0};
    unsigned cap=(max_len && max_len<sizeof cm.io) ? max_len : (unsigned)sizeof cm.io;
    int ok=oc_stat((int)bfd,&bm)>=0 && (bm.mode&OC_TYPE)==OC_REGULAR &&
        bm.size>0 && bm.size<=cap &&
        (!exact_len || bm.size==exact_len) &&
        (oc_u64)offset+bm.size<=(oc_u64)out_size;
    unsigned got=0;
    while (ok && got<(unsigned)bm.size) {
        long r=oc_read((int)bfd,cm.io+got,(unsigned)bm.size-got);
        if (r==-4) continue;
        if (r<=0) { ok=0; break; }
        got+=(unsigned)r;
    }
    if (oc_close((int)bfd)<0) ok=0;
    if (ok) ok=oc_seek_set(out_fd,offset)==(long)offset && oc_write_all(out_fd,cm.io,got);
    return ok;
}

static int oc_compose_uia(int pkg_fd, int orig_fd, int work_fd) {
    const unsigned head_n=456604u, gap_n=32768u, tail_n=217443u;
    const unsigned orig_total=head_n+tail_n, out_total=orig_total+gap_n;
    long sfd=oc_openat(orig_fd,"uia.so",OC_READ,0);
    if (sfd<0) return 0;
    OcMeta sm={0};
    if (oc_stat((int)sfd,&sm)<0 || (sm.mode&OC_TYPE)!=OC_REGULAR || sm.size!=orig_total) {
        (void)oc_close((int)sfd); return 0;
    }
    long ofd=oc_openat(work_fd,"uia.so",OC_RW|OC_CREATE|OC_EXCLUSIVE,0600);
    if (ofd<0) { (void)oc_close((int)sfd); return 0; }
    int ok=oc_copy_exact_bytes((int)sfd,(int)ofd,head_n);
    if (ok) {
        for (unsigned i=0; i<gap_n; ++i) cm.io[i]=0;
        ok=oc_write_all((int)ofd,cm.io,gap_n) && oc_copy_exact_bytes((int)sfd,(int)ofd,tail_n);
    }
    if (oc_close((int)sfd)<0) ok=0;
    if (ok) ok=oc_patch_blob_at((int)ofd,out_total,pkg_fd,"native.bin",456604u,0,2148u) &&
        oc_patch_blob_at((int)ofd,out_total,pkg_fd,"branch.bin",49076u,4u,0) &&
        oc_patch_blob_at((int)ofd,out_total,pkg_fd,"sizes.bin",68u,8u,0);
    if (ok) {
        long lbfd=oc_openat(pkg_fd,"layout.bin",OC_READ,0);
        OcMeta lbm={0}; unsigned lb_len=0;
        if (lbfd<0 || oc_stat((int)lbfd,&lbm)<0 || (lbm.mode&OC_TYPE)!=OC_REGULAR || lbm.size>16384) ok=0;
        while (ok && lb_len<(unsigned)lbm.size) {
            long r=oc_read((int)lbfd,cm.io+lb_len,(unsigned)lbm.size-lb_len);
            if (r==-4) continue;
            if (r<=0) { ok=0; break; }
            lb_len+=(unsigned)r;
        }
        if (lbfd>=0 && oc_close((int)lbfd)<0) ok=0;
        char *ltxt=cm.io+16384;
        if (ok) ok=oc_text(pkg_fd,"layout.txt",ltxt,16384,0)>0;
        char *p=ltxt;
        while (ok && *p) {
            char *ln=p; while (*p && *p!='\n') ++p;
            if (*p=='\n') *p++=0;
            while (*ln==' '||*ln=='\t') ++ln;
            if (!*ln) { ok=0; break; }
            char *a=ln; while (*ln && *ln!=' ' && *ln!='\t') ++ln;
            if (!*ln) { ok=0; break; }
            *ln++=0;
            while (*ln==' '||*ln=='\t') ++ln;
            char *b=ln; while (*ln && *ln!=' ' && *ln!='\t') ++ln;
            while (*ln==' '||*ln=='\t') ++ln;
            if (*ln) { ok=0; break; }
            /* Trim trailing spaces from b. */
            char *be=b; while (*be && *be!=' ' && *be!='\t') ++be;
            *be=0;
            oc_u64 dst_off=0, src_off=0;
            if (!oc_decimal(a,&dst_off) || !oc_decimal(b,&src_off) ||
                src_off>(oc_u64)lb_len || (oc_u64)lb_len-src_off<4 ||
                dst_off>(oc_u64)out_total || (oc_u64)out_total-dst_off<4) { ok=0; break; }
            ok=oc_seek_set((int)ofd,(unsigned)dst_off)==(long)dst_off &&
                oc_write_all((int)ofd,cm.io+(unsigned)src_off,4);
        }
    }
    if (ok) ok=oc_mode((int)ofd,0600)>=0 && oc_sync((int)ofd)>=0;
    if (oc_close((int)ofd)<0) ok=0;
    return ok;
}

static int oc_compose_mmui(int pkg_fd, int orig_fd, int work_fd) {
    long sfd=oc_openat(orig_fd,"mmui.so",OC_READ,0);
    if (sfd<0) return 0;
    OcMeta sm={0};
    if (oc_stat((int)sfd,&sm)<0 || (sm.mode&OC_TYPE)!=OC_REGULAR || sm.size>33554432) {
        (void)oc_close((int)sfd); return 0;
    }
    long ofd=oc_openat(work_fd,"mmui.so",OC_RW|OC_CREATE|OC_EXCLUSIVE,0600);
    if (ofd<0) { (void)oc_close((int)sfd); return 0; }
    int ok=oc_copy_exact_bytes((int)sfd,(int)ofd,(unsigned)sm.size);
    if (oc_close((int)sfd)<0) ok=0;
    static const struct { const char *name; unsigned off; unsigned len; } patches[6]={
        {"mmui-path.bin",15812u,35u},{"mmui-sizes.bin",68u,8u},{"mmui-length.bin",7112u,4u},
        {"mmui-count-pointer.bin",7368u,4u},{"mmui-length.bin",10688u,4u},{"mmui-pointer.bin",12540u,4u}
    };
    for (unsigned i=0; ok && i<6; ++i)
        ok=oc_patch_blob_at((int)ofd,(unsigned)sm.size,pkg_fd,patches[i].name,patches[i].off,patches[i].len,0);
    if (ok) ok=oc_mode((int)ofd,0600)>=0 && oc_sync((int)ofd)>=0;
    if (oc_close((int)ofd)<0) ok=0;
    return ok;
}

/* ---------- Streaming text transforms ---------- */
static int oc_replace_stream(int sfd, int dfd,
                             const char *old1, const char *new1,
                             const char *old2, const char *new2) {
    OcRStream st; st.hash=0; st.fd=sfd; st.at=st.filled=st.total=0; st.limit=524288;
    int had_nl=0, r=0, ok=1;
    unsigned o1=oc_length(old1), n1=oc_length(new1), c1=0, c2=0;
    unsigned o2=old2?oc_length(old2):0, n2=new2?oc_length(new2):0;
    while (ok && (r=oc_rstream_line(&st,cm.line,sizeof cm.line,&had_nl))==1) {
        char *p=cm.line; unsigned at=0;
        while (*p) {
            if (oc_prefix(p,old1)) {
                if (at+n1+2>=sizeof cm.out) { ok=0; break; }
                for (unsigned i=0; i<n1; ++i) cm.out[at++]=new1[i];
                p+=o1; ++c1;
            } else if (old2 && oc_prefix(p,old2)) {
                if (at+n2+2>=sizeof cm.out) { ok=0; break; }
                for (unsigned i=0; i<n2; ++i) cm.out[at++]=new2[i];
                p+=o2; ++c2;
            } else {
                if (at+2>=sizeof cm.out) { ok=0; break; }
                cm.out[at++]=*p++;
            }
        }
        if (ok) {
            if (had_nl) cm.out[at++]='\n';
            ok=oc_write_all(dfd,cm.out,at);
        }
    }
    return ok && r==0 && c1==1 && (!old2 || c2==1);
}

static int oc_replace_file(int src_dir, const char *src_name, int dst_dir, const char *dst_name,
                           const char *old1, const char *new1, const char *old2, const char *new2) {
    long sfd=oc_openat(src_dir,src_name,OC_READ,0);
    if (sfd<0) return 0;
    long dfd=oc_openat(dst_dir,dst_name,OC_WRITE|OC_CREATE|OC_EXCLUSIVE,0600);
    if (dfd<0) { (void)oc_close((int)sfd); return 0; }
    int ok=oc_replace_stream((int)sfd,(int)dfd,old1,new1,old2,new2) &&
        oc_mode((int)dfd,0600)>=0 && oc_sync((int)dfd)>=0;
    if (oc_close((int)sfd)<0) ok=0;
    if (oc_close((int)dfd)<0) ok=0;
    return ok;
}

static int oc_compose_index_tpl(int orig_fd, int work_fd) {
    long sfd=oc_openat(orig_fd,"index.html",OC_READ,0);
    if (sfd<0) return 0;
    long dfd=oc_openat(work_fd,"index-on.html",OC_WRITE|OC_CREATE|OC_EXCLUSIVE,0600);
    if (dfd<0) { (void)oc_close((int)sfd); return 0; }
    OcRStream st; st.hash=0; st.fd=(int)sfd; st.at=st.filled=st.total=0; st.limit=524288;
    int in_comment=0, had_nl=0, r=0, ok=1;
    unsigned head_n=0, body_n=0;
    while (ok && (r=oc_rstream_line(&st,cm.line,sizeof cm.line,&had_nl))==1) {
        char *ln=cm.line;
        if (in_comment) {
            char *end=oc_rfind(ln,"-->");
            if (!end) continue;
            ln=end+3; in_comment=0;
        }
        for (;;) {
            char *start=oc_rfind(ln,"<!--");
            if (!start) break;
            char *end=oc_rfind(start+4,"-->");
            if (!end) { *start=0; in_comment=1; break; }
            char *tail=end+3;
            char *dst=start;
            while (*tail) *dst++=*tail++;
            *dst=0;
        }
        while (*ln==' '||*ln=='\t') ++ln;
        unsigned len=oc_length(ln);
        while (len && (ln[len-1]==' '||ln[len-1]=='\t')) ln[--len]=0;
        if (oc_prefix(ln,"<script ") || oc_prefix(ln,"<script\t")) {
            char *tp=oc_rfind(ln," type=\"text/javascript\"");
            if (tp) {
                char *tail=tp+23;
                while (*tail) *tp++=*tail++;
                *tp=0;
            }
        }
        if (oc_prefix(ln,"var baseApp = new BaseApp();")) ln[28]=0;
        if (!*ln) continue;
        if (oc_rfind(ln,"<head>")) {
            ++head_n;
            const char *hdr="\n<base href=\"file:///jci/gui/\" />\n"
                "<meta name=\"open-connect-token\" content=\"@TOKEN@\" data-boot=\"@BOOT@\" />\n"
                "<meta name=\"open-connect-version\" content=\"@VERSION@\" />\n"
                "<meta name=\"open-connect-notice\" content=\"@NOTICE@\" />\n";
            ok=oc_write_all((int)dfd,ln,oc_length(ln)) && oc_write_all((int)dfd,hdr,oc_length(hdr));
            continue;
        }
        if (oc_rfind(ln,"</body>")) {
            ++body_n;
            const char *inj="<script src=\"file:///tmp/open-connect/feature/runtime.js\"></script>\n";
            ok=oc_write_all((int)dfd,inj,oc_length(inj));
        }
        if (ok) ok=oc_write_all((int)dfd,ln,oc_length(ln)) && oc_write_all((int)dfd,"\n",1);
    }
    if (r!=0 || in_comment || head_n!=1 || body_n!=1) ok=0;
    if (ok) ok=oc_mode((int)dfd,0600)>=0 && oc_sync((int)dfd)>=0;
    if (oc_close((int)sfd)<0) ok=0;
    if (oc_close((int)dfd)<0) ok=0;
    if (ok) ok=oc_copy_file_at(work_fd,"index-on.html",work_fd,"index-off.html",0600,1,1,0);
    return ok;
}

static int oc_append_file_all(int src_dir, const char *name, int dst_fd, unsigned *bytes_out) {
    long fd=oc_openat(src_dir,name,OC_READ,0);
    if (fd<0) return 0;
    OcMeta m={0}, m2={0};
    int ok=oc_stat((int)fd,&m)>=0 && (m.mode&OC_TYPE)==OC_REGULAR && m.size>0 && m.size<=65536;
    unsigned tot=0;
    while (ok) {
        long r=oc_read((int)fd,cm.io,sizeof cm.io);
        if (r==-4) continue;
        if (r<0) { ok=0; break; }
        if (!r) break;
        if ((oc_u64)r > m.size - tot) { ok=0; break; }
        if (!oc_write_all(dst_fd,cm.io,(unsigned)r)) { ok=0; break; }
        tot+=(unsigned)r;
    }
    if (ok) {
        ok=(oc_u64)tot==m.size && oc_stat((int)fd,&m2)>=0 && oc_meta_equal(&m,&m2);
    }
    if (oc_close((int)fd)<0) ok=0;
    if (ok) *bytes_out=tot;
    return ok && tot>0;
}

static int oc_autostart_syntax_ok(const char *root_path, const char *wleaf) {
    char dbase[320], apath[448];
    if (!oc_data_base(root_path,dbase,sizeof dbase) ||
        !oc_join4(apath,sizeof apath,dbase,"/composed/",wleaf,"/autostart")) return 0;
    char *argv[]={"sh","-n",apath,0};
    return oc_run_cmd("/bin/sh",argv,-1,0,0,-1)==0;
}

static int oc_compose_autostart(int pkg_fd, int orig_fd, int work_fd,
                                const char *root_path, const char *wleaf) {
    long sfd=oc_openat(orig_fd,"autostart",OC_READ,0);
    if (sfd<0) return 0;
    long dfd=oc_openat(work_fd,"autostart",OC_WRITE|OC_CREATE|OC_EXCLUSIVE,0600);
    if (dfd<0) { (void)oc_close((int)sfd); return 0; }
    OcRStream st; st.hash=0; st.fd=(int)sfd; st.at=st.filled=st.total=0; st.limit=262144;
    int had_nl=0, r=0, ok=1, prev_sleep1=0;
    unsigned hook_n=0, join_n=0, hb=0, jb=0;
    while (ok && (r=oc_rstream_line(&st,cm.line,sizeof cm.line,&had_nl))==1) {
        if (prev_sleep1 && oc_equal(cm.line,"                $(/jci/scripts/get_board_type.sh)")) {
            if (hook_n!=1) { ok=0; break; }
            ok=oc_append_file_all(pkg_fd,"startup-join.sh",(int)dfd,&jb);
            ++join_n;
        }
        if (ok) ok=oc_write_all((int)dfd,cm.line,oc_length(cm.line)) && (!had_nl || oc_write_all((int)dfd,"\n",1));
        if (ok && oc_equal(cm.line,"        echo $MESSAGE_NORMALMODE")) {
            ok=oc_append_file_all(pkg_fd,"startup-hook.sh",(int)dfd,&hb);
            ++hook_n;
        }
        prev_sleep1=oc_equal(cm.line,"                sleep 1");
    }
    if (r!=0 || hook_n!=1 || join_n!=1 || !hb || !jb) ok=0;
    if (ok) ok=oc_mode((int)dfd,0600)>=0 && oc_sync((int)dfd)>=0;
    if (oc_close((int)sfd)<0) ok=0;
    if (oc_close((int)dfd)<0) ok=0;
    if (!ok) return 0;
    return oc_autostart_syntax_ok(root_path,wleaf);
}

static int oc_patch_mem_at(int out_fd, unsigned out_size, unsigned offset, const void *data, unsigned len) {
    return (oc_u64)offset+len<=(oc_u64)out_size &&
        oc_seek_set(out_fd,offset)==(long)offset && oc_write_all(out_fd,data,len);
}

static int oc_open_verified_carplay(int root, int *cdir_out) {
    long cdir=oc_beneath(root,"jci/carplay",OC_DIRECTORY,0);
    long udir=oc_beneath(root,"usr/bin",OC_DIRECTORY,0);
    const char *so_pin=oc_pin_digest(oc_carplay_pins[0].key,oc_carplay_pins[0].digest);
    const char *d_pin=oc_pin_digest(oc_carplay_pins[1].key,oc_carplay_pins[1].digest);
    const char *x_pin=oc_pin_digest(oc_carplay_pins[2].key,oc_carplay_pins[2].digest);
    const char *bad=0;
    if (cdir<0 || !oc_verify_file_sha((int)cdir,"blmjcicarplay.so",so_pin,33554432)) bad=oc_carplay_pins[0].path;
    else if (udir<0 || !oc_verify_file_sha((int)udir,"carplayd",d_pin,33554432)) bad=oc_carplay_pins[1].path;
    else if (!oc_verify_file_sha((int)cdir,"carplay_config_create.xml",x_pin,262144)) bad=oc_carplay_pins[2].path;
    if (udir>=0) (void)oc_close((int)udir);
    if (!bad) {
        *cdir_out=(int)cdir;
        return 1;
    }
    if (cdir>=0) (void)oc_close((int)cdir);
    oc_diag_set("compose",bad,"carplay_inputs_changed",0,0);
    return 0;
}

static int oc_compose_carplay(int cdir, int work_fd, const char *so_pin) {
    static const oc_u8 p_poll[4]={0x27,0x0c,0xa0,0xe3};
    static const oc_u8 p_nop[8]={0x00,0x00,0xa0,0xe1,0x00,0x00,0xa0,0xe1};
    static const oc_u8 p_mt2[4]={0x02,0x30,0xa0,0xe3};
    static const oc_u8 p_cmp1[4]={0x01,0x00,0x53,0xe3};
    static const char p_xml[39]="/tmp/open-connect/feature/carplay.xml\0";
    static const struct { unsigned off, len; const void *data; } so_p[8]={
        {0xcd79cu,4u,p_poll},{0xd045cu,4u,p_nop},{0xd1b4cu,4u,p_nop},
        {0x11a110u,4u,p_mt2},{0x11a3c0u,4u,p_nop},{0x11a3d0u,4u,p_cmp1},
        {0x11a3e8u,8u,p_nop},{0x1a8654u,39u,p_xml}
    };
    long sfd=oc_openat(cdir,"blmjcicarplay.so",OC_READ,0);
    OcMeta sm={0};
    long ofd=sfd>=0 ? oc_openat(work_fd,"blmjcicarplay.so",OC_RW|OC_CREATE|OC_EXCLUSIVE,0600) : -1;
    int ok=sfd>=0 && ofd>=0 && oc_stat((int)sfd,&sm)>=0 && (sm.mode&OC_TYPE)==OC_REGULAR &&
        sm.size<=33554432 && oc_copy_exact_bytes((int)sfd,(int)ofd,(unsigned)sm.size);
    if (sfd>=0 && oc_close((int)sfd)<0) ok=0;
    for (unsigned i=0; ok && i<8; ++i)
        ok=oc_patch_mem_at((int)ofd,(unsigned)sm.size,so_p[i].off,so_p[i].data,so_p[i].len);
    if (ok) ok=oc_mode((int)ofd,0600)>=0 && oc_sync((int)ofd)>=0;
    if (ofd>=0 && oc_close((int)ofd)<0) ok=0;
    if (ok) ok=oc_verify_file_sha(work_fd,"blmjcicarplay.so",so_pin,33554432);
    if (!ok) return 0;

    return oc_replace_file(cdir,"carplay_config_create.xml",work_fd,"carplay-e.xml",
            "lowFidelity=\"TRUE\"","lowFidelity=\"FALSE\"",
            "multiTouch=\"FALSE\"","multiTouch=\"TRUE\"") &&
        oc_replace_file(cdir,"carplay_config_create.xml",work_fd,"carplay-h.xml",
            "heightPixel=\"480\"","heightPixel=\"608\"",
            "widthPixel=\"800\"","widthPixel=\"1024\"") &&
        oc_replace_file(work_fd,"carplay-e.xml",work_fd,"carplay-eh.xml",
            "heightPixel=\"480\"","heightPixel=\"608\"",
            "widthPixel=\"800\"","widthPixel=\"1024\"");
}

static unsigned oc_composed_mode(const char *nm) {
    return (oc_equal(nm,"start_wifi.sh") || oc_equal(nm,"jci-fw.sh")) ? 0700u : 0600u;
}

static const char *const oc_wcfg_parents[4]={"jci/nms","jci/scripts","jci/bds","jci/scripts"};
static const char *const oc_wcfg_leaves[4]={"ap_profiles.xml","start_wifi.sh","BdsConfiguration.xml","jci-fw.sh"};
static const char *const oc_wcfg_out_keys[4]={
    "composed/ap_profiles.xml","composed/start_wifi.sh","composed/BdsConfiguration.xml","composed/jci-fw.sh"
};
static const char *const oc_wcfg_out_digests[4]={
    "6969735cf0c102fb133a8dcdeca9142093add808a4fe40180b88ff394538bb8b",
    "92a4d3685e44cd7e9f2614578bcd409d3b635a9f33a3b10d7bf5beb49b6b0237",
    "17c19ab8b818a1c504550ee14892c9f38092e0afb6b380bb7ddff035bb1cca04",
    "b2c097a37a9fcab775bba6cac33bba8081c3f64bf43e3a0e27f7da0d2ed1e448"
};
/* Legacy pre-#324 composed start_wifi.sh (with blanket DSCP EF mangle rule). */
static const char oc_legacy_start_wifi_dscp_digest[]=
    "b5d538446b6baa8bd7330ebfe3f7dd98a4bc15e5f75e3350baffffef6f6d4df9";

static const char *oc_wcfg_out_pin(unsigned idx) {
    return oc_pin_digest(oc_wcfg_out_keys[idx],oc_wcfg_out_digests[idx]);
}

static int oc_str_ends_with(const char *s, const char *suf) {
    unsigned sl=oc_length(s), fl=oc_length(suf);
    return sl>=fl && oc_equal(s+(sl-fl),suf);
}

static int oc_mount_top_is_tmpfs(int root, const char *target) {
    if (oc_text(root,"proc/self/mounts",oc_mscratch,sizeof oc_mscratch,1)<0) return 0;
    int top=0, mr; char *p=oc_mscratch, *f[6];
    while ((mr=oc_mounts_next(&p,f))>0) {
        if (oc_equal(f[1],target)) top=oc_equal(f[2],"tmpfs") ? 1 : 0;
    }
    return mr==0 && top;
}

static int oc_open_verified_wireless_cfg(int root, unsigned idx, int *dir_out, int *already_out) {
    const OcPin *pin=&oc_wireless_cfg_pins[idx];
    const char *leaf=oc_wcfg_leaves[idx];
    const char *stock_pin=oc_pin_digest(pin->key,pin->digest);
    long fdir=oc_beneath(root,oc_wcfg_parents[idx],OC_DIRECTORY,0);
    if (fdir>=0 && oc_verify_file_sha((int)fdir,leaf,stock_pin,262144)) {
        *dir_out=(int)fdir; *already_out=0;
        return 1;
    }
    OcMeta rm={0}, om={0}; char dig[65];
    int has_rm=oc_stock_meta(root,&rm);
    long tdir=has_rm ? oc_beneath(root,"tmp",OC_DIRECTORY,0) : -1;
    int odir=tdir>=0 ? oc_open_private((int)tdir,"open-connect-orig") : -1;
    if (tdir>=0) (void)oc_close((int)tdir);
    int orig_present=0;
    if (odir>=0) {
        if (oc_hash_file_at(odir,leaf,dig,&om) &&
            om.size<=262144 && om.device==rm.device && oc_equal(dig,stock_pin)) {
            if (fdir>=0) (void)oc_close((int)fdir);
            *dir_out=odir; *already_out=0;
            return 1;
        }
        if (!oc_absent_at(odir,leaf)) orig_present=1;
        (void)oc_close(odir);
    }
    /* Legacy upgrade path from pre-#324 wireless.sh where a live wireless boot
     * bind-mounted a tmpfs copy of the exact already-composed config over rootfs
     * without creating /tmp/open-connect-orig/<leaf>. Refuse whenever an orig alias
     * exists (failed Branch 2), and require non-rootfs device, owner/group match,
     * topmost tmpfs mount on pin->path, and exact 256-bit output pin. */
    if (!orig_present && fdir>=0 && has_rm && oc_hash_file_at((int)fdir,leaf,dig,&om) &&
        om.size<=262144 && om.device!=rm.device &&
        om.uid==(unsigned)oc_owner() && om.gid==(unsigned)oc_group() &&
        oc_mount_top_is_tmpfs(root,pin->path)) {
        const char *out_pin=oc_wcfg_out_pin(idx);
        if (oc_equal(dig,out_pin)) {
            *dir_out=(int)fdir; *already_out=1;
            return 1;
        }
        if (idx==1 && oc_equal(dig,oc_pin_digest("composed/start_wifi.sh.legacy",
                                                 oc_legacy_start_wifi_dscp_digest))) {
            *dir_out=(int)fdir; *already_out=2;
            return 1;
        }
    }
    if (fdir>=0) (void)oc_close((int)fdir);
    oc_diag_set("compose",pin->path,"wireless_inputs_changed",0,0);
    return 0;
}

static int oc_compose_wireless_cfg(int sdir, unsigned idx, int already_composed,
                                   int work_fd, const char *out_pin) {
    const char *leaf=oc_wcfg_leaves[idx];
    unsigned mode=oc_composed_mode(leaf);
    long sfd=oc_openat(sdir,leaf,OC_READ,0);
    OcMeta sm={0};
    long ofd=sfd>=0 ? oc_openat(work_fd,leaf,OC_WRITE|OC_CREATE|OC_EXCLUSIVE,mode) : -1;
    int ok=sfd>=0 && ofd>=0 && oc_stat((int)sfd,&sm)>=0 && (sm.mode&OC_TYPE)==OC_REGULAR &&
        sm.size<=262144;
    if (ok && already_composed==1) {
        ok=oc_copy_exact_bytes((int)sfd,(int)ofd,(unsigned)sm.size);
    } else if (ok) {
        OcRStream st; st.hash=0; st.fd=(int)sfd; st.at=st.filled=st.total=0; st.limit=262144;
        int had_nl=0, r=0;
        while (ok && (r=oc_rstream_line(&st,cm.line,sizeof cm.line,&had_nl))==1) {
            if (idx==1 && already_composed==2) {
                if (oc_equal(cm.line,"insmod /lib/modules/3.0.35/kernel/net/ipv4/netfilter/iptable_mangle.ko 2>/dev/null || :") ||
                    oc_equal(cm.line,"insmod /lib/modules/3.0.35/kernel/net/netfilter/xt_DSCP.ko 2>/dev/null || :") ||
                    oc_equal(cm.line,"/usr/sbin/iptables -t mangle -A POSTROUTING -o wlan0 -j DSCP --set-dscp-class EF 2>/dev/null || :") ||
                    oc_equal(cm.line,"touch /var/run/start_wifi_ready")) {
                    continue;
                }
                unsigned ll=oc_length(cm.line);
                ok=oc_write_all((int)ofd,cm.line,ll) &&
                    (!had_nl || oc_write_all((int)ofd,"\n",1));
            } else if (idx==0) {
                static const struct { const char *o, *n; } reps[5]={
                    {"<beacon_int>100<","<beacon_int>40<"},
                    {"<ht_capab>[SMPS-STATIC][GF][SHORT-GI-20][RX-STBC1]<","<ht_capab>[SHORT-GI-20][RX-STBC1]<"},
                    {"<wpa_pairwise>2<","<wpa_pairwise>4<"},
                    {"<logger_syslog_level>2<","<logger_syslog_level>4<"},
                    {"<logger_stdout_level>2<","<logger_stdout_level>4<"}
                };
                char *p=cm.line; unsigned at=0;
                while (*p) {
                    int hit=0;
                    for (unsigned k=0; k<5; ++k) {
                        if (oc_prefix(p,reps[k].o)) {
                            unsigned nl=oc_length(reps[k].n);
                            if (at+nl+2>=sizeof cm.out) { ok=0; break; }
                            for (unsigned j=0; j<nl; ++j) cm.out[at++]=reps[k].n[j];
                            p+=oc_length(reps[k].o); hit=1; break;
                        }
                    }
                    if (!ok) break;
                    if (!hit) {
                        if (at+2>=sizeof cm.out) { ok=0; break; }
                        cm.out[at++]=*p++;
                    }
                }
                if (ok) {
                    if (had_nl) cm.out[at++]='\n';
                    ok=oc_write_all((int)ofd,cm.out,at);
                }
            } else if (idx==1) {
                if (oc_equal(cm.line,"touch /var/run/start_wifi_ready")) continue;
                unsigned ll=oc_length(cm.line);
                if (oc_str_ends_with(cm.line,"wl12xx.ko")) {
                    static const char kAdd[]=" ap_ch_is_dominant=1";
                    ok=oc_write_all((int)ofd,cm.line,ll) &&
                        oc_write_all((int)ofd,kAdd,sizeof kAdd-1) &&
                        (!had_nl || oc_write_all((int)ofd,"\n",1));
                } else {
                    ok=oc_write_all((int)ofd,cm.line,ll) &&
                        (!had_nl || oc_write_all((int)ofd,"\n",1));
                }
            } else if (idx==2) {
                static const char kOld[]="enableRoleSwitch=\"false\"";
                static const char kNew[]="enableRoleSwitch=\"true\"";
                static const char kSpp[]=
                    "       <serialPort id=\"15\" name=\"Android Auto Wireless\" noOfInstances=\"1\" "
                    "critical=\"false\" enabled=\"true\" uuidServer=\"4DE17A0052CB11E6BDF40800200C9A66\" "
                    "uuidClient=\"4DE17A0052CB11E6BDF40800200C9A66\" writeDelay=\"3\"/>\n";
                char *p=cm.line; unsigned at=0; int replaced=0;
                while (*p) {
                    if (!replaced && oc_prefix(p,kOld)) {
                        unsigned nl=sizeof kNew-1;
                        if (at+nl+2>=sizeof cm.out) { ok=0; break; }
                        for (unsigned j=0; j<nl; ++j) cm.out[at++]=kNew[j];
                        p+=sizeof kOld-1; replaced=1;
                    } else {
                        if (at+2>=sizeof cm.out) { ok=0; break; }
                        cm.out[at++]=*p++;
                    }
                }
                if (ok) {
                    cm.out[at]=0;
                    const char *t=cm.out;
                    while (*t==' ' || *t=='\t') ++t;
                    if (oc_equal(t,"</serviceConfiguration>"))
                        ok=oc_write_all((int)ofd,kSpp,sizeof kSpp-1);
                    if (ok) {
                        if (had_nl) cm.out[at++]='\n';
                        ok=oc_write_all((int)ofd,cm.out,at);
                    }
                }
            } else {
                static const char kChain[]="        $IPTABLES -N wcp_packets\n";
                static const char kPort[]=
                    "    $IPTABLES -A INPUT -p tcp -i wlan0 -s 192.168.100.0/24 --dport 5277 -m state --state NEW -j ACCEPT\n";
                unsigned ll=oc_length(cm.line);
                ok=oc_write_all((int)ofd,cm.line,ll) &&
                    (!had_nl || oc_write_all((int)ofd,"\n",1));
                if (ok && oc_rfind(cm.line,"echo \"No chain for WCP packets\""))
                    ok=oc_write_all((int)ofd,kChain,sizeof kChain-1);
                if (ok && oc_rfind(cm.line,"-p tcp") &&
                    oc_str_ends_with(cm.line,"--dport 53 -m state --state NEW -j ACCEPT"))
                    ok=oc_write_all((int)ofd,kPort,sizeof kPort-1);
            }
        }
        if (ok && r!=0) ok=0;
        if (ok && idx==1 && already_composed!=1) {
            static const char kTail[]=
                "oc_dbg_mounted=0\n"
                "oc_dbg_ready=0\n"
                "if /bin/busybox grep -Fq ' /sys/kernel/debug debugfs ' /proc/self/mounts 2>/dev/null; then\n"
                "    oc_dbg_ready=1\n"
                "elif test -d /sys/kernel/debug && test ! -L /sys/kernel/debug && /bin/busybox mount -i -n -t debugfs none /sys/kernel/debug 2>/dev/null; then\n"
                "    oc_dbg_mounted=1\n"
                "    oc_dbg_ready=1\n"
                "fi\n"
                "if test \"$oc_dbg_ready\" = 1; then\n"
                "    oc_elp_try=0\n"
                "    while test \"$oc_elp_try\" -lt 20; do\n"
                "        oc_elp_ok=0\n"
                "        for oc_elp in /sys/kernel/debug/ieee80211/phy*/wl12xx/elp_timeout; do\n"
                "            if test -w \"$oc_elp\"; then\n"
                "                { printf '1000\\n' > \"$oc_elp\"; } 2>/dev/null && oc_elp_ok=1 || :\n"
                "            fi\n"
                "        done\n"
                "        if test \"$oc_elp_ok\" = 1; then\n"
                "            break\n"
                "        fi\n"
                "        oc_elp_try=$((oc_elp_try + 1))\n"
                "        /bin/busybox usleep 50000 2>/dev/null || break\n"
                "    done\n"
                "    if test \"$oc_dbg_mounted\" = 1; then\n"
                "        /bin/busybox umount -n /sys/kernel/debug 2>/dev/null || /bin/busybox umount -n -l /sys/kernel/debug 2>/dev/null || :\n"
                "    fi\n"
                "fi\n"
                "touch /var/run/start_wifi_ready\n";
            ok=oc_write_all((int)ofd,kTail,sizeof kTail-1);
        }
    }
    if (sfd>=0 && oc_close((int)sfd)<0) ok=0;
    if (ok) ok=oc_mode((int)ofd,mode)>=0 && oc_sync((int)ofd)>=0;
    if (ofd>=0 && oc_close((int)ofd)<0) ok=0;
    if (ok) ok=oc_verify_file_sha(work_fd,leaf,out_pin,262144);
    return ok;
}

static int oc_open_verified_wl128x(int root, OcRegion region, int *fwdir_out) {
    const char *base_dig=oc_wl128x_digest_for(region);
    if (!base_dig) {
        oc_diag_set("compose",oc_wl128x_pin.path,"wl128x_inputs_changed",0,0);
        return 0;
    }
    long fdir=oc_beneath(root,"lib/firmware/ti-connectivity",OC_DIRECTORY,0);
    const char *fw_pin=oc_pin_digest(oc_wl128x_pin.key,base_dig);
    if (fdir>=0 && oc_verify_file_sha((int)fdir,"wl128x-fw-4-sr.bin",fw_pin,1048576)) {
        *fwdir_out=(int)fdir;
        return 1;
    }
    if (fdir>=0) (void)oc_close((int)fdir);
    /* Active Wireless AA boots bind-mount composed wl128x over /lib/firmware and preserve
     * a 0-byte bind-mount alias of the unmodified rootfs inode inside private 0700 root:root
     * /tmp/open-connect-orig/wl128x-fw-4-sr.bin (outside /tmp/open-connect so oc_mounts_mode
     * keeps rejecting every mount under OC_RAM). */
    OcMeta rm={0}, om={0}; char dig[65];
    long tdir=oc_stock_meta(root,&rm) ? oc_beneath(root,"tmp",OC_DIRECTORY,0) : -1;
    int odir=tdir>=0 ? oc_open_private((int)tdir,"open-connect-orig") : -1;
    if (tdir>=0) (void)oc_close((int)tdir);
    if (odir>=0 && oc_hash_file_at(odir,"wl128x-fw-4-sr.bin",dig,&om) &&
        om.size<=1048576 && om.device==rm.device && oc_equal(dig,fw_pin)) {
        *fwdir_out=odir;
        return 1;
    }
    if (odir>=0) (void)oc_close(odir);
    oc_diag_set("compose",oc_wl128x_pin.path,"wl128x_inputs_changed",0,0);
    return 0;
}

static int oc_compose_wl128x(int fdir, OcRegion region, int work_fd, const char *fw_pin) {
    /* Cap WL1285Q AP-mode Soft Gemini Table 6 (SG_REQ_MGR_AP_BASED_MODE_TABLE) BT ACL
     * serving time to 3 TU (3.07 ms) and extend WLAN EDR max serving time to 100 TU
     * (102.4 ms) while keeping WLAN EDR min at stock 20 TU so idle AP startup does not
     * starve initial BT SDP/HFP negotiation (#321), preserving BT HFP eSCO priority natively.
     * On 74.00.333A ADR (FRev 7.3.10.0.143) chunk 0 grows by +8 bytes, shifting the
     * identical Soft Gemini Table 6 Thumb-2 sequence by +0x8 bytes. */
    static const oc_u8 b_03[1]={0x03};
    static const oc_u8 b_wl[2]={0x64,0x24};
    static const oc_u8 b_30[1]={0x30};
    static const struct { unsigned off, len; const void *data; } fw_p[8]={
        {0x3f372u,1u,b_03},{0x3f37cu,2u,b_wl},{0x3f380u,1u,b_03},{0x3f382u,1u,b_03},
        {0x3f386u,1u,b_03},{0x3f388u,1u,b_03},{0x3f395u,1u,b_30},{0x3f3a1u,1u,b_30}
    };
    if (!oc_region_name(region) || !fw_pin) return 0;
    unsigned delta=(region==OC_REGION_ADR)?8u:0u;
    long sfd=oc_openat(fdir,"wl128x-fw-4-sr.bin",OC_READ,0);
    OcMeta sm={0};
    long ofd=sfd>=0 ? oc_openat(work_fd,"wl128x-fw-4-sr.bin",OC_RW|OC_CREATE|OC_EXCLUSIVE,0600) : -1;
    int ok=sfd>=0 && ofd>=0 && oc_stat((int)sfd,&sm)>=0 && (sm.mode&OC_TYPE)==OC_REGULAR &&
        sm.size<=1048576 && oc_copy_exact_bytes((int)sfd,(int)ofd,(unsigned)sm.size);
    if (sfd>=0 && oc_close((int)sfd)<0) ok=0;
    for (unsigned i=0; ok && i<8; ++i)
        ok=oc_patch_mem_at((int)ofd,(unsigned)sm.size,fw_p[i].off+delta,fw_p[i].data,fw_p[i].len);
    if (ok) ok=oc_mode((int)ofd,0600)>=0 && oc_sync((int)ofd)>=0;
    if (ofd>=0 && oc_close((int)ofd)<0) ok=0;
    if (ok) ok=oc_verify_file_sha(work_fd,"wl128x-fw-4-sr.bin",fw_pin,1048576);
    return ok;
}

static int oc_try_reuse_composed(int data_fd, const char *root_path,
                                 const char *wleaf, int wfd, const OcManifest *pmf,
                                 const char *pkg_id, const char *old_pkg,
                                 const char *old_snap, const char *vout_pin,
                                 const char *cp_so_pin, const char *wl_fw_pin,
                                 const char *const wcfg_pins[4],
                                 OcManifest *reused_mf) {
    if (!old_pkg || !old_snap || !oc_hex(old_pkg,64) || !oc_hex(old_snap,64) || oc_equal(old_pkg,pkg_id))
        return 0;
    /* Composer binary, boot-select (link-safe), and all 13 compose inputs must match. */
    static const char *const inputs[15]={
        "install","boot-select","native.bin","branch.bin","sizes.bin","layout.bin","layout.txt",
        "mmui-path.bin","mmui-sizes.bin","mmui-length.bin",
        "mmui-count-pointer.bin","mmui-pointer.bin",
        "vui-path.bin","startup-hook.sh","startup-join.sh"
    };
    int old_pdir=oc_open_pkg_reuse_verified(data_fd,old_pkg,cm.cat,sizeof cm.cat,reused_mf);
    if (old_pdir<0) return 0;
    int inp_ok=1;
    for (unsigned i=0; inp_ok && i<15; ++i) {
        const char *nd=oc_digest((OcManifest *)pmf,inputs[i]);
        const char *od=oc_digest(reused_mf,inputs[i]);
        if (!nd || !od || !oc_equal(nd,od)) inp_ok=0;
    }
    (void)oc_close(old_pdir);
    if (!inp_ok) return 0;

    /* Anchor composed/<old_pkg>/files.sha256 to SHA-256-verified snapshots/<old_snap>/dependencies. */
    int old_cdir=oc_open_composed_verified(data_fd,old_pkg,old_snap,cm.cat,reused_mf);
    if (old_cdir<0) return 0;
    unsigned comp_n=sizeof oc_composed_names/sizeof *oc_composed_names;
    int ok=reused_mf->count==comp_n && oc_members(old_cdir,reused_mf,1);
    long owner=oc_owner(), group=oc_group();
    if (ok) {
        const char *vd=oc_digest(reused_mf,"vui.so");
        const char *cd=oc_digest(reused_mf,"blmjcicarplay.so");
        const char *wd=oc_digest(reused_mf,"wl128x-fw-4-sr.bin");
        if (!vd || !oc_equal(vd,vout_pin) || !cd || !oc_equal(cd,cp_so_pin) ||
            !wd || !oc_equal(wd,wl_fw_pin)) ok=0;
        for (unsigned k=0; ok && k<4; ++k) {
            const char *d=oc_digest(reused_mf,oc_wcfg_leaves[k]);
            if (!d || !oc_equal(d,wcfg_pins[k])) ok=0;
        }
    }
    unsigned linked=0;
    for (unsigned i=0; ok && i<comp_n; ++i) {
        const char *nm=oc_composed_names[i];
        const char *dig=oc_digest(reused_mf,nm);
        OcMeta om={0};
        if (!dig || !oc_verify_file_sha(old_cdir,nm,dig,33554432) ||
            oc_metadata(old_cdir,nm,&om)<0 ||
            (om.mode&OC_TYPE)!=OC_REGULAR || (om.mode&07777u)!=oc_composed_mode(nm) ||
            om.uid!=(unsigned)owner || om.gid!=(unsigned)group ||
            oc_link(old_cdir,nm,wfd,nm)<0) { ok=0; break; }
        ++linked;
    }
    (void)oc_close(old_cdir);
    if (ok && !oc_autostart_syntax_ok(root_path,wleaf)) ok=0;
    if (!ok) {
        for (unsigned i=0; i<linked; ++i) (void)oc_unlink(wfd,oc_composed_names[i]);
        return 0;
    }
    return 1;
}

static int oc_open_verified_vui(int root) {
    long vdir=oc_beneath(root,"jci/vui",OC_DIRECTORY,0);
    const char *vso_pin=oc_pin_digest(oc_base_pins[3].key,oc_base_pins[3].digest);
    const char *vxml_pin=oc_pin_digest(oc_base_pins[4].key,oc_base_pins[4].digest);
    if (vdir>=0 && oc_verify_file_sha((int)vdir,"svcjcivui.so",vso_pin,33554432) &&
        oc_verify_file_sha((int)vdir,"vui_config.xml",vxml_pin,262144))
        return (int)vdir;
    if (vdir>=0) (void)oc_close((int)vdir);
    oc_diag_set("compose","/jci/vui","vui_inputs_changed",0,0);
    return -1;
}

static int oc_compose_pkg_from(int root, int data_fd, const char *root_path, const char *pkg_id,
                               const char *old_pkg, const char *old_snap, const char **err_out) {
    if (!oc_hex(pkg_id,64) || !oc_originals_verify(data_fd)) return cerr(err_out,"compose_inputs_invalid");
    int pdir=oc_open_sub(data_fd,"packages",pkg_id);
    OcManifest pmf;
    if (pdir<0 || !oc_verify_dir_manifest(pdir,&pmf,cm.mf,sizeof cm.mf)) {
        if (pdir>=0) (void)oc_close(pdir);
        return cerr(err_out,"compose_inputs_invalid");
    }
    int comp_root=oc_open_private(data_fd,"composed");
    if (comp_root<0) { (void)oc_close(pdir); return cerr(err_out,"compose_create_failed"); }
    unsigned comp_n=sizeof oc_composed_names/sizeof *oc_composed_names;
    if (!oc_absent_at(comp_root,pkg_id)) {
        OcRegion region=oc_version_region_or_host_default(root,cm.io,sizeof cm.io);
        const char *wl_exp=oc_wl128x_composed_for(region);
        const char *wl_pin=wl_exp ? oc_pin_digest("composed/wl128x-fw-4-sr.bin",wl_exp) : 0;
        int existing=wl_pin ? oc_open_private(comp_root,pkg_id) : -1;
        OcManifest emf;
        const char *wd=0;
        int eok=existing>=0 && oc_verify_dir_manifest(existing,&emf,cm.mf,sizeof cm.mf) &&
            emf.count==comp_n && oc_members(existing,&emf,1) &&
            (wd=oc_digest(&emf,"wl128x-fw-4-sr.bin"))!=0 && oc_equal(wd,wl_pin);
        if (existing>=0) (void)oc_close(existing);
        (void)oc_close(comp_root); (void)oc_close(pdir);
        return eok ? 1 : cerr(err_out,wl_pin?"composed_files_changed":"unsupported_firmware");
    }
    char nonce[33], wleaf[48];
    if (!oc_random(root,nonce) || !oc_join(wleaf,sizeof wleaf,".new-",nonce) ||
        oc_mkdir(comp_root,wleaf,0700)<0) {
        (void)oc_close(comp_root); (void)oc_close(pdir); return cerr(err_out,"compose_create_failed");
    }
    int wfd=oc_open_private(comp_root,wleaf);
    int orig=oc_open_private(data_fd,"originals");
    long vdir=-1; int cp_cdir=-1; int wl_fdir=-1;
    int wcfg_dirs[4]={-1,-1,-1,-1}, wcfg_already[4]={0,0,0,0};
    const char *wcfg_pins[4]={0,0,0,0};
    const char *ferr=0;
    if (wfd<0 || orig<0) { ferr="compose_create_failed"; goto out; }

    /* Always verify live OEM /jci/vui, CarPlay, WL128x, and wireless config inputs before composing or reusing. */
    OcRegion region=oc_version_region_or_host_default(root,cm.io,sizeof cm.io);
    if (region==OC_REGION_UNKNOWN) { ferr="unsupported_firmware"; goto out; }
    vdir=oc_open_verified_vui(root);
    const char *vout_pin=oc_pin_digest("composed/vui.so",
        "6cc31cd92167624093f95924a15a27536aec2e40cecc170b47cce72d703ba18f");
    if (vdir<0) { ferr="vui_inputs_changed"; goto out; }
    if (!oc_open_verified_carplay(root,&cp_cdir)) { ferr="carplay_inputs_changed"; goto out; }
    const char *cp_so_pin=oc_pin_digest("composed/blmjcicarplay.so",
        "fba1cd3d179160f9920b5a1fb398d43aa0d05bb14d913eabb5d3674809aad8c3");
    if (!oc_open_verified_wl128x(root,region,&wl_fdir)) { ferr="wl128x_inputs_changed"; goto out; }
    const char *wl_fw_pin=oc_pin_digest("composed/wl128x-fw-4-sr.bin",oc_wl128x_composed_for(region));
    for (unsigned k=0; k<4; ++k) {
        if (!oc_open_verified_wireless_cfg(root,k,&wcfg_dirs[k],&wcfg_already[k])) {
            ferr="wireless_inputs_changed"; goto out;
        }
        wcfg_pins[k]=oc_wcfg_out_pin(k);
    }

    OcManifest reused_mf;
    int reused=oc_try_reuse_composed(data_fd,root_path,wleaf,wfd,&pmf,
                                     pkg_id,old_pkg,old_snap,vout_pin,cp_so_pin,wl_fw_pin,wcfg_pins,&reused_mf);
    if (!reused) {
        if (!oc_compose_uia(pdir,orig,wfd)) { oc_diag_set("compose","uia.so","patch_failed",0,0); ferr="compose_patch_failed"; goto out; }
        if (!oc_compose_mmui(pdir,orig,wfd)) { oc_diag_set("compose","mmui.so","patch_failed",0,0); ferr="compose_patch_failed"; goto out; }
        if (!oc_compose_carplay(cp_cdir,wfd,cp_so_pin)) {
            oc_diag_set("compose","carplay","patch_failed",0,0); ferr="compose_patch_failed"; goto out;
        }
        if (!oc_compose_wl128x(wl_fdir,region,wfd,wl_fw_pin)) {
            oc_diag_set("compose","wl128x-fw-4-sr.bin","patch_failed",0,0); ferr="compose_patch_failed"; goto out;
        }
        for (unsigned k=0; k<4; ++k) {
            if (!oc_compose_wireless_cfg(wcfg_dirs[k],k,wcfg_already[k],wfd,wcfg_pins[k])) {
                oc_diag_set("compose",oc_wcfg_leaves[k],"patch_failed",0,0);
                ferr="compose_patch_failed"; goto out;
            }
        }

        long vsfd=oc_openat((int)vdir,"svcjcivui.so",OC_READ,0);
        OcMeta vsm={0};
        long vdfd=vsfd>=0 ? oc_openat(wfd,"vui.so",OC_RW|OC_CREATE|OC_EXCLUSIVE,0600) : -1;
        int vok=vsfd>=0 && vdfd>=0 && oc_stat((int)vsfd,&vsm)>=0 && (vsm.mode&OC_TYPE)==OC_REGULAR &&
            vsm.size<=33554432 && oc_copy_exact_bytes((int)vsfd,(int)vdfd,(unsigned)vsm.size) &&
            oc_patch_blob_at((int)vdfd,(unsigned)vsm.size,pdir,"vui-path.bin",68196u,24u,0) &&
            oc_mode((int)vdfd,0600)>=0 && oc_sync((int)vdfd)>=0;
        if (vsfd>=0 && oc_close((int)vsfd)<0) vok=0;
        if (vdfd>=0 && oc_close((int)vdfd)<0) vok=0;
        if (vok) vok=oc_verify_file_sha(wfd,"vui.so",vout_pin,33554432);
        if (!vok) { oc_diag_set("compose","vui.so","patch_failed",0,0); ferr="compose_patch_failed"; goto out; }
        vok=oc_replace_file((int)vdir,"vui_config.xml",wfd,"vui.xml",
            "value=\"/jci/vui/plugins\"","value=\"/tmp/open-connect/vui-plugins/\"",0,0);
        if (!vok) { oc_diag_set("compose","vui.xml","xml_failed",0,0); ferr="compose_xml_failed"; goto out; }

        if (!oc_replace_file(orig,"mmui.xml",wfd,"mmui.xml",
            "name=\"system\" libpath=\"/jci/mmui/uia/\" lib=\"libjciuiasystem.so\"",
            "name=\"system\" libpath=\"/tmp/open-connect/feature/\" lib=\"uia.so\"",0,0)) {
            oc_diag_set("compose","mmui.xml","xml_failed",0,0);
            ferr="compose_xml_failed"; goto out;
        }
        if (!oc_compose_index_tpl(orig,wfd)) { oc_diag_set("compose","index.html","index_failed",0,0); ferr="compose_index_failed"; goto out; }
        if (!oc_replace_file(orig,"sm.conf",wfd,"sm-normal-off.conf",
            "args=\"-u /jci/gui/index.html\"","args=\"-u /tmp/open-connect/feature/index.html\"",0,0) ||
            !oc_replace_file(orig,"sm.conf",wfd,"sm-normal-on.conf",
            "args=\"-u /jci/gui/index.html\"","args=\"-u /tmp/open-connect/feature/index.html\"",
            "name=\"jciMMUI\" path=\"/jci/mmui/svcjcimmui.so\"","name=\"jciMMUI\" path=\"/tmp/open-connect/feature/mmui.so\"") ||
            !oc_replace_file(orig,"sm_WCP.conf",wfd,"sm-wcp-off.conf",
            "args=\"-u /jci/gui/index.html\"","args=\"-u /tmp/open-connect/feature/index.html\"",0,0) ||
            !oc_replace_file(orig,"sm_WCP.conf",wfd,"sm-wcp-on.conf",
            "args=\"-u /jci/gui/index.html\"","args=\"-u /tmp/open-connect/feature/index.html\"",
            "name=\"jciMMUI\" path=\"/jci/mmui/svcjcimmui.so\"","name=\"jciMMUI\" path=\"/tmp/open-connect/feature/mmui.so\"")) {
            oc_diag_set("compose","sm.conf","config_failed",0,0);
            ferr="compose_config_failed"; goto out;
        }
        if (!oc_compose_autostart(pdir,orig,wfd,root_path,wleaf)) {
            oc_diag_set("compose","/usr/bin/autostart","anchor_missing",0,0);
            ferr="startup_anchor_missing"; goto out;
        }
    }

    /* Write files.sha256 for all composed members in exact oc_composed_names order. */
    {
        long mfd=oc_openat(wfd,"files.sha256",OC_WRITE|OC_CREATE|OC_EXCLUSIVE,0600);
        int mok=mfd>=0;
        for (unsigned i=0; mok && i<comp_n; ++i) {
            char dig[65], row[160]; OcMeta mm={0};
            const char *d=reused ? oc_digest(&reused_mf,oc_composed_names[i]) : 0;
            if (!reused) {
                mok=oc_hash_file_at(wfd,oc_composed_names[i],dig,&mm);
                d=dig;
            }
            if (mok) mok=d!=0 && oc_join4(row,sizeof row,d,"  ",oc_composed_names[i],"\n") &&
                oc_write_all((int)mfd,row,oc_length(row));
        }
        if (mok) mok=oc_mode((int)mfd,0600)>=0 && oc_sync((int)mfd)>=0;
        if (mfd>=0 && oc_close((int)mfd)<0) mok=0;
        if (!mok) { ferr="compose_manifest_failed"; goto out; }
    }
    if (oc_sync(wfd)<0) { ferr="compose_publish_failed"; goto out; }
    (void)oc_close(wfd); wfd=-1;
    if (oc_rename(comp_root,wleaf,pkg_id)<0 || oc_sync(comp_root)<0) ferr="compose_publish_failed";

out:
    for (unsigned k=0; k<4; ++k) if (wcfg_dirs[k]>=0) (void)oc_close(wcfg_dirs[k]);
    if (wl_fdir>=0) (void)oc_close(wl_fdir);
    if (cp_cdir>=0) (void)oc_close(cp_cdir);
    if (vdir>=0) (void)oc_close((int)vdir);
    if (orig>=0) (void)oc_close(orig);
    if (wfd>=0) (void)oc_close(wfd);
    if (ferr) oc_rm_subdir(comp_root,wleaf);
    (void)oc_close(comp_root);
    (void)oc_close(pdir);
    return ferr ? cerr(err_out,ferr) : 1;
}

int oc_compose_pkg(int root, int data_fd, const char *root_path, const char *pkg_id,
                   const char **err_out) {
    return oc_compose_pkg_from(root,data_fd,root_path,pkg_id,0,0,err_out);
}

/* ---------- Dependencies capture & access/selector capture ---------- */
typedef struct { unsigned count; int ok; } OcNameList;
static int oc_collect_visible_cb(const char *name, void *raw) {
    OcNameList *nl=raw;
    if (name[0]=='.') return 1;
    if (!oc_key(name) || nl->count>=80 || !oc_join(cm.names[nl->count],64,"",name)) { nl->ok=0; return 0; }
    ++nl->count;
    return 1;
}

static int oc_deps_append_dir(int dir_fd, const char *scope_prefix, const char *pkg_id, int out_fd) {
    OcNameList nl={0,1};
    if (!oc_dir_iter(dir_fd,oc_collect_visible_cb,&nl) || !nl.ok || !nl.count) return 0;
    for (unsigned i=1; i<nl.count; ++i) {
        char tmp[64]; (void)oc_join(tmp,64,"",cm.names[i]);
        unsigned j=i;
        while (j>0 && oc_order(cm.names[j-1],tmp)>0) {
            (void)oc_join(cm.names[j],64,"",cm.names[j-1]);
            --j;
        }
        (void)oc_join(cm.names[j],64,"",tmp);
    }
    for (unsigned i=0; i<nl.count; ++i) {
        char dig[65], row[256]; OcMeta m={0};
        if (!oc_hash_file_at(dir_fd,cm.names[i],dig,&m) ||
            !oc_join4(row,sizeof row,dig,"  ",scope_prefix,pkg_id) ||
            !oc_join4(row,sizeof row,row,"/",cm.names[i],"\n") ||
            !oc_write_all(out_fd,row,oc_length(row))) return 0;
    }
    return 1;
}

static int oc_dependencies_capture_to(int root, int data_fd, const char *pkg_id, int dst_dir) {
    long ofd=oc_openat(dst_dir,"dependencies",OC_WRITE|OC_CREATE|OC_TRUNC,0600);
    if (ofd<0) return 0;
    int ok=1;
    for (unsigned i=0; ok && i<19; ++i) {
        char dig[65], row[160]; OcMeta m={0};
        long fd=oc_beneath(root,oc_root_paths[i]+1,OC_READ,0);
        ok=fd>=0 && oc_hash_copy((int)fd,-1,33554432,dig,&m)==OC_COPY_OK &&
            oc_join4(row,sizeof row,dig,"  root/",oc_root_names[i],"\n") &&
            oc_write_all((int)ofd,row,oc_length(row));
        if (fd>=0 && oc_close((int)fd)<0) ok=0;
    }
    if (ok && !oc_equal(pkg_id,"-")) {
        int pdir=oc_open_sub(data_fd,"packages",pkg_id);
        int cdir=ok ? oc_open_sub(data_fd,"composed",pkg_id) : -1;
        ok=pdir>=0 && cdir>=0 &&
            oc_deps_append_dir(pdir,"package-",pkg_id,(int)ofd) &&
            oc_deps_append_dir(cdir,"composed-",pkg_id,(int)ofd);
        if (cdir>=0) (void)oc_close(cdir);
        if (pdir>=0) (void)oc_close(pdir);
    }
    if (ok) ok=oc_mode((int)ofd,0600)>=0 && oc_sync((int)ofd)>=0;
    if (oc_close((int)ofd)<0) ok=0;
    return ok;
}

static int oc_access_capture(int root, int dst_fd, const char *uart, const char *ssh,
                             const char *key, const char *login_inode_opt) {
    long ubin=oc_beneath(root,"usr/bin",OC_DIRECTORY,0);
    long essh=oc_beneath(root,"etc/ssh",OC_DIRECTORY,0);
    if (ubin<0 || essh<0) {
        if (ubin>=0) (void)oc_close((int)ubin);
        if (essh>=0) (void)oc_close((int)essh);
        return 0;
    }
    OcMeta lm={0}, sm={0}; char lms[40], sms[40], ino_s[24], line[320];
    int ok=oc_metadata((int)ubin,"runlogin",&lm)>=0 && (lm.mode&OC_TYPE)==OC_REGULAR &&
        oc_metadata((int)essh,"sshd_config",&sm)>=0 && (sm.mode&OC_TYPE)==OC_REGULAR &&
        oc_meta_mode_str(&lm,lms) && oc_meta_mode_str(&sm,sms) &&
        oc_copy_file_at((int)ubin,"runlogin",dst_fd,"runlogin",0600,1,1,0) &&
        oc_copy_file_at((int)essh,"sshd_config",dst_fd,"sshd.conf",0600,1,1,0);
    (void)oc_close((int)ubin); (void)oc_close((int)essh);
    if (!ok) return 0;
    const char *ino_str=login_inode_opt;
    if (!ino_str || !*ino_str || oc_equal(ino_str,"-")) {
        oc_u64_dec(lm.inode,ino_s);
        ino_str=ino_s;
    }
    return oc_join4(line,sizeof line,uart,"|",ssh,"|") &&
        oc_join4(line,sizeof line,line,key,"|",lms) &&
        oc_join4(line,sizeof line,line,"|",sms,"|") &&
        oc_join4(line,sizeof line,line,ino_str,"\n",0) &&
        oc_new_text(dst_fd,"access",line,0600);
}

static int oc_selector_capture(int root, const char *sel_hash, const char *sel_meta,
                               const char *sel_pkg, int dst_fd) {
    if (!oc_selector_matches_at(root,sel_hash,sel_meta)) return 0;
    char line[256];
    if (oc_equal(sel_hash,"-")) return oc_new_text(dst_fd,"selector","-\n",0600);
    return oc_join4(line,sizeof line,sel_hash,"|",sel_meta,"|") &&
        oc_join4(line,sizeof line,line,sel_pkg,"\n",0) &&
        oc_new_text(dst_fd,"selector",line,0600);
}

static int oc_selector_compose(int data_fd, const char *pkg_id, long owner, long group, int dst_fd) {
    int pdir=oc_open_sub(data_fd,"packages",pkg_id);
    if (pdir<0) return 0;
    OcManifest pmf;
    int ok=oc_verified_text(pdir,"files.sha256",pkg_id,cm.mf,sizeof cm.mf) && oc_manifest(cm.mf,&pmf,0);
    const char *bd=ok?oc_digest(&pmf,"boot-select"):0;
    ok=ok && bd && oc_verify_file_sha(pdir,"boot-select",bd,33554432);
    (void)oc_close(pdir);
    if (!ok) return 0;
    char os[24], gs[24], line[256];
    oc_u64_dec((oc_u64)owner,os); oc_u64_dec((oc_u64)group,gs);
    return oc_join4(line,sizeof line,bd,"|700:",os,":") &&
        oc_join4(line,sizeof line,line,gs,"|",pkg_id) &&
        oc_join(line,sizeof line,line,"\n") &&
        oc_new_text(dst_fd,"selector",line,0600);
}

static int oc_stock_runlogin_ok(int root, const char **err_out) {
    long ubin=oc_beneath(root,"usr/bin",OC_DIRECTORY,0);
    if (ubin<0) return cerr(err_out,"unsupported_console");
    char dig[65], ino_s[24], hleaf[64]; OcMeta lm={0};
    const char *pin=oc_pin_digest("root/runlogin",
        "b77e4dadaa1173578e58d319dd3d37bb24117cb9b3baf73731c401f5a47360b8");
    int ok=oc_hash_file_at((int)ubin,"runlogin",dig,&lm) && oc_equal(dig,pin);
    if (!ok) { (void)oc_close((int)ubin); return cerr(err_out,"unsupported_console"); }
    oc_u64_dec(lm.inode,ino_s);
    int absent_ok=oc_join(hleaf,sizeof hleaf,".open-connect-runlogin-",ino_s) && oc_absent_at((int)ubin,hleaf);
    (void)oc_close((int)ubin);
    return absent_ok ? 1 : cerr(err_out,"console_hold_conflict");
}

static int oc_state_capture(int root, int data_fd,
                            const char *pkg_id, int awfd, const char *prefs_text,
                            char out_id[65]) {
    long ubin=oc_beneath(root,"usr/bin",OC_DIRECTORY,0);
    if (ubin<0) return 0;
    OcMeta am={0}; char ams[40], nv[16];
    int ok=oc_metadata((int)ubin,"autostart",&am)>=0 && (am.mode&OC_TYPE)==OC_REGULAR &&
        oc_meta_mode_str(&am,ams) && oc_nvram_at(root,nv) &&
        oc_copy_file_at((int)ubin,"autostart",awfd,"autostart",0600,1,1,0);
    (void)oc_close((int)ubin);
    if (!ok || !oc_dependencies_capture_to(root,data_fd,pkg_id,awfd)) return 0;
    return oc_snapshot_create(root,data_fd,0,pkg_id,nv,ams,0,awfd,prefs_text,out_id);
}

static int oc_access_snapshot(int root, int data_fd,
                              const char *snap_id, int awfd,
                              char out_id[65]) {
    OcTxnSnap *s=&oc_snap_pool[2];
    if (!oc_txn_read_snap(data_fd,snap_id,s)) return 0;
    return oc_snapshot_create(root,data_fd,snap_id,s->pkg,s->nvram,s->meta,snap_id,
                              awfd,"",out_id);
}

static int oc_ensure_subdir(int dir, const char *name) {
    if (oc_absent_at(dir,name) && oc_mkdir(dir,name,0700)<0) return 0;
    int sub=oc_open_private(dir,name);
    if (sub<0) return 0;
    (void)oc_close(sub);
    return 1;
}

static int oc_open_verified_usb_vol(int root, const char *sess_mf_sha,
                                    char mnt_out[32], int *was_ro, int *any_prefs);

static int oc_build_install_prefs(int data_fd, const char *pkg_id, const char *base_nvram,
                                  const char *meta, const char *old_cfg_text, int factory_reset,
                                  char *preset_text, unsigned preset_len,
                                  char out_cfg[1024], OcPrefs *out_prefs, const char **err_out) {
    OcManifest pmf; OcCatalog cat; cat.count=0;
    int pdir=oc_open_pkg_verified(data_fd,pkg_id,cm.mf,sizeof cm.mf,&pmf);
    if (pdir<0) return cerr(err_out,"plan_failed");
    const char *sd=oc_digest(&pmf,"services.tsv");
    int ok=sd && oc_verified_text(pdir,"services.tsv",sd,cm.cat,sizeof cm.cat) &&
        oc_catalog_load(cm.cat,oc_length(cm.cat),&cat);
    (void)oc_close(pdir);
    if (!ok) return cerr(err_out,"plan_failed");

    static char parse_buf[1024];
    if (!factory_reset && old_cfg_text && *old_cfg_text) {
        OcPrefs old_p;
        if (!oc_join(parse_buf,sizeof parse_buf,"",old_cfg_text) ||
            !oc_prefs_parse(parse_buf,0,1,&old_p)) return cerr(err_out,"plan_failed");
        /* Every prior service must exist in the new catalog or be the retired "dvd" service. */
        for (unsigned j=0; j<old_p.svc_count; ++j) {
            int known=oc_equal(old_p.svc_ids[j],"dvd");
            for (unsigned i=0; !known && i<cat.count; ++i)
                if (oc_equal(old_p.svc_ids[j],cat.rows[i].id)) known=1;
            if (!known) return cerr(err_out,"plan_failed");
        }
        *out_prefs=old_p;
        out_prefs->package=(char *)pkg_id;
        out_prefs->metadata=(char *)meta;
        if (!out_prefs->has_aa_density) { out_prefs->aa_density="0"; out_prefs->has_aa_density=1; }
        if (!out_prefs->has_aa_touch) { out_prefs->aa_touch="1"; out_prefs->has_aa_touch=1; }
        if (!out_prefs->has_aa_wireless) { out_prefs->aa_wireless="0"; out_prefs->has_aa_wireless=1; }
        if (!out_prefs->has_autoshow) { out_prefs->autoshow="0"; out_prefs->has_autoshow=1; }
        if (!out_prefs->has_carplay_enhanced) { out_prefs->carplay_enhanced="1"; out_prefs->has_carplay_enhanced=1; }
        if (!out_prefs->has_carplay_hd) { out_prefs->carplay_hd="0"; out_prefs->has_carplay_hd=1; }
        if (!out_prefs->has_source_order) { out_prefs->source_order="0"; out_prefs->has_source_order=1; }
        if (!out_prefs->has_menu_loop) { out_prefs->menu_loop="0"; out_prefs->has_menu_loop=1; }
        if (!out_prefs->has_hold_scroll) { out_prefs->hold_scroll="0"; out_prefs->has_hold_scroll=1; }
        if (!out_prefs->has_prefer_wireless) { out_prefs->prefer_wireless="0"; out_prefs->has_prefer_wireless=1; }
        if (!out_prefs->has_hud_nav) { out_prefs->hud_nav="0"; out_prefs->has_hud_nav=1; }
        out_prefs->svc_count=cat.count;
        out_prefs->aa_svc="1";
        for (unsigned i=0; i<cat.count; ++i) {
            char *val=cat.rows[i].def;
            for (unsigned j=0; j<old_p.svc_count; ++j)
                if (oc_equal(old_p.svc_ids[j],cat.rows[i].id)) { val=old_p.svc_vals[j]; break; }
            out_prefs->svc_ids[i]=cat.rows[i].id;
            out_prefs->svc_vals[i]=val;
            if (oc_equal(cat.rows[i].id,"pandora")) out_prefs->pandora=val;
            if (oc_equal(cat.rows[i].id,"android-auto")) out_prefs->aa_svc=val;
        }
    } else {
        out_prefs->is_oc2=1;
        out_prefs->package=(char *)pkg_id;
        out_prefs->metadata=(char *)meta;
        out_prefs->touch=factory_reset?"0":"1";
        out_prefs->warning=factory_reset?"0":"1";
        out_prefs->base="0";
        out_prefs->wireless="0";
        out_prefs->aa_density="0"; out_prefs->has_aa_density=1;
        out_prefs->aa_touch=factory_reset?"0":"1"; out_prefs->has_aa_touch=1;
        out_prefs->aa_wireless="0"; out_prefs->has_aa_wireless=1;
        out_prefs->autoshow="0"; out_prefs->has_autoshow=1;
        out_prefs->carplay_enhanced=factory_reset?"0":"1"; out_prefs->has_carplay_enhanced=1;
        out_prefs->carplay_hd="0"; out_prefs->has_carplay_hd=1;
        out_prefs->source_order="0"; out_prefs->has_source_order=1;
        out_prefs->menu_loop="0"; out_prefs->has_menu_loop=1;
        out_prefs->hold_scroll="0"; out_prefs->has_hold_scroll=1;
        out_prefs->prefer_wireless="0"; out_prefs->has_prefer_wireless=1;
        out_prefs->hud_nav="0"; out_prefs->has_hud_nav=1;
        out_prefs->pandora="1"; out_prefs->aa_svc="1"; out_prefs->svc_count=cat.count;
        for (unsigned i=0; i<cat.count; ++i) {
            out_prefs->svc_ids[i]=cat.rows[i].id;
            out_prefs->svc_vals[i]=cat.rows[i].def;
            if (oc_equal(cat.rows[i].id,"pandora")) out_prefs->pandora=cat.rows[i].def;
            if (oc_equal(cat.rows[i].id,"android-auto")) out_prefs->aa_svc=cat.rows[i].def;
        }
        if (!factory_reset && preset_text && preset_len) {
            if (!oc_prefs_preset_apply(preset_text,preset_len,&cat,out_prefs,0))
                return cerr(err_out,"invalid_preferences_preset");
        }
    }
    out_prefs->nvram=oc_touch_unlocks_lvds(out_prefs->touch) ? "disable" : (char *)base_nvram;
    return oc_prefs_write(&cat,out_prefs,out_cfg,1024) ? 1 : cerr(err_out,"plan_failed");
}

/* ---------- Full transactional install/upgrade/reinstall ---------- */
int oc_install_run(int root, const char *root_path, const char *session_dir,
                   long owner, long group, const char **err_out) {
    oc_diag_clear();
    /* 1. Verify maintenance bundle manifest + root ro,noatime. */
    {
        long sdir=oc_openat(OC_CWD,session_dir,OC_DIRECTORY,0);
        OcManifest smf;
        int sok=sdir>=0 && oc_verify_dir_manifest((int)sdir,&smf,cm.mf,sizeof cm.mf);
        if (sdir>=0) (void)oc_close((int)sdir);
        if (!sok) return cerr(err_out,"incomplete_maintenance_bundle");
    }
    if (!oc_mounts_mode(root,oc_mscratch,sizeof oc_mscratch,0)) return cerr(err_out,"root_mount_changed");

    int exists=0, data_fd=-1;
    char rec_buf[1024], *rec[13]={0};
    if (!oc_data_absent(root)) {
        data_fd=oc_open_data_dir(root);
        if (data_fd<0) return cerr(err_out,"invalid_state_directory");
        if (!oc_absent_at(data_fd,"record")) {
            if (!oc_record_read_any(data_fd,owner,group,rec_buf,sizeof rec_buf,rec)) {
                (void)oc_close(data_fd); return cerr(err_out,"invalid_record");
            }
            if (!(oc_equal(rec[6],"-") && oc_equal(rec[7],"-") &&
                  (oc_equal(rec[1],"active") || oc_equal(rec[1],"removed")))) {
                (void)oc_close(data_fd); return cerr(err_out,"operation_pending");
            }
            exists=1;
        } else {
            (void)oc_close(data_fd); return cerr(err_out,"invalid_record");
        }
    }

    int fr_pending=0;
    if (exists) {
        fr_pending=oc_equal(rec[1],"active") && oc_factory_reset_pending(root,data_fd,rec[5],rec[4]);
        if (!oc_targets_match_ex(root,data_fd,rec[5],rec[4],
                                 fr_pending?OC_NVRAM_ALLOW_ABSENT:OC_NVRAM_EXACT,owner,group) ||
            !oc_dependencies_match(root,data_fd,rec[5])) {
            (void)oc_close(data_fd); return cerr(err_out,"state_changed");
        }
        if (oc_equal(rec[1],"removed")) {
            int rok=oc_originals_verify(data_fd) &&
                (oc_equal(rec[4],rec[5]) ||
                 (oc_targets_match(root,data_fd,rec[4],rec[4],owner,group) &&
                  oc_dependencies_match(root,data_fd,rec[4])));
            if (!rok) { (void)oc_close(data_fd); return cerr(err_out,"originals_changed"); }
        }
    }

    OcRegion region=oc_version_region_or_host_default(root,cm.io,sizeof cm.io);
    if (region==OC_REGION_UNKNOWN) {
        oc_diag_set("firmware_guard","/jci/version.ini","version_mismatch",0,0);
        if (data_fd>=0) (void)oc_close(data_fd);
        return cerr(err_out,"unsupported_firmware");
    }
    if (!oc_stock_dependencies_ok(root,region)) {
        if (data_fd>=0) (void)oc_close(data_fd);
        return cerr(err_out,"unsupported_original");
    }
    /* Verify live OEM /jci/vui, CarPlay, WL128x, and wireless config inputs BEFORE mutating packages/ or hardlinking old_pkg. */
    {
        int vdir=oc_open_verified_vui(root);
        if (vdir<0) {
            if (data_fd>=0) (void)oc_close(data_fd);
            return cerr(err_out,"vui_inputs_changed");
        }
        (void)oc_close(vdir);
        int cdir=-1;
        if (!oc_open_verified_carplay(root,&cdir)) {
            if (data_fd>=0) (void)oc_close(data_fd);
            return cerr(err_out,"carplay_inputs_changed");
        }
        (void)oc_close(cdir);
        int fdir=-1;
        if (!oc_open_verified_wl128x(root,region,&fdir)) {
            if (data_fd>=0) (void)oc_close(data_fd);
            return cerr(err_out,"wl128x_inputs_changed");
        }
        (void)oc_close(fdir);
        for (unsigned k=0; k<4; ++k) {
            int wd=-1, wa=0;
            if (!oc_open_verified_wireless_cfg(root,k,&wd,&wa)) {
                if (data_fd>=0) (void)oc_close(data_fd);
                return cerr(err_out,"wireless_inputs_changed");
            }
            (void)oc_close(wd);
        }
    }

    /* Pre-validate optional fresh-install USB open-connect.prefs BEFORE touching flash. */
    char preset_raw[1024]; unsigned preset_len=0;
    preset_raw[0]=0;
    if (!exists || oc_equal(rec[1],"removed")) {
        char sess_sha[65], mnt_path[32]; OcMeta sm={0}; int was_ro=0;
        long sfd=oc_openat(OC_CWD,session_dir,OC_DIRECTORY,0);
        int sh_ok=sfd>=0 && oc_hash_file_at((int)sfd,"files.sha256",sess_sha,&sm);
        OcCatalog pre_cat; pre_cat.count=0;
        int cat_ok=sh_ok && oc_text((int)sfd,"services.tsv",cm.cat,sizeof cm.cat,0)>0 &&
            oc_catalog_load(cm.cat,oc_length(cm.cat),&pre_cat);
        int any_prefs=0;
        int vfd=cat_ok ? oc_open_verified_usb_vol(root,sess_sha,mnt_path,&was_ro,&any_prefs) : -1;
        if (vfd==-2 && any_prefs) {
            if (sfd>=0) (void)oc_close((int)sfd);
            if (data_fd>=0) (void)oc_close(data_fd);
            return cerr(err_out,"multiple_preferences_files");
        }
        if (vfd>=0) {
            if (!oc_absent_at(vfd,"open-connect.prefs")) {
                OcMeta vm={0}, pm={0};
                long pfd=oc_stat(vfd,&vm)>=0 ? oc_openat(vfd,"open-connect.prefs",OC_READ,0) : -1;
                int pn=(pfd>=0 && oc_stat((int)pfd,&pm)>=0 && (pm.mode&OC_TYPE)==OC_REGULAR &&
                        pm.device==vm.device && pm.size<=1023)
                    ? oc_text_fd((int)pfd,preset_raw,sizeof preset_raw) : -1;
                if (pfd>=0 && oc_close((int)pfd)<0) pn=-1;
                (void)oc_close(vfd);
                if (pn<=0) {
                    if (sfd>=0) (void)oc_close((int)sfd);
                    if (data_fd>=0) (void)oc_close(data_fd);
                    return cerr(err_out,"invalid_preferences_preset");
                }
                preset_len=(unsigned)pn;
                char pcopy[1024]; OcPrefs chk={0};
                chk.touch="1"; chk.warning="1"; chk.base="0"; chk.wireless="0";
                chk.aa_density="0"; chk.aa_touch="1"; chk.aa_wireless="0"; chk.aa_svc="1"; chk.pandora="1"; chk.autoshow="0"; chk.carplay_enhanced="1"; chk.carplay_hd="0";
                chk.source_order="0"; chk.menu_loop="0"; chk.hold_scroll="0"; chk.prefer_wireless="0"; chk.hud_nav="0";
                chk.svc_count=pre_cat.count;
                for (unsigned i=0; i<pre_cat.count; ++i) {
                    chk.svc_ids[i]=pre_cat.rows[i].id; chk.svc_vals[i]=pre_cat.rows[i].def;
                    if (oc_equal(pre_cat.rows[i].id,"pandora")) chk.pandora=pre_cat.rows[i].def;
                    if (oc_equal(pre_cat.rows[i].id,"android-auto")) chk.aa_svc=pre_cat.rows[i].def;
                }
                if (!oc_join(pcopy,sizeof pcopy,"",preset_raw) ||
                    !oc_prefs_preset_apply(pcopy,preset_len,&pre_cat,&chk,0)) {
                    if (sfd>=0) (void)oc_close((int)sfd);
                    if (data_fd>=0) (void)oc_close(data_fd);
                    return cerr(err_out,"invalid_preferences_preset");
                }
                if (oc_equal(chk.wireless,"1")) {
                    int fw=oc_factory_wireless(root,root_path);
                    if (fw!=1) {
                        if (sfd>=0) (void)oc_close((int)sfd);
                        if (data_fd>=0) (void)oc_close(data_fd);
                        return cerr(err_out,fw==0?"wireless_factory_enabled":"wireless_unavailable");
                    }
                }
                if (!oc_check_preset_pins(root,(int)sfd,&chk,err_out)) {
                    if (sfd>=0) (void)oc_close((int)sfd);
                    if (data_fd>=0) (void)oc_close(data_fd);
                    return 0;
                }
            } else (void)oc_close(vfd);
        }
        if (sfd>=0) (void)oc_close((int)sfd);
    }

    /* 2. initial_begin: stage fresh state in hidden sibling directory until initial_publish. */
    int parent_fd=-1;
    char dbase[320], parent_abs[320], dleaf[128], init_leaf[64];
    const char *dleaf_p=0;
    init_leaf[0]=0;
    if (!oc_data_base(root_path,dbase,sizeof dbase) ||
        !oc_split_parent_leaf(dbase,parent_abs,sizeof parent_abs,&dleaf_p) ||
        !oc_join(dleaf,sizeof dleaf,"",dleaf_p)) {
        if (data_fd>=0) (void)oc_close(data_fd);
        return cerr(err_out,"state_create_failed");
    }
    parent_fd=(int)oc_openat(OC_CWD,parent_abs,OC_DIRECTORY,0);
    if (parent_fd<0) {
        if (data_fd>=0) (void)oc_close(data_fd);
        return cerr(err_out,"state_create_failed");
    }

    const char *ferr=0;
    char aw_leaf[48]; aw_leaf[0]=0;
    int awfd=-1;
    if (!exists) {
        char inonce[33];
        if (!oc_absent_at(parent_fd,dleaf)) { ferr="invalid_record"; goto fail; }
        if (!oc_random(root,inonce) || !oc_join(init_leaf,sizeof init_leaf,".open-connect-initial-",inonce) ||
            oc_mkdir(parent_fd,init_leaf,0700)<0) { init_leaf[0]=0; ferr="state_create_failed"; goto fail; }
        data_fd=oc_open_private(parent_fd,init_leaf);
        if (data_fd<0) { ferr="state_create_failed"; goto fail; }
    }
    if (!oc_ensure_subdir(data_fd,"snapshots") || !oc_ensure_subdir(data_fd,"packages") ||
        !oc_ensure_subdir(data_fd,"composed") || !oc_ensure_subdir(data_fd,"keys") ||
        oc_sync(data_fd)<0) { ferr="state_create_failed"; goto fail; }

    /* 3. originals_save */
    if (!oc_originals_save(root,data_fd,&ferr)) goto fail;

    /* 4. Capture current access, selector, before snapshot, and base snapshot. */
    char old_pkg[65], old_cfg[1024], uart[4], ssh[4], key[65], before_id[65], base_id[65];
    int cur_has_rc=0; oc_u64 cur_rc=0;
    (void)oc_join(old_pkg,sizeof old_pkg,"","-");
    old_cfg[0]=0; (void)oc_join(uart,4,"","0"); (void)oc_join(ssh,4,"","0"); (void)oc_join(key,65,"","-");
    before_id[0]=0; base_id[0]=0;
    if (exists) (void)oc_join(base_id,sizeof base_id,"",rec[4]);

    {
        char anonce[33];
        if (!oc_random(root,anonce) || !oc_join(aw_leaf,sizeof aw_leaf,".access-",anonce) ||
            oc_mkdir(data_fd,aw_leaf,0700)<0) { aw_leaf[0]=0; ferr="access_plan_failed"; goto fail; }
        awfd=oc_open_private(data_fd,aw_leaf);
        if (awfd<0) { ferr="access_plan_failed"; goto fail; }
    }

    if (exists && oc_equal(rec[1],"active")) {
        OcTxnSnap *cur=&oc_snap_pool[0];
        if (!oc_txn_read_snap(data_fd,rec[5],cur)) { ferr="invalid_snapshot"; goto fail; }
        if (!cur->is_oc2) { ferr="unsupported_snapshot"; goto fail; }
        int cdir=oc_open_sub(data_fd,"snapshots",rec[5]);
        int cok=cdir>=0 && oc_text(cdir,"config",old_cfg,sizeof old_cfg,0)>0;
        if (cdir>=0) (void)oc_close(cdir);
        if (!cok) { ferr="invalid_snapshot"; goto fail; }
        (void)oc_join(old_pkg,sizeof old_pkg,"",cur->pkg);
        cur_has_rc=cur->has_reset_count; cur_rc=cur->reset_count;
        if (cur->has_access) {
            if (oc_equal(cur->acc_f[5],"-")) { ferr="developer_reinstall_required"; goto fail; }
            (void)oc_join(uart,4,"",cur->acc_f[0]);
            (void)oc_join(ssh,4,"",cur->acc_f[1]);
            (void)oc_join(key,65,"",cur->acc_f[2]);
        } else if (!oc_stock_runlogin_ok(root,&ferr)) goto fail;
        if (!oc_access_capture(root,awfd,uart,ssh,key,cur->has_access?cur->acc_f[5]:0)) {
            ferr="access_backup_failed"; goto fail;
        }
        if (!oc_selector_capture(root,cur->sel_hash,cur->sel_meta,cur->sel_pkg,awfd)) {
            ferr="selector_backup_failed"; goto fail;
        }
        /* Also carry forward current rendered profiles & reset-count so before snapshot is self-contained. */
        int cdir2=oc_open_sub(data_fd,"snapshots",rec[5]);
        int pcok=cdir2>=0 && oc_copy_opt(cdir2,awfd,0x3f0,0);
        if (cdir2>=0) (void)oc_close(cdir2);
        if (!pcok || !oc_state_capture(root,data_fd,old_pkg,awfd,old_cfg,before_id)) {
            ferr="checkpoint_failed"; goto fail;
        }
        /* Check active base=1 / touch=2 pins before mutating packages (skipped when Factory Reset resets all optional flags to 0). */
        if (!fr_pending && (oc_equal(cur->base,"1") || oc_equal(cur->touch,"2"))) {
            if (!oc_check_active_pins(root,data_fd,old_pkg,rec[5],cur->base,cur->touch,&ferr)) goto fail;
        }
    } else {
        /* Stock autostart + stock runlogin verification. */
        {
            long ubin=oc_beneath(root,"usr/bin",OC_DIRECTORY,0);
            char adig[65], odig[65]; OcMeta am={0}, om={0};
            int orig=oc_open_private(data_fd,"originals");
            int sok=ubin>=0 && orig>=0 &&
                oc_hash_file_at((int)ubin,"autostart",adig,&am) &&
                oc_hash_file_at(orig,"autostart",odig,&om) && oc_equal(adig,odig);
            if (ubin>=0) (void)oc_close((int)ubin);
            if (orig>=0) (void)oc_close(orig);
            if (!sok) { ferr="unsupported_startup"; goto fail; }
        }
        if (!oc_stock_runlogin_ok(root,&ferr)) goto fail;
        if (!oc_access_capture(root,awfd,"0","0","-",0)) { ferr="access_backup_failed"; goto fail; }
        if (!oc_selector_capture(root,"-","-","-",awfd)) { ferr="selector_backup_failed"; goto fail; }
        if (exists) {
            (void)oc_join(before_id,sizeof before_id,"",rec[5]);
            OcTxnSnap *cur=&oc_snap_pool[0];
            if (!oc_txn_read_snap(data_fd,before_id,cur)) { ferr="invalid_snapshot"; goto fail; }
            if (!cur->has_access) {
                char upgraded[65];
                if (!oc_access_snapshot(root,data_fd,before_id,awfd,upgraded)) {
                    ferr="checkpoint_failed"; goto fail;
                }
                (void)oc_join(before_id,sizeof before_id,"",upgraded);
            }
        } else {
            if (!oc_state_capture(root,data_fd,"-",awfd,"",before_id)) {
                ferr="checkpoint_failed"; goto fail;
            }
            (void)oc_join(base_id,sizeof base_id,"",before_id);
        }
    }

    if (exists) {
        OcTxnSnap *bs=&oc_snap_pool[0];
        if (!oc_txn_read_snap(data_fd,base_id,bs)) { ferr="originals_changed"; goto fail; }
        if (!bs->has_access) {
            char upgraded[65];
            (void)oc_unlink(awfd,"selector");
            if (!oc_new_text(awfd,"selector","-\n",0600) ||
                !oc_access_snapshot(root,data_fd,base_id,awfd,upgraded)) {
                ferr="access_backup_failed"; goto fail;
            }
            (void)oc_join(base_id,sizeof base_id,"",upgraded);
        }
    }
    (void)oc_close(awfd); awfd=-1;
    oc_rm_subdir(data_fd,aw_leaf); aw_leaf[0]=0;

    /* 5. Save package from verified RAM session (reusing verified active immutable files via hardlinks). */
    const char *reuse_pkg=(exists && oc_equal(rec[1],"active") && oc_hex(old_pkg,64) && oc_equal(old_pkg,rec[3])) ? old_pkg : 0;
    const char *reuse_snap=reuse_pkg ? rec[5] : 0;
    char pkg_id[65];
    if (!oc_package_save(root,data_fd,session_dir,reuse_pkg,pkg_id,&ferr)) goto fail;

    /* 6. initial_publish: atomically publish fresh state directory with settled removed record. */
    char *work_rec[13];
    char rev_init[33];
    if (!exists) {
        work_rec[0]="OC1"; work_rec[1]="removed"; work_rec[2]=rev_init; work_rec[3]=pkg_id;
        work_rec[4]=base_id; work_rec[5]=before_id; work_rec[6]="-"; work_rec[7]="-";
        work_rec[8]="-"; work_rec[9]="0"; work_rec[10]="-"; work_rec[11]="-"; work_rec[12]="-";
        if (!oc_record_write_atomic(root,data_fd,work_rec,rev_init)) { ferr="record_rename_failed"; goto fail; }
        work_rec[2]=rev_init;
        if (!oc_absent_at(parent_fd,dleaf)) { ferr="state_create_failed"; goto fail; }
        (void)oc_close(data_fd); data_fd=-1;
        if (oc_rename(parent_fd,init_leaf,dleaf)<0 || oc_sync(parent_fd)<0) {
            ferr="state_publish_failed"; goto fail;
        }
        init_leaf[0]=0;
        data_fd=oc_open_data_dir(root);
        if (data_fd<0) { ferr="state_publish_failed"; goto fail; }
    } else {
        for (unsigned i=0; i<13; ++i) work_rec[i]=rec[i];
        work_rec[3]=pkg_id; work_rec[4]=base_id;
        if (oc_equal(rec[1],"removed")) (void)oc_sync(parent_fd);
    }

    /* 7. Compose firmware artifacts for pkg_id (reusing verified composed/<reuse_pkg> when inputs match). */
    if (!oc_compose_pkg_from(root,data_fd,root_path,pkg_id,reuse_pkg,reuse_snap,&ferr)) goto fail;

    /* 8. Compose new access, selector, preferences, rendered profiles, and dependencies into fresh staging dir. */
    {
        char anonce[33];
        if (!oc_random(root,anonce) || !oc_join(aw_leaf,sizeof aw_leaf,".access-",anonce) ||
            oc_mkdir(data_fd,aw_leaf,0700)<0) { aw_leaf[0]=0; ferr="access_plan_failed"; goto fail; }
        awfd=oc_open_private(data_fd,aw_leaf);
        if (awfd<0) { ferr="access_plan_failed"; goto fail; }
    }

    char console_dig[65]; console_dig[0]=0;
    {
        OcManifest pmf;
        int pdir=oc_open_pkg_verified(data_fd,pkg_id,cm.mf,sizeof cm.mf,&pmf);
        const char *cd=pdir>=0?oc_digest(&pmf,"console.sh"):0;
        int cok=pdir>=0 && cd && oc_join(console_dig,sizeof console_dig,"",cd);
        if (pdir>=0) (void)oc_close(pdir);
        if (!cok) { ferr="access_plan_failed"; goto fail; }
    }
    if (!oc_access_compose(root,root_path,data_fd,session_dir,base_id,console_dig,
                           awfd,aw_leaf,fr_pending?"0":uart,fr_pending?"0":ssh,
                           fr_pending?"-":key,owner,group)) {
        ferr="access_plan_failed"; goto fail;
    }
    if (!oc_selector_compose(data_fd,pkg_id,owner,group,awfd)) { ferr="selector_plan_failed"; goto fail; }

    OcTxnSnap *bs=&oc_snap_pool[0];
    if (!oc_txn_read_snap(data_fd,base_id,bs)) { ferr="originals_changed"; goto fail; }
    char new_cfg[1024]; OcPrefs new_prefs;
    if (!oc_build_install_prefs(data_fd,pkg_id,bs->nvram,bs->meta,old_cfg,fr_pending,
                                preset_raw,preset_len,new_cfg,&new_prefs,&ferr)) goto fail;
    const char *want_nvram=new_prefs.nvram;

    char cfg_abs[400];
    if (!oc_new_text(awfd,"config",new_cfg,0600) ||
        !oc_join4(cfg_abs,sizeof cfg_abs,dbase,"/",aw_leaf,"/config") ||
        !oc_render_all_profiles(data_fd,root_path,pkg_id,cfg_abs,oc_length(new_cfg),&new_prefs,region,awfd)) {
        ferr="plan_failed"; goto fail;
    }
    if (!oc_dependencies_capture_to(root,data_fd,pkg_id,awfd)) {
        ferr="checkpoint_dependencies_failed"; goto fail;
    }
    {
        int cdir=oc_open_sub(data_fd,"composed",pkg_id);
        int aok=cdir>=0 && oc_copy_file_at(cdir,"autostart",awfd,"autostart",0600,1,1,0);
        if (cdir>=0) (void)oc_close(cdir);
        if (!aok) { ferr="plan_failed"; goto fail; }
    }
    {
        oc_u64 rc=0;
        if (!oc_factory_reset_count_at(root,&rc)) rc=cur_has_rc?cur_rc:0;
        char rc_s[24], rc_ln[26];
        oc_u64_dec(rc,rc_s);
        if (!oc_join(rc_ln,sizeof rc_ln,rc_s,"\n") || !oc_new_text(awfd,"reset-count",rc_ln,0600)) {
            ferr="plan_failed"; goto fail;
        }
    }

    char after_id[65];
    if (!oc_snapshot_create(root,data_fd,0,pkg_id,want_nvram,bs->meta,0,awfd,new_cfg,after_id)) {
        ferr="plan_failed"; goto fail;
    }
    (void)oc_close(awfd); awfd=-1;
    oc_rm_subdir(data_fd,aw_leaf); aw_leaf[0]=0;
    if ((oc_equal(new_prefs.base,"1") || oc_equal(new_prefs.touch,"2")) &&
        !oc_check_active_pins(root,data_fd,pkg_id,after_id,new_prefs.base,new_prefs.touch,&ferr)) goto fail;

    /* 9. Transactional prepare + reconcile (caller api runs GC under lock_fd). */
    if (fr_pending) {
        work_rec[9]="3"; work_rec[10]="-"; work_rec[11]="-"; work_rec[12]="-";
    }
    char prep_nonce[33];
    if (!oc_transaction_prepare(root,data_fd,work_rec,"install",before_id,after_id,base_id,
                                0,fr_pending,owner,group,prep_nonce)) {
        ferr="record_rename_failed"; goto fail;
    }
    work_rec[2]=prep_nonce;
    if (!oc_transaction_reconcile(root,root_path,data_fd,work_rec,session_dir,prep_nonce,
                                  owner,group,&ferr)) goto fail;

fail:
    if (awfd>=0) (void)oc_close(awfd);
    if (aw_leaf[0] && data_fd>=0 && !init_leaf[0]) oc_rm_subdir(data_fd,aw_leaf);
    if (data_fd>=0) (void)oc_close(data_fd);
    if (init_leaf[0] && parent_fd>=0) oc_rm_subdir(parent_fd,init_leaf);
    if (parent_fd>=0) (void)oc_close(parent_fd);
    return ferr ? cerr(err_out,ferr) : 1;
}

/* ---------- Best-effort sanitized USB failure diagnostic log (#220) ---------- */
typedef struct { char *buf; unsigned cap, used; } OcLogBuf;

static void oc_log_str(OcLogBuf *b, const char *s) {
    if (!s) return;
    while (*s && b->used+1<b->cap) {
        unsigned char c=(unsigned char)*s++;
        b->buf[b->used++]=(c=='\n' || (c>=32 && c<127)) ? (char)c : '?';
    }
    b->buf[b->used]=0;
}

static void oc_log_kv(OcLogBuf *b, const char *k, const char *v) {
    if (!v || !*v || oc_equal(v,"-")) return;
    oc_log_str(b,k); oc_log_str(b,"=");
    while (*v && b->used+2<b->cap) {
        unsigned char c=(unsigned char)*v++;
        b->buf[b->used++]=(c>=32 && c<127) ? (char)c : '?';
    }
    if (b->used+1<b->cap) b->buf[b->used++]='\n';
    b->buf[b->used]=0;
}

static int oc_open_verified_usb_vol(int root, const char *sess_mf_sha,
                                    char mnt_out[32], int *was_ro, int *any_prefs) {
    const char *vnames[4]={"sda1","sdb1","sdc1","sdd1"};
    long mnt=oc_beneath(root,"tmp/mnt",OC_DIRECTORY,0);
    if (mnt<0) return -1;
    int found=-1, dup=0; *was_ro=0; mnt_out[0]=0;
    if (any_prefs) *any_prefs=0;
    for (unsigned i=0; i<4; ++i) {
        if (oc_absent_at((int)mnt,vnames[i])) continue;
        char vabs[32];
        if (!oc_join(vabs,sizeof vabs,"/tmp/mnt/",vnames[i])) continue;
        int mode=oc_vfat_mount_mode(root,vabs);
        if (!mode) continue;
        long vd=oc_openat((int)mnt,vnames[i],OC_DIRECTORY,0);
        if (vd<0) continue;
        long ocd=oc_openat((int)vd,"open-connect",OC_DIRECTORY,0);
        int match=0;
        if (ocd>=0) {
            OcMeta rm={0}, fm={0}; char fdig[65];
            match=oc_metadata((int)ocd,"run.sh",&rm)>=0 && (rm.mode&OC_TYPE)==OC_REGULAR &&
                oc_hash_file_at((int)ocd,"files.sha256",fdig,&fm) && oc_equal(fdig,sess_mf_sha);
            (void)oc_close((int)ocd);
        }
        if (!match) { (void)oc_close((int)vd); continue; }
        if (any_prefs && !oc_absent_at((int)vd,"open-connect.prefs")) *any_prefs=1;
        if (found>=0 || dup) {
            (void)oc_close((int)vd);
            if (found>=0) { (void)oc_close(found); found=-1; }
            dup=1;
            continue;
        }
        found=(int)vd;
        *was_ro=(mode==2);
        (void)oc_join(mnt_out,32,vabs,"");
    }
    (void)oc_close((int)mnt);
    return dup ? -2 : found;
}

void oc_usb_log_failure(int root, const char *session_dir, const char *op, const char *err) {
    if (root<0 || !session_dir || !op || !err) return;
    char sess_sha[65], ver[65]; OcMeta sm={0};
    sess_sha[0]=0; ver[0]=0;
    {
        long sfd=oc_openat(OC_CWD,session_dir,OC_DIRECTORY,0);
        int ok=sfd>=0 && oc_hash_file_at((int)sfd,"files.sha256",sess_sha,&sm);
        if (ok && oc_text((int)sfd,"VERSION",ver,sizeof ver,0)>0 && oc_one_line(ver)) { /* ok */ }
        else ver[0]=0;
        if (sfd>=0) (void)oc_close((int)sfd);
        if (!ok) return;
    }
    char mnt_path[32]; int was_ro=0;
    int vfd=oc_open_verified_usb_vol(root,sess_sha,mnt_path,&was_ro,0);
    if (vfd<0) return;

    OcLogBuf lb={cm.out, 4096, 0};
    lb.buf[0]=0;
    oc_log_str(&lb,"Open Connect diagnostic failure log\n");
    oc_log_kv(&lb,"version",ver[0]?ver:"unknown");
    oc_log_kv(&lb,"operation",op);
    oc_log_kv(&lb,"error",err);
    oc_log_kv(&lb,"step",oc_diag.step);
    oc_log_kv(&lb,"path",oc_diag.path);
    oc_log_kv(&lb,"reason",oc_diag.reason);
    oc_log_kv(&lb,"expected",oc_diag.expected);
    oc_log_kv(&lb,"actual",oc_diag.actual);

    /* Non-secret uptime (first token). */
    {
        char up[64];
        if (oc_text(root,"proc/uptime",up,sizeof up,1)>0) {
            char *sp=up; while (*sp && *sp!=' ' && *sp!='\n') ++sp;
            *sp=0;
            oc_log_kv(&lb,"uptime",up);
        }
    }
    /* Allowlisted version.ini identity lines only (real v74 version.ini is ~15 KiB). */
    if (oc_text(root,"jci/version.ini",oc_big_buf,sizeof oc_big_buf,0)>0) {
        oc_log_str(&lb,"version_ini:\n");
        char *p=oc_big_buf;
        while (*p) {
            char *ln=p; while (*p && *p!='\n') ++p;
            if (*p=='\n') *p++=0;
            if (oc_prefix(ln,"JCI_SW_VER=") || oc_prefix(ln,"JCI_SW_VER_PATCH=") ||
                oc_prefix(ln,"JCI_SW_FLAVOR=")) {
                oc_log_str(&lb,"  "); oc_log_str(&lb,ln); oc_log_str(&lb,"\n");
            }
        }
    }
    /* Allowlisted mount lines (root, data_persist, USB sd[a-d]1). */
    if (oc_text(root,"proc/self/mounts",oc_mscratch,sizeof oc_mscratch,1)>0) {
        oc_log_str(&lb,"mounts:\n");
        char *p=oc_mscratch;
        while (*p) {
            char *ln=p; while (*p && *p!='\n') ++p;
            if (*p=='\n') *p++=0;
            char *sp=ln; while (*sp && *sp!=' ') ++sp;
            if (*sp==' ') ++sp;
            if (oc_prefix(sp,"/ ") || oc_prefix(sp,"/tmp/mnt/data_persist ") ||
                (oc_prefix(sp,"/tmp/mnt/sd") && sp[11]>='a' && sp[11]<='d' &&
                 sp[12]=='1' && sp[13]==' ')) {
                oc_log_str(&lb,"  "); oc_log_str(&lb,ln); oc_log_str(&lb,"\n");
            }
        }
    }
    /* Sanitized record summary (phase, budget, notice only — never nonces/tokens/keys). */
    {
        int dfd=oc_open_data_dir(root);
        if (dfd>=0) {
            char rbuf[1024], *rf[13];
            if (oc_record_read_any(dfd,oc_owner(),oc_group(),rbuf,sizeof rbuf,rf)) {
                oc_log_str(&lb,"record:\n");
                oc_log_kv(&lb,"  phase",rf[1]);
                oc_log_kv(&lb,"  budget",rf[9]);
                oc_log_kv(&lb,"  notice",rf[12]);
            }
            (void)oc_close(dfd);
        }
    }

    int remounted=0;
    if (was_ro) {
        if (!oc_usb_remount(root,mnt_path,1)) { (void)oc_close(vfd); return; }
        remounted=1;
    }
    long lfd=oc_openat(vfd,"open-connect-error.log",OC_WRITE|OC_CREATE|OC_TRUNC,0600);
    if (lfd>=0) {
        OcMeta lm={0};
        if (oc_stat((int)lfd,&lm)>=0 && (lm.mode&OC_TYPE)==OC_REGULAR) {
            (void)oc_write_all((int)lfd,lb.buf,lb.used);
            (void)oc_sync((int)lfd);
        }
        (void)oc_close((int)lfd);
        (void)oc_sync(vfd);
    }
    (void)oc_close(vfd);
    if (remounted) (void)oc_usb_remount(root,mnt_path,0);
}

/* ---------- Automatic USB diagnostic log capture (#285) ---------- */
static char oc_diag_out[131072];

static int dg_hex(char c) {
    return (c>='0'&&c<='9')||(c>='a'&&c<='f')||(c>='A'&&c<='F');
}
static int dg_san(OcLogBuf *o, const char *s, unsigned n) {
    int trunc=0;
    for (unsigned i=0; i<n; ++i) {
        unsigned char c=(unsigned char)s[i];
        if (c=='\n' || c=='\t' || (c>=0x20 && c<0x7f)) {
            if (o->used+1<o->cap) o->buf[o->used++]=(char)c;
            else trunc=1;
        }
    }
    o->buf[o->used]=0;
    return trunc;
}
static void dg_nl(OcLogBuf *o) {
    if (o->used>0 && o->buf[o->used-1]!='\n' && o->used+1<o->cap) { o->buf[o->used++]='\n'; o->buf[o->used]=0; }
}
static void dg_redact_macs(char *s, unsigned n) {
    for (unsigned i=0; i+17<=n; ++i) {
        char sep=s[i+2];
        if ((sep!=':' && sep!='-') || (i && dg_hex(s[i-1])) || (i+17<n && dg_hex(s[i+17]))) continue;
        unsigned k=0;
        for (; k<17; ++k) if (((k==2||k==5||k==8||k==11||k==14) ? (s[i+k]!=sep) : !dg_hex(s[i+k]))) break;
        if (k<17) continue;
        for (k=0; k<17; ++k) s[i+k]=(k==2||k==5||k==8||k==11||k==14)?sep:'X';
        i+=16;
    }
}
static __attribute__((noinline)) void dg_file(OcLogBuf *o, int dir, const char *rel, const char *hdr, unsigned max_b, int virt, int one_line) {
    long fd=virt?oc_openat(dir,rel,OC_READ,0):oc_beneath(dir,rel,OC_READ,0);
    OcMeta m={0};
    if (fd<0) return;
    if (oc_stat((int)fd,&m)<0 || (m.mode&OC_TYPE)!=OC_REGULAR) { (void)oc_close((int)fd); return; }
    oc_log_str(o,one_line?hdr:"--- ");
    oc_log_str(o,one_line?"=":hdr);
    if (!one_line) oc_log_str(o," ---\n");
    else max_b=127;
    for (unsigned got=0; got<max_b; ) {
        unsigned want=max_b-got; if (want>sizeof cm.line) want=sizeof cm.line;
        long r=oc_read((int)fd,cm.line,want);
        if (r==-4) continue;
        if (r<=0) break;
        unsigned take=(unsigned)r;
        if (one_line) {
            unsigned i=0; while (i<take && cm.line[i]!='\n' && cm.line[i]) ++i;
            (void)dg_san(o,cm.line,i);
            if (i<take) break;
        } else (void)dg_san(o,cm.line,take);
        got+=take;
    }
    (void)oc_close((int)fd);
    dg_nl(o);
}
#define OC_DIAG_RING_SLOTS 720u /* 12 hours at 60 s periodic cadence. */

static __attribute__((noinline)) void dg_slot_name(const char *pfx, unsigned idx, char out[24]) {
    unsigned n=idx;
    if (n>=OC_DIAG_RING_SLOTS) n=0;
    char raw[24], d[4]={'0','0','0',0};
    oc_u64_dec(n,raw);
    unsigned len=oc_length(raw);
    if (len>3u) len=3u;
    for (unsigned i=0; i<len; ++i) d[3u-len+i]=raw[i];
    (void)oc_join4(out,24,pfx,d,".txt",0);
}

static int dg_reg_or_absent(int dfd, const char *name) {
    OcMeta m={0};
    long rc=oc_metadata(dfd,name,&m);
    return rc==-2 || (rc>=0 && (m.mode&OC_TYPE)==OC_REGULAR);
}

static int dg_write_atomic(int dfd, const char *tmp_name, const char *dst_name,
                           const char *buf, unsigned len) {
    long fd=oc_openat(dfd,tmp_name,OC_WRITE|OC_CREATE|OC_TRUNC,0600);
    OcMeta m={0};
    int ok=fd>=0 && oc_stat((int)fd,&m)>=0 && (m.mode&OC_TYPE)==OC_REGULAR &&
        oc_write_all((int)fd,buf,len) && oc_sync((int)fd)>=0;
#ifdef OC_HOST
    {
        const char *wf=getenv("OC_HOST_DIAG_WRITE_FAIL");
        if (ok && wf && oc_equal(wf,dst_name)) ok=0;
    }
#endif
    if (fd>=0 && oc_close((int)fd)<0) ok=0;
    if (ok && oc_rename(dfd,tmp_name,dst_name)<0) ok=0;
    if (!ok && fd>=0) (void)oc_unlink(dfd,tmp_name);
    return ok;
}

static int dg_find_usb_vol(int root, int manual, char mnt_path[32], int *was_ro, const char **err_out) {
    static const char *const vnames[4]={"sda1","sdb1","sdc1","sdd1"};
    mnt_path[0]=0;
    *was_ro=0;
    long mnt=oc_beneath(root,"tmp/mnt",OC_DIRECTORY,0);
    if (mnt<0) { if (err_out) *err_out="usb_not_found"; return -1; }
    int all_vfd=-1, trig_vfd=-1;
    unsigned all_cnt=0, trig_cnt=0;
    int all_ro=0, trig_ro=0;
    char all_path[32], trig_path[32];
    all_path[0]=0; trig_path[0]=0;
    for (unsigned i=0; i<4; ++i) {
        char vabs[32]; OcMeta tm={0};
        if (oc_absent_at((int)mnt,vnames[i]) || !oc_join(vabs,sizeof vabs,"/tmp/mnt/",vnames[i])) continue;
        int mode=oc_vfat_mount_mode(root,vabs);
        if (!mode) continue;
        long vd=oc_openat((int)mnt,vnames[i],OC_DIRECTORY,0);
        if (vd<0) continue;
        int has_trig=(oc_metadata((int)vd,"open-connect-log",&tm)>=0 && (tm.mode&OC_TYPE)==OC_REGULAR);
        if (!manual) {
            if (!has_trig) { (void)oc_close((int)vd); continue; }
            ++trig_cnt;
            if (trig_cnt==1u) {
                trig_vfd=(int)vd; trig_ro=(mode==2); (void)oc_join(trig_path,sizeof trig_path,vabs,"");
            } else {
                (void)oc_close((int)vd);
                if (trig_vfd>=0) { (void)oc_close(trig_vfd); trig_vfd=-1; }
            }
            continue;
        }
        ++all_cnt;
        int keep=0;
        if (all_cnt==1u) {
            all_vfd=(int)vd; all_ro=(mode==2); (void)oc_join(all_path,sizeof all_path,vabs,"");
            keep=1;
        } else if (all_vfd>=0) {
            if (all_vfd!=trig_vfd) (void)oc_close(all_vfd);
            all_vfd=-1;
        }
        if (has_trig) {
            ++trig_cnt;
            if (trig_cnt==1u) {
                trig_vfd=(int)vd; trig_ro=(mode==2); (void)oc_join(trig_path,sizeof trig_path,vabs,"");
                keep=1;
            } else if (trig_vfd>=0) {
                if (trig_vfd!=all_vfd) (void)oc_close(trig_vfd);
                trig_vfd=-1;
            }
        }
        if (!keep) (void)oc_close((int)vd);
    }
    (void)oc_close((int)mnt);
    if (!manual) {
        if (trig_cnt==1u && trig_vfd>=0) {
            *was_ro=trig_ro; (void)oc_join(mnt_path,32,trig_path,"");
            return trig_vfd;
        }
        if (err_out) *err_out=(trig_cnt>1u)?"multiple_usb_volumes":"usb_not_found";
        return -1;
    }
    if (all_cnt==1u && all_vfd>=0) {
        *was_ro=all_ro; (void)oc_join(mnt_path,32,all_path,"");
        return all_vfd;
    }
    if (all_vfd>=0 && all_vfd!=trig_vfd) (void)oc_close(all_vfd);
    if (all_cnt>1u && trig_cnt==1u && trig_vfd>=0) {
        *was_ro=trig_ro; (void)oc_join(mnt_path,32,trig_path,"");
        return trig_vfd;
    }
    if (trig_vfd>=0) (void)oc_close(trig_vfd);
    if (err_out) *err_out=(all_cnt>1u)?"multiple_usb_volumes":"usb_not_found";
    return -1;
}

int oc_usb_export_diag_err(int root, const char *reason, const char **err_out) {
    if (err_out) *err_out="export_failed";
    if (root<0 || !reason || !*reason) return 0;
    int manual=oc_equal(reason,"manual");
    int is_mark=oc_equal(reason,"mark");
    int is_pinned=manual || is_mark;
    int is_boot=oc_equal(reason,"boot");

    /* Fail fast if no qualifying FAT32 USB target is mounted before draining stdin. */
    char mnt_path[32]; int was_ro=0;
    int pre_vfd=dg_find_usb_vol(root,manual,mnt_path,&was_ro,err_out);
    if (pre_vfd<0) return 0;
    (void)oc_close(pre_vfd);

    /* Read stdin into oc_diag_out BEFORE acquiring diag.lock so lock hold only covers
     * USB validation + write (~0.3 s instead of ~3.6 s) and header/body timestamps align. */
    OcLogBuf body={oc_diag_out,sizeof oc_diag_out,0};
    body.buf[0]=0;
    int truncated=0;
    for (;;) {
        long r=oc_read(0,cm.line,sizeof cm.line);
        if (r==-4) continue;
        if (r<=0) break;
        if (dg_san(&body,cm.line,(unsigned)r)) truncated=1;
    }

    long owner=oc_owner(), group=oc_group();
    int ram=oc_open_ram_dir(root);
    int selected=(ram>=0 && !oc_absent_at(ram,"selected"));
    int is_fallback_boot=is_boot && !selected;

    OcLogBuf hdr={oc_big_buf,sizeof oc_big_buf,0};
    hdr.buf[0]=0;
    oc_log_str(&hdr,"=== OPEN CONNECT DIAGNOSTICS (OCDIAG1) ===\n");
    oc_log_kv(&hdr,"reason",reason);
    oc_log_kv(&hdr,"selected",selected?"1":"0");
    {
        int dfd=oc_open_data_dir(root);
        if (dfd>=0) {
            char rbuf[1024], *rf[13], vp[128];
            if (oc_record_read_any(dfd,owner,group,rbuf,sizeof rbuf,rf)) {
                if (oc_join4(vp,sizeof vp,"packages/",rf[3],"/VERSION",0)) dg_file(&hdr,dfd,vp,"version",0,0,1);
                oc_log_kv(&hdr,"package",rf[3]);
                oc_log_str(&hdr,"record=phase:"); oc_log_str(&hdr,rf[1]);
                oc_log_str(&hdr," budget:"); oc_log_str(&hdr,rf[9]);
                oc_log_str(&hdr," acc_off:"); oc_log_str(&hdr,rf[10]);
                oc_log_str(&hdr," last_boot:"); oc_log_str(&hdr,rf[11]);
                oc_log_str(&hdr," notice:"); oc_log_str(&hdr,rf[12]); dg_nl(&hdr);
                if (oc_join4(vp,sizeof vp,"snapshots/",rf[5],"/config",0)) dg_file(&hdr,dfd,vp,"config",1024,0,0);
            }
            (void)oc_close(dfd);
        }
    }
    {
        char bid[40], nv[16];
        if (ram>=0 && oc_read_boot_id(ram,owner,group,bid)) oc_log_kv(&hdr,"boot_id",bid);
        else dg_file(&hdr,root,"proc/sys/kernel/random/boot_id","boot_id",0,1,1);
        static const struct { const char *rel, *hdr; unsigned max_b; unsigned char flags; } items[]={
            {"proc/uptime","uptime",0,3},
            {"sys/class/gpio/ACC_Sense/value","acc_sense",0,3},
            {"feature/wireless-applied","wireless_applied",0,5},
            {"startup-times","startup_times",1024,4},
            {"feature/carplay.xml","carplay_xml",4096,4},
            {"hud-cp.diag","hud_cp_diag",768,4},
            {"hud-aa.diag","hud_aa_diag",512,4},
            {"touch-cp.diag","touch_cp_diag",768,4},
            {"touch-aa.diag","touch_aa_diag",512,4},
            {"usbmgr.diag","usbmgr_diag",512,4},
            {"aa-wireless.diag","aa_wireless_diag",512,4},
            {"devmgr-status","devmgr_status",512,4},
        };
        for (unsigned i=0; i<sizeof items/sizeof *items; ++i) {
            int fd=(items[i].flags&4)?ram:root;
            if (fd>=0) dg_file(&hdr,fd,items[i].rel,items[i].hdr,items[i].max_b,items[i].flags&2,items[i].flags&1);
        }
        if (oc_nvram_at(root,nv)) oc_log_kv(&hdr,"nvram",nv);
    }
    if (hdr.used+1>=hdr.cap) truncated=1;

    dg_redact_macs(hdr.buf,hdr.used);
    dg_redact_macs(body.buf,body.used);

    /* Acquire diag.lock with a bounded ~3 s retry so manual exportDiag does not fail
     * spuriously during a ~0.3 s periodic USB write. */
    int dlfd=-1;
    if (ram>=0) {
        dlfd=oc_open_owned_lock(ram,"diag.lock",OC_RW|OC_CREATE,owner,group);
        if (dlfd<0) {
            (void)oc_close(ram); return 0;
        }
        long lr=-1;
        for (unsigned tries=0; tries<=60u; ++tries) {
            lr=oc_lock(dlfd);
            if (lr>=0) break;
            if (!oc_is_wouldblock(lr) && lr!=-4) break;
            if (tries<60u) oc_sleep_ms(50u);
        }
        if (lr<0) {
            (void)oc_close(dlfd);
            (void)oc_close(ram); return 0;
        }
    }

    /* Re-validate USB volume and mount mode (was_ro) under diag.lock BEFORE remounting RW. */
    int vfd=dg_find_usb_vol(root,manual,mnt_path,&was_ro,err_out);
    if (vfd<0) {
        if (dlfd>=0) (void)oc_close(dlfd);
        if (ram>=0) (void)oc_close(ram);
        return 0;
    }

    /* Validate target paths and resolve ring slot/seq under diag.lock BEFORE remounting RW. */
    int write_root=is_pinned || (is_boot && oc_absent_at(vfd,"open-connect-diagnostics.txt"));
    if (write_root &&
        (!dg_reg_or_absent(vfd,"open-connect-diagnostics.txt") ||
         !dg_reg_or_absent(vfd,"open-connect-diagnostics.txt.tmp"))) {
        if (dlfd>=0) (void)oc_close(dlfd);
        if (ram>=0) (void)oc_close(ram);
        (void)oc_close(vfd); return 0;
    }
    unsigned slot=0;
    oc_u64 seq=0;
    int lfd=-1;
    if (!oc_absent_at(vfd,"open-connect-logs")) {
        OcMeta dm={0};
        if (oc_metadata(vfd,"open-connect-logs",&dm)<0 || (dm.mode&OC_TYPE)!=OC_DIR) {
            if (dlfd>=0) (void)oc_close(dlfd);
            if (ram>=0) (void)oc_close(ram);
            (void)oc_close(vfd); return 0;
        }
        long fd=oc_openat(vfd,"open-connect-logs",OC_DIRECTORY,0);
        if (fd<0) {
            if (dlfd>=0) (void)oc_close(dlfd);
            if (ram>=0) (void)oc_close(ram);
            (void)oc_close(vfd); return 0;
        }
        lfd=(int)fd;
        if (!dg_reg_or_absent(lfd,"index.txt") ||
            !dg_reg_or_absent(lfd,"index.txt.tmp") ||
            !dg_reg_or_absent(lfd,"diag.tmp") ||
            (is_boot && (!dg_reg_or_absent(lfd,"boot.txt") || !dg_reg_or_absent(lfd,"boot.tmp"))) ||
            (is_fallback_boot && (!dg_reg_or_absent(lfd,"fallback-boot.txt") || !dg_reg_or_absent(lfd,"fallback-boot.tmp"))) ||
            (is_pinned && !dg_reg_or_absent(lfd,"manual.tmp"))) {
            (void)oc_close(lfd);
            if (dlfd>=0) (void)oc_close(dlfd);
            if (ram>=0) (void)oc_close(ram);
            (void)oc_close(vfd); return 0;
        }
        char ibuf[64];
        if (!oc_absent_at(lfd,"index.txt") && oc_text(lfd,"index.txt",ibuf,sizeof ibuf,1)>0) {
            unsigned n=0;
            while (ibuf[n] && ibuf[n]!='\n' && ibuf[n]!='\r') ++n;
            ibuf[n]=0;
            char *p=ibuf;
            while (*p==' ' || *p=='\t') ++p;
            char *s1=p;
            while (*p && *p!=' ' && *p!='\t') ++p;
            if (*p) *p++=0;
            while (*p==' ' || *p=='\t') ++p;
            char *s2=*p ? p : 0;
            if (s2) {
                while (*p && *p!=' ' && *p!='\t') ++p;
                if (*p) *p++=0;
                while (*p==' ' || *p=='\t') ++p;
            }
            oc_u64 parsed_slot=0, parsed_seq=0;
            if (!*p && oc_decimal(s1,&parsed_slot) && parsed_slot<OC_DIAG_RING_SLOTS) {
                if (!s2) {
                    slot=(unsigned)parsed_slot;
                    seq=parsed_slot;
                } else if (oc_decimal(s2,&parsed_seq)) {
                    slot=(unsigned)parsed_slot;
                    seq=parsed_seq;
                }
            }
        }
        char rname[24], mname[24];
        dg_slot_name("diag-",slot,rname);
        dg_slot_name("manual-",slot,mname);
        if (!dg_reg_or_absent(lfd,rname) || (is_pinned && !dg_reg_or_absent(lfd,mname))) {
            (void)oc_close(lfd);
            if (dlfd>=0) (void)oc_close(dlfd);
            if (ram>=0) (void)oc_close(ram);
            (void)oc_close(vfd); return 0;
        }
    }

    {
        char slot_s[24], seq_s[24];
        oc_u64_dec(slot,slot_s);
        oc_u64_dec(seq,seq_s);
        oc_log_kv(&hdr,"ring_slot",slot_s);
        oc_log_kv(&hdr,"ring_seq",seq_s);
        if (hdr.used+1>=hdr.cap) truncated=1;
    }
    static const char kTrunc[]="[TRUNCATED]\n";
    const unsigned kTruncLen=(unsigned)(sizeof kTrunc-1u);
    const unsigned max_len=(unsigned)(sizeof oc_diag_out-1u);
    int need_nl=body.used>0 ? (body.buf[body.used-1u]!='\n') : (hdr.used>0 && hdr.buf[hdr.used-1u]!='\n');
    if (hdr.used+body.used+(need_nl?1u:0u)>max_len) truncated=1;
    unsigned body_keep=body.used;
    if (truncated) {
        unsigned limit=max_len-(kTruncLen+1u);
        if (hdr.used>limit) hdr.used=limit;
        unsigned avail=limit-hdr.used;
        if (body_keep>avail) body_keep=avail;
    }
    for (unsigned i=body_keep; i>0; --i)
        oc_diag_out[hdr.used+i-1u]=oc_diag_out[i-1u];
    for (unsigned i=0; i<hdr.used; ++i)
        oc_diag_out[i]=hdr.buf[i];
    OcLogBuf out={oc_diag_out,sizeof oc_diag_out,hdr.used+body_keep};
    out.buf[out.used]=0;
    dg_nl(&out);
    if (truncated) oc_log_str(&out,kTrunc);

    int remounted=0, blocked=0, ok=0, sync_vfd=0;
    oc_cut("diag_before_remount");
    if (oc_block()<0) goto done;
    blocked=1;
    if (was_ro) {
        if (!oc_usb_remount(root,mnt_path,1)) { oc_cut("diag_remount_rw_fail"); goto done; }
        remounted=1;
    }
    oc_cut("diag_rw");
    {
        ok=1;
        if (write_root) {
            ok=dg_write_atomic(vfd,"open-connect-diagnostics.txt.tmp",
                               "open-connect-diagnostics.txt",out.buf,out.used);
            if (ok) sync_vfd=1;
        }
        if (ok) {
            if (lfd<0) {
                if (oc_mkdir(vfd,"open-connect-logs",0755)<0) ok=0;
                else {
                    sync_vfd=1;
                    long fd=oc_openat(vfd,"open-connect-logs",OC_DIRECTORY,0);
                    if (fd>=0) lfd=(int)fd; else ok=0;
                }
            }
            if (ok && lfd>=0) {
                char rname[24], next_s[24], seq_s[24], next_line[64];
                dg_slot_name("diag-",slot,rname);
                unsigned next_slot=(slot+1u>=OC_DIAG_RING_SLOTS)?0u:(slot+1u);
                oc_u64 next_seq=(seq<~0ULL)?(seq+1ULL):seq;
                oc_u64_dec(next_slot,next_s);
                oc_u64_dec(next_seq,seq_s);
                int rok=dg_write_atomic(lfd,"diag.tmp",rname,out.buf,out.used);
                if (rok && oc_join4(next_line,sizeof next_line,next_s," ",seq_s,"\n")) {
                    rok=dg_write_atomic(lfd,"index.txt.tmp","index.txt",
                                        next_line,oc_length(next_line));
                } else rok=0;
                if (rok && is_boot) {
                    rok=dg_write_atomic(lfd,"boot.tmp","boot.txt",out.buf,out.used);
                }
                if (rok && is_fallback_boot) {
                    (void)dg_write_atomic(lfd,"fallback-boot.tmp","fallback-boot.txt",out.buf,out.used);
                }
                if (rok && is_pinned) {
                    char mname[24];
                    dg_slot_name("manual-",slot,mname);
                    (void)dg_write_atomic(lfd,"manual.tmp",mname,out.buf,out.used);
                }
                if (rok && oc_sync(lfd)<0) rok=0;
                if (!rok) ok=0;
            }
        }
        if (sync_vfd && oc_sync(vfd)<0) ok=0;
    }
done:
    if (lfd>=0 && oc_close(lfd)<0) ok=0;
    (void)oc_close(vfd);
    if ((remounted || (was_ro && oc_vfat_mount_mode(root,mnt_path)==1)) &&
        !oc_usb_remount(root,mnt_path,0)) ok=0;
    if (dlfd>=0) (void)oc_close(dlfd);
    if (ram>=0) (void)oc_close(ram);
    if (blocked) (void)oc_unblock();
    if (ok && err_out) *err_out=0;
    return ok;
}

int oc_usb_export_diag(int root, const char *reason) {
    return oc_usb_export_diag_err(root, reason, 0);
}
