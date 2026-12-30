// SPDX-License-Identifier: BSD-2-Clause-Patent
// SM8650 Apps DRV2, active TCS1. The caller owns the AP reservation and
// chooses the exact allowed batch. This code never derives permission
// from the previous register contents or from a read response.
#pragma once
#include "ProxyPower.h"
#include "AdspBandwidth.h"

namespace nx769j_power {
template<class Port>
class AdspBcmSlot {
    using A = AdspBandwidth;
    using B = AdspBcm;
    using Reply = B::Reply;
    using Batch = B::Batch;
    static constexpr uint32_t id = 0x30200, bit = 2, stride = 0x2a0;
    static constexpr unsigned irq = AppsRsc::Tcs, pending = irq+4, clear = irq+8;
    static constexpr unsigned base = irq+stride, wait = base+0x20, control = base+0x24;
    static constexpr unsigned status = base+0x28, enable = base+0x2c;
    static constexpr unsigned cmd(unsigned i) { return base+0x34+i*0x18; }
    static constexpr uint32_t mode = 1u<<16, trigger = 1u<<24, msg = 0x10108;
    static_assert(cmd(0) == 0xfd4 && cmd(A::Count-1)+16 < base+stride);
    struct Entry { uint32_t message, address, data; };
    struct Saved {
        Entry entry[A::Count];
        uint32_t irqBit, ctl, waitFor;
    };
    enum class Phase { Idle, Staging, Sent, Done, Cleared, Fault };
    Port &port;
    uint64_t generation = 0;
    Batch work{};
    Saved saved{};
    Phase phase = Phase::Idle;
    unsigned mask = 0, waits = 0;
    bool busy = false;
    struct Guard {
        bool &running;
        explicit Guard(bool &v) : running(v) { running = true; }
        ~Guard() { running = false; }
    };

