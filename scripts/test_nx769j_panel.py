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
    def test_framebuffer_selector_logging(self):
        source = r'''
#include "Nx769jSelectorLog.h"
#include <atomic>
#include <cassert>
#include <thread>
int main() {
    Nx769jSelectorLog log{};
    std::atomic<unsigned> count{0};
    std::thread workers[7];
    for (auto &worker : workers) worker = std::thread([&]() {
        for (unsigned i=0; i<10000; ++i)
            if (log.first(82, false)) ++count;
    });
    for (auto &worker : workers) worker.join();
    assert(count == 1 && log.first(82, true) && !log.first(82, true));
    for (unsigned i=0; i<128; ++i) {
        if (i != 82) assert(log.first(i, false));
        assert(!log.first(i, false));
    }
    assert(log.first(UINT32_MAX, false) && !log.first(128, false));
    assert(log.first(128, true) && !log.first(UINT32_MAX, true));
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            program = Path(tmp) / 'selectors.exe'
            subprocess.run([CXX, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-pthread',
                            '-I', str(ROOT / 'package/display'), '-x', 'c++', '-', '-o',
                            str(program)], input=source, text=True, check=True)
            subprocess.run([str(program)], check=True)

    @unittest.skipUnless(CXX, 'C++ compiler required')
    def test_resident_portrait_log_and_milestones(self):
        source = r'''
#define NX_RESIDENT_FULLSCREEN 1
#include "Nx769jBootLog.h"
#include <cassert>
#include <cstring>
int main() {
    nx_boot_log log{};
    unsigned char font[4096];
    memset(font, 255, sizeof(font));
    uint32_t row[NX_BOOT_WIDTH + 2] = {};
    for (unsigned stage = 1; stage <= 20; ++stage) {
        for (unsigned fault = 0; fault <= 1; ++fault) {
            nx_boot_row(row+1, font, &log, 2403, "boot", stage, fault);
            for (unsigned i = 0; i < 20; ++i) {
                unsigned base = 52 + 51*i;
                unsigned color = i < 5 ? 0xff439bfau : i < 10 ? 0xff8477fdu :
                                 i < 15 ? 0xff20c0c8u : 0xff45d89eu;
                if (i + 1 == stage) color = fault ? 0xffff514du : 0xffffbd45u;
                if (i >= stage) color = 0xff243344u;
                assert(row[base-1] == NX_BOOT_BG && row[base+45] == NX_BOOT_BG);
                for (unsigned x = 0; x < 45; ++x) assert(row[base+x] == color);
            }
        }
    }
    nx_boot_row(row+1, font, &log, NX_LOG_Y, "boot", 1, 0);
    for (unsigned x = 1; x <= NX_BOOT_WIDTH; ++x) assert(row[x] == NX_BOOT_BG);
    for (unsigned n = 0; n < 73; n++)
        nx_boot_line(&log, n % 2 ? "even" : "odd");
    for (unsigned y = 0; y < NX_BOOT_HEIGHT; y++) {
        memset(row, 0, sizeof(row));
        nx_boot_row(row+1, font, &log, y, "boot", 16, 0);
        assert(!row[0] && !row[NX_BOOT_WIDTH+1]);
        for (unsigned x = 1; x <= NX_BOOT_WIDTH; x++) assert(row[x] != 0);
        if (y == NX_LOG_Y) assert(row[1+NX_LOG_X] == 0xffb7c9d8u);
        if (y == 2360) {
            assert(row[52] == 0xff439bfau);
            assert(row[52+51*15] == 0xffffbd45u);
            assert(row[52+51*16] == 0xff243344u);
        }
    }
    nx_boot_row(row+1, font, &log, 2370, "boot", 20, 1);
    assert(row[52+51*19] == 0xffff514du);
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            program = Path(tmp) / 'portrait.exe'
            subprocess.run([CXX, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I',
                            str(ROOT / 'package/usb'), '-x', 'c++', '-', '-o', str(program)],
                           input=source, text=True, check=True)
            subprocess.run([str(program)], check=True)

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
