// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>
namespace nx_resident_smp {
constexpr unsigned cores=7, all=0x7f;
constexpr uint32_t physical[cores]={0,0x200,0x300,0x400,0x500,0x600,0x700};
struct Snapshot {
    uint32_t count,available,boot;
    uint32_t step[cores],target[cores],seen[cores],fail[cores];
    int32_t psci[cores];
    uint32_t timer[cores],ipi[cores];
};
inline unsigned ready(const Snapshot &s) {
    if(s.count!=cores || s.available!=cores)return 0;
    bool boot_known=false;
    unsigned mask=0;
    for(unsigned i=0;i<cores;i++) {
        if(physical[i]==(s.boot&0xffffff)) {boot_known=true;mask|=1u<<i;continue;}
        if(s.step[i]==7 && !s.fail[i] && !s.psci[i] && s.target[i]==physical[i] &&
            (s.seen[i]&0xffffff)==physical[i])mask|=1u<<i;
    }
    return boot_known?mask:0;
}
struct Progress {
    uint32_t timer[cores]={},ipi[cores]={};
    unsigned timers=0,ipis=0;
    void sample(const Snapshot &s) {
        unsigned t=0,p=0;
        for(unsigned i=0;i<cores;i++) {
            if(s.timer[i]!=timer[i])t|=1u<<i;
            if(s.ipi[i]!=ipi[i])p|=1u<<i;
            timer[i]=s.timer[i];ipi[i]=s.ipi[i];
        }
        if(ready(s)==all) {timers|=t;ipis|=p;}else{timers=ipis=0;}
    }
};
}
