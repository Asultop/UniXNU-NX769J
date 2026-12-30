// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../cpu/ResidentSmp.h"
#include "../cpu/ResidentEpss.h"
#include <assert.h>
using namespace nx_resident_smp;
int main() {
    nx769j_epss::Table lut={};
    const unsigned l[]={26,32,38,44,50,56,62,67,73,78,84,89,95,100,106,111,114,117,121,124,127,131,134,137,141,144,148,151,154};
    lut.scanned=true;lut.rows=29;lut.lowest=l[0]*19200;lut.highest=l[28]*19200;
    for(unsigned i=0;i<29;i++){lut.khz[i]=l[i]*19200;lut.index[i]=i;lut.words[i]=(1u<<30)|(2u<<16)|l[i];}
    unsigned selected=99;
    assert(nx_resident_epss::select(lut,1,1,0,28,1200000,selected) && selected==6);
    assert(nx_resident_epss::select(lut,1,1,0,0,1200000,selected) && selected==0);
    assert(!nx_resident_epss::select(lut,0,1,0,28,1200000,selected));
    assert(!nx_resident_epss::select(lut,1,1,1,28,1200000,selected));
    assert(!nx_resident_epss::select(lut,1,UINT32_MAX,0,28,1200000,selected));
    assert(!nx_resident_epss::select(lut,1,1,0,39,1200000,selected));
    assert(!nx_resident_epss::select(lut,1,1,0,28,100000,selected));

    Snapshot s={};s.count=s.available=7;
    for(unsigned i=0;i<cores;i++) {
        s.step[i]=7;s.target[i]=s.seen[i]=physical[i];
        s.timer[i]=10;s.ipi[i]=1;
    }
    assert(ready(s)==all); // R89 boot CPU0.
    s.boot=0x200;s.step[1]=0;s.target[1]=s.seen[1]=0;
    assert(ready(s)==all); // Resident boot CPU2 is logical 1.
    s.step[0]=1;assert(ready(s)==0x7e); // The previous queue omitted CPU0.
    s.step[0]=7;s.psci[0]=-4;assert(ready(s)==0x7e);
    s.psci[0]=0;s.seen[0]=0x100;assert(ready(s)==0x7e);
    s.seen[0]=0;
    Progress p;s.ipi[0]=0;p.sample(s);
    assert(p.timers==all && p.ipis==0x7e);
    s.ipi[0]=1;p.sample(s);assert(p.ipis==all);
    s.available=6;p.sample(s);assert(!p.timers && !p.ipis);
    s.available=7;p.sample(s);assert(!p.timers && !p.ipis);
    for(unsigned i=0;i<cores;i++){s.timer[i]++;s.ipi[i]++;}
    p.sample(s);assert(p.timers==all && p.ipis==all);
    s.boot=0x100;assert(!ready(s)); // Observer must never be an XNU CPU.
}
