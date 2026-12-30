// SPDX-License-Identifier: BSD-2-Clause-Patent
// Compile only. Instantiate the transport with the actual Q6 MMIO adapter.
// The unresolved peripheral operations deliberately preclude a live launch.
#include "../../../drivers/Nx769jResidentQ6.cpp"
#include "../AdspBusPlatform.h"
#include "../Nx769jAdspPlatform.h"
#include "../Nx769jAdspPhysical.h"
#include "../Nx769jBcmPort.h"

// Check the grant and supply gates with freestanding XNU headers.
struct SupplyFixture {
    using Bus = BoardBus;
    using Endpoint = nx769j_power::Smp2pBoot<Bus>;
    nx769j_power::AdspOwnership &ownership();
    Endpoint &smp;
    Endpoint &endpoint() { return smp; }
    struct Scm {
        nx769j_power::AdspScmReply operator()(uint32_t,uint32_t,uint32_t,uint64_t,uint32_t);
    };
    Scm &scm();
    nx769j_power::AdspMemory<nx769j_power::AdspPhysicalSink> &memory();
    bool bandwidth();
    bool rprocBandwidth();
    bool dropScm();
    bool prepareQ6(uint64_t);
    Bus &mailbox;
    Bus &aop() { return mailbox; }
    bool ownsAop(uint64_t);
    nx769j_power::AdspLoadState::Receipt kickAop(nx769j_power::AdspLoadState::Receipt);
    bool raise();
    bool publish();
    nx769j_power::AdspBoot::Peer service(uint64_t);
    bool releaseProxies();
    bool retirePeer();
    bool stopPeer();
};
template class nx769j_power::Nx769jAdspPlatform<SupplyFixture>;

struct PeripheralFixture {
    bool coldOwner();
    bool supply();
    bool prepareQ6();
    bool request(bool);
    bool raise();
    bool releaseProxies();
    bool place(unsigned, uint32_t, const uint8_t *, uint32_t);
    bool publish();
    nx769j_power::AdspBoot::Peer service();
    bool retirePeer();
    bool stopPeer();
    nx769j_power::AdspBoot::Reply pas(nx769j_power::AdspBoot::Op, unsigned, uint64_t, uint64_t);
};

using BoundPort = nx769j_power::Nx769jBcmPort<ControlPort>;
using BoundBus = nx769j_power::AdspBusPlatform<PeripheralFixture,BoundPort>;
template class nx769j_power::Nx769jBcmPort<ControlPort>;
template class nx769j_power::AdspBusPlatform<PeripheralFixture,BoundPort>;

extern "C" unsigned nx_test_bcm(BoundBus *, const nx769j_power::FirmwarePair *,
                                 uint64_t, uint64_t, unsigned);
extern "C" unsigned nx_test_bcm(BoundBus *platform, const nx769j_power::FirmwarePair *pair,
                                 uint64_t base, uint64_t size, unsigned phase) {
    if (phase == 1) return platform->start(*pair,base,size);
    if (phase == 2) return platform->handover();
    return platform->stop();
}
