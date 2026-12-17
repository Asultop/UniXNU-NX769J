// SPDX-License-Identifier: BSD-2-Clause-Patent
// Stateful Magic9 refresh switching. Packet data comes from the authenticated
// ABL/dtbo arrays in Nx769jPanelModes.h. This unit owns no panel policy.
#pragma once

#include <stdint.h>

#include "Nx769jPanelModes.h"

namespace nx769j_panel {

enum class Result : uint32_t {
    Ok = 0,
    Unsupported,
    Busy,
    SendFailed,
    Measure,
    RollbackFailed,
};

inline const char *name(Result result)
{
    switch (result) {
    case Result::Ok: return "ok";
    case Result::Unsupported: return "unsupported";
    case Result::Busy: return "busy";
    case Result::SendFailed: return "send-failed";
    case Result::Measure: return "measure";
    case Result::RollbackFailed: return "rollback-failed";
    }
    return "unknown";
}

constexpr uint64_t kDsiBase = 0x0ae94000ull;
constexpr uint64_t kMdssBase = 0x0ae00000ull;
constexpr uint64_t kIntfBase = kMdssBase + 0x36000ull;
constexpr uint32_t kDsiCtrl = 0x004;
constexpr uint32_t kDsiStatus = 0x008;
constexpr uint32_t kDsiCmdTrigger = 0x090;
constexpr uint32_t kDsiCmdDmaCtrl = 0x110;
constexpr uint32_t kDsiCmdModeDma = 0x15c;
constexpr uint32_t kDsiCmdDmaData = 0x17c;
constexpr uint32_t kDsiDma = 0x03c;
constexpr uint32_t kDsiDma1 = 0x390;
constexpr uint32_t kDsiDmaLength = 0x04c;
constexpr uint32_t kDsiCmdReset = 0x1ec;
constexpr uint32_t kIntfFrame = 0x0ac;
constexpr uint32_t kIntfTearVsync = 0x288;
constexpr uint32_t kIntfAutoRefresh = 0x2b4;
constexpr uint32_t kMeasureUs = 120000;

template <class Read, class Write, class Delay>
struct Switcher {
    Read &read;
    Write &write;
    Delay &delay;
    Result result = Result::Unsupported;
    uint32_t measuredHz = 0;
    uint32_t frames = 0;
    uint32_t packets = 0;

    bool commandIdle()
    {
        if ((read(kDsiBase + kDsiCtrl) & 1u) == 0 ||
            read(kDsiBase + kDsiCmdModeDma) != 0) return false;
        for (uint32_t spin = 0; spin < 5000; ++spin) {
            if ((read(kDsiBase + kDsiStatus) & 6u) == 0) return true;
            delay(10);
        }
        return false;
    }

    bool send(const NX769J_DSI_PACKET &packet)
    {
        if (packet.type != 0x39 || packet.length < 2 || packet.length > sizeof(packet.payload) ||
            (packet.flags != 0 && packet.flags != 0x40)) return false;
        if (!commandIdle()) return false;

        const uint32_t dma = read(kDsiBase + kDsiDma);
        const uint32_t dma1 = read(kDsiBase + kDsiDma1);
        const uint32_t oldLength = read(kDsiBase + kDsiDmaLength);
        const uint32_t enables = read(kDsiBase + kDsiCmdDmaCtrl);

        write(kDsiBase + kDsiCmdDmaCtrl, enables | 1u);
        write(kDsiBase + kDsiCmdModeDma, 0x30006u);
        write(kDsiBase + kDsiCmdDmaData,
              0xc0000000u | (uint32_t(packet.type) << 16) | packet.length);
        const uint32_t words = (packet.length + 3u) / 4u;
        for (uint32_t word = 0; word < words; ++word) {
            uint32_t value = 0xffff0000u;
            for (uint32_t byte = 0; byte < 4; ++byte) {
                const uint32_t at = word * 4u + byte;
                if (at < packet.length)
                    value = (value & ~(0xffu << (byte * 8))) |
                        (uint32_t(packet.payload[at]) << (byte * 8));
            }
            write(kDsiBase + kDsiCmdDmaData, value);
        }
        write(kDsiBase + kDsiDma, (dma & ~0xc0000000u) | 0x14000000u);
        write(kDsiBase + kDsiDma1, dma1 & ~2u);
        write(kDsiBase + kDsiDmaLength, 4u + words * 4u);
        write(kDsiBase + kDsiCmdTrigger, 1u);

        bool complete = false;
        for (uint32_t spin = 0; spin < 5000; ++spin) {
            if (read(kDsiBase + kDsiCmdDmaCtrl) & 1u) {
                complete = true;
                break;
            }
            delay(10);
        }

        write(kDsiBase + kDsiCmdDmaCtrl, enables | 1u);
        write(kDsiBase + kDsiCmdModeDma, 0u);
        write(kDsiBase + kDsiCmdReset, 1u);
        delay(1);
        write(kDsiBase + kDsiCmdReset, 0u);
        write(kDsiBase + kDsiDma, dma);
        write(kDsiBase + kDsiDma1, dma1);
        write(kDsiBase + kDsiDmaLength, oldLength);
        if (complete && packet.waitMs) delay(uint32_t(packet.waitMs) * 1000u);
        return complete;
    }

