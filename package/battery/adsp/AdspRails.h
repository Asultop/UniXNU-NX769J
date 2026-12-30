// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J active-only DRV2 proxy votes. See docs/official-adsp-rails.md.
#pragma once
#include "ProxyPower.h"
#include "AdspBandwidth.h"

namespace nx769j_power {
// HLOS active requests, including other AP consumers of xo_pad.
struct AdspVotes {
    uint32_t cx = ~0u, mx = ~0u, xo = ~0u;
};

enum class AdspRailResult : unsigned {
    Ok, Invalid, Busy, Unknown, Lost, VerifyFailed, TimedOut, Incomplete, SupplyLost
};

// The caller serializes this instance. acquire(prior) reserves AP DRV2, its
// IRQ handling and all three AP votes through release(). Leave prior unknown
// for hardware reads. owned() must attest the same continuous reservation.
// read/write are ordered 32-bit MMIO at byte offsets from AppsRsc::Base.
// delay takes microseconds. Keep this adapter and bus alive while held().
template<class Bus, unsigned ActiveSlot = 1>
class AdspRails {
    using Result = AdspRailResult;
public:
    static_assert(ActiveSlot <= 1, "Only the board control and proxy slots are defined");
    static constexpr unsigned Slot = ActiveSlot, PollUs = 10, MaxPolls = 10000;
    constexpr explicit AdspRails(Bus &b) : bus(b) {}
    AdspRails(const AdspRails &) = delete;
    AdspRails &operator=(const AdspRails &) = delete;

    // An outstanding reservation may need recovery even after ownership loss.
    bool held() const { return reserved; }

    // A read still programs and triggers an AMC. Never write CMD_DATA or
    // publish a partial result. This snapshot does not authorize activation.
    Result snapshot(AdspVotes &out) {
        out = {};
        if (running || reserved) return Result::Busy;
        Guard guard(running);
        AdspVotes sample{};
        Result rc = begin(sample, true);
        if (rc != Result::Ok) return rc;
        rc = release(Result::Ok);
        if (rc == Result::Ok) out = sample;
        return rc;
    }

    // A generic DRV2 read request. It programs and triggers only read
    // commands, restores every TCS field, and never writes regulator data.
    // The caller must validate the addresses and the returned values.
    Result readOnlyValues(const uint32_t *addresses, uint32_t *values, unsigned count,
                          uint32_t *repeat = nullptr) {
        if (!addresses || !values || !count || count > 32 || values == repeat ||
            addresses == values || addresses == repeat) return Result::Invalid;
        for (unsigned i = 0; i < count; ++i) {
            if (!addresses[i] || (addresses[i] & 3)) return Result::Invalid;
            for (unsigned j = 0; j < i; ++j)
                if (addresses[i] == addresses[j]) return Result::Invalid;
        }
        if (running || reserved) return Result::Busy;
        Guard guard(running);
        AdspVotes unused{};
        if (!bus.acquire(unused)) return Result::Busy;
        reserved = true;
        if (read(0) != DrvId) return release(Result::Invalid);
        // Keep both observations under one DRV2 reservation. No local voter
        // may change the baseline between the two passes.
        for (unsigned pass = 0; pass < (repeat ? 2u : 1u); ++pass) {
            for (unsigned i = 0; i < count; ++i) {
                const Result rc = issue({Op::Read, addresses[i], 0});
                if (rc != Result::Ok) return abortAttempt(rc);
                (pass ? repeat : values)[i] = response;
            }
        }
        return release(Result::Ok);
    }

    // Read the two paths twice within one reservation. Keep raw pairs for
    // diagnosis, including a short prefix on failure. A sample cannot grant
    // bandwidth or establish that a branch is safe to release.
    Result bandwidth(CmdDb &db, AdspBandwidth &out) {
        out = {};
        if (running || reserved) return Result::Busy;
        Guard guard(running);
        if (!out.identify(db)) return Result::Invalid;
        AdspVotes unused{};
        if (!bus.acquire(unused)) return Result::Busy;
        reserved = true;
        if (read(0) != DrvId) return release(Result::Invalid);
        for (unsigned pass = 0; pass < 2; ++pass) {
            for (unsigned i = 0; i < AdspBandwidth::Count; ++i) {
                const Result rc = issue({Op::Read, AdspBandwidth::entries[i].address, 0});
                if (rc != Result::Ok) return abortAttempt(rc);
                auto &pair = out.raw[i];
                if (!pass) pair.first = response;
                else {
                    pair.second = response;
                    if (pair.first != pair.second) out.changed |= 1u << i;
                }
                ++out.completed;
            }
        }
        return release(out.changed ? Result::Unknown : Result::Ok);
    }

