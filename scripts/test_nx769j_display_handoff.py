#!/usr/bin/env python3
"""Exercise the patched XNU video console with a queued writer."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


PATCH = Path(__file__).resolve().parents[1] / 'patches/xnu/nx769j-console-mute.patch'
FIXTURE = r'''
#include <assert.h>
#include <stdbool.h>

#define __unused __attribute__((unused))
#define VCPUTC_LOCK_LOCK() lock_console()
#define VCPUTC_LOCK_UNLOCK() unlock_console()
#define SCHED_HYGIENE_DEBUG 0

static int kernel_debugger_entry_count;
static bool gc_initialized, gc_enabled = true, locked, handoff_before_lock;
static bool progress;
static int posts, progress_posts;
static unsigned gc_x, gc_y;

void nx769j_console_handoff(void);

static void lock_console(void)
{
    assert(gc_initialized && !locked);
    if (handoff_before_lock) {
        handoff_before_lock = false;
        nx769j_console_handoff();
    }
    locked = true;
}

static void unlock_console(void) { assert(locked); locked = false; }
static void gc_hide_cursor(unsigned x, unsigned y) { (void)x; (void)y; }
static void gc_show_cursor(unsigned x, unsigned y) { (void)x; (void)y; }
static void gc_putchar(char c) { (void)c; assert(locked); ++posts; }
static bool boot_progress_active(void) { return progress; }
static void boot_progress_putc(char c) { (void)c; ++progress_posts; }
'''

CHECK = r'''
int main(void)
{
    nx769j_console_handoff(); /* Do not take an uninitialized lock. */
    assert(houji_console_muted);
    houji_console_muted = 0;
    gc_initialized = true;
    vcputc_options('a', false);
    assert(posts == 1);

    handoff_before_lock = true;
    vcputc_options('b', false); /* Passed the fast check before the handoff. */
    assert(houji_console_muted && !locked && posts == 1);
    vcputc_options('c', false);
    assert(posts == 1);
    progress = true;
    vcputc_options('d', false);
    assert(progress_posts == 0);

    progress = false;
    kernel_debugger_entry_count = 1;
    vcputc_options('!', true);
    assert(posts == 2);
    return 0;
}
'''


class ConsoleHandoff(unittest.TestCase):
    @unittest.skipUnless(shutil.which('cc') or shutil.which('gcc'), 'C compiler required')
    def test_queued_write_and_panic(self):
        applied = '\n'.join(line[1:] for line in PATCH.read_text(encoding='utf-8').splitlines()
                            if line.startswith((' ', '+')) and not line.startswith('+++'))
        body = re.search(r'^int houji_console_muted = 0;\n.*?^void\nvcputc_options\(.*?^}',
                         applied, re.M | re.S)
        self.assertIsNotNone(body, 'patch must carry the complete console handoff and write path')
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'handoff.c'
            binary = Path(tmp) / 'handoff.exe'
            source.write_text(FIXTURE + body[0] + '\n' + CHECK, encoding='ascii')
            subprocess.run([shutil.which('cc') or shutil.which('gcc'), '-std=c11', '-Wall',
                            '-Wextra', '-Werror', str(source), '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
