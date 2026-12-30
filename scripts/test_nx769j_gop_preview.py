"""D94AP post-copy preview transport and integrity tests."""
import contextlib
import io
from pathlib import Path
import runpy
import shutil
import subprocess
import struct
import tempfile
import unittest
import zlib

from nx769j_cdc_boot import BOOT_LEASE, ObserverText
from nx769j_gop_live import Stream
from nx769j_gop_preview import HEIGHT, WIDTH, V2_HEIGHT, V2_WIDTH, V3_HEIGHT, V3_WIDTH, captures, previews, rgb888


def line(seq=1, copy=4, y=0, color=0xf800):
    raw = struct.pack('<H', color) * WIDTH
    crc = zlib.crc32(struct.pack('<III', seq, copy, y) + raw)
    return f'\nNX769J FB {seq} {copy} {y} {crc:08x} {raw.hex()}\n'.encode()


def timed(seq=1, copy=9, us=5_000_000_002, y=0, repeat=V2_HEIGHT, encoded=None):
    if encoded is None:
        encoded = struct.pack('<HH', V2_WIDTH, 0xf800)
    crc = zlib.crc32(struct.pack('<IIQII', seq, copy, us, y, repeat) + encoded)
    return f'\nNX769J FB V2 {seq} {copy} {us} {y} {repeat} {crc:08x} {encoded.hex()}\n'.encode()