    // Compare the retained Goodix request without issuing another VRM vote.
    // Goodix resolved ldob14 through cmd-db and retired all three commands.
    struct TouchCheck {
        uint32_t raw[3] = {~0u, ~0u, ~0u};
        unsigned completed = 0, matches = 0;
    };
    Result touchControl(TouchCheck &out) {
        out = {};
        if (running || reserved) return Result::Busy;
        Guard guard(running);
        AdspVotes unused{};
        if (!bus.acquire(unused)) return Result::Busy;
        reserved = true;
        if (!owner()) return Result::Lost;
        constexpr unsigned base = 0x41600;
        if (bus.touchAddress() != base) return release(Result::Unknown);
        if (read(0) != DrvId) return release(Result::Invalid);
        constexpr uint32_t expected[] = {3200, 1, 7}; // mV, enable, mode
        for (unsigned i = 0; i < 3; ++i) {
            const auto rc = issue({Op::TouchRead, base + i * 4, 0});
            if (rc != Result::Ok) return abortAttempt(rc);
            out.raw[i] = response;
            ++out.completed;
            // R310 measured this exact response form on TCS0 for L14B.
            // Preserve the wire value. No generic mask covers ARC or BCM.
            const uint32_t wire = (Slot == 0 ? 0x80000000u : 0u) | expected[i];
            if (response == wire) out.matches |= 1u << i;
        }
        return release(out.matches == 7 ? Result::Ok : Result::VerifyFailed);
    }

    // One LPASS-only active command. The scoped transport checks its own
    // live grant, command order, physical slot and exact rollback word.
    // This never enters the ARC journal or borrows the read-only slot.
    Result lpassCommand(bool enable) {
        static_assert(Slot == 1, "LP0 uses TCS1");
        if (running || reserved) return Result::Busy;
        Guard guard(running);
        AdspVotes unused{};
        if (!bus.acquire(unused)) return Result::Busy;
        reserved = true;
        if (!owner()) return Result::Lost;
        if (!bus.lpassAllowed(enable)) return release(Result::Invalid);
        const Result rc = issue({Op::Lpass, 0x50050, enable ? 0x60004001u : 0x40000000u});
        return rc == Result::Ok ? release(rc) : abortAttempt(rc);
    }

    // Host replay only. RAM51 could not confirm the live ARC request.
    struct Audit {
        AdspVotes before{}, active{}, after{};
        Result release = Result::Unknown;
    };

    // A completed write does not prove the HLOS request changed. Sample all
    // three ARC responses while holding the same lease, including after the
    // last withdrawal. Never turn a readback mismatch into another raise.
    Result exercise(const Resource &cx, const Resource &mx, const Resource &xo, Audit &a) {
        a = {};
        if (running || reserved) return Result::Busy;
        const Result start = activate(cx, mx, xo, &a.before);
        if (start != Result::Ok) {
            a.release = rollback();
            return start;
        }
        Guard guard(running);
        // matches() pins the three ARC tables and their highest indices.
        const Result active = compare({7, 4, 3}, a.active, true);
        a.release = restore();
        if (a.release == Result::Ok) {
            a.release = compare(a.before, a.after, false);
            if (phase == Phase::Clean) a.release = release(a.release);
        }
        return active == Result::Ok ? a.release : active;
    }

    Result activate(const Resource &cx, const Resource &mx, const Resource &xo, AdspVotes *baseline = nullptr) {
        if (Slot == 0) return Result::Invalid;
        if (running || reserved) return Result::Busy;
        Guard guard(running);
        ProxyPlan plan{};
        if (!matches(cx, mx, xo) || !plan.resolve(cx, mx, xo)) return Result::Invalid;
        AdspVotes prior{};
        const Result start = begin(prior, false);
        if (start != Result::Ok) return start;

        if (baseline) *baseline = prior;

        // PAS prepares the parent clock before the DT regulator list.
        const Vote requests[] = {{Xo, prior.xo, 3}, {Cx, prior.cx, plan.cxIndex}, {Mx, prior.mx, plan.mxIndex}};
        for (const auto &v : requests) {
            if (v.prior >= v.target) continue;
            journal[depth] = {Op::Restore, v.address, v.prior};
            const Result rc = issue({Op::Raise, v.address, v.target});
            if (rc != Result::Ok) return abortAttempt(rc);
        }
        return owner() ? Result::Ok : Result::Lost;
    }