    bool owner() {
        if (!generation || phase == Phase::Fault || !port.ownsBcm(generation)) {
            phase = Phase::Fault;
            return false;
        }
        return true;
    }
    uint32_t read(unsigned at) { return owner() ? port.read(at) : ~0u; }
    bool set(unsigned at, uint32_t value) {
        if (!owner()) return false;
        port.write(at,value);
        return read(at) == value && owner();
    }
    bool interrupt(uint32_t desired) {
        const auto old = read(irq);
        return old != ~0u && ((old & bit) == desired || set(irq,(old & ~bit) | desired));
    }
    bool vacant(unsigned active, unsigned expectedIrq) {
        if (read(0) != id || (read(pending) & 7u) != expectedIrq) return false;
        for (unsigned i=0; i<3; ++i) {
            const unsigned offset = irq+i*stride;
            if (read(offset+0x28) != 1 || read(offset+0x2c) != (i==1 ? active : 0)) return false;
        }
        return (read(pending) & 7u) == expectedIrq && owner();
    }
    bool save() {
        if (!vacant(0,0)) return false;
        const auto previousIrq = read(irq);
        saved.irqBit = previousIrq & bit;
        saved.ctl = read(control);
        saved.waitFor = read(wait);
        if (previousIrq == ~0u || (saved.ctl & ~mode) || saved.waitFor > 0xffff) return false;
        for (unsigned i=0; i<work.count; ++i) {
            const auto at = cmd(i);
            auto &v = saved.entry[i];
            v = {read(at),read(at+4),read(at+8)};
            if (v.message == ~0u || v.address == ~0u || v.data == ~0u) return false;
        }
        return read(control) == saved.ctl && vacant(0,0);
    }
    bool matches(bool staging) {
        for (unsigned i=0; i<work.count; ++i) {
            const auto at = cmd(i);
            const auto &s = saved.entry[i];
            const auto &c = work.commands[i];
            const uint32_t m = read(at), a = read(at+4), d = read(at+8);
            if ((m != msg && (!staging || m != s.message)) ||
                (a != c.address && (!staging || a != s.address)) ||
                (d != c.data && (!staging || d != s.data))) return false;
        }
        const auto w = read(wait);
        return (w == waits || (staging && w == saved.waitFor)) && owner();
    }
    bool armed(unsigned expectedIrq) {
        const auto ctl = read(control), irqEnable = read(irq);
        if (irqEnable == ~0u || !(irqEnable & bit) ||
            (ctl != mode && !(expectedIrq && ctl == (mode|trigger)))) return false;
        return matches(false) && vacant(mask,expectedIrq);
    }
    bool stage() {
        if (!set(control,0)) return false;
        for (unsigned i=0; i<work.count; ++i) {
            const auto at = cmd(i);
            const auto &c = work.commands[i];
            if (!set(at,msg) || !set(at+4,c.address) || !set(at+8,c.data)) return false;
        }
        return set(wait,waits) && set(enable,mask) && interrupt(bit) &&
            set(control,mode) && armed(0);
    }
    Reply fault() {
        phase = Phase::Fault;
        return Reply::Uncertain;
    }
    Reply restore(bool sent) {
        const auto ctl = read(control), en = read(enable);
        if ((ctl & ~(mode|trigger)) || (!sent && (ctl & trigger)) ||
            (en != mask && (sent || en)) || !vacant(en,sent ? bit : 0) ||
            !matches(!sent)) return fault();
        if ((ctl & trigger) && !set(control,ctl & ~trigger)) return fault();
        if (!set(control,0) || !set(enable,0) || !set(wait,0)) return fault();
        if (sent) {
            if (!vacant(0,bit)) return fault();
            port.write(clear,bit);
            phase = Phase::Cleared;
        }
        if (!vacant(0,0)) return fault();
        // No command is enabled while restoring the inherited programming.
        for (unsigned i=0; i<work.count; ++i) {
            const auto at = cmd(i);
            const auto &v = saved.entry[i];
            if (!set(at,v.message) || !set(at+4,v.address) || !set(at+8,v.data)) return fault();
        }
        if (!set(wait,saved.waitFor) || !set(control,saved.ctl) ||
            !interrupt(saved.irqBit) || !vacant(0,0)) return fault();
        phase = Phase::Idle;
        generation = 0;
        return sent ? Reply::Complete : Reply::NotIssued;
    }
    Reply finish() {
        // A timed-out command stays in the slot until a late completion.
        // Never retrigger, clear an unrelated IRQ or infer success from idle.
        for (unsigned poll=0; poll<10000; ++poll) {
            auto p = read(pending);
            if ((p & 5u) || read(0) != id) return fault();
            if ((p & bit) && read(status)==1) {
                bool all = true;
                for (unsigned i=0; i<work.count; ++i) {
                    const auto st = read(cmd(i)+12);
                    if (st == ~0u) return fault();
                    all = all && (st & ~1u) == 0x10100;
                }
                if (all) {
                    if (!armed(bit)) return fault();
                    phase = Phase::Done;
                    return restore(true);
                }
            }
            if (!owner()) return Reply::Uncertain;
            if (poll+1<10000) port.delay(10);
        }
        return Reply::Uncertain;
    }
public:
    explicit constexpr AdspBcmSlot(Port &p) : port(p) {}
    AdspBcmSlot(const AdspBcmSlot &) = delete;
    AdspBcmSlot &operator=(const AdspBcmSlot &) = delete;
    bool held() const { return phase != Phase::Idle; }
    bool waiting() const { return phase == Phase::Sent; }
    static bool same(const Batch &a, const Batch &b) {
        if (a.count != b.count || a.count > A::Count) return false;
        for (unsigned i=0; i<a.count; ++i) {
            const auto &x = a.commands[i], &y = b.commands[i];
            if (x.address != y.address || x.data != y.data || x.wait != y.wait) return false;
        }
        return true;
    }
    static bool valid(const Batch &batch) {
        if (!batch.count || batch.count > A::Count) return false;
        constexpr unsigned order[] = {A::MC0,A::SH1,A::SH0,A::SN3,A::SN0,A::CE0,A::LP0,A::ACV};
        unsigned at = 0, previousVcd = 0;
        for (unsigned i=0; i<batch.count; ++i, ++at) {
            const auto &c = batch.commands[i];
            while (at < A::Count && A::entries[order[at]].address != c.address) ++at;
            if (at == A::Count) return false;
            const auto index = order[at];
            if (!B::validWord(index,c.data) || c.wait != unsigned(bool(c.data & B::Commit)))
                return false;
            const unsigned vcd = A::entries[index].vcd;
            if (i && bool(batch.commands[i-1].wait) != (vcd != previousVcd)) return false;
            previousVcd = vcd;
        }
        return batch.commands[batch.count-1].wait == 1;
    }
    Reply submit(uint64_t epoch, const Batch &batch) {
        if (busy || held()) return Reply::Uncertain;
        Guard guard(busy);
        if (!epoch || !valid(batch) || !port.ownsBcm(epoch) ||
            !port.approveBcm(epoch,batch)) return Reply::NotIssued;
        generation = epoch;
        work = batch;
        if (!save()) {
            if (!owner()) return Reply::Uncertain;
            generation = 0;
            return Reply::NotIssued;
        }
        mask = (1u<<batch.count)-1;
        waits = 0;
        for (unsigned i=0; i<work.count; ++i) waits |= work.commands[i].wait << i;
        phase = Phase::Staging;
        if (!stage() || !port.approveBcm(epoch,work)) return restore(false);
        // The authorization callback is an external boundary. Never trigger
        // a different command or overwrite a foreign slot after it returns.
        if (!armed(0)) return fault();
        phase = Phase::Sent;
        port.write(control,mode|trigger);
        return finish();
    }
    Reply retire(uint64_t epoch, const Batch &batch) {
        if (busy || !waiting() || epoch != generation || !same(work,batch)) return Reply::Uncertain;
        Guard guard(busy);
        return owner() ? finish() : Reply::Uncertain;
    }
};
} // namespace nx769j_power
