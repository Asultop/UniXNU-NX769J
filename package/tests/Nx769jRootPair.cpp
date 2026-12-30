// SPDX-License-Identifier: BSD-2-Clause-Patent
// Two noncoherent DMA slots with an independently visible device copy.
#include "Bridge.h"
#include "../storage/Nx769jResidentUfs.h"
#include "../storage/Nx769jUfsShutdown.h"
#include <initializer_list>
static nx_ufs::Policy nxPolicy;
constexpr unsigned kIOReturnNotPermitted=0xe00002e2;
#include "RootCommands.h"
static bool online;
static unsigned errors;
static bool nx769j_owner_health() {
    return online && gHost.ready && !gHost.poisoned && !nxPolicy.failed && !nxPolicy.writeCount;
}
static void nx_shutdown_note_locked(unsigned add,unsigned clear) {
    assert(add==NX_UFS_TRANSFER_ERROR && clear==NX_UFS_SYNC_OK);
    ++errors;
}
#define IOLog(...) ((void)0)
#include "../storage/Nx769jRootPair.inc"

enum Mode { Good, Reverse, Tag0, Tag1, Residual, Timeout0, Timeout1, Fatal, Issue1,
            Check0, Check1, Busy0, Full1, BusyBoth, FullAlways, Ocs0, Ocs1, BusyCheck, BusyOcs, CheckFull };