    // Also drains late completions. The caller selects the confirmed
    // handover or abort point. There is no implicit MMIO on destruction.
    Result rollback() {
        if (running) return Result::Busy;
        Guard guard(running);
        return reserved ? unwind() : Result::Ok;
    }

private:
    static constexpr uint32_t Cx = 0x30030, Mx = 0x30040, Xo = 0x300d0;
    static constexpr uint32_t DrvId = 0x30200, IrqBit = 1u << Slot;
    static constexpr unsigned IrqEnable = AppsRsc::Tcs, IrqStatus = IrqEnable + 4, IrqClear = IrqEnable + 8;
    static constexpr unsigned Stride = 0x2a0, Base = AppsRsc::Tcs + Slot * Stride;
    static constexpr unsigned Wait = Base + 0x20, Control = Base + 0x24, Status = Base + 0x28,
                              Enable = Base + 0x2c, Message = Base + 0x34, Address = Base + 0x38,
                              Data = Base + 0x3c, CommandStatus = Base + 0x40, Response = Base + 0x44;
    static constexpr uint32_t Mode = 1u << 16, Trigger = 1u << 24, ReadRequest = 0x108,
                              WriteRequest = 0x10108, IssuedComplete = (1u << 8) | (1u << 16);
    static_assert(Response == (Slot ? 0xfe4 : 0xd44) && Response + 4 <= AppsRsc::Size,
                  "DRV2 v3 CMD0 response");
    struct Guard {
        bool &flag;
        explicit Guard(bool &f) : flag(f) { flag = true; }
        ~Guard() { flag = false; }
    };
    enum class Op { Read, TouchRead, Raise, Restore, Lpass };
    struct Command {
        Op op;
        uint32_t address, data;
        bool reading() const { return op == Op::Read || op == Op::TouchRead; }
        // Isolate the per-slot wait mask from the MSGID response request.
        // Keep the IRQ, idle and CMD_STATUS checks on every transfer.
        uint32_t waitMask() const { return Slot == 0 || op == Op::TouchRead ? 0u : 1u; }
        uint32_t message() const { return reading() ? ReadRequest : WriteRequest; }
    };
    struct Vote { uint32_t address, prior, target; };
    struct Saved { uint32_t control, wait, message, address, data, irq; };
    enum class Phase { Clean, Setup, Pending, Done, Cleared };
    Bus &bus;
    Command current{}, journal[3]{};
    uint32_t response = ~0u;
    unsigned depth = 0;
    Saved saved{};
    Phase phase = Phase::Clean;
    bool reserved = false, running = false, lost = false;

    template<unsigned N>
    static bool table(const Resource &r, uint32_t address, const uint16_t (&levels)[N]) {
        if (r.address != address || r.count != N) return false;
        for (unsigned i = 0; i < N; ++i) if (r.levels[i] != levels[i]) return false;
        return true;
    }
    static bool matches(const Resource &cx, const Resource &mx, const Resource &xo) {
        constexpr uint16_t c[] = {0, 16, 56, 64, 128, 192, 256, 384};
        constexpr uint16_t m[] = {0, 16, 192, 256, 384};
        constexpr uint16_t x[] = {0, 32, 80, 128};
        return table(cx, Cx, c) && table(mx, Mx, m) && table(xo, Xo, x);
    }
    bool owner() {
        if (!lost && !bus.owned()) lost = true;
        return !lost;
    }
    Result error() { return owner() ? Result::VerifyFailed : Result::Lost; }
    Result release(Result rc) {
        if (!owner()) return Result::Lost;
        bus.release();
        reserved = false;
        return rc;
    }
    uint32_t read(unsigned offset) { return owner() ? bus.read(offset) : ~0u; }
    bool set(unsigned offset, uint32_t value) {
        if (!owner()) return false;
        bus.write(offset, value);
        return read(offset) == value && owner();
    }
    bool interrupt(bool on) {
        const uint32_t old = read(IrqEnable);
        if (old == ~0u) return false;
        const uint32_t next = on ? old | IrqBit : old & ~IrqBit;
        return next == old || set(IrqEnable, next);
    }

