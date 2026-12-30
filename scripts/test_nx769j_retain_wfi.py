"""Compile the Resident WFI decision and count calls to the original cache hook."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


PATCH = Path(__file__).resolve().parents[1] / 'patches/xnu-12377/nx769j-resident-retain-wfi.patch'
CC = os.getenv('CC') or shutil.which('clang') or shutil.which('gcc')
PREFIX = '\tif (wfi) {\n#if !defined(APPLE_ARM64_ARCH_FAMILY)\n'
SUFFIX = '#endif\n'
CALL = '\t\tplatform_cache_idle_enter();\n'


def fragments():
    """Compile the same declarations and WFI block that the XNU patch installs."""
    text = PATCH.read_text(encoding='utf-8')
    if text.count('--- a/') != 1 or text.count('\n@@ ') != 2 or (
            '--- a/osfmk/arm64/cpu.c\n+++ b/osfmk/arm64/cpu.c\n@@ ' not in text):
        raise ValueError('Expected a mask and a cpu_idle decision')
    _, declarations, body = text.split('\n@@ ')
    if '\n-' in declarations:
        raise ValueError('Unexpected change outside cpu_idle')
    mask = ''.join(s[1:] for s in declarations.splitlines(keepends=True) if s.startswith('+'))
    hunk = body.split('@@ cpu_idle(void)\n', 1)[1].splitlines(keepends=True)
    before = ''.join(s[1:] for s in hunk if s.startswith((' ', '-')))
    after = ''.join(s[1:] for s in hunk if s.startswith((' ', '+')))
    if before != PREFIX + CALL + SUFFIX or not after.startswith(PREFIX) or not after.endswith(SUFFIX):
        raise ValueError('Cache decision escaped the generic WFI path')
    return mask, after


STUB = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#define os_atomic_load(p, order) (*(p))
#define __atomic_store_n(p, v, m) (++stores, __atomic_store_n(p, v, m))
enum { InitState = 0x2000, StartedState = 0x1000, SleepState = 0x0800 };
typedef void (*callback)(void);
static void marker(void) {}
static unsigned calls, stores, real_ncpus, processor_avail_count;
static callback arm64_platform_sleep_hook;
static struct {
    uint16_t cpu_flags, cpu_number;
    uintptr_t cpu_reset_assist;
    uint64_t cpu_idle_latency;
    callback cpu_cache_dispatch, cpu_idle_notify, idle_timer_notify;
} cpu;
#define cpu_data_ptr (&cpu)
static void platform_cache_idle_enter(void) { ++calls; }
"""

RUN = r"""
#if EXPECT_RETAIN
#define SEEN() nx769j_wfi_seen_mask()
#elif defined(NX769J_PLAIN_WFI)
#error Unexpected WFI retention
#else
#define SEEN() 0u
#endif
static unsigned run(unsigned wfi) {
    calls = 0;
"""

CASES = r"""
    }
    return calls;
}
int main(void) {
    real_ncpus = processor_avail_count = 7;
    cpu.cpu_flags = InitState | StartedState;
    assert(run(0) == 0);
    assert(run(2) == 1);
    assert(run(3) == 1);
    assert(run(0x101) == 1);
    cpu.cpu_number = 8;
    assert(run(1) == 1);
    cpu.cpu_number = 0;
    for (unsigned i = 0; i <= 1; ++i) {
        real_ncpus = i;
        assert(run(1) == 1);
        real_ncpus = 7;
        processor_avail_count = i;
        assert(run(1) == 1);
        processor_avail_count = 7;
    }
    for (unsigned i = 0; i < 8; ++i) {
        cpu.cpu_flags = i << 11;
        if (cpu.cpu_flags != (InitState | StartedState)) assert(run(1) == 1);
    }
    cpu.cpu_flags = InitState | StartedState;
    for (unsigned mask = 63; ; --mask) {
        arm64_platform_sleep_hook = (mask & 1) ? marker : NULL;
        cpu.cpu_reset_assist = mask & 2;
        cpu.cpu_idle_latency = mask & 4;
        cpu.cpu_cache_dispatch = (mask & 8) ? marker : NULL;
        cpu.cpu_idle_notify = (mask & 16) ? marker : NULL;
        cpu.idle_timer_notify = (mask & 32) ? marker : NULL;
        if (!mask) break;
        assert(run(1) == 1);
        assert(run(2) == 1);
    }
    assert(SEEN() == 0 && stores == 0);
    for (unsigned core = 0; core < 8; ++core) {
        cpu.cpu_number = core;
        for (unsigned repeat = 0; repeat < 3; ++repeat) {
            assert(run(1) == !EXPECT_RETAIN);
            assert(SEEN() == (EXPECT_RETAIN ? (2u << core) - 1u : 0u));
            assert(stores == (EXPECT_RETAIN ? core + 1 : 0));
        }
    }
    real_ncpus = processor_avail_count = 2;
    assert(run(1) == !EXPECT_RETAIN);
    assert(stores == 8 * EXPECT_RETAIN);
    return 0;
}
"""


class RetainWfi(unittest.TestCase):
    def test_patch_scope(self):
        mask, decision = fragments()
        self.assertIn('unsigned nx769j_wfi_seen_mask(void);', mask)
        self.assertEqual(decision.count('platform_cache_idle_enter();'), 2)

    @unittest.skipUnless(CC, 'A C compiler is required')
    def test_cache_path(self):
        mask, decision = fragments()
        source = STUB + mask + RUN + decision + CASES
        with tempfile.TemporaryDirectory() as temp:
            src = Path(temp) / 'idle.c'
            exe = Path(temp) / ('idle.exe' if os.name == 'nt' else 'idle')
            src.write_text(source, encoding='utf-8')
            for resident, enabled, retention, expect in (
                    (None, None, 0, 0), (None, 1, 0, 0), (0, 1, 0, 0),
                    (1, None, 0, 0), (1, 0, 0, 0), (1, 2, 0, 0),
                    (1, 1, 1, 0), (1, 1, 0, 1)):
                with self.subTest(resident=resident, enabled=enabled, retention=retention):
                    flags = [f'-DHAS_RETENTION_STATE={retention}', f'-DEXPECT_RETAIN={expect}']
                    if resident is not None:
                        flags.append(f'-DNX769J_RESIDENT_IO={resident}')
                    if enabled is not None:
                        flags.append(f'-DNX769J_RETAIN_WFI={enabled}')
                    subprocess.run([CC, '-std=c11', '-Wall', '-Wextra', '-Werror', '-O2',
                                    *flags, str(src), '-o', str(exe)], check=True)
                    subprocess.run([str(exe)], check=True)


if __name__ == '__main__':
    unittest.main()
