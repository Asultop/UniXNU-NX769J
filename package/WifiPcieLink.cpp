// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "WifiPcieLink.h"
#include "WcnPower.h"

namespace nx_wifi::pcie {
namespace {
// NX769J pineapple-pcie.dtsi, pineapple-kiwi-cnss.dtsi, gcc-pineapple.c
// and tcsrcc-pineapple.c. Both saved trees give the same RC0 windows.
constexpr uint32_t gcc = 0x16b000, clkref = 0x1ff1100;
constexpr uint32_t wlan = 0xf110000, perst = 0xf15e000;
constexpr uint32_t parf = 0x1c00000, phy = 0x1c06000;
constexpr uint32_t dbi = 0x60000000, elbi = 0x60000f20;
constexpr uint32_t atu = 0x60001000, cfg = 0x60100000;
constexpr uint32_t high = 1u << 31;
static_assert(transport::rid == 0x100 && transport::sid == 0x1401);
static_assert(sizeof(transport::nx769jWifiPhySequence) / sizeof(transport::Nx769jWifiPhyWord) == 114);
Lease lease;
Stage state;

bool owned() {
    return lease.owned(lease.context);
}

bool read(uint32_t pa, uint32_t &v, unsigned width = 4) {
    return owned() && lease.read(lease.context, pa, width, v);
}

bool write(uint32_t pa, uint32_t value, unsigned width = 4) {
    return owned() && lease.write(lease.context, pa, width, value);
}

bool check(uint32_t pa, uint32_t mask, uint32_t expected, unsigned attempts = 1) {
    for (unsigned i = 0; i < attempts; ++i) {
        uint32_t v;
        if (!read(pa, v) || v == UINT32_MAX) return false;
        if ((v & mask) == expected) return true;
        if (i + 1 < attempts) lease.delayUs(lease.context, 10);
    }
    return false;
}

bool update(uint32_t pa, uint32_t mask, uint32_t bits) {
    uint32_t old;
    return read(pa, old) && old != UINT32_MAX && write(pa, (old & ~mask) | bits) &&
           check(pa, mask, bits);
}

bool powered() {
    // No PARF, DBI, QMP or config reads until both GDSCs, reference clock,
    // slave, master, CFG, AUX, Q2A and PHY rate change branches are live.
    if (!check(gcc + 4, high | 1, high) || !check(gcc + 0x1000, high | 1, high) ||
        !check(clkref, 1, 1) || !check(gcc, 1, 0) || !check(gcc + 0x101c, 1, 0))
        return false;
    constexpr unsigned offsets[] = {0x20, 0x2c, 0x38, 0x3c, 0x1c, 0x54};
    for (unsigned offset : offsets) if (!check(gcc + offset, high, 0)) return false;
    return true;
}

bool up() {
    // NX769J msm_pcie_link_train requires XMLH_LINK_UP and DLL active.
    return check(elbi + 8, 0x400, 0x400) && check(dbi + 0x80, 1u << 29, 1u << 29);
}

bool train() {
    state = Stage::Clocks;
    if (!powered() || !check(gcc + 0x70, 3, 2)) return false;
    state = Stage::Reset;
    if (!check(wlan, 0x23c, 0x200) || !check(wlan + 4, 2, 2) ||
        !check(perst, 0x23c, 0x200) || !check(perst + 4, 2, 0) ||
        !check(perst + 0x1000, 0x23c, 4) || !check(perst + 0x2000, 0x23c, 0)) return false;

    state = Stage::Controller;
    // Require a cold controller. Do not retrain an inherited link.
    if (!check(parf + 0x1b0, 0x100, 0) || !write(parf + 0x1000, 4) ||
        !update(parf + 0x40, 1, 0) || !write(parf + 0x350, 0) ||
        !write(parf, 0x365e) || !update(parf + 0x174, 16, 16) ||
        !write(parf + 0x358, 0x4000000) ||
        !update(parf + 0x1a8, high, high)) return false;
    state = Stage::Phy;
    for (const auto &word : transport::nx769jWifiPhySequence) {
        if (word.offset >= 0x2000 || (word.offset & 3) || word.delay > 1000 ||
            !write(phy + word.offset, word.value)) return false;
        if (word.delay) lease.delayUs(lease.context, word.delay);
    }
    if (!check(phy + 0x214, 64, 0, 2000)) return false;
    state = Stage::Pipe;
    if (!update(gcc + 0x70, 3, 0) || !check(gcc + 0x48, high, 0, 1000) ||
        !check(dbi, 0xffff, 0x17cb) || !check(dbi + 4, 7, 0) ||
        !check(atu + 4, high, 0) || !check(atu + 0x204, high, 0)) return false;

    state = Stage::Training;
    // Hold reset beyond the FDT's 10 ms endpoint latency and allow a cold
    // power-up interval before deasserting PERST#. Leave BT_EN untouched.
    lease.delayUs(lease.context, 100000);
    if (!powered() || !update(perst + 4, 2, 2)) return false;
    lease.delayUs(lease.context, 20000);
    if (!update(dbi + 0x80c, 0x1f00, 0x100) || !update(parf + 0x1b0, 0x100, 0x100))
        return false;
    for (unsigned i = 0; i < 1000; ++i) {
        uint32_t link;
        if (!read(elbi + 8, link) || link == UINT32_MAX) return false;
        if ((link & 0x400) && up()) return true;
        lease.delayUs(lease.context, 1000);
    }
    return false;
}

constexpr unsigned sidSlot() {
    // crc8_populate_msb(7) over the big-endian requester ID, as in pci-msm.c.
    uint8_t hash = 0;
    for (unsigned j = 0; j < 2; ++j) {
        hash ^= uint8_t(transport::rid >> (j ? 0 : 8));
        for (unsigned i = 0; i < 8; ++i)
            hash = uint8_t((hash << 1) ^ (hash & 0x80 ? 7 : 0));
    }
    return hash;
}

bool route() {
    state = Stage::Route;
    // The RC has only 00:00.0 (all-zero entry) and 01:00.0. Reject stale
    // or foreign routes instead of clearing the entire PARF table.
    static_assert(sidSlot() == 0x15);
    for (unsigned i = 0; i < 256; ++i)
        if (!check(parf + 0x2000 + i * 4, UINT32_MAX, 0)) return false;
    constexpr uint32_t entry = parf + 0x2000 + sidSlot() * 4;
    constexpr uint32_t value = (transport::rid << 16) | ((transport::sid - 0x1400) << 8);
    return write(entry, value) && check(entry, UINT32_MAX, value) &&
           update(parf + 0x2c00, 1, 0);
}

bool outbound(unsigned region, uint32_t base, uint32_t size, uint32_t target, uint32_t type) {
    const uint32_t window = atu + region * 0x200;
    const uint32_t words[][2] = {{8, base}, {12, 0}, {16, base + size - 1}, {32, 0},
                                  {20, target}, {24, 0}, {0, type}};
    for (const auto &word : words) {
        if (!write(window + word[0], word[1]) ||
            !check(window + word[0], UINT32_MAX, word[1])) return false;
    }
    return write(window + 4, high) && check(window + 4, high, high, 100);
}

bool enumerate(const transport::Resources &r) {
    state = Stage::Config;
    if (!update(dbi + 0x18, 0xffffff, 0x10100) ||
        !outbound(0, cfg, 0x100000, transport::rid << 16, 4)) return false;
    state = Stage::Endpoint;
    uint32_t id = 0;
    for (unsigned i = 0; i < 40; ++i) {
        if (!up() || !read(cfg, id)) return false;
        if (id == 0x110717cb) break;
        if (id != UINT32_MAX && id != 0xffff0001) return false;
        lease.delayUs(lease.context, 5000);
    }
    uint32_t command, original, upper;
    if (id != 0x110717cb || !read(cfg + 4, command, 2) || (command & 7) ||
        !read(cfg + 16, original) || (original & 7) != 4 ||
        !read(cfg + 20, upper) || upper) return false;

    state = Stage::Bar;
    // Size both halves with memory decoding and bus mastering disabled.
    // A failed access requires a cold reset through withdraw, never reuse.
    uint32_t mask, maskHigh;
    if (!write(cfg + 16, UINT32_MAX) || !write(cfg + 20, UINT32_MAX) ||
        !read(cfg + 16, mask) || !read(cfg + 20, maskHigh) ||
        !write(cfg + 20, upper) || !write(cfg + 16, original) ||
        maskHigh != UINT32_MAX || mask != (~(r.barBytes - 1) | (original & 15))) return false;
    const uint32_t bridge = ((r.barAddress + r.barBytes - 1) & 0xfff00000) |
                            (r.barAddress >> 16);
    const uint32_t bar = r.barAddress | (original & 15);
    uint32_t root;
    if (!outbound(1, r.barAddress, r.barBytes, r.barAddress, 0) ||
        !write(dbi + 0x20, bridge) || !check(dbi + 0x20, UINT32_MAX, bridge) ||
        !read(dbi + 4, root, 2) || (root & 7) || !write(dbi + 4, root | 6, 2) ||
        !check(dbi + 4, 7, 6) || !up() || !write(cfg + 16, bar) ||
        !check(cfg + 16, UINT32_MAX, bar) || !check(cfg + 20, UINT32_MAX, 0) ||
        !write(cfg + 4, command | 2, 2) || !check(cfg + 4, 7, 2)) return false;
    state = Stage::Ready;
    return true;
}

bool accessible(int offset, int width) {
    return state == Stage::Ready && (width == 1 || width == 2 || width == 4) &&
           offset >= 0 && offset <= 4096 - width && !(offset & (width - 1)) && up();
}
} // namespace

Stage stage() { return state; }

bool install(const Lease &candidate) {
    if (lease.reserve || !candidate.reserve || !candidate.owned || !candidate.withdraw ||
        !candidate.read || !candidate.write || !candidate.delayUs) return false;
    lease = candidate;
    return true;
}

bool acquire(transport::Resources &r) {
    if (!lease.reserve || state != Stage::Idle || !(sheng_wcn_power_owners() & 1)) return false;
    state = Stage::Reserve;
    if (!lease.reserve(lease.context, r)) return false;
    r.read = [](int offset, int width, uint32_t *v) {
        return v && accessible(offset, width) && read(cfg + offset, *v, width) ? 0 : -1;
    };
    r.write = [](int offset, int width, uint32_t v) {
        return accessible(offset, width) && write(cfg + offset, v, width) ? 0 : -1;
    };
    return transport::valid(r) && !(uintptr_t(r.bar) & 3) && train() && route() && enumerate(r);
}

bool release() {
    if (state == Stage::Idle || state == Stage::Released) return true;
    if (state == Stage::Quarantined) return false;
    state = lease.withdraw(lease.context) ? Stage::Released : Stage::Quarantined;
    return state == Stage::Released;
}

#ifdef KERNEL
Result start(const Lease &ops, void (*wake)(), const nw_wifi_events &events) {
    if (!wake || !install(ops)) return Result::Invalid;
    const Result result = nx_wifi::start(Link{acquire, release, wake}, events);
    if (state == Stage::Idle) lease = {};
    return result;
}
#endif
} // namespace nx_wifi::pcie