static Mode mode;
static uint64_t now;
static unsigned rings[2], armed, peak, delayCalls, dataAcquired;
alignas(4096) static uint8_t device[kDmaBytes], output[2*kDataMax];
alignas(4096) static uint8_t list[4096];
static constexpr unsigned first=0x1000;
static void complete(unsigned i) {
    const auto s=ufsSlot(i);
    if (!(armed & s.bit)) return;
    uint8_t *entry=gListUncached ? s.utrd : device+ufsSlotUtrdOffset(i);
    uint8_t *rsp=device+ufsSlotUcdOffset(i)+kRspOffset;
    rsp[0]=0x21; rsp[3]=s.entry;
    if (mode==(i?Tag1:Tag0)) ++rsp[3];
    if (mode==Residual && i) rsp[15]=1;
    if (mode==(i?Check1:Check0)) rsp[7]=2;
    if (mode==FullAlways && i) rsp[7]=0x28;
    if (mode==BusyCheck) rsp[7]=i ? 2 : 8;
    if (mode==CheckFull) rsp[7]=i ? 0x28 : 2;
    if (mode==BusyOcs && !i) rsp[7]=8;
    if ((mode==BusyBoth || mode==(i?Full1:Busy0)) && rings[i]==1) rsp[7]=i?0x28:8;
    memset(device+ufsSlotDataOffset(i),0x61+i,kDataMax);
    entry[8]=mode==(i?Ocs1:Ocs0) || (mode==BusyOcs && i) ? 3 : 0;
    armed&=~s.bit;
}
static uint64_t io(unsigned op,uint64_t at,uint64_t value,void *bytes) {
    if (op==4) return now;
    if (op==5) { now+=value+10000; ++delayCalls; return 0; }
    if (op==2 || op==3) {
        assert(at>=gHost.phys && at-gHost.phys+value<=sizeof(device));
        auto *p=device+(at-gHost.phys);
        if (op==2) memcpy(p,bytes,value);
        else {
            if (value==kDataMax) ++dataAcquired;
            memcpy(bytes,p,value);
        }
        return 0;
    }
    if (op==0 && at==0x20) return mode==Fatal && rings[1] ? kUfsFatalStatus : 0;
    if (op==1 && at==0x20) { assert(value==1);return 0; }
    assert(at==0x58);
    if (op==0) {
        if (mode==Issue1 && rings[0] && !rings[1]) {
            complete(0);
            return ufsSlot(1).bit;
        }
        if (rings[0] && rings[1]) {
            if (mode==Reverse && !delayCalls) complete(1);
            else {
                if (mode!=Timeout0) complete(0);
                if (mode!=Timeout1) complete(1);
            }
        }
        return armed;
    }
    assert(op==1 && (value==1 || value==ufsSlot(1).bit) && !(value & armed));
    const unsigned i=value==1 ? 0 : 1;
    const auto s=ufsSlot(i);
    const uint8_t *c=device+ufsSlotUcdOffset(i);
    assert(nxPolicy.allows(c,2,kDataMax,s.entry) && c[3]==s.entry && c[16]==0x28);
    assert(c[2]==0 && loadBe32(c+18)==NX_UNIXNU_FIRST+first+32*i && c[24]==32);
    const auto *entry=gListUncached ? s.utrd : device+ufsSlotUtrdOffset(i);
    uint64_t descriptor=0, data=0;
    memcpy(&descriptor,entry+16,8); memcpy(&data,c+kPrdtOffset,8);
    assert(descriptor==s.ucdPhys && data==s.dataPhys && entry[8]==15);
    assert((gSlotFree&3)==0 && gSlotsBusy==2);
    if (rings[i]++) assert(!armed && rings[!i]); // retry only after both original completions
    armed|=s.bit;
    if (armed==(1u|ufsSlot(1).bit)) peak=2;
    return 0;
}
static void reset(bool wc,Mode selected=Good) {
    mode=selected; online=true;now=1000;
    errors=rings[0]=rings[1]=armed=peak=delayCalls=dataAcquired=0;
    memset(memory,0,sizeof(memory)); memset(device,0,sizeof(device)); memset(output,0xcf,sizeof(output));
    callback=io;
    gHost={memory,0x800000000ULL,true,false,0,nullptr,kDmaBytes};
    nxPolicy={};nxPolicy.rootBlocks=first+64;
    gOutstanding=0;gSlotsBusy=0;gSlotsPeak=0;gHostPanic=false;gZeroCopy=false;
    gSlotWaitHead=nullptr;
    hostSlotGeometryRegionA(8);
    if (wc) {
        memset(gEntrySlot,-1,sizeof(gEntrySlot));
        gListUncached=true;
        for (unsigned i=0;i<8;++i)
            hostSlotGeometry(i,list+32*i,i,memory+ufsSlotUcdOffset(i),gHost.phys+ufsSlotUcdOffset(i),
                             memory+ufsSlotDataOffset(i),gHost.phys+ufsSlotDataOffset(i));
    }
    hostSlotsInit(8,reinterpret_cast<IOLock *>(memory));
}
static int run() {return nx769j_resident_ufs_read_pair(first,output,output+kDataMax);}
int main() {
    unsigned cases=0;
    for (bool wc : {false,true}) {
        for (auto fault : {Good,Reverse,Tag0,Tag1,Residual,Timeout0,Timeout1,Fatal,Issue1,
                           Check0,Check1,Busy0,Full1,BusyBoth,FullAlways,Ocs0,Ocs1,BusyCheck,BusyOcs,CheckFull}) {
            reset(wc,fault);
            const bool pass=fault==Good || fault==Reverse || fault==Busy0 || fault==Full1 || fault==BusyBoth;
            assert(run()==(pass ? 0 : 1) && errors==unsigned(!pass));
            assert(rings[0] && (fault==Issue1 ? !rings[1] : peak==2));
            if (fault==Reverse) assert(delayCalls);
            if (fault==FullAlways) assert(rings[0]==1 && rings[1]==kBusyRetries+1);
            if (fault==BusyBoth) assert(rings[0]==2 && rings[1]==2);
            if (fault==BusyCheck || fault==BusyOcs || fault==CheckFull)
                assert(rings[0]==1 && rings[1]==1 && !delayCalls);
            if (fault==Timeout0 || fault==Timeout1 || fault==Fatal) {
                assert(gHost.poisoned && !gHost.ready && gOutstanding);
                for (unsigned i=0;i<2;++i) if (gOutstanding&ufsSlot(i).bit) assert(!(gSlotFree&(1u<<i)));
            } else assert(!gOutstanding && gSlotFree==127 && !gSlotsBusy);
            if (fault==Issue1 || fault==Tag0) assert(gHost.poisoned);
            for (unsigned j=0;j<sizeof(output);++j)
                assert(output[j]==(pass ? 0x61+(j>=kDataMax) : 0xcf));
            if (pass) assert(dataAcquired>=2);
            ++cases;
        }
        for (unsigned i=0;i<15;++i) {
            reset(wc);
            UfsSlotWaiter waiter{};
            switch (i) {
            case 0: hostSlotsInit(1,gSlotLock);break;
            case 1: hostSlotsInit(2,gSlotLock);break;
            case 2: gSlotFree&=~2u;break;
            case 3: gSlotWaitHead=&waiter;break;
            case 4: gSlotsBusy=1;break;
            case 5: gOutstanding=2;break;
            case 6: gHostPanic=true;break;
            case 7: gZeroCopy=true;break;
            case 8: gSlotGeom[1].entry=0;break;
            case 9: gSlotGeom[1].dataPhys=gSlotGeom[0].dataPhys;break;
            case 10:gSlotGeom[1].ucd=gSlotGeom[0].ucd;break;
            case 11:gHost.dmaBytes=kDmaBytesOneSlot;break;
            case 12:gSlotGeom[1].utrd=gSlotGeom[0].utrd;break;
            case 13:gSlotLock=nullptr;break;
            case 14:gEntrySlot[gSlotGeom[1].entry]=-1;break;
            }
            const auto free=gSlotFree;
            assert(run()==-1 && gSlotFree==free && !errors && !rings[0] && !rings[1]);
            ++cases;
        }
        reset(wc);
        assert(nx769j_resident_ufs_read_pair(first+1,output,output+kDataMax)==1);
        assert(nx769j_resident_ufs_read_pair(UINT64_MAX,output,output+kDataMax)==1);
        assert(nx769j_resident_ufs_read_pair(first,output,output+4096)==1);
        online=false;
        assert(run()==1 && !errors && !rings[0] && !rings[1]);
        cases+=4;
    }
    printf("PASS %u command, DMA, fallback and quarantine cases\n",cases);
}
