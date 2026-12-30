// SPDX-License-Identifier: BSD-2-Clause-Patent
// One AP DRV2 owner. A nonzero word is a reservation, never a free slot.
#pragma once
namespace nx769j_power {
struct Drv2 {
    enum Owner : unsigned { Free, Touch, Adsp, Wcn, Camera, Modem, Monitor, ResidentQ6 };
    unsigned owner;
    // Protected by the same release/acquire as the TCS. A completed touch
    // command is a comparison input only, never an ADSP power grant.
    unsigned touchAddress;
    bool finishTouch(unsigned address) {
        if (!owned(Touch)) return false;
        touchAddress = address;
        return release(Touch);
    }
    bool acquire(Owner who) { return who != ResidentQ6 && take(who); }
    bool owned(Owner who) const { return __atomic_load_n(&owner, __ATOMIC_ACQUIRE) == who; }
    bool release(Owner who) { return who != ResidentQ6 && drop(who); }

    // Only the original preparation session may return this reservation.
    // It cannot borrow or release a launch owner's Adsp reservation.
    class Preparation {
        Drv2 &ap;
        bool attempted = false, held = false;
    public:
        explicit constexpr Preparation(Drv2 &d) : ap(d) {}
        Preparation(const Preparation &) = delete;
        Preparation &operator=(const Preparation &) = delete;
        bool acquire() {
            if (attempted) return false;
            attempted = true;
            held = ap.take(ResidentQ6);
            return held;
        }
        bool owned() {
            if (held && !ap.owned(ResidentQ6)) held = false;
            return held;
        }
        bool touchReady() { return owned() && ap.touchAddress == 0x41600; }
        bool release() {
            if (!owned()) return false;
            held = false;
            return ap.drop(ResidentQ6);
        }
    };

private:
    bool take(Owner who) {
        unsigned expected = Free;
        return who != Free && __atomic_compare_exchange_n(&owner, &expected, who, false,
                                                          __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
    }
    bool drop(Owner who) {
        unsigned expected = who;
        return who != Free && __atomic_compare_exchange_n(&owner, &expected, Free, false,
                                                          __ATOMIC_RELEASE, __ATOMIC_RELAXED);
    }
};
extern Drv2 appsDrv2;
} // namespace nx769j_power
