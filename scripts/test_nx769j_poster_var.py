"""Compile the actual Resident syscall diagnostics against synthetic syscall results."""
from collections import Counter
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


PATCH = Path(__file__).resolve().parents[1] / "patches/xnu-12377/nx769j-resident-var-trace.patch"
CC = shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")
LOG = re.compile(r"NX769J VAR proc=(PosterBoard|lsd|mcm|system) pid=(\d+) sc=(\d+) op=([0-9a-f]+) errno=(\d+)")


def body():
    text = PATCH.read_text(encoding="utf-8")
    section = text.split("(*(callp->sy_call))", 1)[1].split("AUDIT_SYSCALL_EXIT", 1)[0]
    return "\n".join(line[1:] for line in section.splitlines() if line.startswith("+"))


SHIM = r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#ifdef THREADS
#include <pthread.h>
#endif
enum {
    SYS_chmod=15, SYS_chown=16, SYS_fcntl=92, SYS_rename=128, SYS_fchown=123,
    SYS_fchmod=124, SYS_mkdir=136, SYS_setattrlist=221, SYS_fsetattrlist=229,
    SYS_setxattr=236, SYS_fsetxattr=237, SYS_chmod_extended=282, SYS_fchmod_extended=283,
    SYS_mkdir_extended=292, SYS_lchown=364, SYS_fcntl_nocancel=406,
    SYS_fchmodat=467, SYS_fchownat=468, SYS_renameat=465, SYS_mkdirat=475,
    SYS_renameatx_np=488, SYS_setattrlistat=524, F_GETPROTECTIONCLASS=63, F_SETPROTECTIONCLASS=64
};
struct task { const char *p_name; };
struct args { uint64_t uu_arg[5]; };
static void trace(const char *name, int pid, unsigned code, unsigned selector, int error) {
    struct task value = {name}, *proc = name ? &value : NULL;
    struct args input = {{UINT64_MAX, selector, UINT64_MAX, UINT64_MAX, UINT64_MAX}};
    struct args *uthread = &input;
    (void)pid; (void)proc; (void)code; (void)uthread; (void)error;
'''


CASES = r'''
}
#define EVENT(sc, op, err) trace("PosterBoard", 184, sc, op, err)
static void *fill(void *unused) {
    for (int i=0; i<90; ++i) {
        EVENT(SYS_mkdir, 99, 0);
        EVENT(SYS_mkdirat, 99, EEXIST);
        EVENT(SYS_mkdir_extended, 99, EACCES);
        EVENT(SYS_chmod, 99, 0);
        EVENT(SYS_setattrlist, 99, ENOENT);
        EVENT(SYS_fcntl, F_SETPROTECTIONCLASS, EACCES);
        EVENT(5, 99, ENOENT);
        EVENT(5, 99, EACCES);
    }
    return unused;
}
int main(int argc, char **argv) {
    if (argc > 1 && !strcmp(argv[1], "limits")) {
#ifdef THREADS
        pthread_t workers[8];
        for (int i=0; i<8; ++i) assert(!pthread_create(&workers[i], NULL, fill, NULL));
        for (int i=0; i<8; ++i) assert(!pthread_join(workers[i], NULL));
#else
        fill(NULL);
#endif
        const char *names[] = {"lsd", "containermanagerd", "containermanagerd_system"};
        for (int p=0; p<3; ++p) for (int i=0; i<90; ++i) {
            trace(names[p], 100+p, SYS_mkdir, 99, 0);
            trace(names[p], 100+p, 5, 99, ENOENT);
            trace(names[p], 100+p, SYS_fcntl, 64, EACCES);
        }
        return 0;
    }
    trace(NULL, 3, SYS_mkdir, 1, EACCES);
    trace("PosterBoardHelper", 4, SYS_mkdir, 1, EACCES);
    trace("Poster", 5, SYS_setattrlist, 1, EACCES);
    trace("SpringBoard", 6, SYS_fcntl, 64, EACCES);
    EVENT(5, 63, 0);
    EVENT(5, 63, -2);
    EVENT(SYS_mkdir, 99, -1);
    EVENT(SYS_fcntl, 8, 0);
    EVENT(SYS_mkdir, 99, 0);
    EVENT(SYS_mkdirat, 99, EACCES);
    EVENT(SYS_setattrlist, 99, 0);
    EVENT(SYS_fsetattrlist, 99, 0);
    EVENT(SYS_setattrlistat, 99, 0);
    EVENT(SYS_fcntl, F_GETPROTECTIONCLASS, 0);
    EVENT(SYS_fcntl_nocancel, F_SETPROTECTIONCLASS, EACCES);
    EVENT(SYS_fcntl, 8, ENOENT);
    EVENT(5, 99, ENOENT);
    trace("PosterBoard", 305, SYS_chmod, 99, EACCES);
    return 0;
}
'''


class PosterTrace(unittest.TestCase):
    def test_numeric_only(self):
        poster = body().split("/* PosterBoard", 1)[1]
        self.assertEqual(re.findall(r"uu_arg\[(\d+)\]", poster), ["1"])
        self.assertNotRegex(poster, r"copyin|copyinstr|%[sp]|uu_rval|vnode_|user_addr_t")
        self.assertEqual(poster.count("printf("), 1)

    @unittest.skipUnless(CC, "Requires a C compiler")
    def test_real_trace_and_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "poster.exe"

            def compile_trace(*flags):
                subprocess.run([CC, "-std=c11", "-Wall", "-Wextra", "-Werror", *flags,
                                "-x", "c", "-", "-o", str(exe)], cwd=tmp,
                               input=SHIM + body() + "\n" + CASES, text=True, check=True)

            def results(*args):
                raw = subprocess.check_output([str(exe), *args], cwd=tmp, text=True, timeout=10)
                result = []
                for line in raw.splitlines():
                    match = LOG.fullmatch(line)
                    self.assertIsNotNone(match, line)
                    name, pid, code, op, error = match.groups()
                    result.append((name, int(pid), int(code), int(op, 16), int(error)))
                return result

            compile_trace()
            self.assertEqual(results(), [])
            flags = ["-DNX769J_RESIDENT_IO=1"]
            if Path("/usr/include/pthread.h").is_file():
                flags += ["-pthread", "-DTHREADS"]
            compile_trace(*flags)
            self.assertEqual(results(), [
                ("PosterBoard", 184, 136, 0, 0), ("PosterBoard", 184, 475, 0, 13),
                ("PosterBoard", 184, 221, 0, 0), ("PosterBoard", 184, 229, 0, 0),
                ("PosterBoard", 184, 524, 0, 0), ("PosterBoard", 184, 92, 63, 0),
                ("PosterBoard", 184, 406, 64, 13), ("PosterBoard", 184, 92, 8, 2),
                ("PosterBoard", 184, 5, 0, 2), ("PosterBoard", 305, 15, 0, 13)])
            expected = Counter()
            for code, op, err in [(136, 0, 0), (475, 0, 17), (292, 0, 13), (15, 0, 0),
                                  (221, 0, 2), (92, 64, 13), (5, 0, 2), (5, 0, 13)]:
                expected["PosterBoard", 184, code, op, err] = 24
            for pid, name in enumerate(("lsd", "mcm", "system"), start=100):
                for code, op, err in [(136, 0, 0), (5, 0, 2), (92, 64, 13)]:
                    expected[name, pid, code, op, err] = 72
            self.assertEqual(Counter(results("limits")), expected)


if __name__ == "__main__":
    unittest.main()
