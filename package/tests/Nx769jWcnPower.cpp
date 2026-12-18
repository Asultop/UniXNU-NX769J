// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../Nx769jWcnPower.h"
#include "../QcomRpmh.h"
#include <cassert>
#include <cerrno>
#include <cstring>
#include <thread>
#include <vector>

namespace {
using namespace nx_radio;
constexpr unsigned bt = SHENG_WCN_BLUETOOTH, wlan = SHENG_WCN_WLAN;
const char *keys[] = {"ldob15", "ldoc3", "ldok6", "smpc1", "smpc3", "smpc6", "smpc2", "smpi4"};
constexpr unsigned uv[] = {1800000, 1200000, 1800000, 1316000, 916000, 1864000, 976000, 940000};
uint8_t db[CmdDbSize];
void word(unsigned at, uint32_t value) {
    for (unsigned i = 0; i < 4; ++i) db[at + i] = uint8_t(value >> (8 * i));
}

struct Model {
    unsigned active = 0, failTake = 8, failDrop = 8;
    int denied = 0;
    std::vector<int> changes;
    unsigned index(const RadioSupply &rail, uint32_t address) {
        unsigned i = (address - 0x41000) / 0x100;
        assert(i < 8 && address == 0x41000 + i * 0x100);
        assert(std::strcmp(keys[i], rail.key) == 0 && uv[i] == rail.microvolts);
        return i;
    }
};
int check(void *ctx, unsigned radio, unsigned held) {
    auto &m = *static_cast<Model *>(ctx);
    assert(radio <= bt && held == m.active);
    return m.denied;
}
int take(void *ctx, const RadioSupply &rail, uint32_t address) {
    auto &m = *static_cast<Model *>(ctx);
    unsigned i = m.index(rail, address);
    assert(!(m.active & (1u << i)));
    if (m.failTake == i) return EIO;
    m.active |= 1u << i;
    m.changes.push_back(int(i + 1));
    return 0;
}
int drop(void *ctx, const RadioSupply &rail, uint32_t address) {
    auto &m = *static_cast<Model *>(ctx);
    unsigned i = m.index(rail, address);
    assert(m.active & (1u << i));
    if (m.failDrop == i) return ETIMEDOUT;
    m.active &= ~(1u << i);
    m.changes.push_back(-int(i + 1));
    return 0;
}
} // namespace

int main(int argc, char **) {
    auto get = sheng_wcn_power_get;
    auto put = sheng_wcn_power_put;
    auto owners = sheng_wcn_power_owners;
    assert(!owners() && get(2) == EINVAL && put(~0u) == EINVAL);
    assert(get(bt) == ENXIO && get(wlan) == ENXIO && !put(bt));
    Model m;
    // Deliberately interleave WLAN-only entries in the synthetic sequence.
    WcnProvider ops{&m, check, take, drop, argc == 1, {0, 1, 7, 6, 4, 5, 3, 2}};
    auto bind = [&] { return bindWcnPower(ops, db, sizeof(db)); };
    assert(bind() == ENXIO);
    word(4, QCOM_CMD_DB_MAGIC);
    word(8, 4);
    word(12, (8u << 16) | (8 * 24));
    for (unsigned i = 0; i < 8; ++i) {
        std::memcpy(db + 144 + 24 * i, keys[i], std::strlen(keys[i]));
        word(160 + 24 * i, 0x41000 + i * 0x100);
    }
    for (unsigned bad : {0u, 0x31000u, 0x41001u, 0x41100u, 0x41104u, 0x410f8u}) {
        word(160, bad);
        assert(bind() == ENXIO && get(bt) == ENXIO);
    }
    word(160, 0x41000);
    assert(bindWcnPower(ops, db, 144) == EINVAL);
    ops.drop = nullptr;
    assert(bind() == EINVAL);
    ops.drop = drop;
    if (ops.wlan) {
        ops.wlanOrder[0] = 7;
        assert(bind() == EINVAL);
        ops.wlanOrder[0] = 8;
        assert(bind() == EINVAL);
        ops.wlanOrder[0] = 0;
    }
    assert(!bind() && bind() == EBUSY && m.changes.empty());
    std::memset(db, 0, sizeof(db));
    m.denied = EBUSY;
    assert(get(bt) == EBUSY && m.changes.empty());
    m.denied = -1;
    assert(get(bt) == EIO && m.changes.empty());
    m.denied = 0;
    assert(!get(bt) && !get(bt) && owners() == 2 && m.active == 0x3f);
    assert(!put(bt) && !put(bt) && !owners() && !m.active);
    assert(m.changes == std::vector<int>({1, 2, 5, 4, 6, 3, -3, -6, -4, -5, -2, -1}));
    if (!ops.wlan) {
        assert(get(wlan) == ENXIO && !owners() && !m.active);
        return 0;
    }
    for (unsigned radio : {bt, wlan}) {
        for (unsigned i = 0; i < (radio == bt ? 6u : 8u); ++i) {
            m.failTake = i;
            m.changes.clear();
            assert(get(radio) == EIO && !owners() && !m.active);
            for (size_t j = 0; j < m.changes.size(); ++j)
                assert(m.changes[j] == -m.changes[m.changes.size() - j - 1]);
            m.failTake = 8;
            assert(!get(radio));
            m.failDrop = i;
            assert(put(radio) == ETIMEDOUT && owners() == (1u << radio));
            assert(get(radio) == EBUSY && get(1 - radio) == EBUSY);
            m.failDrop = 8;
            assert(!put(radio) && !owners() && !m.active);
        }
    }
    assert(!get(bt));
    m.failTake = 6;
    m.failDrop = 7;
    assert(get(wlan) == ETIMEDOUT && owners() == 2 && m.active == 0xbf);
    assert(get(wlan) == ETIMEDOUT && !get(bt) && m.active == 0xbf);
    m.failDrop = 8;
    assert(get(wlan) == EIO && owners() == 2 && m.active == 0x3f);
    m.failTake = 8;
    assert(!get(wlan) && owners() == 3 && m.active == 0xff);
    assert(!put(bt) && owners() == 1 && m.active == 0xff);
    assert(!put(wlan) && !owners() && !m.active);
    assert(!get(wlan) && !get(bt));
    m.failDrop = 7;
    assert(put(wlan) == ETIMEDOUT && owners() == 3 && m.active == 0xbf);
    assert(!get(bt) && put(bt) == EBUSY && get(wlan) == EBUSY);
    m.failDrop = 8;
    assert(!put(wlan) && owners() == 2 && m.active == 0x3f);
    assert(!put(bt) && !owners() && !m.active);
    auto cycle = [&](unsigned radio) {
        for (unsigned i = 0; i < 1000; ++i) {
            assert(!get(radio) && (owners() & (1u << radio)));
            assert(!put(radio));
        }
    };
    std::thread a(cycle, bt), b(cycle, wlan);
    a.join();
    b.join();
    assert(!owners() && !m.active);
}
