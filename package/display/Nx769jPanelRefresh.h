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
constexpr uint32_t kDsiTriggerControl = 0x084;
constexpr uint32_t kDsiCmdTrigger = 0x090;
constexpr uint32_t kDsiCmdDmaCtrl = 0x110;
constexpr uint32_t kDsiCmdModeDma = 0x15c;
constexpr uint32_t kDsiCmdDmaData = 0x17c;
constexpr uint32_t kDsiDma = 0x03c;
constexpr uint32_t kDsiDma1 = 0x390;
constexpr uint32_t kDsiDmaLength = 0x04c;
constexpr uint32_t kDsiCmdReset = 0x1ec;
constexpr uint32_t kIntfConfig = 0x004;
constexpr uint32_t kIntfMdpFrame = 0x0a4;
constexpr uint32_t kIntfFrame = 0x0ac;
constexpr uint32_t kIntfTearVsync = 0x288;
constexpr uint32_t kIntfAutoRefresh = 0x2b4;
// Magic9 command mode. The DPU can skip every second TE even while the
// panel timing is unchanged. Only touch the divisor on the R45 handoff.
struct AutoCadence {
    uint32_t before=0,after=0,saved=0,finalValue=0;
    uint64_t beforeUs=0,afterUs=0;
    bool attempted=false;
    template<class Read,class Write,class Wait,class Time>
    bool run(Read read,Write write,Wait wait,Time now) {
        constexpr uint64_t ar=kIntfBase+kIntfAutoRefresh;
        const auto stable=[&](uint32_t value) {
            return read(ar)==value && read(kIntfBase+0x284)==9 &&
                   read(kIntfBase+kIntfTearVsync)==0x18007d &&
                   read(kMdssBase+0x160fc)==0x30000 && !read(kMdssBase+0x16018) &&
                   read(kMdssBase+0x5014)==0xe3940000 && read(kMdssBase+0x7014)==0xe3940000;
        };
        auto measure=[&](uint32_t value,uint32_t hz,uint32_t &frames,uint64_t &us) {
            if(!stable(value))return false;
            const uint64_t start=now();
            const auto first=read(kIntfBase+kIntfMdpFrame);
            wait(250);
            const auto last=read(kIntfBase+kIntfMdpFrame);
            us=now()-start;
            frames=last-first;
            if(!stable(value) || first==UINT32_MAX || last==UINT32_MAX ||
               us<240000 || us>300000)return false;
            const uint64_t expected=us*hz,observed=uint64_t(frames)*1000000;
            return observed+1000000>=expected && observed<=expected+1000000;
        };
        finalValue=saved=read(ar);
        if(saved==0x80000001)return measure(saved,60,after,afterUs);
        if(saved!=0x80000002 || !measure(saved,30,before,beforeUs))return false;
        attempted=true;
        write(ar,0x80000001);
        wait(50);
        if(measure(0x80000001,60,after,afterUs)) {
            finalValue=0x80000001;
            return true;
        }
        write(ar,saved);
        finalValue=read(ar);
        return false;
    }
};
constexpr uint32_t kMeasureUs = 120000;
// The earliest change in the accepted floor/ceil pairs occurs at 11/90 s.
constexpr uint32_t kMaxMeasureUs = 11000000u / 90u;
// DSI_INT_CTRL pairs W1C status bits with mask bits. Preserve the masks
// without acknowledging TE, frame, BTA, deskew or error interrupts.
constexpr uint32_t kInterruptMasks = 0xa222aa02u;

// Pineapple sde_hw_intf_get_frame_count uses the MDP VSYNC counter
// during automatic refresh or programmable fetch. The two counters do
// not share an epoch. Never subtract values from different sources.
struct FrameWindow {
    uint32_t offset = 0;

    template <class Read>
    uint32_t sample(Read &read) {
        const uint32_t automatic = read(kIntfBase + kIntfAutoRefresh);
        const uint32_t config = read(kIntfBase + kIntfConfig);
        if (automatic == UINT32_MAX || config == UINT32_MAX) return UINT32_MAX;
        const uint32_t selected = ((automatic | config) & 0x80000000u) ? kIntfMdpFrame : kIntfFrame;
        if (offset && offset != selected) return UINT32_MAX;
        offset = selected;
        return read(kIntfBase + offset);
    }
};

template <class Read, class Write, class Delay>
struct Switcher {
    Read &read;
    Write &write;
    Delay &delay;
    uint64_t (*clockUs)() = nullptr;
    uint32_t elapsedUs = 0;
    Result result = Result::Unsupported;
    uint32_t measuredHz = 0;
    uint32_t previousHz = 0;
    uint32_t frames = 0;
    uint32_t packets = 0;
    uint32_t frameOffset = 0;
    uint32_t firstFrames = 0, firstUs = 0, trigger = 0;
    bool paired = false;

