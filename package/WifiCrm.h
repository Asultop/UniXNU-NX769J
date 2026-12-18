// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J PCIe0, pcie_crm_hw_0. References in NX769J Android f2200890:
// pci-msm.c, pineapple.c, icc-rpmh.c, bcm-voter.c, crm.c and soc/qcom/tcs.h.
#pragma once
#include <stddef.h>
#include <stdint.h>
#include "QcomRpmh.h"

namespace nx_wifi::crm {
constexpr uint32_t Base = 0x1d01000, Size = 0x3000;
constexpr uint32_t ClockBase = 0x1d05000, ClockSize = 0x2000;
constexpr uint32_t SmBase = 0x1d07000, SmSize = 0x2000; // RC0 subset only
constexpr unsigned CurrentPerf = ClockBase - Base + 0xc;
constexpr unsigned Busy = 0x1000, Update = 0x1020;
constexpr unsigned States = 5, MaxPerf = 8, MaxBw = 16;

struct Bank {
    uint32_t perf[States][MaxPerf], bw[States][MaxBw];
};
struct Baseline {
    uint32_t version, cfg1, cfg2, enable, active, currentPerf;
    Bank bank[2];
};
struct Grant {
    void *context;
    // Pin the same exclusive HW DRV0 grant across both switches and unwind.
    // Exclude IPA changes, other writers and clock or mapping revocation.
    bool (*owned)(void *);
    // Independently authenticate this boot's baseline and command DB, route,
    // running RC0 CESTA program and reference clocks before voting. For
    // cold adoption the independent client owner authorizes the earlier
    // read-only survey. A register snapshot alone cannot authorize access.
    bool (*authenticate)(void *, const Baseline &, const uint8_t *, size_t);
    Baseline prior;
};
struct Io {
    void *context;
    // Ordered 32-bit accesses, byte offsets from Base. CurrentPerf is the
    // only read outside Size. Map the separate ClockBase window read-only.
    bool (*read)(void *, unsigned, uint32_t &);
    bool (*write)(void *, unsigned, uint32_t);
    void (*delayUs)(void *, unsigned);
};

namespace detail {
constexpr unsigned perf[] = {0x200, 0x240, 0x280, 0x800, 0x840};
constexpr unsigned bw[] = {0x2c0, 0x340, 0x880, 0x900, 0x980};
// 5003 -> 5515 -> 5002 -> 5514 -> 5001 -> 5512. The CRM index is
// independent of the command DB address and the fabric voter list order.
struct Bcm {
    char name[8];
    unsigned index, bus, channels;
    bool enable;
};
constexpr Bcm path[] = {
    {"SN4", 3, 16, 1, false}, {"SH1", 2, 16, 1, true},
    {"SH0", 1, 16, 4, false}, {"MC0", 0, 4, 4, false}, {"ACV", 5, 4, 4, true}
};
constexpr uint32_t Flags = 0x60000000, Mask = 0x3fff;
inline uint32_t le16(const uint8_t *p) { return p[0] | uint32_t(p[1]) << 8; }
inline uint32_t le32(const uint8_t *p) { return le16(p) | le16(p + 2) << 16; }

inline uint32_t scaled(unsigned kbps, unsigned width, unsigned divisor, unsigned unit) {
    // bcm_div truncates, keeping a positive sub-unit request at one.
    const uint64_t raw = uint64_t(kbps) * width / divisor;
    const uint64_t vote = (raw ? raw : 1) * 1000 / unit;
    return vote > Mask ? Mask : vote ? uint32_t(vote) : 1;
}

// Read raw BCM aux records. The ARC level parser stops at embedded zero
// halfwords, which are legal inside a BCM unit or width.
inline bool bandwidth(const uint8_t *db, size_t bytes, uint32_t (&votes)[6]) {
    if (!db || bytes < 144 || le32(db + 4) != QCOM_CMD_DB_MAGIC) return false;
    uint32_t addresses[6]{};
    for (unsigned s = 0; s < 8; ++s) {
        const auto *slave = db + 8 + s * 16;
        if (!le16(slave)) break;
        const size_t heads = 144 + le16(slave + 2), data = 144 + le16(slave + 4);
        const unsigned count = le16(slave + 6);
        if (heads + 24 * count > bytes) return false;
        for (unsigned n = 0; n < count; ++n) {
            const auto *entry = db + heads + 24 * n;
            for (const auto &b : path) {
                unsigned k = 0;
                while (k < 8 && entry[k] == uint8_t(b.name[k])) ++k;
                if (k != 8) continue;
                const uint32_t address = le32(entry + 16);
                const size_t at = data + le16(entry + 22);
                if (le16(slave) != 5 || ((address >> 16) & 7) != 5 || (address & 3) ||
                    addresses[b.index] || le16(entry + 20) != 8 || at + 8 > bytes ||
                    at < heads + count * 24) return false;
                for (auto a : addresses) if (address == a) return false;
                addresses[b.index] = address;
                const auto unit = le32(db + at), width = le16(db + at + 4);
                const unsigned u = unit ? unit : 1, w = width ? width : 1;
                const auto x = b.enable ? 0 : scaled(500, w, b.bus * b.channels, u);
                const auto y = b.enable ? 1 : scaled(800, w, b.bus, u);
                votes[b.index] = Flags | (x << 14) | y;
            }
        }
    }
    for (const auto &b : path) if (!addresses[b.index]) return false;
    return true;
}

inline uint32_t merge(uint32_t prior, uint32_t vote, unsigned index) {
    if (index == 2 || index == 5) return prior | vote;
    const uint32_t x = Mask << 14;
    return Flags | ((prior & x) > (vote & x) ? prior & x : vote & x) |
                   ((prior & Mask) > (vote & Mask) ? prior & Mask : vote & Mask);
}
} // namespace detail

// Hardware ownership, clock access and exclusion of IPA and all other
// writers must already be pinned by the PCIe claim. Only accept a running
// stock state manager and a reversible, empty, published HW0 channel.
// Neither the SM program nor an uninitialized channel is provisioned here.
namespace cold {
// NX769J qcom,pcie-sm-seq and qcom,pcie-sm-branch-seq. PWR_CTRL and
// PWR_MASK offsets are from pci-msm-drv.pcie_sm_regs in the stock cmdline.
constexpr uint32_t program[] = {
    0x1c018081, 0x70074002, 0x50028000, 0x28007003, 0x80804002,
    0x70021c01, 0x18001802, 0x70005000, 0x10004000, 0x80814002,
    0x18001c01, 0x1c018080, 0x100
};
constexpr uint32_t branches[] = {4, 0x1c, 0x24, 0x2c, 0, 0, 0};

inline bool vacant(const Grant &g) {
    static constexpr Baseline empty{};
    return !g.context && !g.owned && !g.authenticate &&
           !__builtin_memcmp(&g.prior, &empty, sizeof(empty));
}

template<class IO>
bool sample(IO &io, Baseline &b) {
    auto read = [&](uint32_t pa) { return io.pinned() ? io.read(pa) : UINT32_MAX; };
    auto running = [&] {
        const auto start = read(SmBase + 0x1090);
        return start != UINT32_MAX && (start & 1) && !read(SmBase + 0x1040) &&
               !read(SmBase + 0x1048);
    };
    if (!running()) return false;
    unsigned off = 0;
    for (auto word : program) {
        if (read(SmBase + off) != word) return false;
        off += 4;
    }
    off = 0x1000;
    for (auto word : branches) {
        if (read(SmBase + off) != word) return false;
        off += 4;
    }
    b = {};
    b.enable = read(Base + 12);
    if (b.enable != 1) return false;
    b.version = read(Base);
    b.cfg1 = read(Base + 4);
    b.cfg2 = read(Base + 8);
    const auto np = (b.cfg1 >> 8) & 15, nb = (b.cfg2 >> 26) & 31;
    // crm.c: 5 power states, 2 channels, 2 HW clients and 1 SW client.
    if (!b.version || b.version == UINT32_MAX || (b.cfg1 & 0xff00ff) != 0x120025 ||
        !(b.cfg1 & (15u << 24)) ||
        !np || np > MaxPerf || nb < 6 || nb > MaxBw) return false;
    b.active = read(Base + Update);
    b.currentPerf = read(Base + CurrentPerf);
    if ((b.active != 1 && b.active != 2) || b.currentPerf || read(Base + Busy) != b.active)
        return false;
    for (unsigned c = 0; c < 2; ++c) {
        for (unsigned s = 0; s < States; ++s) {
            for (unsigned i = 0; i < np; ++i) {
                auto &v = b.bank[c].perf[s][i];
                v = read(Base + detail::perf[s] + 4 * (c * np + i));
                if (v) return false;
            }
            for (unsigned i = 0; i < nb; ++i) {
                auto &v = b.bank[c].bw[s][i];
                v = read(Base + detail::bw[s] + 4 * (c * nb + i));
                // Preserve the precise valid/commit encoding of empty
                // votes. Unrelated entries must survive a switch unchanged.
                if (v && v != (1u << 29) && v != detail::Flags) return false;
                if (c && (i == 4 || i >= 6) && v != b.bank[0].bw[s][i]) return false;
            }
        }
    }
    return read(Base + Update) == b.active && read(Base + Busy) == b.active &&
           !read(Base + CurrentPerf) && running() && io.pinned();
}

template<class IO>
bool adopt(IO &io, Grant &grant, const uint8_t *db, size_t bytes) {
    uint32_t votes[6]{};
    if (!vacant(grant) || !io.pinned() || !detail::bandwidth(db, bytes, votes)) return false;
    auto check = [](void *ctx, const Baseline &prior, const uint8_t *data, size_t length) {
        auto &owner = *static_cast<IO *>(ctx);
        Baseline observed{};
        return owner.pinned() && owner.sameCommands(data, length) &&
               sample(owner, observed) && !__builtin_memcmp(&prior, &observed, sizeof(prior));
    };
    if (!sample(io, grant.prior) || !check(&io, grant.prior, db, bytes)) {
        grant = {};
        return false;
    }
    grant.context = &io;
    grant.owned = [](void *ctx) { return static_cast<IO *>(ctx)->pinned(); };
    grant.authenticate = check;
    return true;
}
} // namespace cold

// Single non-reentrant worker. Never copy an active lease. Keep both contexts
// and mappings pinned until release succeeds, including after a failed d0().
class Lease {
    enum Phase { Idle, Bandwidth, D0, Quarantine };
    Phase phase = Idle;
    Io io{};
    Grant grant{};
    uint32_t votes[6]{};
    unsigned source = 0, perfCount = 0, bwCount = 0;

