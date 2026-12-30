// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../Nx769jUvc.h"
#include "../Nx769jStream.h"
#include <cassert>
#include <cstring>
#include <initializer_list>

namespace {
constexpr uint32_t missing = kOpdCamCount;

void checkRoutes(const nx769j::UvcPorts &ports, unsigned mask) {
    const auto first = mask & 1 ? kOpdCamRear : mask & 2 ? kOpdCamFront : missing;
    const auto second = mask == 3 ? kOpdCamFront : missing;
    assert(ports.location(1) == 0x05100000 && ports.location(2) == 0x05200000);
    for (unsigned route : {1u,0x00100000u,0x05100000u,0x05110000u})
        assert(ports.resolve(route) == first);
    for (unsigned route : {2u,0x00200000u,0x05200000u,0x05120000u})
        assert(ports.resolve(route) == second);
    for (unsigned bad : {0u,3u,0x05130000u,0x05110001u,0x00200001u,0x06110000u,0xffffffffu})
        assert(ports.resolve(bad) == missing);
}

struct Device { unsigned id; };
void checkDevices() {
    nx769j::UvcDevices<Device> devices;
    Device front{88}, rear{42}, replacement{551}, stranger{42};
    uint32_t epoch = 7, oldFront, oldRear;
    assert(!devices.reserve(missing) && !devices.current(missing,1));
    assert(devices.identify(nullptr,0,epoch) == missing && !epoch);
    assert(devices.detach(nullptr) == missing);
    // Attach the front camera first. USB addresses now differ from the
    // port numbers and cannot select the sensor on their own.
    assert(devices.reserve(kOpdCamFront) == 1);
    assert(!devices.reserve(kOpdCamFront));
    assert(devices.bind(kOpdCamFront,1,&front));
    assert(devices.reserve(kOpdCamRear) == 2);
    assert(!devices.bind(kOpdCamRear,1,&rear));
    assert(devices.bind(kOpdCamRear,2,&rear));
    assert(devices.identify(&front,1,oldFront) == kOpdCamFront && oldFront);
    assert(devices.identify(&rear,2,oldRear) == kOpdCamRear && oldRear);
    assert(devices.identify(&front,2,epoch) == missing && !epoch);
    assert(devices.identify(&stranger,2,epoch) == missing && !epoch);
    assert(devices.identify(&rear,0,epoch) == missing && !epoch);
    assert(devices.detach(&stranger) == missing && devices.current(kOpdCamRear,oldRear));

    nx769j::UvcDeviceFrame<nx769j::UvcFrame> frames[kOpdCamCount]{};
    auto &selfie = frames[kOpdCamFront];
    auto &main = frames[kOpdCamRear];
    assert(selfie.changed(oldFront) && main.changed(oldRear));
    selfie.frame.begin(33);
    main.frame.begin(55);
    main.frame.offset = 16372;
    assert(!main.changed(oldRear) && main.frame.offset == 16372);

    assert(devices.detach(&rear) == kOpdCamRear);
    assert(!devices.current(kOpdCamRear,oldRear) && !devices.device(kOpdCamRear));
    assert(!devices.reserve(kOpdCamRear) && !devices.bind(kOpdCamRear,2,&rear));
    devices.finishClose(kOpdCamRear);
    assert(devices.reserve(kOpdCamRear) == 3 && !devices.bind(kOpdCamRear,3,nullptr));
    assert(devices.reserve(kOpdCamRear) == 4 && !devices.bind(kOpdCamRear,4,&front));
    assert(devices.reserve(kOpdCamRear) == 5 && devices.bind(kOpdCamRear,5,&replacement));
    assert(devices.identify(&rear,2,epoch) == missing && !epoch);
    assert(devices.identify(&replacement,5,epoch) == kOpdCamRear && epoch != oldRear);
    assert(!devices.current(kOpdCamRear,oldRear) && devices.current(kOpdCamRear,epoch));
    assert(main.changed(epoch) && main.frame.empty() && !main.frame.pts);
    assert(devices.current(kOpdCamFront,oldFront) && !selfie.changed(oldFront));
    assert(!selfie.frame.empty() && selfie.frame.pts == 33);

    // Address 1 remains live while the other port cycles past address 127.
    bool wrapped = false;
    for (unsigned i = 0; i < 260; ++i) {
        const auto prior = epoch;
        assert(devices.detach(&replacement) == kOpdCamRear);
        devices.finishClose(kOpdCamRear);
        const uint16_t address = devices.reserve(kOpdCamRear);
        assert(address >= 2 && address <= 127 && devices.bind(kOpdCamRear,address,&replacement));
        if (address == 2) wrapped = true;
        assert(devices.identify(&replacement,address,epoch) == kOpdCamRear && epoch != prior);
        assert(!devices.current(kOpdCamRear,prior) && devices.current(kOpdCamFront,oldFront));
    }
    assert(wrapped);
}
}

int main()
{
    checkDevices();
    for (unsigned mask = 0; mask < 4; ++mask) {
        const auto ports = nx769j::uvcPorts(mask & 1, mask & 2);
        checkRoutes(ports,mask);
        assert(ports.count == (mask & 1) + (mask >> 1));
        if (mask & 1) assert(ports.camera[1] == kOpdCamRear);
        if (mask & 2) assert(ports.camera[ports.count] == kOpdCamFront);
        for (unsigned fail = 0; fail <= 2; ++fail) {
            unsigned calls = 0;
            auto load = [&](const char *name) {
                ++calls;
                assert(!strcmp(name, calls == 1 ? "com.apple.driver.usb.AppleUSBCommon"
                                               : "com.apple.iokit.IOUSBHostFamily"));
                return calls == fail ? -42 : 0;
            };
            int32_t status = 0;
            const auto stage = nx769j::prepareUvc(ports, load, status);
            assert(stage == (!mask ? 93 : fail ? 93 + fail : 0));
            assert(calls == (!mask ? 0 : fail ? fail : 2));
            assert(status == (mask && fail ? -42 : 0));
        }
    }
}
