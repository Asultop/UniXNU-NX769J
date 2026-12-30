"""Exercise the metadata-only HFSX archive policy with synthetic observations."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CC = shutil.which('cc') or shutil.which('clang') or shutil.which('gcc')

FIXTURE = r'''
#include "Nx769jPersonaArchive.h"
#include <assert.h>
#include <stdio.h>

typedef struct nx_pa_node Node;
typedef struct nx_pa_view View;
typedef struct nx_pa_run Run;
typedef struct nx_pa_policy Policy;
static const Policy policy = { 1, 10, 20, 30, true, true };
static const Node missing = { .error = ENOENT };

static Node regular(uint64_t id, enum nx_pa_identity identity) {
    return (Node){ .kind=NX_PA_REGULAR, .identity=identity, .volume=1, .id=id,
                   .bytes=512, .mode=0600, .links=1 };
}

static View initial(void) {
    return (View){ .trusted_path=true, .writable_journaled_hfsx=true,
                   .directory={ .kind=NX_PA_DIRECTORY, .volume=1, .id=10, .mode=0700 },
                   .session=regular(20, NX_PA_UNKNOWN),
                   .live=regular(30, NX_PA_ORIGINAL), .saved=missing };
}

static View archived(void) {
    View v = initial();
    v.saved = v.live;
    v.live = missing;
    return v;
}

static View rebuilt(void) {
    View v = archived();
    v.live = regular(40, NX_PA_NATIVE);
    return v;
}

static void denied(Policy p, View v, int err) {
    Run r = nx_pa_begin(p, &v);
    assert(r.next == NX_PA_STOP && r.error == err);
}

static void metadata(void) {
    View v = initial();
    Policy p = policy;
    p.allow_archive = false;
    denied(p, v, EACCES);
    p = policy; p.recovery_verified = false;
    denied(p, v, EACCES);
    p = policy; p.original = p.session;
    denied(p, v, EACCES);
    denied(policy, (View){0}, EACCES);
    v.trusted_path = false;
    denied(policy, v, EACCES);
    v = initial(); v.writable_journaled_hfsx = false;
    denied(policy, v, EROFS);
    v = initial(); v.live = missing;
    denied(policy, v, ENOENT);
    v = initial(); v.directory.kind = NX_PA_REGULAR;
    denied(policy, v, EINVAL);
    v = initial(); v.session = missing;
    denied(policy, v, ENOENT);
    v = initial(); v.live.identity = NX_PA_UNKNOWN;
    denied(policy, v, EACCES);
    v = initial(); v.live.id = 40;
    denied(policy, v, EACCES);
    v = initial(); v.saved.id = 30;
    denied(policy, v, EINVAL);
    v = archived(); v.saved.identity = NX_PA_NATIVE;
    denied(policy, v, EEXIST);
    v = archived(); v.saved.id = 40;
    denied(policy, v, EEXIST);
    v = rebuilt(); v.live.identity = NX_PA_ORIGINAL;
    denied(policy, v, EACCES);
    v = rebuilt(); v.live.identity = NX_PA_UNKNOWN;
    denied(policy, v, EACCES);
    v = rebuilt(); v.live.id = v.saved.id;
    denied(policy, v, EACCES);
    v = rebuilt(); v.live.id = v.session.id;
    denied(policy, v, EINVAL);
    v = rebuilt(); v.saved.id = v.directory.id;
    denied(policy, v, EINVAL);
    v = rebuilt(); v.session.id++;
    denied(policy, v, EACCES);
    v = rebuilt(); v.directory.id++;
    denied(policy, v, EACCES);
    for (unsigned i=0; i<4; ++i) {
        v = rebuilt();
        Node *nodes[] = { &v.directory, &v.session, &v.live, &v.saved };
        Node *n = nodes[i], original = *n;
        n->error = EIO; denied(policy, v, EIO);
        *n = original; n->volume++; denied(policy, v, EXDEV);
        *n = original; n->uid = 501; denied(policy, v, EACCES);
        *n = original; n->mode |= 020; denied(policy, v, EACCES);
        *n = original; n->mode |= 002; denied(policy, v, EACCES);
        *n = original; n->kind = NX_PA_NONE; denied(policy, v, EINVAL);
        if (!i) continue;
        *n = original; n->links = 2; denied(policy, v, EINVAL);
        *n = original; n->bytes = 160; denied(policy, v, EINVAL);
        n->bytes = 65537; denied(policy, v, EINVAL);
        n->bytes = 161; assert(nx_pa_begin(policy, &v).next == NX_PA_READY);
        n->bytes = 65536; assert(nx_pa_begin(policy, &v).next == NX_PA_READY);
    }
}

static void errors(void) {
    View a = initial(), b = archived(), c = rebuilt();
    // Each bit injects a distinct failure at one I/O or observation boundary.
    for (unsigned mask=0; mask<64; ++mask) {
        Run r = nx_pa_begin(policy, &a);
        assert(r.next == NX_PA_FULL_SOURCE);
        View source = a;
        if (mask & 2) source.session.error = ENXIO;
        nx_pa_after_full(&r, mask & 1 ? ENOSPC : 0, &source);
        assert(r.check_error == (mask & 2 ? ENXIO : 0));
        if (mask & 3) {
            assert(r.next == NX_PA_STOP && r.error == (mask & 1 ? ENOSPC : ENXIO));
            continue;
        }
        assert(!r.error && r.next == NX_PA_MOVE_AND_CLOSE);
        View saved = mask & 4 ? a : b;
        if (mask & 16) saved.directory.error = EINVAL;
        nx_pa_after_close(&r, mask & 4 ? EEXIST : 0, mask & 8 ? EBADF : 0, &saved);
        assert(r.check_error == (mask & 16 ? EINVAL : 0));
        if (mask & (4 | 16)) {
            assert(r.next == NX_PA_STOP);
            assert(r.error == (mask & 4 ? EEXIST : mask & 8 ? EBADF : EINVAL));
            continue;
        }
        assert(r.next == NX_PA_FULL_DIRECTORY && r.observed == NX_PA_SAVED_ONLY);
        nx_pa_after_full(&r, mask & 32 ? EIO : 0, &saved);
        assert(r.error == (mask & 8 ? EBADF : mask & 32 ? EIO : 0));
        assert(r.next == (r.error ? NX_PA_STOP : NX_PA_WAIT_NATIVE));
    }
    // A changed observation after either FULL, or a false success on move,
    // is terminal. Never infer successful regeneration from the name alone.
    Run r = nx_pa_begin(policy, &a);
    nx_pa_after_full(&r, 0, &b);
    assert(r.error == EIO && r.next == NX_PA_STOP);
    r = nx_pa_begin(policy, &a);
    nx_pa_after_full(&r, 0, &a);
    nx_pa_after_close(&r, 0, 0, &a);
    assert(r.error == EIO && r.next == NX_PA_STOP);
    r = nx_pa_begin(policy, &b);
    nx_pa_after_full(&r, 0, &c);
    assert(r.error == EIO && r.next == NX_PA_STOP);
    r = nx_pa_begin(policy, &a);
    nx_pa_after_close(&r, 0, 0, &b);
    assert(r.error == EIO && r.next == NX_PA_STOP);
    r = nx_pa_begin(policy, &a);
    nx_pa_after_full(&r, 0, &a);
    nx_pa_after_close(&r, 0, EBADF, &b);
    assert(r.next == NX_PA_FULL_DIRECTORY && r.error == EBADF);
    nx_pa_after_full(&r, ENOSPC, NULL);
    assert(r.error == EBADF && r.check_error == EACCES && r.next == NX_PA_STOP);
    r = nx_pa_begin(policy, &b);
    assert(r.observed == NX_PA_SAVED_ONLY && r.next == NX_PA_FULL_DIRECTORY);
    nx_pa_after_full(&r, 0, &b);
    assert(!r.error && r.next == NX_PA_WAIT_NATIVE);
    nx_pa_after_full(&r, 0, &b);
    assert(r.error == EIO && r.next == NX_PA_STOP);
    r = nx_pa_begin(policy, &b);
    b.saved.error = EACCES;
    nx_pa_after_full(&r, EIO, &b);
    assert(r.error == EIO && r.check_error == EACCES && r.next == NX_PA_STOP);
    nx_pa_after_close(&r, EINVAL, EBADF, &a);
    assert(r.error == EIO && r.next == NX_PA_STOP);
}

static void restart(void) {
    // Stop at each boundary. Only the independent observation survives.
    for (unsigned cut=0; cut<=4; ++cut) {
        View disk = initial();
        Run r = nx_pa_begin(policy, &disk);
        unsigned moves = 0;
        if (cut >= 1) nx_pa_after_full(&r, 0, &disk);
        if (cut >= 2) {
            assert(r.next == NX_PA_MOVE_AND_CLOSE);
            disk = archived();
            ++moves;
        }
        if (cut >= 3) nx_pa_after_close(&r, 0, 0, &disk);
        if (cut >= 4) nx_pa_after_full(&r, 0, &disk);
        r = nx_pa_begin(policy, &disk);
        if (r.next == NX_PA_FULL_SOURCE) {
            nx_pa_after_full(&r, 0, &disk);
            assert(r.next == NX_PA_MOVE_AND_CLOSE);
            disk = archived();
            ++moves;
            nx_pa_after_close(&r, 0, 0, &disk);
        }
        assert(moves == 1 && r.next == NX_PA_FULL_DIRECTORY);
        nx_pa_after_full(&r, 0, &disk);
        assert(!r.error && r.next == NX_PA_WAIT_NATIVE);
        Policy resume = policy;
        resume.allow_archive = false;
        r = nx_pa_begin(resume, &disk);
        assert(r.next == NX_PA_FULL_DIRECTORY);
        nx_pa_after_full(&r, 0, &disk);
        assert(!r.error && r.next == NX_PA_WAIT_NATIVE);
        disk = rebuilt();
        for (unsigned i=0; i<3; ++i) {
            r = nx_pa_begin(resume, &disk);
            assert(!r.error && r.next == NX_PA_READY && r.observed == NX_PA_REBUILT);
        }
    }
}

int main(void) {
    metadata();
    errors();
    restart();
    puts("PASS synthetic metadata, 64 fault masks and 5 restart boundaries");
}
'''


class PersonaArchive(unittest.TestCase):
    @unittest.skipUnless(CC, 'Requires a host C compiler')
    def test_transitions(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / ('archive.exe' if os.name == 'nt' else 'archive')
            subprocess.run([CC, '-std=c11', '-Wall', '-Wextra', '-Werror', '-Wshadow',
                            '-I', str(ROOT / 'package/storage'), '-x', 'c', '-', '-o', str(exe)],
                           input=FIXTURE, text=True, check=True, cwd=tmp)
            subprocess.run([str(exe)], check=True, timeout=10, cwd=tmp)


if __name__ == '__main__':
    unittest.main()