    bool held() const { return grant.owned(grant.context); }
    bool read(unsigned off, uint32_t &v) const {
        return held() && io.read(io.context, off, v) && v != UINT32_MAX;
    }
    bool equal(unsigned off, uint32_t value) const {
        uint32_t v;
        return read(off, v) && v == value;
    }
    bool selected(unsigned channel) const {
        return equal(Update, 1u << channel) && equal(Busy, 1u << channel);
    }
    bool geometry() const {
        const auto &b = grant.prior;
        return equal(0, b.version) && equal(4, b.cfg1) && equal(8, b.cfg2) && equal(12, b.enable);
    }
    bool valid() const {
        const auto &b = grant.prior;
        // A never-published channel has no documented inverse operation.
        if (!b.version || !b.enable || b.currentPerf > 5 || (b.active != 1 && b.active != 2) ||
            (b.cfg1 & 255) != 0x25 || ((b.cfg1 >> 16) & 15) != 2 ||
            !perfCount || perfCount > MaxPerf || bwCount < 6 || bwCount > MaxBw) return false;
        for (unsigned s = 0; s < States; ++s) {
            for (unsigned i = 0; i < perfCount; ++i) {
                const auto a = b.bank[0].perf[s][i], z = b.bank[1].perf[s][i];
                const unsigned limit = i ? 7 : 5; // RC0 levels stop at Gen4.
                if (a > limit || z > limit || ((i || s >= 2) && a != z)) return false;
            }
            for (unsigned i = 0; i < bwCount; ++i) {
                const auto a = b.bank[0].bw[s][i], z = b.bank[1].bw[s][i];
                if (((a | z) & 0x90000000u) || (a && !(a & (1u << 29))) ||
                    (z && !(z & (1u << 29))) || ((i == 4 || i > 5) && a != z)) return false;
            }
        }
        return true;
    }

