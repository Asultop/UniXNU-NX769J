// SPDX-License-Identifier: BSD-2-Clause-Patent
// Optional 24A446 Resident diagnostics. Keep no path, descriptor, syscall
// argument or user pointer. Each slot is try-only, including on exit.
struct nx_poster_io_row {
    unsigned busy, serial;
    uint64_t task_id, tid, ticks;
    int version, error;
    unsigned code;
};
enum { NX_POST_ROWS = 128, NX_POST_PRINT = 12 };
static struct nx_poster_io_row nx_poster_io[NX_POST_ROWS];
static unsigned nx_poster_seq;

static void
nx_poster_io_note(proc_t p, unsigned code, int error)
{
    if (!p || error < 0 || p->p_name[0] != 'S') return;
    switch (code) {
    case SYS_mkdir: case SYS_mkdirat: case SYS_mkdir_extended:
    case SYS_rmdir: case SYS_rename: case SYS_renameat: case SYS_renameatx_np:
    case SYS_setattrlist: case SYS_setattrlistat: case SYS_fsetattrlist:
    case SYS_chmod: case SYS_fchmod: case SYS_fchmodat:
    case SYS_setxattr: case SYS_fsetxattr:
        break;
    case SYS_access: case SYS_faccessat: case SYS_getattrlist: case SYS_fgetattrlist:
    case SYS_stat: case SYS_lstat: case SYS_stat64: case SYS_lstat64:
    case SYS_fstatat: case SYS_fstatat64: case SYS_getxattr: case SYS_fgetxattr:
    case SYS_open: case SYS_openat: case SYS_open_nocancel: case SYS_openat_nocancel:
    case SYS_open_dprotected_np: case SYS_openat_dprotected_np:
    case SYS_fcntl: case SYS_fcntl_nocancel:
        if (!error) return;
        break;
    default:
        return;
    }
    if (strcmp(p->p_name, "SpringBoard")) return;
    const unsigned sn = __atomic_fetch_add(&nx_poster_seq, 1u, __ATOMIC_RELAXED);
    struct nx_poster_io_row *r = &nx_poster_io[sn % NX_POST_ROWS];
    if (__atomic_exchange_n(&r->busy, 1u, __ATOMIC_ACQUIRE)) return;
    r->serial = sn;
    r->task_id = proc_uniqueid(p);
    r->version = proc_pidversion(p);
    r->tid = thread_tid(current_thread());
    r->ticks = mach_absolute_time();
    r->code = code;
    r->error = error;
    __atomic_store_n(&r->busy, 0u, __ATOMIC_RELEASE);
}

void nx769j_poster_io_exit(proc_t);
void
nx769j_poster_io_exit(proc_t p)
{
    const uint64_t task_id = proc_uniqueid(p), tid = thread_tid(current_thread());
    const int version = proc_pidversion(p);
    if (!task_id || !tid || strcmp(p->p_name, "SpringBoard")) return;
    const unsigned end = __atomic_load_n(&nx_poster_seq, __ATOMIC_RELAXED);
    const uint64_t now = mach_absolute_time();
    unsigned printed = 0, gaps = 0;
    for (unsigned i = 0; i < NX_POST_ROWS && printed < NX_POST_PRINT; ++i) {
        const unsigned sn = end - 1u - i;
        struct nx_poster_io_row *r = &nx_poster_io[sn % NX_POST_ROWS];
        if (__atomic_exchange_n(&r->busy, 1u, __ATOMIC_ACQUIRE)) {
            ++gaps;
            continue;
        }
        const bool valid = r->serial == sn && r->ticks && r->ticks <= now;
        const bool same = valid && r->task_id == task_id && r->version == version && r->tid == tid;
        const unsigned code = r->code;
        const int error = r->error;
        const uint64_t ticks = r->ticks;
        if (!valid && r->ticks) ++gaps;
        __atomic_store_n(&r->busy, 0u, __ATOMIC_RELEASE);
        if (!same) continue;
        printf("NX769J POSTIO pid=%d gen=%d n=%u sc=%u errno=%d ticks=%llu\n",
            proc_getpid(p), version, printed++, code, error, (unsigned long long)ticks);
    }
    printf("NX769J POSTIO end pid=%d gen=%d rows=%u gaps=%u ticks=%llu\n",
        proc_getpid(p), version, printed, gaps, (unsigned long long)now);
}
