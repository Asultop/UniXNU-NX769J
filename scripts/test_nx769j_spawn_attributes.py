"""Exercise the 24A446 scalar converter without an SDK or a running phone."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


PATCH = Path(__file__).resolve().parents[1] / 'patches/xnu-12377/nx769j-spawn-attributes.patch'
COMPILER = shutil.which('cc') or shutil.which('clang') or shutil.which('gcc')


class SpawnAttributesTest(unittest.TestCase):
    @unittest.skipUnless(COMPILER, 'requires a host C compiler')
    def test_scalar_copy(self):
        # Compile the actual helper, not a Python reimplementation. Use distinct
        # sentinels in the old and new workloop slots and poison the extensions.
        hunk = PATCH.read_text().split('@@ -')[1]
        helper = '\n'.join(line[1:] for line in hunk.splitlines() if line.startswith('+'))
        self.assertIn('nx_spawn_copyin_26(', helper)
        source = '''
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <errno.h>
typedef const void *user_addr_t;
struct _posix_spawnattr {
    uint8_t prefix[0xaa];
    uint16_t psa_sec_flags;
    uint32_t psa_crash_count, psa_throttle_timeout;
    uint32_t psa_kqworkloop_soft_limit, psa_kqworkloop_hard_limit;
    uint32_t psa_conclave_mem_limit;
    uint64_t psa_ports;
};
static int copyin(user_addr_t src, void *dst, size_t size) {
    assert(size == 0xc8);
    if (!src) return EFAULT;
    memcpy(dst, src, size);
    return 0;
}
''' + helper + '''
int main(void) {
    uint8_t raw[0x100] = {0};
    struct _posix_spawnattr attr = {.psa_ports = 99};
    raw[0xa8] = 3;
    raw[0xac] = 7;
    raw[0xad] = 1;
    raw[0xb0] = 9;
    raw[0xb4] = 6;
    raw[0xb8] = 11;
    raw[0xbc] = 40;
    raw[0xc0] = 80;
    raw[0xc4] = 21;
    memset(raw + 0xc8, 0xff, 0x38);
    assert(nx_spawn_copyin_26(raw, &attr) == 0);
    assert(attr.prefix[0xa8] == 3 && attr.psa_sec_flags == 0x107);
    assert(attr.psa_crash_count == 6 && attr.psa_throttle_timeout == 11);
    assert(attr.psa_kqworkloop_soft_limit == 40 && attr.psa_kqworkloop_hard_limit == 80);
    assert(attr.psa_conclave_mem_limit == 21 && attr.psa_ports == 99);
    raw[0xae] = 1;
    assert(nx_spawn_copyin_26(raw, &attr) == EINVAL);
    assert(nx_spawn_copyin_26(NULL, &attr) == EFAULT);
    return 0;
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'check.exe'
            subprocess.run([COMPILER, '-std=c11', '-Wall', '-Werror', '-x', 'c', '-', '-o', out],
                           input=source, text=True, check=True)
            subprocess.run([out], check=True)


if __name__ == '__main__':
    unittest.main()
