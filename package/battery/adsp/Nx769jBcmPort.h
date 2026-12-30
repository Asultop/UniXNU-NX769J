// SPDX-License-Identifier: BSD-2-Clause-Patent
// Borrow the launch owner's existing exclusive Apps DRV2 reservation.
#pragma once
#include "AdspBcmSlot.h"
#include "Drv2.h"

namespace nx769j_power {
template<class Port> class AdspBcmOwner;
// The owner of a previous active command must transfer its own confirmed
// history and prove a continuous grant. An idle slot, an EFI reservation
// or a saved pair of READ responses cannot supply these callbacks.
struct BcmHandoff {
    void *context;
    uint64_t generation;
    bool (*exclusive)(void *, uint64_t);
    bool (*claim)(void *, uint64_t, AdspBcm::State &);
    bool (*approve)(void *, uint64_t, const AdspBcm::Batch &);
    bool (*giveBack)(void *, uint64_t);
};

// Io performs ordered 32-bit accesses relative to AppsRsc::Base. It owns the
// mapping for the entire boot. The bandwidth path does not unlock the outer
// AP reservation needed for ARC withdrawal and the Q6 stop acknowledgement.
template<class Io>
class Nx769jBcmPort {
    using B = AdspBcm;
    Io &io;
    Drv2 &ap;
    const BcmHandoff handoff;
    bool tried = false, claimed = false, lost = false;

    bool valid() {
        if (lost || !handoff.generation || !handoff.exclusive ||
            !ap.owned(Drv2::Adsp) || ap.touchAddress != 0x41600 ||
            !handoff.exclusive(handoff.context,handoff.generation)) {
            lost = true;
            return false;
        }
        return true;
    }
    static bool allowed(unsigned at, bool write) {
        if (at & 3) return false;
        if (at==0xd00 || at==0xd20 || at==0xd24 || at==0xd2c || at==0xd34 || at==0xd38 ||
            at==0xfc0 || at==0xfc4 || at==0xfcc) return true;
        if (at==0xd08) return write;
        if (at==0 || at==0xd04 || at==0xd28 || at==0xd40 || at==0xd44 ||
            at==0xfc8 || at==0x1268 || at==0x126c) return !write;
        if (at<0xfd4 || at>0xfe0+7*0x18) return false;
        const unsigned reg = (at-0xfd4)%0x18;
        return reg <= 8 || (reg==12 && !write);
    }
public:
    Nx769jBcmPort(Io &i, Drv2 &owner, BcmHandoff proof)
        : io(i), ap(owner), handoff(proof) {}
    Nx769jBcmPort(const Nx769jBcmPort &) = delete;
    Nx769jBcmPort &operator=(const Nx769jBcmPort &) = delete;
    uint64_t claimBcm(B::State &state) {
        state.reset();
        if (tried) return 0;
        tried = true;
        if (!handoff.claim || !handoff.approve || !handoff.giveBack || !valid() ||
            !handoff.claim(handoff.context,handoff.generation,state)) return 0;
        claimed = true;
        return handoff.generation;
    }
    bool ownsBcm(uint64_t epoch) {
        return claimed && epoch == handoff.generation && valid();
    }
    bool approveBcm(uint64_t epoch, const B::Batch &batch) {
        return ownsBcm(epoch) && handoff.approve(handoff.context,epoch,batch) && ownsBcm(epoch);
    }
    bool dropBcm(uint64_t epoch) {
        if (!ownsBcm(epoch) || !handoff.giveBack(handoff.context,epoch)) return false;
        claimed = false;
        return true;
    }
private:
    friend class AdspBcmOwner<Nx769jBcmPort<Io>>;
    friend class AdspBcmSlot<Nx769jBcmPort<Io>>;
    uint32_t read(unsigned at) {
        if (!ownsBcm(handoff.generation) || !allowed(at,false)) {
            lost = true;
            return ~0u;
        }
        return io.read(at);
    }
    void write(unsigned at, uint32_t value) {
        if (!ownsBcm(handoff.generation) || !allowed(at,true) ||
            (at == 0xd08 && value != 1 && value != 2)) {
            lost = true;
            return;
        }
        io.write(at,value);
    }
    void delay(unsigned us) { io.delay(us); }
};
} // namespace nx769j_power
