// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J apps DRV2 v3.2. The caller holds appsDrv2(Modem) and the
// platform grant across the entire vote and withdrawal sequence.
#pragma once
#include <stdint.h>

namespace nx_mpss {
struct TcsWord { uint32_t address, data, wait; };
enum class TcsResult { Done, Busy, Unknown };

namespace modem_tcs {
constexpr unsigned Irq = 0xd00, Pending = Irq + 4, Clear = Irq + 8;
constexpr unsigned Stride = 0x2a0, Base = Irq + Stride, Bit = 2;
constexpr unsigned Wait = Base + 0x20, Control = Base + 0x24, Idle = Base + 0x28;
constexpr unsigned Enable = Base + 0x2c, First = Base + 0x34, Step = 24;
constexpr unsigned Mode = 1u << 16, Trigger = 1u << 24;
constexpr unsigned Valid = 1u << 29, Commit = 1u << 30, Payload = 0x0fffffff;

// Active BCM order and VCD membership from the pineapple interconnect
// and CMD-DB. Within a VCD only the last changed vote commits and waits.
inline bool allowed(const TcsWord *words, unsigned count) {
    if (!words || !count || count > 7) return false;
    if (count == 1 && words->wait == 1) {
        switch (words->address) {
        case 0x300d0: return words->data <= 3; // xo.lvl
        case 0x30000: return words->data <= 9; // cx.lvl
        case 0x30060: return words->data <= 6; // mss.lvl
        }
    }
    constexpr unsigned addr[] = {0x50000, 0x50008, 0x50004, 0x5001c, 0x50010, 0x50034, 0x50068};
    constexpr unsigned vcd[] = {0, 1, 1, 3, 3, 6, 12};
    unsigned id = 0;
    for (unsigned i = 0; i < count; ++i, ++id) {
        const auto &w = words[i];
        while (id < 7 && addr[id] != w.address) ++id;
        if (id == 7 || (w.data & ~(Payload | Valid | Commit))) return false;
        const unsigned xy = w.data & Payload;
        if (bool(w.data & Valid) != bool(xy)) return false;
        if ((id == 0 || id == 2 || id == 4) && !xy) return false; // MC0, SH0, SN0 keepalive
        if (id == 1 && xy > 1) return false; // SH1 enable
        if (id == 6 && xy > 1 && xy != 3) return false; // ACV enable/performance
        const bool tail = i + 1 == count || id == 6 || vcd[id] != vcd[id + 1] ||
                          words[i + 1].address != addr[id + 1];
        if (bool(w.data & Commit) != tail || w.wait != unsigned(tail)) return false;
    }
    return true;
}

template<class Bus>
class Batch {
    Bus &bus;
    bool lost = false;
    struct Command { uint32_t msg, address, data; };
    Command saved[7]{}, next[7]{};
    uint32_t priorIrq = 0, priorWait = 0, priorControl = 0;
    unsigned count = 0, wait = 0, enabled = 0;

