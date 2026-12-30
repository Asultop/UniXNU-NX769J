"""Compile and exercise the real NX769J persona migration include with host mocks."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
INC = ROOT / "package/storage/Nx769jPersonaMigration.inc"
CC = os.environ.get("CC") or shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")

FIXTURE = r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef struct vnode *vnode_t; typedef struct proc *proc_t; typedef uintptr_t user_addr_t;
typedef void *vfs_context_t; typedef char *caddr_t; typedef unsigned ucred_t;
struct mount { int readonly; unsigned flags; };
struct vnode { const char *name; int directory; uint64_t id, bytes; struct mount *mnt; };
struct proc { int unused; };
struct vnode_attr { uint32_t va_uid, va_mode, va_nlink; uint64_t va_fileid, va_data_size; void *va_acl; unsigned va_flags, valid; };
enum { A_UID=1, A_MODE=2, A_FILEID=4, A_ACL=8, A_FLAGS=16, A_NLINK=32, A_SIZE=64 };
#define VATTR_INIT(va) memset((va), 0, sizeof(*(va)))
#define VATTR_WANTED(va, f) ((void)(va), (void)sizeof(#f))
#define VATTR_IS(va, f, x) (VATTR_IS_SUPPORTED(va,f) && (va)->f==(x))
#define VATTR_IS_NOT(va, f, x) (VATTR_IS_SUPPORTED(va,f) && (va)->f!=(x))
#define VATTR_IS_SUPPORTED(va, f) ((va)->valid==127)
#define MNT_JOURNALED 0x100u
#define UIO_READ 0
#define UIO_SYSSPACE 0
#define IO_NOAUTH 0
#define F_FULLFSYNC 0x800
#define Z_WAITOK 0
#define NX769J_HFS_PERSONA_ARCHIVE 1
#define EAUTH EACCES
#include "Nx769jPersonaArchive.h"
typedef struct { unsigned dummy; } SHA256_CTX;
static int SHA256_Init(SHA256_CTX *c) { c->dummy=1; return 1; }
static int SHA256_Update(SHA256_CTX *c, const void *p, unsigned n) { (void)c;(void)p;(void)n; return 1; }
static int SHA256_Final(uint8_t *out, SHA256_CTX *c) { (void)c; memset(out,0x5a,32); return 1; }
#define SHA256_DIGEST_LENGTH 32
static struct mount mount_state={0,MNT_JOURNALED};
static struct vnode root_v={"/",1,1,0,&mount_state}, dir={"keybags",1,10,0,&mount_state};
static struct vnode session={"usersession.kb",0,20,512,&mount_state}, live={"persona.kb",0,30,512,&mount_state}, saved={".nx769j-persona.kb",0,30,512,&mount_state};
static int live_exists,dir_err,dir_lookup_err,bad_acl,bad_id,short_read,held;
static int disk_saved,lookup_calls,fullsync_calls,move_calls,put_calls,move_err,close_err,fullsync_err,physical_active=1,forced_lookup_error;
static struct nx_pa_policy nx_recovery={1,10,20,30,true,true};
static uint64_t nx_original_size=512,nx_session_size=512; static uint8_t nx_original_digest[32],nx_session_digest[32];
int VNOP_IOCTL(vnode_t,int,void*,int,vfs_context_t);
int nx769j_move_exclusive(proc_t,user_addr_t,vnode_t,const char*,int*);
int nx769j_hfs_physical_active(void){return physical_active;}
int nx769j_desktop_arg(const char *k,uint32_t v){return (!strcmp(k,"nx-hfs-hi")&&v==0)||(!strcmp(k,"nx-hfs-lo")&&v==1);}
struct mount *vnode_mount(vnode_t v){return v->mnt;} int vfs_isrdonly(struct mount*m){return m->readonly;} unsigned vfs_flags(struct mount*m){return m->flags;}
vfs_context_t vfs_context_current(void){return NULL;} ucred_t vfs_context_ucred(vfs_context_t c){(void)c;return 0;} proc_t vfs_context_proc(vfs_context_t c){(void)c;return NULL;}
void vnode_put(vnode_t v){assert(v && held>0);--held;put_calls++;} void kauth_acl_free(void*p){(void)p;}
void *kalloc_data(uint64_t n,int f){(void)f;return calloc(1,(size_t)n);} void kfree_data(void*p,uint64_t n){(void)n;free(p);}

int nx769j_ram_child(vnode_t p, const char *name, bool directory, vnode_t *out)
{
    ++lookup_calls;
    if (forced_lookup_error) return forced_lookup_error;
    if (directory) {
        assert(p==&root_v && !strcmp(name,"keybags"));
        *out=&dir;
    } else {
        assert(p==&dir);
        if (!strcmp(name,"usersession.kb")) *out=&session;
        else if (!strcmp(name,"persona.kb") && live_exists) *out=&live;
        else if (!strcmp(name,".nx769j-persona.kb") && disk_saved) *out=&saved;
        else return ENOENT;
    }
    ++held;
    return 0;
}

int vnode_getattr(vnode_t v, struct vnode_attr *a, vfs_context_t ctx)
{
    (void)ctx;
    a->va_mode=v->directory ? 0755 : 0644;
    a->va_fileid=v->id + (v==&session && bad_id);
    a->va_acl=bad_acl ? (void *)v : NULL;
    a->va_nlink=1;
    a->va_data_size=v->bytes;
    a->valid=A_UID|A_MODE|A_FILEID|A_ACL|A_FLAGS|A_NLINK|A_SIZE;
    return 0;
}

int vn_rdwr(int op, vnode_t v, caddr_t data, int sz, int off, int sp, int au,
            ucred_t cr, int *res, proc_t p)
{
    (void)op; (void)v; (void)off; (void)sp; (void)au; (void)cr; (void)p;
    memset(data,0x5a,(size_t)sz);
    *res=short_read;
    return 0;
}

#include "Nx769jPersonaMigration.inc"

int VNOP_IOCTL(vnode_t v, int cmd, void *data, int flags, vfs_context_t ctx)
{
    (void)data; (void)flags; (void)ctx;
    assert(cmd==F_FULLFSYNC);
    ++fullsync_calls;
    if (v==&dir) {
        assert(!live_exists && disk_saved);
        forced_lookup_error=dir_lookup_err;
        return dir_err;
    }
    assert(v==&live && live_exists && !disk_saved);
    return fullsync_err;
}

int nx769j_move_exclusive(proc_t p, user_addr_t s, vnode_t parent, const char *name, int *closed)
{
    (void)p; (void)s;
    assert(parent==&dir && !strcmp(name,"persona.kb"));
    assert(!disk_saved && live_exists && fullsync_calls==1);
    move_calls++;
    *closed=close_err;
    if (!move_err) {
        disk_saved=1;
        live_exists=0;
    }
    return move_err;
}

static void reset_state(void)
{
    assert(held==0);
    live_exists=physical_active=1;
    disk_saved=lookup_calls=fullsync_calls=move_calls=put_calls=0;
    move_err=close_err=fullsync_err=forced_lookup_error=dir_err=dir_lookup_err=0;
    bad_acl=bad_id=short_read=0;
    mount_state.readonly=0;
    mount_state.flags=MNT_JOURNALED;
    memset(nx_original_digest,0x5a,32);
    memset(nx_session_digest,0x5a,32);
}

static void expect_status(int status,int moves,int flushes)
{
    struct proc p={0};
    assert(nx769j_archive_session(&p,0x1234,&root_v)==status);
    assert(move_calls==moves && fullsync_calls==flushes && held==0);
}

int main(void)
{
    reset_state(); expect_status(0,1,2);
    assert(disk_saved && !live_exists);
    reset_state(); move_err=EIO; expect_status(EIO,1,1);
    assert(!disk_saved && live_exists);
    reset_state(); close_err=EBADF; expect_status(EBADF,1,2);
    reset_state(); fullsync_err=EIO; expect_status(EIO,0,1);
    reset_state(); dir_err=ENOSPC; expect_status(ENOSPC,1,2);
    reset_state(); dir_lookup_err=EIO; expect_status(EIO,1,2);
    reset_state(); close_err=EBADF; dir_err=ENOSPC; dir_lookup_err=EIO;
    expect_status(EBADF,1,2);
    reset_state(); disk_saved=1; live_exists=0; expect_status(0,0,1);
    reset_state(); disk_saved=1; expect_status(EEXIST,0,0);
    reset_state(); disk_saved=bad_id=1; expect_status(EAUTH,0,0);
    reset_state(); forced_lookup_error=EIO; expect_status(EIO,0,0);
    reset_state(); physical_active=0; expect_status(EROFS,0,0);
    reset_state(); bad_acl=1; expect_status(EACCES,0,0);
    reset_state(); short_read=1; expect_status(EIO,0,0);
    reset_state(); nx_original_digest[2]^=1; expect_status(EAUTH,0,0);
    reset_state(); nx_session_digest[2]^=1; expect_status(EAUTH,0,0);
    reset_state(); mount_state.flags=0; expect_status(EROFS,0,0);
    puts("PASS exclusive HFSX migration, failure ordering and recovery");
    return 0;
}
'''

class PersonaMigration(unittest.TestCase):
    @unittest.skipUnless(CC, "Requires a host C compiler")
    def test_real_include_and_faults(self):
        with tempfile.TemporaryDirectory() as td:
            tmp=Path(td)
            (tmp/"Nx769jPersonaMigration.inc").write_text(INC.read_text(encoding="utf-8"),encoding="utf-8")
            (tmp/"Nx769jPersonaRecovery.h").write_text("#pragma once\nextern struct nx_pa_policy nx_recovery;\nextern uint64_t nx_original_size, nx_session_size;\nextern uint8_t nx_original_digest[32], nx_session_digest[32];\n",encoding="utf-8")
            src=tmp/"migration.c"; exe=tmp/("migration.exe" if os.name=="nt" else "migration")
            src.write_text(FIXTURE,encoding="utf-8")
            subprocess.run([CC,"-std=c11","-Wall","-Wextra","-Werror","-Wshadow","-I",str(tmp),"-I",str(ROOT/"package/storage"),str(src),"-o",str(exe)],check=True)
            subprocess.run([str(exe)],check=True,timeout=10)

if __name__ == "__main__": unittest.main()
