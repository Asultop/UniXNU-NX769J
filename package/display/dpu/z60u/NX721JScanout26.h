// SPDX-License-Identifier: BSD-2-Clause-Patent
// Z60U RAM32 ios26/NX721JScanout26.h and the layout predicate from
// NX721JQseed26.h. See LICENSE.z60u and LICENSE.k80. NX769J uses the
// native panel geometry, four GOP mappings and asynchronous boot restore.
#pragma once
#include "ZornDpuLatch26.h"
// Under the framebuffer writer lock. The owner supplies already leased,
// authenticated surface mappings. This class never owns a raw device address.
namespace NxScanout26 {
using Target=ZornDpuLatch26::Target;
using Result=ZornDpuLatch26::Result;
constexpr unsigned Width=1116, Height=2480, Slots=4;
struct Layout {
    uint32_t pitch;
    uint64_t bytes;
    bool valid() const {
        return pitch>=Width*4 && pitch<=0xffffu && !(pitch&3) &&
            bytes>=uint64_t(pitch)*Height;
    }
};
enum class Outcome { Latched, Retry, Ineligible, Frozen, Armed };
enum class Fault { None, Lease, Timeout, Sample, Counter, Flush, Target, Binding };
struct Buffer {
    uint64_t identity;             // stable owner identity, not a pointer
    uint64_t generation;
    uint64_t mappedBytes;
    uint32_t producer;
    Target target;
    bool qualified()const {
        const auto &t=target;
        return identity && generation && producer && t.address && !(t.address&3) &&
            Layout{t.stride,mappedBytes}.valid() &&
            mappedBytes<=(uint64_t(1)<<32)-t.address;
    }
    bool conflicts(const Buffer &b)const {
        return identity==b.identity ||
            (target.address<b.target.address+b.mappedBytes && b.target.address<target.address+mappedBytes);
    }
};
struct Queue {
    enum State : unsigned {Free, Rendering, Pending, Scanning};
    struct Slot { State state=Free; Buffer buffer{}; };
    Slot slots[Slots]{};
    // An asynchronous switch to the inherited GOP never consumes a GPU slot.
    static constexpr int Back=Slots;
    int current=-1, pending=-1;
    Target fallback{};
    bool frozen=false,started=false;
    Fault reason=Fault::None;
    uint32_t initialScan=0,priorScan=0;
    bool observedClear=false;
    uint64_t armedAt=0,submitted=0,latched=0,reverted=0,waited=0;
    bool begin(Target back,uint64_t available){
        if(started || frozen || !back.address || (back.address&3) ||
           !Layout{back.stride,available}.valid() ||
           available>(uint64_t(1)<<32)-back.address)return false;
        fallback=back;started=true;return true;
    }
    bool retain(unsigned index,const Buffer &buffer){
        if(!started || frozen || index>=Slots || slots[index].state!=Free || !buffer.qualified())return false;
        const uint64_t fallbackBytes=uint64_t(fallback.stride)*Height;
        if(buffer.target.address<fallback.address+fallbackBytes &&
           fallback.address<buffer.target.address+buffer.mappedBytes)return false;
        for(const auto &s:slots)if(s.state!=Free && buffer.conflicts(s.buffer))return false;
        slots[index]={Rendering,buffer};return true;
    }
    Target shown() const {return current<0?fallback:slots[current].buffer.target;}
    // Discard a rejected pre-flush offer only. Never drop a posted slot.
    void discard(unsigned i){
        if(i<Slots && slots[i].state==Rendering)slots[i]={};
    }
    // The display work loop separates the post from the first latch tick.
    // The NX counter read after the flush is strictly later than arm's read.
    template<class Port>
    Outcome submit(Port &port,unsigned i,uint64_t generation,uint32_t completed){
        if(frozen)return Outcome::Frozen;
        if(!started || pending>=0 || i>Slots)return Outcome::Ineligible;
        Target target=fallback;
        if(i<Slots){
            if(slots[i].state!=Rendering || slots[i].buffer.generation!=generation)
                return Outcome::Ineligible;
            const auto &b=slots[i].buffer;
            if(!completed || uint32_t(completed-b.producer)>=0x80000000u)return Outcome::Retry;
            if(!port.binding(b))return Outcome::Ineligible;
            target=b.target;
        }else if(current<0)return Outcome::Ineligible;
        if(!port.lease())return Outcome::Ineligible;
        const auto rc=ZornDpuLatch26::arm(port,shown(),target,initialScan);
        if(rc!=Result::Confirmed)return Outcome::Retry;
        // Once program() runs, report ownership even if its counter is lost.
        initialScan=port.postScan();
        armedAt=port.nowUs();
        priorScan=initialScan;observedClear=false;
        pending=int(i);
        if(i<Slots)slots[i].state=Pending;
        ++submitted;
        return Outcome::Armed;
    }
    template<class Port>
    Outcome settle(Port &port){
        if(frozen)return Outcome::Frozen;
        if(pending<0)return Outcome::Ineligible;
        const bool boot=pending==Back;
        if(port.nowUs()-armedAt>=50000)return stop(Fault::Timeout);
        if(!port.lease())return stop(Fault::Lease);
        if(!boot && !port.binding(slots[pending].buffer))return stop(Fault::Binding);
        ZornDpuLatch26::Sample s{};
        // A contended SMMU reader or an edge during the NX double observation
        // cannot prove either target. Leave both pinned for the next tick.
        if(!port.sample(s)){++waited;return Outcome::Retry;}
        if(s.fault)return stop(Fault::Sample);
        if(port.nowUs()-armedAt>=50000)return stop(Fault::Timeout);
        // Mirror K80 transfer() across nonblocking settle calls. Once clear,
        // a second pending flush cannot be attributed to the original flip.
        if(uint32_t(s.scan-initialScan)>6 || uint32_t(s.scan-priorScan)>6)return stop(Fault::Counter);
        if(!port.lease())return stop(Fault::Lease);
        priorScan=s.scan;
        if(s.pending){
            if(observedClear)return stop(Fault::Flush);
            ++waited;return Outcome::Retry;
        }
        if(!s.matches(boot?fallback:slots[pending].buffer.target))return stop(Fault::Target);
        observedClear=true;
        if(s.scan==initialScan){++waited;return Outcome::Retry;}
        if(!boot && !port.binding(slots[pending].buffer))return stop(Fault::Binding);
        // A confirmed first manual scan has its own bounded OneTe handoff.
        // Both buffers stay pinned until that operation also succeeds.
        if(!port.finishTransfer())return stop(Fault::Sample);
        if(current>=0)slots[current].state=Free;
        current=boot?-1:pending;pending=-1;
        if(boot)++reverted;
        else slots[current].state=Scanning;
        ++latched;
        return Outcome::Latched;
    }
    Outcome stop(Fault why){reason=why;frozen=true;return Outcome::Frozen;}
};
}
