// SPDX-License-Identifier: BSD-2-Clause-Patent
// The same exclusive AP reservation covers TCS0 reads and TCS1 writes.
// Only a previous active writer can hand over its confirmed HLOS state.
#pragma once
#include "AdspBcmSlot.h"
#include "AdspBandwidthTransaction.h"
#include "AdspRails.h"

namespace nx769j_power {
template<class Port>
class AdspBcmOwner {
    using B = AdspBcm;
    using A = AdspBandwidth;
    using Reply = B::Reply;
    using Slot = AdspBcmSlot<Port>;
    Port &port;
    Slot slot;
    // Generic read-only operations are private. No caller can pass a
    // physical address to this object or write through its TCS0 reader.
    struct ReadPort {
        AdspBcmOwner &owner;
        uint32_t early[2*A::Count]{};
        unsigned issued = 0, observed = 0;
        bool borrowed = false;
        bool acquire(AdspVotes &) {
            if (borrowed || !owner.owned(owner.lease) || owner.slot.held()) return false;
            issued = observed = 0;
            return borrowed = true;
        }
        bool owned() { return borrowed && owner.owned(owner.lease); }
        void release() { borrowed = false; }
        bool permitted(unsigned address) const {
            return issued < 2*A::Count && address == A::entries[issued % A::Count].address;
        }
        bool canRaise() const { return false; }
        void delay(unsigned us) { owner.port.delay(us); }
        uint32_t read(unsigned at) {
            if (!owned()) return ~0u;
            const uint32_t value = owner.port.read(at);
            if (at == 0xd04 && value != ~0u && (value & 1) && observed < issued) {
                if (!owned()) return ~0u;
                early[observed++] = owner.port.read(0xd44);
            }
            return value;
        }
        void write(unsigned at, uint32_t value) {
            if (!owned()) return;
            switch (at) {
            case 0xd00: if (!((read(at)^value) & ~1u)) break; return owner.fail();
            case 0xd08: if (value == 1 && issued && issued == observed) break; return owner.fail();
            case 0xd20: case 0xd34: case 0xd38:
                if (!read(0xd2c) && !(read(0xd24) & 0x1000000)) break;
                return owner.fail();
            case 0xd2c: if (value <= 1) break; return owner.fail();
            case 0xd24:
                if (value == 0 || value == 0x10000) break;
                if (value != 0x1010000 || read(0) != 0x30200 || read(0xd34) != 0x108 ||
                    read(0xd20) || read(0xd24) != 0x10000 || read(0xd2c) != 1 ||
                    read(0xd28) != 1 || !permitted(read(0xd38)) || (read(0xd04) & 7) ||
                    observed != issued) return owner.fail();
                ++issued;
                break;
            default: return owner.fail();
            }
            if (owned()) owner.port.write(at,value);
        }
    };
    ReadPort gate;
    AdspRails<ReadPort,0> reader;
    uint64_t lease = 0;
    B::State baseline{}, current{};
    bool fault = false, acquired = false, checked = false, issued = false;

    void fail() { fault = true; }
    static bool valid(const B::State &s) {
        for (unsigned i=0; i<A::Count; ++i)
            if (!s.rows[i].supported(i)) return false;
        return true;
    }
    bool verify() {
        if (!owned(lease) || slot.held() || reader.held() || !valid(current)) return false;
        uint32_t addr[A::Count]{}, first[A::Count]{}, second[A::Count]{};
        for (unsigned i=0; i<A::Count; ++i) addr[i] = A::entries[i].address;
        if (reader.readOnlyValues(addr,first,A::Count,second) != AdspRailResult::Ok ||
            reader.held() || gate.borrowed || gate.issued != 2*A::Count ||
            gate.observed != gate.issued || !owned(lease)) return false;
        for (unsigned i=0; i<A::Count; ++i) {
            if (first[i] != (current.rows[i].data & ~B::Commit) || first[i] != second[i] ||
                first[i] != gate.early[i] || second[i] != gate.early[i+A::Count]) return false;
        }
        return true;
    }
    Reply finish(Reply result, const B::Batch &batch) {
        if (result == Reply::Uncertain) {
            if (!slot.waiting()) fail();
            return result;
        }
        if (!owned(lease) || slot.held()) { fail(); return Reply::Uncertain; }
        if (result == Reply::Complete) {
            issued = true;
            // Record only retired writes. The transaction calls snapshot
            // before exposing new active references or allowing a release.
            for (unsigned i=0; i<batch.count; ++i)
                for (auto &r : current.rows)
                    if (batch.commands[i].address == r.address) r.data = batch.commands[i].data;
        }
        return result;
    }
public:
    explicit constexpr AdspBcmOwner(Port &p) : port(p), slot(p), gate{*this}, reader(gate) {}
    AdspBcmOwner(const AdspBcmOwner &) = delete;
    AdspBcmOwner &operator=(const AdspBcmOwner &) = delete;
    bool held() const { return lease || reader.held() || slot.held(); }
    bool confirmed() { return checked && !slot.held() && !reader.held() && owned(lease); }
    bool owned(uint64_t epoch) {
        if (!epoch || epoch != lease || fault) return false;
        if (!port.ownsBcm(epoch)) fail();
        return !fault;
    }
    uint64_t acquire() {
        if (acquired || held() || fault) return 0;
        acquired = true;
        lease = port.claimBcm(baseline);
        if (!lease) return 0;
        if (!owned(lease)) return lease; // preserve the uncertain reservation
        current = baseline;
        return lease;
    }
    bool snapshot(uint64_t epoch, B::State &state) {
        state.reset();
        checked = false;
        if (!owned(epoch) || !valid(current)) return false;
        if (!verify()) { fail(); return false; }
        checked = true;
        state = current;
        return true;
    }
    Reply submit(uint64_t epoch, const B::Batch &batch) {
        if (!owned(epoch) || !checked || reader.held() || slot.held()) return Reply::Uncertain;
        checked = false;
        return finish(slot.submit(epoch,batch),batch);
    }
    Reply retire(uint64_t epoch, const B::Batch &batch) {
        if (!owned(epoch) || !slot.waiting()) return Reply::Uncertain;
        return finish(slot.retire(epoch,batch),batch);
    }
    bool release(uint64_t epoch) {
        if (!owned(epoch) || (issued && !checked) || slot.held() || reader.held() || gate.borrowed) return false;
        for (unsigned i=0; i<A::Count; ++i)
            if ((current.rows[i].data ^ baseline.rows[i].data) & ~B::Commit) return false;
        if (!port.dropBcm(epoch)) { fail(); return false; }
        lease = 0;
        return true;
    }
};
} // namespace nx769j_power