    // DRV0 offsets from crm_get_offset. Never write IP0, another PERF
    // resource or a state that does not belong to this route.
    template<class Visit>
    bool walk(unsigned channel, Phase image, Visit visit) const {
        const auto &bank = grant.prior.bank[image == Idle ? channel : source];
        const auto &original = grant.prior.bank[channel];
        for (unsigned s = 0; s < States; ++s) {
            for (unsigned i = 0; i < perfCount; ++i) {
                uint32_t value = bank.perf[s][i];
                // Three qcom,bw-scale rows plus PERF_LVL_L1SS.
                if (image == D0 && !i && s < 2 && value < 4) value = 4;
                if (!visit(detail::perf[s] + 4 * (channel * perfCount + i), value, original.perf[s][i]))
                    return false;
            }
            for (unsigned i = 0; i < bwCount; ++i) {
                uint32_t value = bank.bw[s][i];
                if (image != Idle && i < 6 && i != 4)
                    value = detail::merge(value, s < 2 ? votes[i] : detail::Flags, i);
                if (!visit(detail::bw[s] + 4 * (channel * bwCount + i), value, original.bw[s][i]))
                    return false;
            }
        }
        return true;
    }
    bool matches(unsigned ch, Phase image) const {
        return walk(ch, image, [&](unsigned reg, uint32_t v, uint32_t) { return equal(reg, v); });
    }
    bool check(unsigned active, Phase current, Phase other) const {
        return geometry() && selected(active) && matches(active, current) &&
               matches(active ^ 1, other) && selected(active) && held();
    }
    bool quarantine() {
        phase = Quarantine;
        return false;
    }
    bool publish(unsigned ch) {
        if (!selected(ch ^ 1) || !held() || !io.write(io.context, Update, 1u << ch))
            return quarantine();
        for (unsigned n = 0; n < 100; ++n) {
            uint32_t busy;
            if (!equal(Update, 1u << ch) || !read(Busy, busy)) return quarantine();
            if (busy == (1u << ch)) return true;
            io.delayUs(io.context, 100);
        }
        return quarantine(); // A delayed switch could still consume either bank.
    }
    bool waitPerf(bool up) const {
        for (unsigned n = 0; n < 1000; ++n) {
            uint32_t value;
            if (!read(CurrentPerf, value) || value > 5) return false;
            if (up ? value >= 4 : value == grant.prior.currentPerf) return true;
            io.delayUs(io.context, 100);
        }
        return false;
    }

