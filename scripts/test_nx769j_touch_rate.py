"""Run the 24A446 Goodix event and delivery path with a deterministic Mach clock."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = r'''
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
using kern_return_t = int;
using wait_result_t = int;
using thread_t = void *;
using thread_continue_t = void (*)(void *, wait_result_t);
constexpr int KERN_SUCCESS = 0;
static uint64_t ticks;
static uint64_t mach_absolute_time() { return ticks; }
static void absolutetime_to_nanoseconds(uint64_t t, uint64_t *ns) { *ns = t * 125 / 3; }
static bool PE_parse_boot_argn(const char *, void *, unsigned) { return false; }
static void IOSleep(unsigned) {}
static thread_t current_thread() { return nullptr; }
static kern_return_t thread_terminate(thread_t) { return KERN_SUCCESS; }
#include "GoodixTouch.cpp"
using namespace nx769j_touch;
static bool accept = true;
static unsigned reports;
extern "C" int kernel_thread_start(thread_continue_t, void *, thread_t *) { return -1; }
extern "C" void thread_deallocate(thread_t) {}
extern "C" uint32_t nx769j_gop_copy_number() { return 0; }
extern "C" void nx769j_opp_touch(uint64_t) { ticks += 2400; }
extern "C" int nx769j_hid_touch(const uint8_t *p, unsigned n) {
    assert(n == 62 && p[0] == 3 && p[61] >= 1);
    ++reports;
    ticks += 72;
    return accept;
}
static uint8_t packet[26];
namespace nx769j_touch {
void spi_read(uint32_t, uint8_t *dst, size_t n) { assert(n == sizeof(packet)); memcpy(dst, packet, n); ticks += 120; }
void spi_write(uint32_t, const uint8_t *, size_t) {}
bool bus_init() { return false; }
bool avdd_on() { return false; }
void chip_reset_pulse() {}
void chip_power(bool) {}
bool irq_pending() { return true; }
int irq_level() { return 0; }
uint16_t le16(const uint8_t *) { return 0; }
uint32_t le32(const uint8_t *) { return 0; }
}

int main() {
    ContactTracker contacts;
    auto event = [&](uint64_t us, int x, bool broken = false) {
        ticks = us * 24;
        rate.poll(ticks);
        memset(packet, 0, sizeof(packet));
        packet[0] = 0x80;
        packet[2] = x >= 0;
        packet[6] = packet[0] + packet[2];
        if (x >= 0) {
            packet[10] = x;
            packet[16] = x + broken;
        }
        handle_event(contacts);
    };
    assert(nx769j_last_touch_abs() == 0);
    assert(!nx769j_touch_busy());
    event(1000, 10, true);
    assert(reports == 0 && rate.window.samples == 0);
    assert(!nx769j_touch_busy());
    event(2000, 10);
    assert(nx769j_last_touch_abs() == 2008 * 24);
    event(3000, 10);
    assert(nx769j_last_touch_abs() == 2008 * 24);
    accept = false;
    event(4000, 20);
    assert(nx769j_last_touch_abs() == 2008 * 24);
    accept = true;
    event(5000, 20);
    assert(nx769j_last_touch_abs() == 5008 * 24);
    accept = false;
    event(6000, -1);
    accept = true;
    delivery.retry(send_report);
    assert(nx769j_last_touch_abs() == 5008 * 24);
    event(12000, 20);
    assert(nx769j_last_touch_abs() == 12008 * 24);
    report_rate();
    assert(rate.window.samples == 0);
    event(13500, 25);
    assert(rate.window.sampleGap.count == 1 && micros(rate.window.hidGap.peak) == 1500);
    publish(contacts, ContactFrame{}, true);
    assert(nx769j_last_touch_abs() == 13508 * 24);
    event(45000, 25);
    assert(rate.window.hidGap.count == 1);
    assert(nx769j_last_touch_abs() == 45008 * 24);
    ticks = 900000 * 24;
    assert(nx769j_touch_busy()); // long press, no movement or new IRQ
    event(910000, 25);
    assert(nx769j_last_touch_abs() == 45008 * 24);
    accept = false;
    event(920000, -1);
    ticks = 1170005 * 24 - 1;
    assert(nx769j_touch_busy());
    ++ticks;
    assert(!nx769j_touch_busy());
    accept = true;
    delivery.retry(send_report);
    event(1300000, -1);
    assert(!nx769j_touch_busy()); // empty IRQ must not extend cooldown
    event(1310000, 42);
    publish(contacts, ContactFrame{}, true);
    assert(nx769j_touch_busy());
    ticks += 250000 * 24;
    assert(!nx769j_touch_busy());

    TouchRate multi{};
    ContactFrame pair{};
    pair.mask = 3;
    pair.count = 2;
    pair.points[0] = {0, 21, 100};
    pair.points[1] = {1, 42, 420};
    assert(multi.delivered(100, pair));
    auto old = pair.points[0];
    pair.points[0] = pair.points[1];
    pair.points[1] = old;
    assert(!multi.delivered(110, pair));
    pair.count = 1;
    pair.mask = 2;
    assert(!multi.delivered(120, pair));
    pair.points[0].y += 10;
    assert(multi.delivered(130, pair));
    pair.count = 2;
    pair.mask = 3;
    assert(multi.delivered(140, pair));
    multi.sample(150, 2); // ID 0 lifted, accepted by a later retry
    multi.sample(160, 3); // reused at unchanged coordinates
    assert(multi.delivered(170, pair));
}
'''


class TouchRateTest(unittest.TestCase):
    def test_goodix_sensor_to_hid(self):
        compiler = shutil.which("clang++") or shutil.which("g++") or shutil.which("c++")
        self.assertIsNotNone(compiler)
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            for name in ("IOKit/IOLib.h", "pexpert/pexpert.h", "mach/mach_time.h"):
                path = work / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            source, exe = work / "rate.cpp", work / "test.exe"
            source.write_text(FIXTURE, encoding="utf-8")
            subprocess.run([compiler, "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror",
                            "-DNX769J_HID_27=1", "-I", str(work), "-I", str(ROOT / "package/touch"),
                            str(source), "-o", str(exe)], check=True)
            output = subprocess.check_output([str(exe)], text=True)
        self.assertIn("NX769J TOUCH rate polls=7 samples=5 accepted=4 updates=3 "
                      "poll_gap_us=6/1833/6000 sample_gap_us=3/1000/1000 hid_gap_us=2/1500/2000", output)
        self.assertIn("NX769J TOUCH latency poll_sample_us=5/5/5 sample_hid_us=4/3/3 poll_hid_us=4/8/8", output)


if __name__ == "__main__":
    unittest.main()
