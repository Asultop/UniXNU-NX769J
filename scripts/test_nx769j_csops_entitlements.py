"""Check Resident csops against the pinned source in UNIXNU_TREE or XNU_SOURCE."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'patches/xnu-12377/nx769j-resident-csops-entitlements.patch'
PROFILE = ROOT / 'os-profiles/ios-27.0.1-24A446/profile.toml'
XNU = os.environ.get('XNU_SOURCE') or os.environ.get('UNIXNU_TREE')


class ResidentCsops(unittest.TestCase):
    def test_trace_scope(self):
        patch = PATCH.read_text()
        self.assertIn('NX769J_RESIDENT_IO && (DEVELOPMENT || DEBUG)', patch)
        self.assertIn('if (forself && ops == CS_OPS_DER_ENTITLEMENTS_BLOB)', patch)
        self.assertIn('PE_parse_boot_argn("nx769j-cdc-early"', patch)
        self.assertIn('early != 1', patch)
        self.assertEqual([line for line in patch.splitlines() if line.startswith('+\tprintf(')],
                         ['+\tprintf("NX769J CSOPS name=%s pid=%d op=16 stage=%s usize=%zu der=%zu err=%d\\n",'])

    @unittest.skipUnless(XNU and os.name == 'posix' and shutil.which('cc'),
                         'Set UNIXNU_TREE to a Git checkout and run with a POSIX C compiler')
    def test_pinned_xnu_der_path(self):
        revision = tomllib.loads(PROFILE.read_text())['os']['xnu_revision']
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'bsd/kern/kern_proc.c'
            source.parent.mkdir(parents=True)
            source.write_bytes(subprocess.check_output([
                'git', '-C', XNU, 'show', revision + ':bsd/kern/kern_proc.c']))
            subprocess.run(['git', 'apply', '-'], cwd=tmp, check=True,
                           input=PATCH.read_bytes().replace(b'\r\n', b'\n'))
            code = source.read_text()
            helpers = code[code.index('static int\ncsops_copy_token('):
                           code.index('static int\ncsops_internal(')]
            start = code.index('case CS_OPS_DER_ENTITLEMENTS_BLOB: {')
            der = code[start:code.index('case CS_OPS_VALIDATION_CATEGORY:', start)]
            program = STUBS + helpers + QUERY + der + CHECKS
            binary = Path(tmp) / 'csops'
            for trace in (0, 1):
                with self.subTest(trace=trace):
                    subprocess.run(['cc', '-std=c11', '-Werror', '-DNX769J_RESIDENT_IO=1',
                                    f'-DNX769J_CSOPS_TRACE={trace}', '-x', 'c', '-', '-o', binary],
                                   cwd=tmp, input=program, text=True, check=True)
                    lines = subprocess.check_output([binary], text=True).splitlines()
                    self.assertEqual(len(lines), 8 * trace)
                    for name in ('securityd', 'ClockPosterExtension'):
                        self.assertEqual(sum(f'name={name} ' in line for line in lines), 4 * trace)


STUBS = r'''
#include <arpa/inet.h>
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef size_t user_size_t;
typedef void *user_addr_t;
typedef struct proc { const char *name; } *proc_t;
typedef struct { uint32_t magic, length; char payload[8]; } CS_GenericBlob;
struct cs_blob { int unused; };
#define CS_VALID 1
#define CS_DEBUGGED 2
#define CS_OPS_DER_ENTITLEMENTS_BLOB 16
#define EBADEXEC 85
#define proc_lock(p) ((void)0)
#define proc_unlock(p) ((void)0)
#define proc_best_name(p) ((p)->name)
#define proc_getpid(p) 42
#define os_atomic_load(p, order) (*(p))
#define os_atomic_inc_orig(p, order) ((*(p))++)
#define PE_parse_boot_argn(key, p, size) (*(p) = early_enabled, 1)
#define proc_getcsflags(p) flags
#define csproc_get_blob(p) active
#define csblob_os_entitlements_get(b) NULL
#define kfree_data(p, n) (++freed)
static int flags = CS_VALID, early_enabled, failed, absent, xml_error, calls, freed;
static struct cs_blob blob_storage, *active = &blob_storage;
static CS_GenericBlob signed_der, converted;
static struct { int (*OSEntitlements_get_transmuted)(void *, const CS_GenericBlob **); } *amfi;
static int copyout(const void *p, void *u, size_t n) {
    if (!u) return EFAULT;
    memcpy(u, p, n);
    return 0;
}
static int csblob_get_der_entitlements(struct cs_blob *b, const CS_GenericBlob **out, size_t *len) {
    *out = absent || failed ? NULL : &signed_der;
    *len = *out ? sizeof(signed_der) : 0;
    return failed;
}
int miniamfi_copy_der_entitlements(proc_t pt, void **out, size_t *len) {
    ++calls;
    if (xml_error) return xml_error;
    *out = &converted;
    *len = sizeof(converted);
    return 0;
}
'''
QUERY = r'''
static int query(proc_t pt, void *uaddr, size_t usize) {
    const char *der_stage = "audit";
    size_t der_length = 0;
    int error = 0;
    switch (CS_OPS_DER_ENTITLEMENTS_BLOB) {
'''
CHECKS = r'''
    }
out:
#if NX769J_CSOPS_TRACE
    nx769j_trace_der(pt, der_stage, usize, der_length, error);
#endif
    return error;
}
int main(void) {
    struct proc p = { "securityd" };
    CS_GenericBlob out = {0};
    signed_der.payload[0] = 'D';
    converted.payload[0] = 'X';
    assert(query(&p, &out, 8) == ERANGE && ntohl(out.length) == sizeof(out));
    assert(query(&p, &out, sizeof(out)) == 0 && !memcmp(&out, &signed_der, sizeof(out)));
    assert(query(&p, NULL, sizeof(out)) == EFAULT);
    flags = 0;
    assert(query(&p, &out, sizeof(out)) == EINVAL);
    flags = CS_VALID;
    active = NULL;
    assert(query(&p, &out, sizeof(out)) == EBADEXEC);
    active = &blob_storage;
    failed = EBADEXEC;
    assert(query(&p, &out, sizeof(out)) == EBADEXEC && calls == 0 && freed == 0);
    failed = 0;
    absent = 1;
    xml_error = ENOMEM;
    assert(query(&p, &out, sizeof(out)) == ENOMEM && calls == 1 && freed == 0);
    xml_error = 0;
    assert(query(&p, &out, 8) == ERANGE && freed == 1);
    assert(query(&p, &out, sizeof(out)) == 0 && out.payload[0] == 'X' && freed == 2);
    absent = 0;
    early_enabled = 1;
    const char *names[] = { "other", "securityd", "ClockPosterExtension" };
    for (int i = 0; i < 3; ++i) {
        p.name = names[i];
        for (int j = 0; j < 6; ++j) assert(query(&p, &out, sizeof(out)) == 0);
    }
    return 0;
}
'''

if __name__ == '__main__':
    unittest.main()