    // Stage into a verified inactive bank. Track attempts before issuing
    // writes, since a failed callback can still have reached the register.
    bool stage(unsigned active, Phase current, Phase next) {
        const unsigned ch = active ^ 1;
        if (!check(active, current, Idle)) return current == Idle ? false : quarantine();
        struct Change { unsigned reg; uint32_t before, after; };
        Change changes[States * 5 + 2];
        unsigned count = 0;
        const bool staged = walk(ch, next, [&](unsigned reg, uint32_t value, uint32_t prior) {
            if (!equal(reg, prior)) return false;
            if (prior == value) return true;
            if (count == States * 5 + 2 || !selected(active) || !held()) return false;
            changes[count++] = {reg, prior, value};
            return io.write(io.context, reg, value) && equal(reg, value);
        });
        if (staged && check(active, current, next)) return publish(ch);
        if (!geometry() || !selected(active) || !matches(active, current)) return quarantine();
        while (count) {
            const auto &c = changes[--count];
            uint32_t value;
            if (!read(c.reg, value)) return quarantine();
            if (value == c.before) continue;
            if (value != c.after || !selected(active) || !held() ||
                !io.write(io.context, c.reg, c.before) || !equal(c.reg, c.before))
                return quarantine();
        }
        if (!check(active, current, Idle)) return quarantine();
        return false;
    }
    bool restore(unsigned active, Phase current, Phase inactive) {
        const unsigned ch = active ^ 1;
        return check(active, current, inactive) &&
            walk(ch, inactive, [&](unsigned reg, uint32_t v, uint32_t value) {
                return equal(reg, v) && (v == value || (selected(active) && held() &&
                        io.write(io.context, reg, value) && equal(reg, value)));
            }) && check(active, current, Idle);
    }

public:
    Lease() = default;
    Lease(const Lease &) = delete;
    Lease &operator=(const Lease &) = delete;
    bool quarantined() const { return phase == Quarantine; }
    bool owned() const { return (phase == Bandwidth || phase == D0) && held(); }

