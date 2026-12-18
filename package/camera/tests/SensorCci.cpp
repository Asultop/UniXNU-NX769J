// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../Nx769jSensor.h"
#include <cassert>

static void testPower(bool rear)
{
    unsigned active = 0;
    unsigned calls = 0;
    const unsigned count = rear ? 6 : 5;
    auto up = [&](nx769j::PowerStep s) {
        ++calls;
        assert(s.value && !(active & (1u << s.code)));
        assert(rear || s.code != nx769j::Digital);
        if (s.code == nx769j::Mclk) {
            assert(s.value == (rear ? 19200000u : 24000000u));
            assert(calls == count);
        }
        active |= 1u << s.code;
        return true;
    };
    auto down = [&](nx769j::PowerStep s) {
        assert(active & (1u << s.code));
        assert(s.value == ((!rear && s.code == nx769j::Standby) ? 1u : 0u));
        active &= ~(1u << s.code);
        return true;
    };
    assert(nx769j::power(rear, true, up) && calls == count);
    assert(nx769j::power(rear, false, down) && !active);
    for (unsigned fail = 1; fail <= count; ++fail) {
        calls = 0;
        assert(!nx769j::power(rear, true, [&](nx769j::PowerStep s) {
            if (calls == fail) return down(s);
            return up(s) && calls != fail;
        }));
        assert(!active && calls == fail);
    }
}

static void testCamera(bool rear)
{
    const unsigned initCount = rear ? 1213 : 554;
    const unsigned modeCount = rear ? 772 : 650;
    const unsigned count = initCount + modeCount + 1;
    const unsigned expected = rear ? 0x08e5 : 0x1641;
    unsigned observed = expected;
    int readError = 0;
    unsigned reads = 0, writes = 0, failAt = 0;
    auto read = [&](const CamSensor &s, uint16_t addr, uint8_t *buf, unsigned size, uint32_t *irq) {
        assert(s.cci == (rear ? 0 : 1) && s.master == (rear ? 1 : 0));
        assert(s.sid7 == (rear ? 0x2d : 0x36));
        assert(addr == (rear ? 0 : 0x300b) && size == 2);
        ++reads;
        *irq = rear ? 0x1000 : 1;
        buf[0] = uint8_t(observed >> 8);
        buf[1] = uint8_t(observed);
        return readError;
    };
    auto write = [&](const CamSensor &s, const CamRegWrite &entry) {
        assert(s.chipId == expected && reads > 0);
        assert(entry.dataBytes == (rear ? 2 : 1));
        uint32_t words[2] = {};
        assert(nx769j::packWrite(entry, words) == (rear ? 2u : 1u));
        assert(((words[0] >> 8) & 0xff) == (entry.addr >> 8));
        assert(((words[0] >> 16) & 0xff) == (entry.addr & 0xff));
        ++writes;
        if (writes == 1)
            assert(words[0] == (rear ? 0x40fcfc49u : 0x01030139u));
        const CamRegWrite *init = rear ? kSc1320csInit : kSc820csInit;
        const CamRegWrite *mode = rear ? kSc1320csMode1920x1080 : kSc820csMode1632x1224;
        if (writes <= initCount) assert(&entry == &init[writes - 1]);
        else if (writes < count) assert(&entry == &mode[writes - initCount - 1]);
        else if (writes == count) {
            assert(words[0] == (rear ? 0x01000149u : 0x01000139u));
            assert(words[1] == (rear ? 3u : 0u));
        } else {
            assert(writes == count + 1 && entry.addr == 0x0100 && entry.val == 0);
        }
        return writes == failAt ? -EIO : 0;
    };
    nx769j::Probe p = {};
    assert(nx769j::start(rear, p, read, write) == 0);
    assert(reads == 1 && writes == count && p.id == expected && p.irq);
    assert(nx769j::stop(rear, write) == 0 && writes == count + 1);

    writes = 0;
    observed = rear ? 0x38e1 : 0x1645;
    assert(nx769j::start(rear, p, read, write) == -ENODEV);
    assert(p.id == observed && reads == 2 && !writes);
    observed = expected;
    readError = -ETIMEDOUT;
    assert(nx769j::start(rear, p, read, write) == -ETIMEDOUT);
    assert(p.id == 0 && reads == 3 && !writes);
    readError = 0;
    const unsigned errors[] = {1, initCount, initCount + 1, count - 1, count};
    for (unsigned n : errors) {
        failAt = n;
        writes = 0;
        assert(nx769j::start(rear, p, read, write) == -EIO);
        assert(writes == n && p.rc == 0);
    }
}

int main()
{
    testPower(true);
    testPower(false);
    testCamera(true);
    testCamera(false);
    uint32_t words[2] = {};
    assert(!nx769j::packWrite({0x10000, 1, 0, 1, {}}, words));
    assert(!nx769j::packWrite({0x100, 256, 0, 1, {}}, words));
    assert(!nx769j::packWrite({0x100, 1, 0, 0, {}}, words));
    assert(!nx769j::packWrite({0x100, 1, 0, 4, {}}, words));
    return 0;
}