    bool commandIdle()
    {
        if ((read(kDsiBase + kDsiCtrl) & 5u) != 5u ||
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
        // The paired DSI0 FIFO path uses only the DMA registers from
        // dsi_ctrl_hw_cmn_kickoff_fifo_command.
        const uint32_t dma1 = paired ? 0 : read(kDsiBase + kDsiDma1);
        const uint32_t oldLength = read(kDsiBase + kDsiDmaLength);
        const uint32_t interrupts = read(kDsiBase + kDsiCmdDmaCtrl);
        if (dma == UINT32_MAX || dma1 == UINT32_MAX || oldLength == UINT32_MAX ||
            interrupts == UINT32_MAX || (interrupts & (1u << 24))) return false;
        const uint32_t enables = interrupts & kInterruptMasks;

        write(kDsiBase + kDsiCmdDmaCtrl, enables | 1u);
        if (read(kDsiBase + kDsiCmdDmaCtrl) & 1u) return false;
        write(kDsiBase + kDsiCmdModeDma, 0x30006u);
        write(kDsiBase + kDsiCmdDmaData,
              0xc0000000u | (uint32_t(packet.type) << 16) | packet.length);
        const uint32_t words = (packet.length + 3u) / 4u;
        for (uint32_t word = 0; word < words; ++word) {
            uint32_t value = 0xffffffffu;
            for (uint32_t byte = 0; byte < 4; ++byte) {
                const uint32_t at = word * 4u + byte;
                if (at < packet.length)
                    value = (value & ~(0xffu << (byte * 8))) |
                        (uint32_t(packet.payload[at]) << (byte * 8));
            }
            write(kDsiBase + kDsiCmdDmaData, value);
        }
        // Qualcomm's command FIFO takes pairs of words. The extra word is
        // not part of DSI_DMA_CMD_LENGTH or the packet's payload length.
        if ((1u + words) & 1u) write(kDsiBase + kDsiCmdDmaData, 0);
        write(kDsiBase + kDsiDma, (dma & ~0xc0000000u) | 0x14000000u);
        if (!paired) write(kDsiBase + kDsiDma1, dma1 & ~2u);
        write(kDsiBase + kDsiDmaLength, 4u + words * 4u);
        write(kDsiBase + kDsiCmdTrigger, 1u);

        bool complete = false;
        for (uint32_t spin = 0; spin < 5000; ++spin) {
            const uint32_t state = read(kDsiBase + kDsiCmdDmaCtrl);
            if (state & (1u << 24)) break;
            if (state & 1u) {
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
        if (!paired) write(kDsiBase + kDsiDma1, dma1);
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

    // Called only after AutoCadence verified the paired 60 Hz handoff.
    // Check the same MDP counter over two independent windows. A successful
    // FIFO command alone says nothing about the panel's new cadence.
    bool pairedWindow(uint32_t hz, uint32_t tear) {
        auto valid = [&]() {
            return read(kIntfBase + kIntfAutoRefresh) == 0x80000001u &&
                   read(kIntfBase + kIntfTearVsync) == tear &&
                   read(kIntfBase + 0x284) == 9 &&
                   read(kMdssBase + 0x160fc) == 0x30000u &&
                   !read(kMdssBase + 0x16018) &&
                   read(kMdssBase + 0x5014) == 0xe3940000u &&
                   read(kMdssBase + 0x7014) == 0xe3940000u;
        };
        if (!valid()) return false;
        FrameWindow window{};
        const uint64_t start = clockUs();
        const uint32_t a = window.sample(read);
        delay(250000);
        const uint32_t b = window.sample(read);
        const uint64_t elapsed = clockUs() - start;
        frameOffset = window.offset;
        frames = b - a;
        elapsedUs = elapsed > UINT32_MAX ? UINT32_MAX : uint32_t(elapsed);
        if (a == UINT32_MAX || b == UINT32_MAX || frameOffset != kIntfMdpFrame ||
            !valid() || elapsed < 240000 || elapsed > 300000) return false;
        const uint64_t observed = uint64_t(frames) * 1000000, expected = elapsed * hz;
        return observed + 1000000 >= expected && observed <= expected + 1000000;
    }

    Result paired120() {
        constexpr uint64_t ar = kIntfBase + kIntfAutoRefresh;
        constexpr uint64_t vs = kIntfBase + kIntfTearVsync;
        constexpr uint64_t trig = kDsiBase + kDsiTriggerControl;
        constexpr uint32_t base = 0x18007du;
        constexpr uint32_t fast = (base & ~0x7ffffu) | ((base & 0x7ffffu) / 2u);
        paired = true;
        trigger = read(trig);
        if (!clockUs || trigger == UINT32_MAX || !pairedWindow(60, base) ||
            !commandIdle()) return result = Result::Busy;
        previousHz = measuredHz = 60;
        write(ar, 1);
        delay(20000);
        if (read(ar) != 1 || !commandIdle()) {
            write(ar, 0x80000001u);
            return result = Result::Busy;
        }
        // Only the DMA trigger selector is temporarily owned here.
        const uint32_t software = (trigger & ~15u) | 4u;
        if (software != trigger) write(trig, software);
        if (read(trig) != software) {
            write(trig, trigger);
            write(ar, 0x80000001u);
            return result = Result::Busy;
        }
        bool sent = sendSet(kNx769jSwitch120, sizeof(kNx769jSwitch120)/sizeof(kNx769jSwitch120[0]));
        if (sent) {
            write(vs, fast);
            write(ar, 0x80000001u);
            delay(50000);
            const bool first = pairedWindow(120, fast);
            firstFrames = frames;
            firstUs = elapsedUs;
            if (first && pairedWindow(120, fast)) {
                if (software != trigger) write(trig, trigger);
                measuredHz = 120;
                return result = Result::Ok;
            }
            write(ar, 1);
            delay(20000);
        }
        const bool restored = read(ar) == 1 && commandIdle() &&
            sendSet(kNx769jSwitch60, sizeof(kNx769jSwitch60)/sizeof(kNx769jSwitch60[0]));
        if (software != trigger) write(trig, trigger);
        write(vs, base);
        write(ar, 0x80000001u);
        delay(50000);
        if (!restored || !pairedWindow(60, base)) {
            measuredHz = 0;
            return result = Result::RollbackFailed;
        }
        return result = sent ? Result::Measure : Result::SendFailed;
    }

    static uint32_t rawHz(uint32_t sampledFrames)
    {
        return sampledFrames
            ? uint32_t((uint64_t(sampledFrames) * 1000000ull) / kMeasureUs)
            : 0;
    }

    static uint32_t classify(uint32_t sampledFrames, uint32_t targetHz)
    {
        // At an arbitrary sampling phase a stable clock can produce either
        // floor or ceil of the expected count. A missed frame is not 120 Hz.
        const uint64_t ticks = uint64_t(targetHz) * kMeasureUs;
        if (sampledFrames == ticks / 1000000u || sampledFrames == (ticks + 999999u) / 1000000u)
            return targetHz;
        return sampledFrames > 30 ? 0 : rawHz(sampledFrames);
    }

    uint32_t measure(uint32_t targetHz = 0)
    {
        FrameWindow window{};
        const uint64_t start = clockUs ? clockUs() : 0;
        const uint32_t first = window.sample(read);
        delay(kMeasureUs);
        const uint32_t last = window.sample(read);
        frameOffset = window.offset;
        frames = first == UINT32_MAX || last == UINT32_MAX ? 0 : last - first;
        const uint64_t elapsed = clockUs ? clockUs() - start : kMeasureUs;
        elapsedUs = elapsed > UINT32_MAX ? UINT32_MAX : uint32_t(elapsed);
        // A delayed 60 Hz sample can contain 14 or 15 frames too.
        if (elapsed < kMeasureUs || elapsed > kMaxMeasureUs || frames > 30)
            return measuredHz = 0;
        measuredHz = targetHz ? classify(frames, targetHz) : rawHz(frames);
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

        previousHz = measure();
        if (!previousHz || !commandIdle()) {
            result = Result::Busy;
            return measuredHz = 0;
        }
        if (classify(frames, targetHz) == targetHz) {
            result = Result::Ok;
            return measuredHz = targetHz;
        }
        const uint32_t savedVsync = read(kIntfBase + kIntfTearVsync);
        const uint32_t savedAuto = read(kIntfBase + kIntfAutoRefresh);
        if (savedVsync == UINT32_MAX || savedAuto == UINT32_MAX) {
            result = Result::Busy;
            return measuredHz = 0;
        }
        uint32_t auto1x = savedAuto;
        if ((savedAuto & 0x80000000u) && (savedAuto & 0xffffu) > 1u)
            auto1x = (savedAuto & ~0xffffu) | 1u;
        if (auto1x & 0x80000000u) write(kIntfBase + kIntfAutoRefresh, auto1x & ~0x80000000u);

        bool sent = sendSet(target, targetCount);
        if (sent) {
            uint32_t vsync = read(kIntfBase + kIntfTearVsync);
            const uint32_t count = vsync & 0x7ffffu;
            if (targetHz == 120u && classify(frames, 60) == 60 && count >= 80u && count <= 200u)
                write(kIntfBase + kIntfTearVsync, (vsync & ~0x7ffffu) | (count / 2u));
            write(kIntfBase + kIntfAutoRefresh, auto1x);
            measure(targetHz);
        }

        if (sent && measuredHz == targetHz) {
            result = Result::Ok;
            return measuredHz;
        }

        result = sent ? Result::Measure : Result::SendFailed;
        const uint32_t failedHz = measuredHz;
        // Measurement resumed automatic transfers. Pause them again before
        // the rollback packets, just as for the initial command set.
        if (sent && (auto1x & 0x80000000u))
            write(kIntfBase + kIntfAutoRefresh, auto1x & ~0x80000000u);
        sent = sendSet(kNx769jSwitch60,
                       sizeof(kNx769jSwitch60) / sizeof(kNx769jSwitch60[0]));
        write(kIntfBase + kIntfTearVsync, savedVsync);
        write(kIntfBase + kIntfAutoRefresh, savedAuto);
        if (!sent) {
            result = Result::RollbackFailed;
            measuredHz = failedHz;
            return measuredHz;
        }
        measure(60);
        if (measuredHz != 60) {
            result = Result::RollbackFailed;
            return measuredHz;
        }
        return measuredHz;
    }
};

} // namespace nx769j_panel