    bool owned() {
        if (!lost && !bus.owned()) lost = true;
        return !lost;
    }
    uint32_t read(unsigned offset) { return owned() ? bus.read(offset) : ~0u; }
    bool set(unsigned offset, uint32_t value) {
        if (!owned()) return false;
        bus.write(offset, value);
        return read(offset) == value && owned();
    }
    bool idle(unsigned mask, unsigned pending = 0) {
        if (read(0) != 0x30200 || (read(Pending) & 7) != pending) return false;
        for (unsigned i = 0; i < 3; ++i) {
            const unsigned slot = Irq + i * Stride;
            if (read(slot + 0x28) != 1 || read(slot + 0x2c) != (i == 1 ? mask : 0) ||
                (read(slot + 0x24) & Trigger)) return false;
        }
        return (read(Pending) & 7) == pending && owned();
    }
    bool same(const Command *commands) {
        for (unsigned i = 0; i < count; ++i) {
            const unsigned at = First + Step * i;
            const auto &c = commands[i];
            if (read(at) != c.msg || read(at + 4) != c.address || read(at + 8) != c.data) return false;
        }
        return true;
    }
    bool program(unsigned i, const Command &c) {
        const unsigned at = First + Step * i;
        return set(at, c.msg) && set(at + 4, c.address) && set(at + 8, c.data);
    }
    bool baseline() {
        return idle(0) && read(Irq) == priorIrq && read(Control) == priorControl &&
            read(Wait) == priorWait && same(saved) && idle(0);
    }
    bool capture() {
        if (!idle(0)) return false;
        priorIrq = read(Irq);
        priorControl = read(Control);
        priorWait = read(Wait);
        if (priorIrq == ~0u || (priorIrq | Bit) == ~0u || (priorControl & ~Mode) ||
            priorWait > 0xffff) return false;
        for (unsigned i = 0; i < count; ++i) {
            const unsigned at = First + Step * i;
            auto &c = saved[i];
            c = {read(at), read(at + 4), read(at + 8)};
            if (c.msg == ~0u || c.address == ~0u || c.data == ~0u) return false;
        }
        return baseline();
    }
    bool armed() {
        return same(next) && read(Wait) == wait && read(Enable) == enabled &&
            read(Irq) == (priorIrq | Bit) && owned();
    }
    bool complete() {
        if (read(Idle) != 1) return false;
        for (unsigned i = 0; i < count; ++i)
            if ((read(First + Step * i + 12) & ~1u) != 0x10100) return false;
        return true;
    }
    bool retire() {
        if (!armed() || (read(Control) & ~Trigger) != Mode || !complete() ||
            (read(Pending) & 7) != Bit || !set(Control, Mode) || !set(Control, 0) ||
            !set(Enable, 0) || !set(Wait, 0) || !idle(0, Bit)) return false;
        // Clear only the fresh TCS1 completion. Never acknowledge a sibling.
        bus.write(Clear, Bit);
        if (!idle(0) || !same(next) || read(Irq) != (priorIrq | Bit)) return false;
        for (unsigned i = count; i-- > 0;)
            if (!program(i, saved[i])) return false;
        if (!set(Wait, priorWait) || !set(Control, priorControl) ||
            read(Irq) != (priorIrq | Bit) || !set(Irq, priorIrq)) return false;
        return baseline();
    }

public:
    explicit Batch(Bus &b) : bus(b) {}
    TcsResult run(const TcsWord *words, unsigned n) {
        if (!owned()) return TcsResult::Unknown;
        if (!allowed(words, n)) return TcsResult::Busy;
        count = n;
        enabled = (1u << n) - 1;
        for (unsigned i = 0; i < n; ++i) {
            // rpmh_write_batch uses per-command response requests.
            const auto &w = words[i];
            next[i] = {w.wait ? 0x10108u : 0x10008u, w.address, w.data};
            wait |= w.wait << i;
        }
        if (!capture()) return owned() ? TcsResult::Busy : TcsResult::Unknown;
        // From the first store, a failure quarantines the entire lease.
        if (!set(Control, 0)) return TcsResult::Unknown;
        for (unsigned i = 0; i < n; ++i)
            if (!program(i, next[i])) return TcsResult::Unknown;
        if (!set(Wait, wait) || !set(Enable, enabled) || read(Irq) != priorIrq ||
            !set(Irq, priorIrq | Bit) || !set(Control, Mode) || !armed() ||
            read(Control) != Mode || !idle(enabled)) return TcsResult::Unknown;
        bus.write(Control, Mode | Trigger);
        for (unsigned i = 0; i < 2000; ++i) {
            const uint32_t pending = read(Pending);
            if (read(0) != 0x30200 || (pending & 5) || !owned()) return TcsResult::Unknown;
            if ((pending & Bit) && complete()) return retire() ? TcsResult::Done : TcsResult::Unknown;
            if (!owned()) return TcsResult::Unknown;
            if (i + 1 < 2000) bus.delay(10);
        }
        return TcsResult::Unknown;
    }
};
} // namespace modem_tcs

// Busy means no stores. Unknown requires the caller to keep the reservation
// and the prior vote state pinned. Done includes restoration of the disabled
// TCS slot. Withdrawal of completed resource votes belongs to the caller.
template<class Bus>
TcsResult issueTcs(Bus &bus, const TcsWord *words, unsigned count) {
    return modem_tcs::Batch<Bus>(bus).run(words, count);
}
} // namespace nx_mpss
