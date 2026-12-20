// SPDX-License-Identifier: MIT
#pragma once
#include <stdint.h>

namespace nx769j_pixel {
struct Proof {
    uint64_t sequence;
    uint32_t slot,samples,mismatches,firstX,firstY,srcHash,dstHash,expectedHash;
    bool valid(uint64_t issued,unsigned reserved,unsigned asked,uint64_t timed) const {
        if(!sequence || sequence>UINT32_MAX || issued!=sequence || timed!=sequence ||
           slot>=3 || slot+1!=reserved || reserved!=asked ||
           samples!=2790 || mismatches>samples)return false;
        if(!mismatches)return firstX==UINT32_MAX && firstY==UINT32_MAX && dstHash==expectedHash;
        return firstX>=16 && firstX<1116 && !((firstX-16)%64) && firstY<2480 && !(firstY%16);
    }
};
static_assert(sizeof(Proof)==40);
inline uint32_t digest(const volatile uint32_t *pixels) {
    uint32_t h=2166136261u;
    for(unsigned y=0;y<2480;y+=16)
        for(unsigned x=16;x<1116;x+=64)
            h=(h^pixels[y*1116+x])*16777619u;
    return h;
}
}
