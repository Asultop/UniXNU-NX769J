"""Exercise the 24A446 observer grammar and HID replay with a deterministic clock."""
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
TOUCH = ROOT / "package/touch"
USB = ROOT / "package/usb"

# Share the real Goodix integration fixture, including its refusing HID device.
STUBS = runpy.run_path(str(ROOT / "scripts/test_nx769j_touch_rate.py"))["FIXTURE"].split("int main()")[0]
REPLAY = r'''
extern "C" uint64_t nx769j_swipe_poll(void) { return 0; }
void step(uint64_t us, unsigned token = 0, unsigned op = 0, bool physical = false) {
    ticks = us * 24;
    replay.tick(op ? nx_swipe_word(token, op, ticks) : 0, physical);
}
int main() {
    // An unarmed command or stale host cannot initiate a contact.
    step(10, 1, NX_SWIPE_LEFT);
    step(11, 2, NX_SWIPE_PING);
    step(60000012, 3, NX_SWIPE_LEFT);
    assert(!reports && !replay.id && !nx769j_ui_trace_active());
    uint64_t t = 70000000;
    step(t++, 4, NX_SWIPE_PING);
    for (unsigned op = NX_SWIPE_LEFT; op <= NX_SWIPE_RIGHT360; ++op) {
        auto path = SwipePath::get(op);
        unsigned token = 100 + op;
        step(t, token, op);
        assert(nx769j_ui_trace_active() == token && delivery.delivered.count == 1);
        const auto &p = delivery.delivered.points[0];
        assert(p.x == (path.x0 * 17855 + 500) / 1000 && p.y == (path.y0 * 39679 + 500) / 1000);
        step(t+2000, 800, NX_SWIPE_NC);
        assert(replay.id == token && replay.samples == 1);
        for (unsigned us = 1000; us <= path.duration(); us += 1000) step(t+us);
        assert(!replay.id && !delivery.delivered.count && !delivery.pending);
        assert(replay.x == path.x1 && replay.y == path.y1);
        assert(replay.samples == 1 + (path.duration() + 7999) / 8000);
        step(t + path.duration() + 1999999);
        assert(nx769j_ui_trace_active() == token);
        t += path.duration() + 2100000;
        step(t++);
        assert(!nx769j_ui_trace_active());
    }
    assert(delivery.presses == 12 && delivery.lifts == 12);
    // Physical input cancels the automation before submitting real ID zero.
    ContactTracker hw;
    ContactFrame finger{};
    finger.points[0] = {0, 322, 440};
    finger.count = finger.mask = 1;
    step(t, 201, NX_SWIPE_NC);
    step(t += 30000);
    assert(replay.samples == 2); // skip missed 8 and 16 ms slots
    publish(hw, finger);
    assert(!replay.id && !nx769j_ui_trace_active() && delivery.lifts == 13);
    assert(delivery.delivered.count == 1 && delivery.delivered.points[0].x == 322);
    step(t += 1000, 202, NX_SWIPE_PING, hw.touching());
    publish(hw, ContactFrame{});
    step(t += 1000, 203, NX_SWIPE_CLOSE);
    assert(!replay.id && !delivery.delivered.count);
    // Refused press, move and lift. A failed lift must use the usual retry
    // path and block another replay while outstanding.
    step(t += 1000, 204, NX_SWIPE_PING);
    accept = false;
    step(t += 1000, 205, NX_SWIPE_UP);
    assert(!replay.id && !delivery.pending && !delivery.delivered.count);
    accept = true;
    step(t += 1000, 206, NX_SWIPE_PING);
    step(t += 1000, 207, NX_SWIPE_UP);
    accept = false;
    step(t += 9000);
    assert(!replay.id && !nx769j_ui_trace_active() && delivery.pending == 1);
    step(t += 1000, 208, NX_SWIPE_PING);
    accept = true;
    delivery.retry(send_report);
    assert(!delivery.pending && !delivery.delivered.count);
    // Explicit cancellation, USB disconnect and a stalled worker.
    for (unsigned n=0; n<3; ++n) {
        step(t += 1000, 209, NX_SWIPE_PING);
        step(t += 1000, 210+n, NX_SWIPE_CC);
        if (n < 2) step(t += 1000, n ? 0 : 210, NX_SWIPE_CANCEL);
        else step(t += 501000);
        assert(!replay.id && !delivery.delivered.count && !nx769j_ui_trace_active());
    }
    assert(delivery.presses == delivery.lifts);
}
'''