    // After GDSC, before GCC. The DB and input structs are borrowed only
    // for this call. Failure leaves no changes unless quarantined.
    bool claim(const Grant &g, const Io &bus, const uint8_t *db, size_t bytes,
               unsigned master, unsigned slave) {
        if (phase != Idle || master != 5003 || slave != 5512 || !g.owned ||
            !g.authenticate || !bus.read || !bus.write || !bus.delayUs || !db) return false;
        grant = g;
        io = bus;
        perfCount = (grant.prior.cfg1 >> 8) & 15;
        bwCount = (grant.prior.cfg2 >> 26) & 31;
        source = grant.prior.active == 2 ? 1 : 0;
        if (!valid() || !held() || !grant.authenticate(grant.context, grant.prior, db, bytes) ||
            !detail::bandwidth(db, bytes, votes) || !equal(CurrentPerf, grant.prior.currentPerf) ||
            !stage(source, Idle, Bandwidth)) return false;
        phase = Bandwidth;
        return check(source ^ 1, Bandwidth, Idle) || quarantine();
    }
    // After clocks, before reset. On failure quiesce the port and release.
    bool d0() {
        if (phase != Bandwidth || !stage(source ^ 1, Bandwidth, D0)) return false;
        phase = D0;
        return waitPerf(true) && check(source, D0, Bandwidth);
    }
    // After DMA and port quiescence, before clock teardown. This also
    // handles an acknowledged D0 switch followed by a PERF_OL timeout.
    bool leaveD0() {
        if (phase == Idle || phase == Bandwidth) return true;
        if (phase == Quarantine) return false;
        if (!check(source, D0, Bandwidth) || !publish(source ^ 1) ||
            !waitPerf(false) || !restore(source ^ 1, Bandwidth, D0))
            return quarantine();
        phase = Bandwidth;
        return true;
    }
    // After clocks, before GDSCs. Drop bandwidth on the original bank.
    bool release() {
        if (phase == Idle) return true;
        if (!leaveD0()) return false;
        if (!check(source ^ 1, Bandwidth, Idle) || !publish(source) ||
            !restore(source, Idle, Bandwidth) || !waitPerf(false) ||
            !check(source, Idle, Idle)) return quarantine();
        phase = Idle;
        return true;
    }
};
} // namespace nx_wifi::crm
