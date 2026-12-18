// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "PadCamera.h"

namespace nx769j {

struct UvcPorts {
    uint32_t count = 0;
    uint32_t camera[kOpdCamCount + 1]{}; // USB ports start at one.
};

inline UvcPorts uvcPorts(bool rear, bool front)
{
    UvcPorts ports;
    if (rear) ports.camera[++ports.count] = kOpdCamRear;
    if (front) ports.camera[++ports.count] = kOpdCamFront;
    return ports;
}

// A deferred load does not make the base metaclasses available. Never run
// the late C++ initializer until both synchronous loads have succeeded.
template <typename Load>
inline uint32_t prepareUvc(const UvcPorts &ports, Load load, int32_t &status)
{
    if (!ports.count) return 93;
    status = load("com.apple.driver.usb.AppleUSBCommon");
    if (status) return 94;
    status = load("com.apple.iokit.IOUSBHostFamily");
    return status ? 95 : 0;
}

} // namespace nx769j