class PreviewTests(unittest.TestCase):
    def test_native_heartbeat_inside_hex_preserves_crc_and_rejects_gaps(self):
        # R249 and R250 had observer records inside long V3 pixel rows.
        payload = bytes(range(8)) * (V3_WIDTH // 4)
        header = struct.pack('<IIQIIII', 12, 4567, 616924620, 0, V3_HEIGHT, V3_WIDTH, V3_HEIGHT)
        crc = zlib.crc32(header + payload)
        prefix = f'NX769J FB V3 12 4567 616924620 0 {V3_HEIGHT} {crc:08x} '.encode()
        heartbeat = (b'\r\nNX769J WD CPU1 seen=0x0000000000000100 left_ms=0x0000000000003a41 '
                     b'fault=0x0000000000000000 peak_dC=0x0000000000000211 thermal=0x0000000000000000\r\n')
        digits = payload.hex().encode()
        for split in (465, 977):
            left = BOOT_LEASE + prefix + digits[:split]
            right = digits[split:] + b'\n'
            frame, = captures(left + heartbeat + right)
            self.assertEqual(frame.pixels, payload * V3_HEIGHT)
            with self.assertRaisesRegex(ValueError, 'Bad CRC'):
                list(captures(left + heartbeat + b'f' + right[1:]))
            for marker in (heartbeat[:-3], b'\r\nNX769J EARLY dropped=1\r\n'):
                with self.assertRaises(ValueError):
                    list(captures(left + marker + right))

    def test_cpu1_watchdog_interleaved_with_pixels(self):
        record = (b'\r\nNX769J WD CPU1 seen=0x0000000000000100 left_ms=0x0000000000003a41 '
                  b'fault=0x0000000000000000 peak_dC=0x00000000000001cb thermal=0x0000000000000000\r\n')
        row = timed()
        for cut in range(len(record)+1):
            messages = []
            parser = ObserverText(messages.append)
            before = parser.console(row[:-6] + record[:cut])
            after = parser.console(record[cut:] + row[-6:])
            self.assertEqual(before + after + parser.pending, row)
            self.assertIn(record.strip().decode(), messages)
        self.assertEqual(len(list(captures(BOOT_LEASE + row[:-6] + record + row[-6:]))), 1)

    def test_late_native_samples_keep_legacy_bounds(self):
        def packet(seq):
            encoded = struct.pack('<HH', V3_WIDTH, 0x1234)
            header = struct.pack('<IIQIIII', seq, 100 + seq, 500 + seq, 0, V3_HEIGHT, V3_WIDTH, V3_HEIGHT)
            crc = zlib.crc32(header + encoded)
            return f'NX769J FB V3 {seq} {100+seq} {500+seq} 0 {V3_HEIGHT} {crc:08x} {encoded.hex()}\n'.encode()
        raw = BOOT_LEASE + packet(6) + packet(7) + packet(12)
        self.assertEqual([f.sequence for f in captures(raw)], [6, 7, 12])
        for invalid in (packet(13), timed(seq=6), line(seq=6)):
            with self.assertRaises(ValueError):
                list(captures(BOOT_LEASE + invalid))

    def test_native_rows_bind_resolution_and_reject_mixed_versions(self):
        def packet(encoded, y, repeat):
            header = struct.pack('<IIQIIII', 1, 10, 517, y, repeat, V3_WIDTH, V3_HEIGHT)
            crc = zlib.crc32(header + encoded)
            return f'NX769J FB V3 1 10 517 {y} {repeat} {crc:08x} {encoded.hex()}\n'.encode()
        literal = bytes(range(8)) * (V3_WIDTH // 4)
        first = packet(literal, 0, 1)
        tail = packet(struct.pack('<HH', V3_WIDTH, 0xf800), 1, V3_HEIGHT - 1)
        ack = b'\r\nNX769J WD ACK a0b1c2d3\r\n'
        frame, = captures(BOOT_LEASE + first[:2758] + ack + first[2758:] + tail)
        self.assertEqual(frame.pixels, literal + b'\0\xf8' * V3_WIDTH * (V3_HEIGHT - 1))
        for bad in (timed() + tail, timed().replace(b'V2', b'V3'), first.replace(b'V3', b'V2'),
                    packet(literal, 1, V3_HEIGHT), packet(struct.pack('<HH', V2_WIDTH, 0), 0, V3_HEIGHT)):
            with self.assertRaises(ValueError):
                list(captures(BOOT_LEASE + bad))

    def test_timed_rows_grouped_runs_literals_and_ack(self):
        literal = struct.pack('<H', 0x07e0) * V2_WIDTH
        first = timed(repeat=1, encoded=literal)
        tail = timed(y=1, repeat=V2_HEIGHT - 1)
        ack = b'\r\nNX769J WD ACK 01234567\r\n'
        frame, = captures(BOOT_LEASE + tail + first[:93] + ack + first[93:] + tail)
        self.assertEqual((frame.width, frame.height, frame.copy, frame.us), (558, 1240, 9, 5_000_000_002))
        self.assertEqual(frame.pixels, literal + b'\x00\xf8' * V2_WIDTH * (V2_HEIGHT - 1))
        self.assertEqual(list(captures(BOOT_LEASE + tail, on_incomplete=lambda _: None)), [])

    def test_timed_rejects_invalid_metadata_runs_or_overlap(self):
        for bad in (timed(y=1), timed(repeat=1) + timed(), timed() + line(),
                    timed().replace(b'5000000002', b'5000000003'), timed() + timed(us=1),
                    timed() + timed(seq=2, copy=10, us=1), timed() + timed(seq=2, copy=9),
                    timed(encoded=bytes(4)), timed(encoded=bytes(6)),
                    timed(encoded=struct.pack('<HH', 559, 1)), timed(encoded=struct.pack('<HH', 557, 1))):
            with self.assertRaises(ValueError):
                list(captures(BOOT_LEASE + bad))

    def test_ack_mid_row_and_duplicates(self):
        rows = b''.join(line(y=i) for i in reversed(range(HEIGHT))) + line()
        raw = BOOT_LEASE + rows[:97] + b'\r\nNX769J WD ACK a0b1c2d3\r\n' + rows[97:]
        self.assertEqual(list(previews(raw)), [(1, 4, b'\x00\xf8' * WIDTH * HEIGHT)])
        self.assertEqual(rgb888(bytes.fromhex('00f8e0071f00')), bytes.fromhex('ff000000ff000000ff'))

    def test_rejects_mixed_frames_bad_pixels_and_bad_metadata(self):
        for invalid in (line(copy=5), line(color=1), line(y=HEIGHT), line().replace(b' 4 ', b' 3 ', 1),
                        line()[:-3] + b'00\n', line()[:-2] + b'\n', BOOT_LEASE):
            with self.assertRaises(ValueError):
                list(previews(BOOT_LEASE + line() + invalid))
        with self.assertRaises(ValueError):
            list(previews(line()))

    def test_incomplete_frame_not_published(self):
        raw = BOOT_LEASE + line() + b''.join(line(seq=2, copy=7, y=i) for i in range(HEIGHT))
        with contextlib.redirect_stdout(io.StringIO()):
            complete = list(previews(raw))
        self.assertEqual([(seq, copy) for seq, copy, _ in complete], [(2, 7)])


class ObserverMilestoneTests(unittest.TestCase):
    verdicts = staticmethod(runpy.run_path(str(Path(__file__).with_name('nx769j-milestone.py')))['verdicts'])
    ready = b'interface=1 driver=1 registered=1 active=1\n'

    def rows(self, body):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            rows = self.verdicts(BOOT_LEASE + body)
        self.assertEqual(output.getvalue(), '')
        return {name: state for name, state, detail in rows}

    def test_announced_but_missing_frames_and_conflicting_clocks(self):
        marker = b'NX769J GOP sample=1 copy=9 us=5000000002 capture_us=100\n'
        self.assertEqual(self.rows(marker + timed())['cdc frames'], 'PASS')
        self.assertEqual(self.rows(marker + timed(us=7))['cdc frames'], 'FAIL')
        self.assertEqual(self.rows(marker + timed(seq=2))['cdc frames'], 'PARTIAL')

    def test_clear_restarts_pixel_baseline_without_fabricating_an_edge(self):
        on = b'NX769J GOP bar=1 copy=12 us=2700 prev=0 prev_us=0\n'
        blank = b'NX769J GOP blank=1 after_copy=12 us=2800\n'
        off = b'NX769J GOP bar=0 copy=13 us=4100 prev=0 prev_us=0\n'
        rows = self.verdicts(BOOT_LEASE + on + blank + off)
        detail, = [d for name, state, d in rows if name == 'GOP bar' and state == 'INFO']
        self.assertNotIn('edge in', detail)

    def test_timed_transport_does_not_prove_unlock(self):
        rows = self.rows(timed())
        self.assertEqual(rows['cdc frames'], 'PASS')
        self.assertNotIn('unlock', rows)
        self.assertEqual(self.rows(timed(repeat=9))['cdc frames'], 'PARTIAL')

    def test_only_device_clocks_determine_phase_span(self):
        start = b'[   58.12]: NX769J GOP phase=logo copy=1 us=71000000\n'
        other = b'NX769J GOP phase=other copy=8 us=97444000 last_logo_us=84000000\n'
        interleaved = b'NX769J panel handoff copy=8\nNX769J WD ACK ffffffff\n'
        rows = self.verdicts(BOOT_LEASE + start * 2 + interleaved + other * 2)
        timing, = [detail for name, state, detail in rows if name == 'GOP timing' and state == 'INFO']
        self.assertIn('span 13000000 us', timing)
        self.assertNotIn('GOP timing', self.rows(interleaved))
        self.assertEqual(self.rows(start)['GOP timing'], 'PARTIAL')
        self.assertEqual(self.rows(start + other.replace(b'84000000', b'99000000'))['GOP timing'], 'FAIL')
        self.assertEqual(self.rows(start + other + other.replace(b'copy=8', b'copy=9'))['GOP timing'], 'PARTIAL')

    def test_bar_edges_use_adjacent_device_copies_not_host_or_overlay_times(self):
        start = b'NX769J GOP bar=0 copy=1 us=1200 prev=0 prev_us=0\n'
        up = b'NX769J GOP bar=1 copy=10 us=224005000 prev=9 prev_us=224001000\n'
        down = b'NX769J GOP bar=0 copy=28 us=260000000 prev=27 prev_us=259960000\n'
        rows = self.verdicts(BOOT_LEASE + start + b'[  900.123]: ' + up + up + down)
        detail, = [d for name, state, d in rows if name == 'GOP bar' and state == 'INFO']
        self.assertIn('present at copy 10, edge in (224001000, 224005000] us (gap 4000 us)', detail)
        self.assertIn('absent at copy 28', detail)
        self.assertNotIn('unlock', detail)
        self.assertEqual(self.rows(start)['GOP bar'], 'INFO')
        self.assertEqual(self.rows(up)['GOP bar'], 'PARTIAL')
        self.assertEqual(self.rows(start + up.replace(b'prev=9', b'prev=8'))['GOP bar'], 'PARTIAL')
        self.assertEqual(self.rows(start + up + down.replace(b'bar=0', b'bar=1'))['GOP bar'], 'PARTIAL')
        self.assertEqual(self.rows(start + up.replace(b'224001000', b'224005001'))['GOP bar'], 'FAIL')
        self.assertEqual(self.rows(start + up + up.replace(b'224005000', b'224005001'))['GOP bar'], 'FAIL')

    def test_clears_have_their_own_device_times_not_another_preview(self):
        a = b'NX769J GOP blank=1 after_copy=947 us=253000123\n'
        b = b'NX769J GOP blank=2 after_copy=947 us=253017012\n'
        rows = self.rows(a + b'[  253.0031]: ' + a + b)
        self.assertEqual((rows['GOP blank'], rows['cdc frames']), ('INFO', 'PARTIAL'))
        self.assertEqual(self.rows(b)['GOP blank'], 'PARTIAL')
        self.assertEqual(self.rows(a + b.replace(b'947', b'946'))['GOP blank'], 'FAIL')
        self.assertEqual(self.rows(a + b.replace(b'253017012', b'252000000'))['GOP blank'], 'FAIL')

    def test_durations_bind_closed_pixel_runs_not_the_last_usb_frame(self):
        a = (b'NX769J GOP span=bar first=13 last=1968 before_us=264604130 start_us=264639162 '
             b'last_us=322709269 end_us=322727269 by=clear\n')
        b = b'NX769J GOP span=band first=80 last=80 before_us=0 start_us=267000000 last_us=267000000 end_us=267001000 by=copy\n'
        c = b'NX769J GOP sample=5 copy=1395 us=306354854 capture_us=13286\n'
        lines = self.verdicts(BOOT_LEASE + c + b + b'[   987.04]: ' + a + a + c)
        info = {name: text for name, state, text in lines if state == 'INFO'}
        self.assertEqual(info['GOP bar spans'].count('observed 58070107 us, outer 58123139 us'), 1)
        self.assertIn('observed 0 us, outer unknown (no baseline)', info['GOP band spans'])
        self.assertEqual(info['GOP sampling'].count('#5 13286 us'), 1)
        self.assertNotIn('GOP bar spans', self.rows(c + b))
        for broken in (a.replace(b'1968', b'12'), a.replace(b'322727269', b'322700001'),
                       a + a.replace(b'1968', b'1969'), a.replace(b'264604130', b'265604130')):
            self.assertEqual(self.rows(broken)['GOP bar spans'], 'FAIL')

    def test_observer_uses_embedded_frames_not_the_legacy_sidecar(self):
        frame = b''.join(line(y=y) for y in range(HEIGHT))
        ack = b'\r\nNX769J WD ACK 01234567\r\n'
        rows = self.rows(frame[:91] + ack + frame[91:])
        self.assertEqual(rows['cdc frames'], 'PASS')
        self.assertEqual((rows['power gauge'], rows['GPU']), ('INFO', 'INFO'))
        self.assertNotIn('gauge scan', rows)
        self.assertEqual(self.rows(line())['cdc frames'], 'PARTIAL')
        self.assertEqual(self.rows(frame + line(seq=2))['cdc frames'], 'PARTIAL')
        self.assertEqual(self.rows(frame[:-3] + b'00\n')['cdc frames'], 'FAIL')
        self.assertEqual(self.rows(frame + BOOT_LEASE), {'first light': 'FAIL'})

    def test_touch_requires_its_own_driver_and_actual_activity(self):
        keys = b'NX769J HID ' + self.ready
        touch = b'NX769J HID touch ' + self.ready
        chip = (b'NX769J TOUCH chip BERLIN patch 9916R...\n'
                b'NX769J TOUCH ic info 177 bytes: drv 18 sen 40, touch data 0x10308\n'
                b'NX769J TOUCH running: irq level 1\n')
        polls = b'NX769J TOUCH polls 5000 frames 5 contacts 2 downs 1 bad 0/0 resets 0 last 12,23 irq 1\n'
        report = b'NX769J HID report=3 contacts=1 status=0x0 accepted=1 refused=0\n'
        rows = self.rows(keys + chip + polls + report + touch)
        self.assertEqual((rows['HID keys'], rows['HID touch'], rows['Goodix polling']), ('PASS',) * 3)
        self.assertEqual(rows['touch reports'], 'PARTIAL')
        base = keys + chip + touch + polls
        self.assertEqual(self.rows(base + report)['touch reports'], 'PASS')
        for bad in (base.replace(touch, b''), base.replace(b'downs 1', b'downs 0'), base.replace(b'9916R', b'other'),
                    base + touch.replace(b'active=1', b'active=0')):
            self.assertEqual(self.rows(bad + report)['touch reports'], 'PARTIAL')
        self.assertEqual(self.rows(base + report.replace(b'refused=0', b'refused=1'))['touch reports'], 'PARTIAL')

    def test_direct_key_callbacks_need_genuine_pairs_after_registration(self):
        driver = b'NX769J HID ' + self.ready
        edges = b''.join(f'NX769J KEYS {name} {edge} ts {2*i+j+1} callback yes\n'.encode()
                         for i, name in enumerate(('power', 'volume up', 'volume down'))
                         for j, edge in enumerate(('down', 'up')))
        self.assertEqual(self.rows(driver + edges + edges)['side keys'], 'PASS')
        self.assertEqual(self.rows(edges + driver)['side keys'], 'PARTIAL')
        for bad in (edges.replace(b'power up', b'recovery power up'), edges.replace(b'yes', b'no', 1)):
            self.assertEqual(self.rows(driver + bad)['side keys'], 'PARTIAL')
        self.assertEqual(self.rows(driver + edges + b'NX769J KEYS parked after 8 faults\n')['side keys'], 'FAIL')

    def test_copy_is_not_a_verified_preview(self):
        counters = b'NX769J GOP totals swaps=3 refused=0 copies=3 retired=3 blanks=0 errors=0\n'
        rows = self.rows(counters)
        self.assertEqual((rows['GOP transfers'], rows['cdc frames']), ('PASS', 'PARTIAL'))
        self.assertEqual(self.rows(counters.replace(b'errors=0', b'errors=1'))['GOP transfers'], 'FAIL')
        self.assertEqual(self.rows(counters.replace(b'copies=3', b'copies=0'))['GOP transfers'], 'PARTIAL')


CXX = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')


class WireEncoderTests(unittest.TestCase):
    @unittest.skipUnless(CXX, 'C++ compiler required')
    def test_kernel_encoder_against_host(self):
        # Exercise the production sampler, two-slot queue, row codec and CRC.
        # Stub only IOKit, the clock and output. Do not emulate a USB driver.
        source = Path(__file__).resolve().parents[1] / 'package/display/GopPreview.cpp'
        shim = r'''
#include <cstdint>
#include <cassert>
#include <cstdlib>
#include <cstdio>
#include <cstring>
using wait_result_t = int;
using thread_t = int;
const int THREAD_NULL = 0, KERN_SUCCESS = 0;
uint64_t ticks = 5000000002000ULL;
uint64_t mach_absolute_time() { return ticks; }
void absolutetime_to_nanoseconds(uint64_t n, uint64_t *out) { *out = n; }
void IOSleep(unsigned) {}
void *IOMallocZeroData(size_t n) { return calloc(1, n); }
void IOFreeData(void *p, size_t) { free(p); }
bool timingOnly;
bool traceActive;
uint64_t lastTouch;
extern "C" uint32_t nx769j_ui_trace_active() { return traceActive ? 1u : 0u; }
extern "C" uint64_t nx769j_last_touch_abs() { return lastTouch; }
#ifdef NX769J_RESIDENT_IO
bool contact;
unsigned untilContact;
static uint64_t pending;
static uint32_t number;
static unsigned reads, revokeAt;
static const uint32_t *target;
extern "C" uint64_t nx769j_mini_pending() { return pending; }
extern "C" bool nx769j_mini_read(uint64_t store, uint32_t *copy, unsigned y,
                                 void (*sample)(unsigned, const uint32_t *)) {
    assert(!contact && !traceActive);
    if (++reads == revokeAt) pending = 0;
    if (pending != store) return false;
    *copy = number;
    sample(y, target);
    return true;
}
extern "C" bool nx769j_touch_busy() {
    if (untilContact && !--untilContact) contact = true;
    return contact || (lastTouch && ticks - lastTouch < 250000000ULL);
}
#endif
bool PE_parse_boot_argn(const char *name, unsigned *v, size_t) {
    *v = 1;
    return timingOnly || strcmp(name, "nx769j-fb-timing") != 0;
}
int kernel_thread_start(void (*)(void *, int), void *, int *) { return KERN_SUCCESS; }
void thread_deallocate(thread_t) {}
extern "C" void nx769j_preview_status() {}
static unsigned withheld, stopAfter;
extern "C" int nx769j_cdc_preview_row(const char *p, unsigned n) {
    assert(n <= 96 + 1116 * 4);
    if (withheld) { --withheld; return 0; }
    if (stopAfter && !--stopAfter) withheld = 2;
    return fwrite(p, 1, n, stdout) == n;
}
'''
        harness = r'''
int main(int argc, char **) {
    timingOnly = argc == 2;
    nx769j_preview_start();
    alignas(8) static uint32_t image[1116 * 2480];
#ifdef NX769J_RESIDENT_IO
    struct ReleaseMini {
        ~ReleaseMini() {
            if (mini) IOFreeData(mini, sizeof(Mini));
            mini = nullptr;
        }
    } releaseMini;
    if (argc == 4) {
        assert(mini && queue && !mini->sequence);
        memset(image, 0xff, sizeof(image));
        assert(!nx769j_preview_copy(image, width, height, 7));
        assert(produced == 1 && !consumed);
        uint32_t guard = 0;
        contact = true;
        assert(!nx769j_preview_mini(&guard, 98, ticks));
        contact = false;
        traceActive = true;
        assert(!nx769j_preview_mini(&guard, 99, ticks));
        traceActive = false;
        untilContact = 3;
        assert(!nx769j_preview_mini(image, 100, ticks));
        assert(contact && !mini->ready && !mini->sequence);
        assert(mini->rows[0][0] == 0xffff && !mini->rows[16][0]);
        contact = false;
        assert(nx769j_preview_mini(image, 101, ticks));
        withheld = 1;
        assert(!sendMini() && !mini->row && mini->ready && !withheld);
        assert(mini->sequence == 1 && sendMini() && mini->row == 1);
        contact = true;
        assert(!sendMini() && mini->ready && mini->row == 1);
        contact = false;
        ticks += 3000001000ULL;
        assert(!sendMini() && mini->ready && mini->row == 1);
        pending = ticks; // A newer store wins before the retry is due.
        assert(!sendMini() && !mini->ready);
        pending = 0;
        assert(!nx769j_preview_mini(&guard, 102, ticks));
        assert(!mini->ready && mini->sequence == 1);

        // Set only the centers of the 144x320 sample cells. The full
        // snapshot must still contain the earlier all-white GOP image.
        memset(image, 0, sizeof(image));
        for (unsigned y = 0; y < 320; ++y)
            for (unsigned x = 0; x < 144; ++x)
                image[((2*y+1)*2480/640)*1116 + (2*x+1)*1116/288] =
                    x < 48 ? 0xff0000 : x < 96 ? 0x00ff00 : 0x0000ff;
        ticks += 999999000ULL;
        assert(nx769j_preview_mini(image, 102, ticks));
        assert(mini->ready && mini->sequence == 2 && !mini->row);
        memset(image, 0, sizeof(image));
        unsigned row = 0;
        assert(send(queue->frames[0], 1, row) == SendResult::Complete && row == height);
        assert(mini->row > 0 && mini->row < 320);
        while (sendMini()) {}
        assert(!mini->ready && mini->row == 320 && produced == 1 && !consumed);

        // The worker frees the large slots once the last V3 frame drains.
        produced = consumed = limit;
        IOFreeData(queue, sizeof(Queue));
        queue = nullptr;
        ticks += 4000000000ULL;
        assert(nx769j_preview_mini(image, 103, ticks));
        assert(mini->ready && mini->sequence == 3);
        while (sendMini()) {}
        assert(!mini->ready && mini->row == 320 && produced == limit && consumed == limit);
        // The final swipe store precedes trace expiry. Revoke the first
        // source halfway through sampling and require a complete retry.
        traceActive = true;
        ticks += 1000000000ULL;
        target = image;
        number = 104;
        assert(!nx769j_preview_mini(&guard, number, ticks));
        pending = ticks;
        ticks += 5000000000ULL;
        assert(!sendMini() && !reads);
        traceActive = false;
        contact = true;
        assert(!sendMini() && !reads);
        contact = false;
        revokeAt = 161;
        assert(!sendMini() && reads == 161 && !mini->ready && mini->sequence == 3);
        memset(image, 0xff, sizeof(image));
        traceActive = true;
        number = 105;
        pending = ticks;
        assert(!nx769j_preview_mini(&guard, number, ticks));
        ticks += 5000000000ULL;
        traceActive = false;
        assert(claimMini() && !sendMini()); // Never transmit a filling slot.
        __atomic_store_n(&mini->ready, 0, __ATOMIC_RELEASE);
        assert(sendMini() && mini->sequence == 4 && mini->row == 1);
        assert(mini->us == pending / 1000 && mini->started == ticks / 1000);
        memset(image, 0, sizeof(image));
        traceActive = true;
        assert(!sendMini() && mini->row == 1);
        traceActive = false;
        while (sendMini()) {}
        ticks += 5000000000ULL;
        assert(!sendMini() && reads == 481 && !mini->ready);
        // A final store inside the cadence window survives without a
        // subsequent presentation. A distinct source must replace white.
        number = 106;
        pending = ticks;
        assert(sendMini() && mini->sequence == 5);
        number = 107;
        ticks += 1000000000ULL;
        pending = ticks;
        assert(!nx769j_preview_mini(&guard, number, ticks));
        while (sendMini()) {}
        assert(mini->sequence == 5 && !mini->ready);
        ticks += 3000000000ULL;
        while (sendMini()) {}
        assert(mini->sequence == 6 && mini->copy == 107 && !mini->ready);

        // Retain a complete snapshot through a timeout. A new sequence
        // starts at row zero even if the original source has changed.
        ticks += 4000000000ULL;
        number = 108;
        pending = ticks;
        memset(image, 0xff, sizeof(image));
        assert(sendMini() && mini->sequence == 7 && mini->row == 1);
        const unsigned sampled = reads;
        memset(image, 0, sizeof(image));
        ticks += 3000001000ULL;
        assert(!sendMini() && mini->ready && !mini->retry);
        traceActive = true;
        ticks += 999999000ULL;
        assert(!sendMini() && mini->sequence == 7 && mini->row == 1);
        traceActive = false;
        assert(sendMini() && mini->sequence == 8 && mini->row == 1 && mini->retry);
        assert(mini->store == pending && mini->us == pending / 1000);
        while (sendMini()) {}
        assert(!mini->ready && reads == sampled);

        // A second timeout releases the slot permanently for this store.
        ticks += 4000000000ULL;
        number = 109;
        pending = ticks;
        assert(sendMini() && mini->sequence == 9 && !mini->retry);
        ticks += 4000000000ULL;
        assert(sendMini() && mini->sequence == 10 && mini->retry);
        ticks += 4000000000ULL;
        assert(!sendMini() && !mini->ready);
        ticks += 4000000000ULL;
        assert(!sendMini() && mini->sequence == 10 && reads == sampled + 320);

        // A new store preempts a retry even while busy. The retry did
        // not reset the capture cadence, so the latest store can go now.
        number = 110;
        pending = ticks;
        assert(sendMini() && mini->sequence == 11 && !mini->retry);
        ticks += 4000000000ULL;
        assert(sendMini() && mini->sequence == 12 && mini->retry);
        ticks += 100000000ULL;
        contact = true;
        number = 111;
        pending = ticks;
        assert(!sendMini() && !mini->ready);
        contact = false;
        while (sendMini()) {}
        assert(mini->sequence == 13 && mini->copy == 111 && !mini->retry && !mini->ready);
        return 0;
    }
    if (argc == 3) {
        // A stationary finger has no recent coordinate change. It must
        // still suppress both edge probes and every full frame read.
        contact = true;
        assert(!nx769j_preview_copy(image,1116,2480,1));
        assert(handedOff && !sampling && !produced && !bar.previous && !band.previous);
        // After handoff even a single readable word suffices during a
        // gesture. Any attempted probe would read beyond this allocation.
        auto *guard = new uint32_t(0);
        assert(!nx769j_preview_copy(guard,1116,2480,2));
        contact = false;
        lastTouch = ticks;
        ticks += 249999999;
        assert(!nx769j_preview_copy(guard,1116,2480,3));
        ++ticks;
        traceActive = true;
        assert(!nx769j_preview_copy(guard,1116,2480,4));
        traceActive = false;
        assert(!sampling && !produced && !bar.previous && !band.previous);
        // A landing during an idle capture stops at the next strip.
        memset(image,0xff,sizeof(image));
        untilContact = 3;
        assert(!nx769j_preview_copy(image,1116,2480,5));
        assert(contact && !sampling && !produced);
        assert(queue->frames[0].rows[0][0] == 0xffff && !queue->frames[0].rows[8][0]);
        assert(!nx769j_preview_copy(guard,1116,2480,6));
        delete guard;
        contact = false;
        assert(!nx769j_preview_copy(image,1116,2480,7));
        assert(produced == 1 && bar.previous == 7 && band.previous == 7);
        unsigned row = 0;
        untilContact = 2;
        assert(send(queue->frames[0],1,row) == SendResult::Paused && !row);
        contact = false;
        withheld = 12;
        for (unsigned i=0;i<12;++i) {
            assert(send(queue->frames[0],1,row) == SendResult::Paused && !row);
            assert(withheld == 11-i && !consumed);
        }
        queue->frames[0].rows[1][0] = 0;
        stopAfter = 1;
        assert(send(queue->frames[0],1,row) == SendResult::Paused && row == 1 && withheld == 1);
        assert(send(queue->frames[0],1,row) == SendResult::Paused && row == 1 && !withheld);
        assert(send(queue->frames[0],1,row) == SendResult::Complete && row == height);
        IOFreeData(queue,sizeof(Queue));
        return 0;
    }
#endif
    if (timingOnly) {
        assert(enabled && !queue && produced == limit);
        assert(!nx769j_preview_copy(image, 1116, 2480, 1));
        assert(handedOff && !queue && produced == limit && !consumed);
        nx769j_preview_blank(1, 1);
        return 0;
    }
    for (unsigned x = 0; x < 1116; x++) image[x] = (x & 1) ? 0xff0000 : 0x00ff00;
    image[1116*2480-1] = 0x0000ff;
    // Real D94AP BGRA uses 4608 bytes per row. Make padding visibly wrong.
    alignas(8) static uint32_t padded[1152 * 2480];
    memset(padded, 0xff, sizeof(padded));
    for (unsigned y = 0; y < 2480; ++y)
        memcpy(padded + 1152*y, image + 1116*y, 4464);
    assert(!nx769j_preview_copy(padded,1116,2480,9,1115));
    assert(!produced);
    assert(!nx769j_preview_copy(padded,1116,2480,9,1152));
    ticks += 12345000;
    assert(!nx769j_preview_copy(image,1116,2480,10));
    ticks += 3000000000ULL;
    image[0] = 0;
    assert(!nx769j_preview_copy(image,1116,2480,11));
    assert(produced == 2 && handedOff);
    unsigned sendRow = 0;
    traceActive = true;
    assert(send(queue->frames[0],1,sendRow) == SendResult::Paused);
    assert(sendRow == 0);
    traceActive = false;
    assert(send(queue->frames[0],1,sendRow) == SendResult::Complete);
    assert(sendRow == height);
    consumed = 1;
    assert(!nx769j_preview_copy(image,1116,2480,12));
    assert(produced == 3);
    sendRow = 0;
    assert(send(queue->frames[1],2,sendRow) == SendResult::Complete);
    sendRow = 0;
    assert(send(queue->frames[0],3,sendRow) == SendResult::Complete);
    // Simulate a drained, freed preview queue. Edge observation must not
    // read it or depend on the USB worker completing a new sample.
    produced = consumed = limit;
    IOFreeData(queue,sizeof(Queue));
    queue = nullptr;
    for (unsigned y = 1202; y <= 1209; y++)
        for (unsigned x = 179; x <= 377; x++) image[(2*y+1)*1116+2*x+1] = 0xffffff;
    ticks += 8000000;
    assert(!nx769j_preview_copy(image,1116,2480,13));
    ticks += 9000000;
    // The same indicator moves down to ram14 copy 324's resting position.
    memset(image, 0, sizeof(image));
    for (unsigned y = 1220; y <= 1227; y++)
        for (unsigned x = 179; x <= 377; x++) image[(2*y+1)*1116+2*x+1] = 0xffffff;
    assert(brightBar(image));
    assert(!nx769j_preview_copy(image,1116,2480,14));
    memset(image, 0xff, sizeof(image));
    ticks += 11000000;
    assert(!nx769j_preview_copy(image,1116,2480,15));
    assert(produced == limit);
    nx769j_preview_blank(1,15);
    nx769j_preview_blank(17,15);
    memset(image, 0, sizeof(image));
    for (unsigned y = 1220; y <= 1227; y++)
        for (unsigned x = 0; x < 558; x++) image[(2*y+1)*1116+2*x+1] = 0xffffff;
    assert(!brightBar(image));
    assert(!brightBand(image));
    for (unsigned y = 2250; y < 2290; y++)
        for (unsigned x = 460; x < 660; x++) image[y*1116+x] = 0xffffff;
    assert(brightBand(image));
    ticks += 1000000;
    assert(!nx769j_preview_copy(image,1116,2480,16));
    ticks += 3000000;
    assert(!nx769j_preview_copy(image,1116,2480,17));
    ticks += 2000000;
    nx769j_preview_blank(2,17);
    nx769j_preview_blank(3,17);
    memset(image, 0xff, sizeof(image));
    assert(!brightBand(image));
}
'''
        with tempfile.TemporaryDirectory() as work:
            unit = Path(work) / 'timed.cpp'
            program = Path(work) / 'timed.exe'
            unit.write_text(shim + '\n'.join(line for line in source.read_text().splitlines()
                                             if not line.startswith('#include')) + harness, encoding='ascii')
            subprocess.run([CXX, '-std=c++17', '-Wall', '-Wextra', '-Werror', str(unit), '-o', str(program)], check=True)
            raw = subprocess.check_output([str(program)], timeout=10)
            timing = subprocess.check_output([str(program), 'timing'], timeout=5)
            self.assertIn(b'preview=0 timing only', timing)
            self.assertIn(b'GOP phase=other copy=1', timing)
            self.assertIn(b'GOP blank=1', timing)
            self.assertNotIn(b'GOP sample=', timing)
            subprocess.run([CXX, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-DNX769J_RESIDENT_IO=1',
                            str(unit), '-o', str(program)], check=True)
            self.assertEqual(subprocess.check_output([str(program)], timeout=10), raw)
            self.assertEqual(subprocess.check_output([str(program), 'timing'], timeout=5), timing)
            busy = subprocess.check_output([str(program), 'busy', 'resident'], timeout=5)
            self.assertEqual(busy.count(b'GOP phase=other'), 1)
            self.assertIn(b'GOP phase=other copy=1', busy)
            self.assertIn(b'bar=0 copy=7', busy)
            self.assertEqual(busy.count(b'NX769J FB V3 '), 3)
            resumed, = captures(BOOT_LEASE + busy)
            expected = bytearray(b'\xff\xff' * (V3_WIDTH * V3_HEIGHT))
            expected[2*V3_WIDTH:2*V3_WIDTH+2] = b'\0\0'
            self.assertEqual((resumed.copy, resumed.pixels), (7, expected))
            wire = BOOT_LEASE + subprocess.check_output([str(program), 'mini', 'and', 'gop'], timeout=10)
            self.assertEqual(wire.count(b'NX769J MINI V1 '), 2246)
            self.assertEqual(wire.count(b'NX769J FB V3 '), 1)
            full, staging = [], []
            decoder = Stream(full.append, mini_publish=staging.append)
            for off in range(0, len(wire), 503):
                decoder.feed(wire[off:off+503])
            decoder.finish()
            self.assertEqual([(f.sequence, f.copy, f.us) for f in full], [(1, 7, 5000000002)])
            self.assertEqual(full[0].pixels, b'\xff\xff' * (V3_WIDTH * V3_HEIGHT))
            self.assertEqual(full, list(captures(wire)))
            self.assertEqual((decoder.mini.bad_rows, decoder.mini.dropped), (0, 6))
            self.assertEqual([(f.sequence, f.copy, f.us) for f in staging],
                             [(2, 102, 5004000002), (3, 103, 5008000002),
                              (4, 105, 5014000002), (5, 106, 5024000002), (6, 107, 5025000002),
                              (8, 108, 5032000002), (13, 111, 5056100002)])
            bands = b'\x00\xf8' * 48 + b'\xe0\x07' * 48 + b'\x1f\x00' * 48
            self.assertEqual(staging[0].pixels, bands * 320)
            self.assertEqual(staging[1].pixels, bytes(144 * 320 * 2))
            self.assertEqual(staging[2].pixels, b'\xff\xff' * (144 * 320))
            self.assertEqual(staging[3].pixels, staging[1].pixels)
            self.assertEqual(staging[4].pixels, staging[1].pixels)
            self.assertEqual(staging[5].pixels, staging[2].pixels)
            self.assertEqual(staging[6].pixels, staging[1].pixels)
        self.assertEqual(raw.count(b'NX769J GOP blank='), 3)
        self.assertEqual(raw.count(b'NX769J GOP span=band'), 1)
        self.assertIn(b'span=band first=16 last=17 before_us=0 start_us=5003041347 last_us=5003044347 end_us=5003046347 by=clear', raw)
        self.assertIn(b'span=bar first=13 last=14 before_us=5003012347 start_us=5003020347 last_us=5003029347 end_us=5003040347 by=copy', raw)
        self.assertEqual(raw.count(b'capture_us='), 3)
        self.assertIn(b'blank=1 after_copy=15 us=5003040347', raw)
        self.assertEqual(raw.count(b'NX769J GOP bar='), 4)
        self.assertIn(b'bar=1 copy=13 us=5003020347 prev=12 prev_us=5003012347', raw)
        self.assertIn(b'bar=0 copy=15 us=5003040347 prev=14 prev_us=5003029347', raw)
        frames = list(captures(BOOT_LEASE + raw))
        self.assertEqual([(f.copy, f.us) for f in frames], [(9, 5000000002), (10, 5000012347), (12, 5003012347)])
        expected = b'\xe0\x07\x00\xf8' * 558 + bytes(1116 * 2479 * 2 - 2) + b'\x1f\x00'
        self.assertEqual((frames[0].width, frames[0].height), (V3_WIDTH, V3_HEIGHT))
        self.assertEqual(frames[0].pixels, expected)
        self.assertEqual(frames[1].pixels, expected)
        self.assertEqual(frames[2].pixels, b'\0\0' + expected[2:])
