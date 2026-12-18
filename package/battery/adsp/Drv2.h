// SPDX-License-Identifier: BSD-2-Clause-Patent
// One AP DRV2 owner. A nonzero word is a reservation, never a free slot.
#pragma once
namespace nx769j_power {
struct Drv2 {
    enum Owner : unsigned { Free, Touch, Adsp, Wcn, Camera, Modem };
    unsigned owner;
    // Protected by the same release/acquire as the TCS. A completed touch
    // command is a comparison input only, never an ADSP power grant.
    unsigned touchAddress;
    bool finishTouch(unsigned address) {
        if (!owned(Touch)) return false;
        touchAddress = address;
        return release(Touch);
    }
    bool acquire(Owner who) {
        unsigned expected = Free;
        return who != Free && __atomic_compare_exchange_n(&owner, &expected, who, false,
                                                          __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
    }
    bool owned(Owner who) const { return __atomic_load_n(&owner, __ATOMIC_ACQUIRE) == who; }
    bool release(Owner who) {
        unsigned expected = who;
        return who != Free && __atomic_compare_exchange_n(&owner, &expected, Free, false,
                                                          __ATOMIC_RELEASE, __ATOMIC_RELAXED);
    }
};
extern Drv2 appsDrv2;
} // namespace nx769j_power
