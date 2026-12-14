#!/usr/bin/env python3
"""Replay the D94AP panel parser and pixel writes without XNU or a phone."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CXX = next((p for name in ('c++', 'g++', 'clang++') if (p := shutil.which(name))), None)

FIXTURE = r'''
#include "Nx769jBootLog.h"
#include <cassert>
#include <cstring>
#include <cstdio>

int main() {
    nx_boot_log log{};
    auto feed = [&](const char *s) { while (*s) nx_log_byte(&log, *s++); };
    feed("UFS RO\r\nUFS RO\n\nNX76");
    feed("9J FB 1 2 3 4 deadbeef\n");
    assert(log.serial == 1 && !strcmp(log.lines[0], "UFS RO"));
    log.skip = 1;
    feed("partial\nnew\tmessage\n");
    assert(log.serial == 2 && !strcmp(log.lines[1], "new message"));
    for (int i = 0; i < 1024; ++i) nx_log_byte(&log, 'A');
    feed("\n");
    assert(strlen(log.lines[2]) == NX_LOG_COLUMNS);
    for (unsigned i = 0; i < NX_LOG_ROWS + 3; ++i) {
        char line[32];
        snprintf(line, sizeof(line), "copy %u\r\n", i);
        feed(line);
    }
    assert(!strcmp(log.lines[log.next], "copy 3"));
    assert(!strcmp(log.lines[(log.next + NX_LOG_ROWS - 1) % NX_LOG_ROWS], "copy 12"));
    unsigned char font[256 * 16] = {};
    font['A' * 16 + 15] = 0x41;
    uint32_t px[NX_LOG_WIDTH + 2] = {};
    nx_log_scanline(px + 1, font, "A", 31, 42);
    assert(!px[0] && !px[NX_LOG_WIDTH + 1]);
    for (unsigned i = 0; i < NX_LOG_WIDTH; i++) {
        bool set = i < 2 || i == 12 || i == 13;
        assert(px[i + 1] == (set ? 42 : 0xff05090eu));
    }
}
'''


class BootLogTests(unittest.TestCase):
    @unittest.skipUnless(CXX, 'C++ compiler required')
    def test_panel_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'panel.cpp'
            program = Path(tmp) / 'panel.exe'
            src.write_text(FIXTURE, encoding='ascii')
            subprocess.run([CXX, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I',
                            str(ROOT / 'package/usb'), str(src), '-o', str(program)], check=True)
            subprocess.run([str(program)], check=True)


if __name__ == '__main__':
    unittest.main()
