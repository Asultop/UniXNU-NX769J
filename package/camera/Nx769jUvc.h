// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "PadCamera.h"

namespace nx769j {

struct UvcPorts {
    uint32_t count = 0;
    uint32_t camera[kOpdCamCount + 1]{}; // USB ports start at one.

    static constexpr uint32_t controller = 0x05000000u;
    static constexpr uint32_t location(uint32_t port) {
        return controller | (port << 20);
    }
    // D94AP puts each root port in the first free nibble at bit 20.
    // The two earlier NX locations shared bits 23:20. Match those two
    // values exactly, without treating arbitrary hub routes as cameras.
    uint32_t resolve(uint32_t route) const {
        if (count > kOpdCamCount) return kOpdCamCount;
        for (uint32_t port = 1; port <= count; ++port) {
            const uint32_t root = port << 20;
            const uint32_t legacy = 0x05100000u + (port << 16);
            if (route == port || route == root || route == location(port) ||
                route == legacy) return camera[port];
        }
        return kOpdCamCount;
    }
};

inline UvcPorts uvcPorts(bool rear, bool front)
{
    UvcPorts ports;
    if (rear) ports.camera[++ports.count] = kOpdCamRear;
    if (front) ports.camera[++ports.count] = kOpdCamFront;
    return ports;
}

// The controller serializes these operations with its queue lock. USB
// addresses can wrap or be reused. Each attachment gets a separate epoch.
template<class Device>
class UvcDevices {
    struct Entry {
        Device *device = nullptr;
        uint32_t epoch = 0;
        uint16_t address = 0;
        bool closing = false;
    };
    Entry entries[kOpdCamCount]{};
    uint16_t next = 0;
public:
    uint16_t reserve(uint32_t camera) {
        if (camera >= kOpdCamCount || entries[camera].address ||
            entries[camera].epoch == UINT32_MAX) return 0;
        for (unsigned n = 0; n < kOpdCamCount; ++n) {
            next = next == 127 ? 1 : next + 1;
            bool used = false;
            for (const auto &entry : entries) if (entry.address == next) used = true;
            if (!used) {
                entries[camera].address = next;
                return next;
            }
        }
        return 0;
    }
    bool bind(uint32_t camera, uint16_t address, Device *device) {
        if (camera >= kOpdCamCount || !address || entries[camera].address != address ||
            entries[camera].device || entries[camera].closing) return false;
        auto &entry = entries[camera];
        bool unique = device != nullptr;
        for (const auto &other : entries) if (other.device == device) unique = false;
        if (!unique) { entry.address = 0; return false; }
        entry.device = device;
        ++entry.epoch;
        return true;
    }
    Device *device(uint32_t camera) const {
        return camera < kOpdCamCount ? entries[camera].device : nullptr;
    }
    uint32_t identify(Device *device, uint16_t address, uint32_t &epoch) const {
        epoch = 0;
        if (device) {
            for (uint32_t i = 0; i < kOpdCamCount; ++i) {
                const auto &entry = entries[i];
                if (entry.device == device && entry.address == address) {
                    epoch = entry.epoch;
                    return i;
                }
            }
        }
        return kOpdCamCount;
    }
    bool current(uint32_t camera, uint32_t epoch) const {
        return device(camera) && entries[camera].epoch == epoch;
    }
    uint32_t detach(Device *device) {
        if (device) {
            for (uint32_t i = 0; i < kOpdCamCount; ++i) {
                if (entries[i].device != device) continue;
                entries[i].device = nullptr;
                entries[i].closing = true;
                return i;
            }
        }
        return kOpdCamCount;
    }
    void finishClose(uint32_t camera) {
        if (camera < kOpdCamCount && entries[camera].closing) {
            entries[camera].address = 0;
            entries[camera].closing = false;
        }
    }
};

template<class Frame>
struct UvcDeviceFrame {
    Frame frame{};
    uint32_t epoch = 0;
    bool changed(uint32_t current) {
        if (epoch == current) return false;
        frame = {};
        epoch = current;
        return true;
    }
};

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