    Result begin(AdspVotes &prior, bool forceRead) {
        if (!bus.acquire(prior)) return Result::Busy;
        reserved = true;
        if (!owner()) return Result::Lost;
        // Tests may supply all three values at acquisition. Never mix sources.
        const bool injected = !forceRead && (prior.cx != ~0u || prior.mx != ~0u || prior.xo != ~0u);
        if (injected && (prior.cx >= 8 || prior.mx >= 5 || prior.xo >= 4)) return release(Result::Unknown);
        if (read(0) != DrvId) return release(Result::Invalid);
        if (injected) return available() ? Result::Ok : release(Result::Busy);

        struct Request { uint32_t address, count; uint32_t *value; };
        const Request reads[] = {
            {Cx, 8, &prior.cx}, {Mx, 5, &prior.mx}, {Xo, 4, &prior.xo}
        };
        for (const auto &r : reads) {
            const Result rc = issue({Op::Read, r.address, 0});
            if (rc != Result::Ok) return abortAttempt(rc);
            if (response >= r.count) return release(Result::Unknown);
            *r.value = response;
        }
        return Result::Ok;
    }
    // Goodix may leave its trigger set on an idle, disabled sibling.
    bool available(unsigned enabled = 0) {
        if (read(IrqStatus) & 7u) return false;
        for (unsigned i = 0; i < 3; ++i) {
            const unsigned at = AppsRsc::Tcs + i * Stride;
            if (read(at + 0x28) != 1 || read(at + 0x2c) != (i == Slot ? enabled : 0)) return false;
        }
        return !(read(IrqStatus) & 7u);
    }
    bool programmed() {
        const uint32_t irq = read(IrqEnable);
        return irq != ~0u && (irq & IrqBit) && read(Enable) == 1 && read(Wait) == current.waitMask() &&
               read(Message) == current.message() && read(Address) == current.address &&
               (current.reading() || read(Data) == current.data);
    }
    Result issue(Command command) {
        // The control adapter must approve each address before setup and
        // revalidate the programmed register before triggering a read.
        if constexpr (Slot == 0) {
            if (!command.reading() || command.data || !bus.permitted(command.address))
                return Result::Invalid;
        }
        if (!owner()) return Result::Lost;
        if (read(0) != DrvId || !available()) return owner() ? Result::Busy : Result::Lost;
        saved = {read(Control), read(Wait), read(Message), read(Address),
                 command.reading() ? 0 : read(Data), read(IrqEnable)};
        if ((saved.control & ~Mode) || saved.wait > 0xffff || saved.irq == ~0u ||
            saved.message == ~0u || saved.address == ~0u || saved.data == ~0u ||
            !available() || read(Control) != saved.control) return owner() ? Result::Busy : Result::Lost;
        current = command;
        phase = Phase::Setup;
        // The trigger is already clear. Drop AMC enable before rearming it.
        if (!set(Control, 0) || !set(Message, command.message()) || !set(Address, command.address) ||
            (!command.reading() && !set(Data, command.data)) || !set(Wait, command.waitMask()) || !set(Enable, 1) ||
            !interrupt(true) || !set(Control, Mode) || !programmed() || !available(1) ||
            read(Control) != Mode || read(0) != DrvId || !owner()) return error();

        // A baseline read or previous AMC can outlive the EPSS clearance.
        // A refusal leaves an untriggered setup for abortAttempt to restore.
        // Always allow withdrawals under the continuous DRV2 lease.
        if (command.op == Op::Raise && !bus.canRaise()) return Result::SupplyLost;
        if (!owner()) return Result::Lost;
        // A triggered raise may already have changed the rail on timeout.
        if (command.op == Op::Raise) ++depth;
        phase = Phase::Pending;
        bus.write(Control, Mode | Trigger);
        return finish();
    }
    Result waitForDone() {
        bool incomplete = false;
        for (unsigned i = 0; i < MaxPolls; ++i) {
            const uint32_t irq = read(IrqStatus);
            if (irq == ~0u || read(0) != DrvId) return error();
            if ((irq & IrqBit) && read(Status) == 1) {
                const uint32_t status = read(CommandStatus);
                if ((status & ~1u) == IssuedComplete) {
                    if (!programmed() || read(Status) != 1) return error();
                    const uint32_t fresh = read(IrqStatus);
                    if (fresh == ~0u || !(fresh & IrqBit) || !owner()) return error();
                    // RESP_DATA belongs to this CMD0 only until TCS retirement.
                    if (current.reading()) response = read(Response);
                    phase = Phase::Done;
                    return Result::Ok;
                }
                incomplete = true;
            }
            if (!owner()) return Result::Lost;
            if (i + 1 < MaxPolls) bus.delay(PollUs);
        }
        return incomplete ? Result::Incomplete : Result::TimedOut;
    }
    // A failed setup/retirement can leave a mix of saved and programmed
    // fields. Refuse cleanup if any field belongs to a different command.
    bool recognizable(bool done) {
        const uint32_t msg = read(Message), addr = read(Address), wait = read(Wait);
        if ((msg != current.message() && (done || msg != saved.message)) ||
            (addr != current.address && (done || addr != saved.address)) ||
            (wait && wait != current.waitMask() && (done || wait != saved.wait))) return false;
        if (current.reading()) return true;
        const uint32_t data = read(Data);
        return data == current.data || (!done && data == saved.data);
    }
    Result finish() {
        if (phase == Phase::Pending) {
            const Result rc = waitForDone();
            if (rc != Result::Ok) return rc;
        }
        if (read(0) != DrvId || read(Status) != 1) return error();
        const bool done = phase == Phase::Done;
        const uint32_t irq = read(IrqStatus), ctl = read(Control), enabled = read(Enable);
        if (irq == ~0u || bool(irq & IrqBit) != done || (ctl & ~(Mode | Trigger)) ||
            (!done && (ctl & Trigger)) || enabled > 1 || (phase == Phase::Cleared && enabled) ||
            !recognizable(done)) return error();
        if (phase != Phase::Cleared) {
            if ((ctl & Trigger) && !set(Control, ctl & ~Trigger)) return error();
            if (!set(Control, 0) || !set(Enable, 0) || !set(Wait, 0)) return error();
        }
        if (done) {
            const uint32_t pending = read(IrqStatus);
            if (pending == ~0u || !(pending & IrqBit) || !owner()) return error();
            bus.write(IrqClear, IrqBit);
            phase = Phase::Cleared;
        }
        if (!idle() || !set(Wait, saved.wait) || !set(Message, saved.message) || !set(Address, saved.address) ||
            (!current.reading() && !set(Data, saved.data)) || !set(Control, saved.control) ||
            !interrupt((saved.irq & IrqBit) != 0) || !idle()) return error();
        if (current.op == Op::Restore && phase == Phase::Cleared) --depth;
        phase = Phase::Clean;
        return Result::Ok;
    }
    bool idle() { return !(read(IrqStatus) & IrqBit) && read(Status) == 1 && !read(Enable); }
    Result abortAttempt(Result rc) {
        if (lost || phase == Phase::Pending) return rc;
        const Result cleanup = unwind();
        return cleanup == Result::Ok ? rc : cleanup;
    }
    Result compare(AdspVotes expected, AdspVotes &observed, bool active) {
        AdspVotes values{};
        struct Request { uint32_t address, *value; };
        const Request reads[] = {{Cx, &values.cx}, {Mx, &values.mx}, {Xo, &values.xo}};
        for (const auto &r : reads) {
            if (!owner()) return Result::Lost;
            if (active && !bus.canRaise()) return Result::SupplyLost;
            const Result rc = issue({Op::Read, r.address, 0});
            if (rc != Result::Ok) return rc;
            *r.value = response;
        }
        observed = values;
        return values.cx == expected.cx && values.mx == expected.mx && values.xo == expected.xo
            ? Result::Ok : Result::VerifyFailed;
    }
    Result unwind() {
        const Result rc = restore();
        return rc == Result::Ok ? release(rc) : rc;
    }
    Result restore() {
        if (!owner()) return Result::Lost;
        if (phase != Phase::Clean) {
            const Result rc = finish();
            if (rc != Result::Ok) return rc;
        }
        for (unsigned remaining = depth; remaining; --remaining) {
            const Result rc = issue(journal[remaining - 1]);
            if (rc != Result::Ok) {
                // Restore an untriggered slot. Keep the journal and lease.
                if (phase == Phase::Setup && !lost) {
                    const Result cleanup = finish();
                    if (cleanup != Result::Ok) return cleanup;
                }
                return rc;
            }
            if (depth != remaining - 1) return error();
        }
        return Result::Ok;
    }
};
} // namespace nx769j_power
