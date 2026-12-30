#!/usr/bin/env python3
"""Exercise the same contact decoder and tracker as the GT9916R kernel driver."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CXX = next((p for name in ('c++', 'g++', 'clang++') if (p := shutil.which(name))), None)

FIXTURE = r'''
#include "GoodixContacts.h"
#include "GoodixBus.h"
#include "GoodixDigitizer.h"
#include <cassert>
#include <initializer_list>
#include <vector>

using namespace nx769j_touch;

struct Raw { unsigned id, type; uint16_t x, y; };
struct Edge { unsigned id; bool down, first; uint16_t x, y; };

static std::vector<uint8_t> packet(std::initializer_list<Raw> points)
{
    std::vector<uint8_t> bytes;
    for (const auto &p : points) {
        const uint8_t point[] = {uint8_t(p.id << 4 | p.type), 0, uint8_t(p.x), uint8_t(p.x >> 8),
                                 uint8_t(p.y), uint8_t(p.y >> 8), 0, 0};
        bytes.insert(bytes.end(), point, point + kContact);
    }
    unsigned sum = 0;
    for (auto byte : bytes) sum += byte;
    bytes.push_back(uint8_t(sum));
    bytes.push_back(uint8_t(sum >> 8));
    return bytes;
}

int main()
{
    constexpr auto rd = read_prefix(0x01234567);
    constexpr auto wr = write_prefix(0xfedcba98);
    static_assert(sizeof(rd.bytes) == 8 && sizeof(wr.bytes) == 5);
    assert(rd.bytes[0] == 0xf1 && rd.bytes[1] == 1 && rd.bytes[2] == 0x23 && rd.bytes[3] == 0x45 && rd.bytes[4] == 0x67);
    assert(rd.bytes[5] == 0xff && rd.bytes[6] == 0xff && rd.bytes[7] == 0xff);
    assert(wr.bytes[0] == 0xf0 && wr.bytes[1] == 0xfe && wr.bytes[2] == 0xdc && wr.bytes[3] == 0xba && wr.bytes[4] == 0x98);
    // D94AP: no 20F66 canvas offsets. A surviving contact and a lift share
    // one report, even when the surviving ID moves to a different slot.
    ContactTracker hardware;
    auto send = [&](std::initializer_list<Raw> points) {
        auto raw = packet(points);
        ContactFrame frame;
        assert(decode_contacts(raw.data(), raw.size(), unsigned(points.size()), frame));
        DigitizerReport report;
        hardware.update(frame, [&](const Contact &p, bool down, bool) { report.append(p, down); });
        return report;
    };
    auto first = send({{9, 0, 17855, 39679}, {1, 0, 0, 0}});
    assert(first.bytes[0] == 3 && first.count() == 2 && first.bytes[61] == 2);
    assert(first.bytes[1] == 3 && first.bytes[2] == 9 && contact_word(first.bytes + 3) == 32767);
    assert(contact_word(first.bytes + 5) == 32767 && contact_word(first.bytes + 9) == 0);
    auto moved = send({{1, 0, 8928, 19840}});
    assert(moved.count() == 2 && moved.bytes[1] == 3 && moved.bytes[2] == 1);
    assert(contact_word(moved.bytes + 3) == 16384 && contact_word(moved.bytes + 5) == 16383);
    assert(moved.bytes[7] == 2 && moved.bytes[8] == 9 && contact_word(moved.bytes + 9) == 32767);
    auto up = send({});
    assert(up.count() == 1 && up.bytes[1] == 2 && up.bytes[2] == 1);
    assert(contact_word(up.bytes + 3) == contact_word(moved.bytes + 3) && send({}).count() == 0);
    DigitizerReport maximum;
    for (unsigned i = 0; i < 11; i++) maximum.append({i, 65535, 65535}, true);
    assert(maximum.count() == 10 && maximum.bytes[56] == 9 && contact_word(maximum.bytes + 59) == 32767);

    DigitizerDelivery tx;
    DigitizerReport last;
    unsigned calls = 0;
    bool ok = false;
    auto sink = [&](const DigitizerReport &r) { ++calls; last = r; return ok; };
    auto deliver = [&](std::initializer_list<Raw> points) {
        auto raw = packet(points);
        ContactFrame f;
        assert(decode_contacts(raw.data(), raw.size(), unsigned(points.size()), f));
        return tx.submit(f, sink);
    };
    assert(!deliver({{3, 0, 70, 80}})); // refused tip has no release to replay
    tx.retry(sink);
    assert(!deliver({}) && calls == 1 && !tx.pending);
    ok = true;
    assert(deliver({{2, 0, 400, 800}, {9, 0, 800, 900}}));
    ok = false;
    assert(!deliver({{9, 0, 1100, 1100}, {3, 0, 12, 34}}));
    assert(tx.pending == 4 && tx.delivered.count == 2);
    ok = true;
    tx.retry(sink);
    assert(last.count() == 2 && last.bytes[1] == 3 && last.bytes[2] == 9);
    assert(contact_word(last.bytes + 3) == DigitizerReport::normalize(800, 17856));
    assert(last.bytes[7] == 2 && last.bytes[8] == 2 && !tx.pending);
    assert(tx.presses == 2 && tx.lifts == 1 && tx.retries == 1);
    ok = false;
    assert(!deliver({}));
    for (unsigned i = 0; i < 20; ++i) tx.retry(sink);
    assert(tx.retries == 4 && tx.pending == 512 && tx.refused == 6);
    ok = true;
    for (unsigned i = 0; i < 250; ++i) tx.retry(sink);
    assert(last.count() == 1 && last.bytes[1] == 2 && !tx.pending);
    assert(!tx.pending && !tx.delivered.count && tx.presses == tx.lifts);
    assert(deliver({{9, 0, 900, 900}}) && last.bytes[1] == 3);
    assert(deliver({}) && last.bytes[1] == 2 && tx.presses == 3 && tx.lifts == 3);
    assert(!deliver({}));

    // An accepted release retried on the next physical frame must not
    // consume a short tap that reuses its ID. No movement follows this tap.
    assert(deliver({{2, 0, 100, 200}}));
    ok = false;
    assert(!deliver({}) && tx.pending == 4);
    const auto beforeTap = calls;
    ok = true;
    assert(deliver({{2, 0, 600, 750}}));
    assert(calls == beforeTap + 2 && last.bytes[1] == 3 && last.bytes[2] == 2);
    assert(tx.presses == 5 && tx.lifts == 4 && !tx.pending);
    assert(deliver({}) && tx.lifts == 5 && !tx.delivered.mask);

    EdgeContact edge{};
    edge.observe({1, 160, 2300 * 16}, true, 1);
    assert(!edge.active);
    edge.observe({1, 160, 2479 * 16}, true, 2);
    edge.observe({1, 160, 1700 * 16}, false, 3);
    edge.observe({1, 160, 1900 * 16}, false, 4);
    assert(edge.active && edge.moves == 2 && edge.startY - edge.lowestY == 779 && edge.began == 2);
    edge.observe({1, 160, 2480 * 16}, true, 5);
    assert(!edge.active && !edge.moves);
    ContactTracker tracker;
    ContactFrame frame;
    std::vector<Edge> events;
    const auto emit = [&](const Contact &p, bool down, bool first) {
        events.push_back({p.id, down, first, p.x, p.y});
    };
    auto update = [&](std::initializer_list<Raw> points) {
        const auto bytes = packet(points);
        assert(decode_contacts(bytes.data(), bytes.size(), points.size(), frame));
        tracker.update(frame, emit);
    };

    update({{2, 0, 16000, 32000}, {0, 0, 420, 780}, {9, 0, 160, 320}});
    assert(tracker.touching() && events.size() == 3);
    assert(events[0].id == 2 && events[0].first && events[0].x == 16000 && events[0].y == 32000);
    assert(events[1].id == 0 && events[1].first && events[2].id == 9 && events[2].first);

    auto bad_crc = packet({{2, 0, 9, 9}});
    bad_crc[3] ^= 1;
    assert(!decode_contacts(bad_crc.data(), bad_crc.size(), 1, frame));
    assert(!decode_contacts(bad_crc.data(), bad_crc.size(), 11, frame));
    auto full = packet({{2, 0, 9, 9}, {2, 0, 10, 10}});
    assert(!decode_contacts(full.data(), full.size(), 2, frame));
    assert(!decode_contacts(full.data(), full.size() - 1, 2, frame));
    auto bad_id = packet({{15, 0, 9, 9}});
    assert(!decode_contacts(bad_id.data(), bad_id.size(), 1, frame));
    assert(frame.count == 3 && frame.mask == ((1 << 0) | (1 << 2) | (1 << 9)));
    assert(tracker.touching() && events.size() == 3);

    update({{0, 0, 421, 781}, {2, 0, 16100, 32100}, {15, 3, 1, 2}});
    assert(events.size() == 6);
    assert(events[3].id == 0 && events[3].down && !events[3].first);
    assert(events[4].id == 2 && events[4].down && !events[4].first);
    assert(events[5].id == 9 && !events[5].down && events[5].x == 160);

    tracker.reset(emit);
    assert(!tracker.touching() && events.size() == 8);
    assert(events[6].id == 0 && !events[6].down && events[6].x == 421);
    assert(events[7].id == 2 && !events[7].down && events[7].y == 32100);
    tracker.reset(emit);
    assert(events.size() == 8);
    update({{2, 0, 300, 500}});
    assert(tracker.touching() && events.size() == 9 && events.back().first);
    update({});
    assert(!tracker.touching() && events.size() == 10 && !events.back().down && events.back().y == 500);
}
'''


class GoodixContactsTest(unittest.TestCase):
    @unittest.skipUnless(CXX, 'C++ compiler required')
    def test_shared_rail_transaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            program = Path(tmp) / 'vote.exe'
            source = ROOT / 'package/touch/tests/GoodixVote.cpp'
            subprocess.run([CXX, '-std=c++17', '-Wall', '-Wextra', '-Werror', str(source),
                            '-o', str(program)], check=True, timeout=30)
            subprocess.run([str(program)], check=True, timeout=5)

    @unittest.skipUnless(CXX, 'C++ compiler required')
    def test_contact_lifetime(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp) / 'contacts.cpp'
            program = Path(tmp) / 'contacts.exe'
            fixture.write_text(FIXTURE, encoding='ascii')
            subprocess.run([CXX, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I',
                            str(ROOT / 'package/touch'), str(fixture), '-o', str(program)], check=True)
            subprocess.run([str(program)], check=True)


if __name__ == '__main__':
    unittest.main()