    bool sendSet(const NX769J_DSI_PACKET *rows, uint32_t count)
    {
        for (uint32_t index = 0; index < count; ++index) {
            if (!send(rows[index])) return false;
            ++packets;
        }
        return true;
    }

    uint32_t measure()
    {
        const uint32_t first = read(kIntfBase + kIntfFrame);
        delay(kMeasureUs);
        frames = read(kIntfBase + kIntfFrame) - first;
        const uint32_t raw = uint32_t((uint64_t(frames) * 1000000ull) / kMeasureUs);
        if (frames >= 13 && frames <= 17) measuredHz = 120;
        else if (frames >= 9 && frames <= 13) measuredHz = 90;
        else if (frames >= 5 && frames <= 9) measuredHz = 60;
        else measuredHz = raw;
        return measuredHz;
    }

    uint32_t run(uint32_t targetHz)
    {
        const NX769J_DSI_PACKET *target = nullptr;
        uint32_t targetCount = 0;
        if (targetHz == 60) {
            target = kNx769jSwitch60;
            targetCount = sizeof(kNx769jSwitch60) / sizeof(kNx769jSwitch60[0]);
        } else if (targetHz == 90) {
            target = kNx769jSwitch90;
            targetCount = sizeof(kNx769jSwitch90) / sizeof(kNx769jSwitch90[0]);
        } else if (targetHz == 120) {
            target = kNx769jSwitch120;
            targetCount = sizeof(kNx769jSwitch120) / sizeof(kNx769jSwitch120[0]);
        } else {
            result = Result::Unsupported;
            return measuredHz = 0;
        }

        const uint32_t savedVsync = read(kIntfBase + kIntfTearVsync);
        const uint32_t savedAuto = read(kIntfBase + kIntfAutoRefresh);
        uint32_t auto1x = savedAuto;
        if ((savedAuto & 0x80000000u) && (savedAuto & 0xffffu) > 1u)
            auto1x = (savedAuto & ~0xffffu) | 1u;
        if (auto1x & 0x80000000u) write(kIntfBase + kIntfAutoRefresh, auto1x & ~0x80000000u);

        bool sent = sendSet(target, targetCount);
        if (sent) {
            uint32_t vsync = read(kIntfBase + kIntfTearVsync);
            const uint32_t count = vsync & 0x7ffffu;
            if (count >= 80u && count <= 200u)
                write(kIntfBase + kIntfTearVsync, (vsync & ~0x7ffffu) | (count / 2u));
            write(kIntfBase + kIntfAutoRefresh, auto1x);
            measure();
        }

        if (sent && measuredHz == targetHz) {
            result = Result::Ok;
            return measuredHz;
        }

        result = sent ? Result::Measure : Result::SendFailed;
        const uint32_t failedHz = measuredHz;
        sent = sendSet(kNx769jSwitch60,
                       sizeof(kNx769jSwitch60) / sizeof(kNx769jSwitch60[0]));
        write(kIntfBase + kIntfTearVsync, savedVsync);
        write(kIntfBase + kIntfAutoRefresh, savedAuto);
        if (!sent) {
            result = Result::RollbackFailed;
            measuredHz = failedHz;
            return measuredHz;
        }
        measure();
        if (measuredHz != 60) {
            result = Result::RollbackFailed;
            return measuredHz;
        }
        result = Result::Measure;
        return measuredHz;
    }
};

} // namespace nx769j_panel
