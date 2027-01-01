// SPDX-License-Identifier: BSD-2-Clause-Patent
// BF068 / RM692H0, DSI0 v2.8. See docs/official-panel-transport.md.
#pragma once
#include "Nx769jPanelRefresh.h"

namespace nx769j_panel {

// For a normalized signed Q16 request use the stock non-HDR Android scales.
// Blank, AOD, HBM and out-of-range values do not belong to this command.
inline uint32_t normalDbv(int32_t level)
{
    if (level <= 0 || level > 65536) return 0;
    const uint32_t logical = (uint32_t(level) * 2047u + 32768u) >> 16;
    const uint32_t dbv = logical * 3515u / 2047u;
    return dbv < 15 ? 15 : dbv;
}

enum class Transfer : unsigned { Complete, Busy, Unavailable, Uncertain, Pending };

// Exactly one outstanding DSI0 FIFO command. A zero level means no owner.
// Preserve the pre-trigger image through asynchronous work-loop callbacks.
struct DbvTransaction {
    int32_t level;
    uint32_t savedDma, savedLength, polls;
    uint64_t startedUs;
    bool ackSent;
    static constexpr unsigned intervalUs=977, maxPolls=48, maxUs=50000;
    static constexpr uint64_t ctrl=kDsiBase+kDsiCtrl, status=kDsiBase+kDsiStatus;
    static constexpr uint64_t fifo=kDsiBase+kDsiCmdModeDma, irq=kDsiBase+kDsiCmdDmaCtrl;
    static constexpr uint64_t dma=kDsiBase+kDsiDma, len=kDsiBase+kDsiDmaLength;
    static constexpr uint32_t error=1u<<24, done=1u;

    uint32_t commandDma() const {return (savedDma & ~0xc0000000u) | 0x14000000u;}

    template<class Read>
    bool paired(Read read) const {
        return read(ctrl)==0x1f5u && read(kDsiBase+kDsiTriggerControl)==0x80000004u;
    }
    template<class Read>
    bool owned(Read read) const {
        return paired(read) && read(fifo)==0x30006u && read(len)==8u && read(dma)==commandDma();
    }

    // A poll never calls the trigger. Require both engines idle and our
    // observed completion before touching the W1C register or FIFO.
    template<class Read, class Write, class Delay, class Clock>
    Transfer poll(int32_t target,Read read,Write write,Delay delay,Clock now) {
        if(!level || level!=target || polls>=maxPolls || now()-startedUs>maxUs || !owned(read))
            return Transfer::Uncertain;
        ++polls;
        if(!ackSent) {
            const uint32_t flags=read(irq), engine=read(status);
            if((flags&(error|kInterruptMasks)) || engine==UINT32_MAX)return Transfer::Uncertain;
            if(!(flags&done) || (engine&6u))return Transfer::Pending;
            if(!owned(read) || (read(irq)&(error|kInterruptMasks|done))!=done)
                return Transfer::Uncertain;
            const uint32_t check=read(status);
            if(check==UINT32_MAX)return Transfer::Uncertain;
            if(check&6u)return Transfer::Pending;
            write(irq,done);
            ackSent=true;
        }
        // DSI0 can start another MDP refresh between W1C and FIFO cleanup.
        // Preserve the same transaction and deadline across that refresh.
        // A second DMA, a fresh completion or lost ownership is terminal.
        if(!owned(read) || (read(irq)&(error|kInterruptMasks|done)))return Transfer::Uncertain;
        const uint32_t active=read(status);
        if(active&2u)return Transfer::Uncertain;
        if(active&4u)return Transfer::Pending;
        write(fifo,0u);
        write(kDsiBase+kDsiCmdReset,1u);
        delay(1u);
        write(kDsiBase+kDsiCmdReset,0u);
        write(dma,savedDma);
        write(len,savedLength);
        if(!paired(read) || read(fifo) || read(len)!=savedLength || read(dma)!=savedDma ||
           (read(irq)&(error|kInterruptMasks|done)))return Transfer::Uncertain;
        level=0;
        ackSent=false;
        return Transfer::Complete;
    }

    template<class Read, class Write, class Delay, class Clock>
    Transfer begin(int32_t target,Read read,Write write,Delay delay,Clock now) {
        const uint32_t dbv=normalDbv(target);
        if(level || !dbv || !paired(read) || read(fifo))return Transfer::Unavailable;
        savedDma=read(dma);
        savedLength=read(len);
        if(savedDma==UINT32_MAX || savedLength==UINT32_MAX ||
           (read(irq)&(kInterruptMasks|error|done)))return Transfer::Unavailable;
        const uint32_t engine=read(status);
        if(engine==UINT32_MAX)return Transfer::Unavailable;
        if(engine&6u)return Transfer::Busy;
        write(fifo,0x30006u);
        write(kDsiBase+kDsiCmdDmaData,0xc0390003u);
        write(kDsiBase+kDsiCmdDmaData,0xff000051u|((dbv&255u)<<16)|((dbv>>8)<<8));
        write(dma,commandDma());
        write(len,8u);
        if(!owned(read) || (read(irq)&(kInterruptMasks|error|done)))return Transfer::Uncertain;
        level=target;
        polls=0;
        ackSent=false;
        startedUs=now();
        write(kDsiBase+kDsiCmdTrigger,1u);
        return poll(target,read,write,delay,now);
    }
};

struct BrightnessQueue {
    int32_t request, pending;
    uint32_t completed, waits;
    bool armed, failed;
    bool offer(int32_t q16) {
        if (failed || !normalDbv(q16)) return false;
        request = q16;
        return true;
    }
    // A replaced or cancelled request does not release a launched DMA.
    void cancel() { if(!pending)armed=false; request=0; waits=0; }
    void abandon() { if(pending)failed=true; pending=0; cancel(); }
    // An unchanged request coalesces with the last successful transfer.
    bool due() const { return !failed && request && normalDbv(request) != completed; }
    bool retry() { return ++waits < 48; }
};
} // namespace nx769j_panel
