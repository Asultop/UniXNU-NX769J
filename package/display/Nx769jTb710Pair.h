// SPDX-License-Identifier: BSD-2-Clause-Patent
// From limingerf/UniXNU-tb710fu@bf0838d06cd6aa7c33d939f428a0bd99aa9b775c
// package/GopDisplaySupport.cpp, Q8 slot, write, mark-written and flip hooks.
// The three NX anchors and their descriptors never move or get evicted.
#pragma once
#include "Nx769jTb710Dpu.h"

namespace nx_tb {
namespace dpu = nx769j_tb710_dpu;
constexpr uint32_t kLease=0x4e585531, kSeal=0x4e585532, kCancel=0x4e585533;
constexpr uint32_t kTag=0x4e580200;
struct Request { uint64_t sequence; uint32_t magic,slot; };
struct MappingReply {
    uint64_t address,bytes;
    uint32_t slot,magic,pixelOffset,pixelPitch,flagPitch,reserved;
};
struct Receipt { uint64_t sequence; uint32_t magic,slot,linear,compressed; };
static_assert(sizeof(Request)==16 && sizeof(MappingReply)==40 && sizeof(Receipt)==24);

// A mapping is immutable after publication. Each reserve starts a fresh
// first-write proof. All field mutations after issue run under g.lock or
// after the producer has been sealed and the presenter has retired it.
struct TbDpuUbwcSlot {
    uint64_t linearFirstPa,compFirstPa,compMidPa,compLastPa;
    uint32_t compIova,pixelOffset,pixelPitch,flagPitch,totalBytes;
    uint32_t firstWriteFence,firstWriteRing;
    bool valid,paired,gpuWritten;
    uint64_t sequence;
    uint32_t linearTicket;
    bool published,conflict;

    bool pair(unsigned slot,uint64_t anchor,const uint64_t *pages,unsigned count,uint32_t address) {
        if (slot>=3 || !anchor || paired || !dpu::validPages(pages,count) ||
            address!=dpu::iova(4+slot) || anchor!=dpu::latch::kSlot0+slot*0xa90000u)
            return false;
        linearFirstPa=anchor;
        compFirstPa=pages[0];
        compMidPa=pages[count/2];
        compLastPa=pages[count-1];
        compIova=address;
        pixelOffset=dpu::kPixelOffset;
        pixelPitch=dpu::kPixelPitch;
        flagPitch=dpu::kFlagPitch;
        totalBytes=dpu::kTotalBytes;
        valid=paired=true;
        return true;
    }
    void begin(uint64_t seq,uint32_t ticket) {
        sequence=seq;
        linearTicket=ticket;
        firstWriteFence=firstWriteRing=0;
        gpuWritten=published=conflict=false;
    }
    void note(uint64_t first,uint32_t fence,uint32_t ring,uint64_t middle,uint64_t last,uint64_t bytes) {
        if (!valid || !paired || !sequence || !linearTicket || first!=compFirstPa) return;
        if (!fence || firstWriteFence || ring || middle!=compMidPa ||
            last!=compLastPa || bytes!=totalBytes || int32_t(fence-linearTicket)<=0) {
            conflict=true;
            return;
        }
        firstWriteFence=fence;
        firstWriteRing=ring;
    }
    bool tryMarkWritten(uint64_t seq,uint32_t linear,uint32_t ticket,uint32_t retired,
                        bool timed,bool publish) {
        if (!valid || !paired || conflict || gpuWritten || published ||
            !seq || sequence!=seq || !linear || linear!=linearTicket ||
            !retired || int32_t(retired-linear)<0 || firstWriteRing || ticket!=firstWriteFence) return false;
        if (!ticket) return !publish;
        // TB permits a ring-local prefix. NX requires the tighter software
        // prefix, after the cache acquire, plus a successful CP timestamp.
        if (!timed || int32_t(retired-firstWriteFence)<0) return false;
        gpuWritten=true;
        published=publish;
        return true;
    }
    bool get(uint64_t seq,dpu::Surface &surface) const {
        if (!seq || seq!=sequence || !valid || !paired || !compIova ||
            !gpuWritten || !published || conflict) return false;
        surface={compIova,pixelOffset,pixelPitch,flagPitch,totalBytes};
        return dpu::valid(surface);
    }
};
}