WIRE = r'''
#include <assert.h>
#include <string.h>
#include "Nx769jEarlyConsole.h"
#include "Nx769jSwipe.h"
#include "Nx769jEdl.h"
static struct nx_swipe_line parser;
static struct nx_edl_input edl;
static uint64_t feed(const char *s, unsigned n) {
    for (unsigned i=0; i<n-1; ++i) assert(!nx_swipe_byte(&parser, s[i], 0));
    return nx_swipe_byte(&parser, s[n-1], 0);
}
#define LINE(s) feed(s, sizeof(s) - 1)
int main(void) {
    assert(LINE("NX769J SWIPE 999999999 ping\r\n") == nx_swipe_word(999999999, NX_SWIPE_PING, 0));
    assert(!LINE("NX769J SWIPE 0 left\n"));
    assert(!LINE("NX769J SWIPE 01 left\n"));
    assert(!LINE("NX769J SWIPE 12 tap\n"));
    assert(LINE("NX769J SWIPE 999999999 right360\n") == nx_swipe_word(999999999, NX_SWIPE_RIGHT360, 0));
    assert(LINE("NX769J SWIPE 14 left360\n") == nx_swipe_word(14, NX_SWIPE_LEFT360, 0));
    assert(!LINE("NX769J SWIPE 14 left361\n"));
    assert(!LINE("NX769J SWIPE 1000000000 left\n"));
    assert(!LINE("NX769J SWIPE 123 left over\n"));
    assert(!LINE("NX769J SWIPE 123 le\0ft\n"));
    assert(!LINE("NX769J SWIPE 123 le\rft\n"));
    assert(!LINE("NX769J SWIPE 123 left\0\n"));
    assert(!LINE("junk NX769J SWIPE 123 left\n"));
    assert(!LINE("012345678901234567890123456789012NX769J SWIPE 123 left\n"));
    assert(!LINE("NX769J EDL PREPARE\n"));
    assert(!LINE("NX769J EDL GO 0123456789abcdef\n"));
    assert(!LINE("NX769J SWI"));
    assert(LINE("PE 123 left\n") == nx_swipe_word(123, NX_SWIPE_LEFT, 0));
    const char *lines = "NX769J SWIPE 1 left\nNX769J EDL PREPARE\nNX769J EDL GO 0123456789abcdef\n";
    unsigned prepares=0, goes=0, commands=0;
    while (*lines) {
        commands += !!nx_swipe_byte(&parser, *lines, 256);
        enum nx_edl_request r = nx_edl_byte(&edl, *lines++);
        if (r == NX_EDL_PREPARE) { prepares++; edl.challenge = 0x0123456789abcdefULL; }
        if (r == NX_EDL_GO) goes++;
    }
    assert(prepares == 1 && goes == 1 && commands == 1);
    uint64_t t = (1ULL << 38) - 256;
    uint64_t w = nx_swipe_word(999999999, NX_SWIPE_LEFT, t);
    assert(nx_swipe_fresh(w, t+240000, 24000000));
    assert(!nx_swipe_fresh(w, t+6400000, 24000000));
    assert(!nx_swipe_fresh(w, t-20000, 24000000));
    assert(!nx_swipe_fresh(w, t, 0));
}
'''


class GestureTests(unittest.TestCase):
    def compile_run(self, source, cxx):
        compiler = (shutil.which("clang++") or shutil.which("g++")) if cxx else (
            shutil.which("clang") or shutil.which("gcc"))
        self.assertIsNotNone(compiler)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for stub in ("IOKit/IOLib.h", "pexpert/pexpert.h", "mach/mach_time.h"):
                path = root / stub
                path.parent.mkdir(parents=True)
                path.touch()
            src = root / ("test.cpp" if cxx else "test.c")
            exe = root / "test.exe"
            src.write_text(source, encoding="utf-8")
            opts = (["-std=c++17", "-DNX769J_HID_27=1", "-DNX769J_SWIPE_FIXTURE=1"] if cxx else
                    ["-std=c11", str(USB / "Nx769jEdl.c")])
            subprocess.run([compiler, "-O2", "-Wall", "-Wextra", "-Werror", "-I", str(TOUCH),
                            "-I", str(USB), "-I", str(root), str(src), *opts, "-o", str(exe)],
                           check=True, timeout=30)
            return subprocess.check_output([str(exe)], text=True, timeout=10)

    def test_wire(self):
        self.compile_run(WIRE, False)

    def test_hid_and_trace(self):
        log = self.compile_run(STUBS + REPLAY, True)
        events = re.findall(r"NX769J SWIPE id=(\d+) event=(\w+) us=\d+ samples=(\d+)", log)
        self.assertEqual(sum(e == "end" for _, e, _ in events), 12)
        self.assertEqual(sum(e == "cancel" for _, e, _ in events), 5)
        self.assertIn(("103", "end", "52"), events)
        self.assertIn(("113", "end", "47"), events)
        self.assertIn(("114", "end", "47"), events)
        self.assertIn(("202", "busy", "0"), events)
        self.assertIn(("203", "refused", "0"), events)
        self.assertIn(("205", "refused", "0"), events)
        self.assertIn(("208", "busy", "0"), events)
        self.assertRegex(log, r"NX769J TL p id=103 phase=1 x=850 y=550 us=\d+")
        self.assertRegex(log, r"NX769J TL p id=103 phase=3 x=150 y=550 us=\d+")


if __name__ == "__main__":
    unittest.main()
