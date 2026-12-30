// SPDX-License-Identifier: BSD-2-Clause-Patent
// One XNU heartbeat worker samples the same SM8650 groups as ObserverEpss.
#include <IOKit/IOLib.h>
#include <pexpert/pexpert.h>
#include <mach/mach_time.h>
#include <mach/vm_prot.h>
#include "../cpu/Tsens.h"
extern "C" vm_offset_t ml_io_map_with_prot(vm_offset_t,vm_size_t,vm_prot_t);
extern "C" void nx769j_cdc_thermal_sample(int,unsigned);
namespace ts=nx769j_tsens;
#include "../cpu/ResidentSmp.h"
#include "../cpu/ResidentEpss.h"
static unsigned epssDomains;
static bool epssFailed;
static void cap_epss(unsigned ready,unsigned timers,unsigned ipis,bool report) {
    unsigned cap=0;
    PE_parse_boot_argn("nx769j-epss-cap-khz",&cap,sizeof(cap));
    static volatile uint32_t *regs;
    if(epssDomains==0xe && report && regs) {
        for(unsigned d=1;d<4;d++) {
            auto *r=regs+(d-1)*0x400;
            printf("NX769J RESIDENT EPSS steady domain=%u request=%u state_khz=%u\n",
                d,r[nx769j_epss::requestOffset()/4],nx769j_epss::stateKHz(r[nx769j_epss::StateOffset/4]));
        }
    }
    if(!cap || epssFailed || epssDomains==0xe || ready!=0x7f || timers!=0x7f || ipis!=0x7f)return;
    if(cap<500000 || cap>1500000){epssFailed=true;return;}
    if(!regs)regs=reinterpret_cast<volatile uint32_t *>(ml_io_map_with_prot(
        0x17d92000,3*0x1000,VM_PROT_READ|VM_PROT_WRITE));
    if(!regs){epssFailed=true;return;}
    namespace ep=nx769j_epss;
    for(unsigned domain=1;domain<4;domain++) {
        auto *r=regs+(domain-1)*0x400;
        auto read=[r](unsigned offset){uint32_t v=r[offset/4];__asm__ volatile("dsb sy":::"memory");return v;};
        const auto table=ep::Table::scan([&](unsigned i){return read(ep::lutOffset(i));});
        uint32_t enable=read(0),control=read(ep::ControlOffset),request=read(ep::requestOffset());
        unsigned selected=0;
        if(!nx_resident_epss::select(table,domain,enable,control,request,cap,selected) ||
            read(ep::StateOffset)==UINT32_MAX || read(ep::ControlOffset)!=control ||
            read(ep::requestOffset())!=request || read(ep::lutOffset(selected))!=table.words[selected]) {
            printf("NX769J RESIDENT EPSS refused domain=%u enable=%x ctrl=%x request=%u valid=%u\n",
                domain,enable,control,request,unsigned(table.matches(domain)));
            epssFailed=true;return;
        }
        if(selected!=request) {
            r[ep::requestOffset()/4]=selected;
            __asm__ volatile("dsb sy":::"memory");
        }
        unsigned actual=read(ep::requestOffset());
        printf("NX769J RESIDENT EPSS domain=%u request=%u selected=%u readback=%u cap_khz=%u state_khz=%u\n",
            domain,request,selected,actual,cap,ep::stateKHz(read(ep::StateOffset)));
        if(actual!=selected){epssFailed=true;return;}
        epssDomains|=1u<<domain;
    }
}
extern "C" {
extern unsigned processor_count;
extern uint32_t processor_avail_count;
extern volatile uint32_t armcpu_boot_mpidr,armcpu_smp_step[8],armcpu_smp_fail[8];
extern volatile uint32_t armcpu_smp_mpidr[8],armcpu_smp_seen_mpidr[8];
extern volatile uint32_t armcpu_core_timer[8],armcpu_core_sgi[8];
extern volatile int32_t armcpu_smp_psci_rc[8];
}
static void report_smp(bool report) {
    unsigned smp=0,mask=0;
    PE_parse_boot_argn("smp",&smp,sizeof(smp));
    PE_parse_boot_argn("cpumask",&mask,sizeof(mask));
    if(smp!=1 || mask!=0xfd)return;
    nx_resident_smp::Snapshot s={};
    s.count=processor_count;s.available=processor_avail_count;s.boot=armcpu_boot_mpidr;
    for(unsigned i=0;i<nx_resident_smp::cores;i++) {
        s.step[i]=armcpu_smp_step[i];s.fail[i]=armcpu_smp_fail[i];
        s.target[i]=armcpu_smp_mpidr[i];s.seen[i]=armcpu_smp_seen_mpidr[i];
        s.psci[i]=armcpu_smp_psci_rc[i];s.timer[i]=armcpu_core_timer[i];s.ipi[i]=armcpu_core_sgi[i];
    }
    static nx_resident_smp::Progress progress;
    progress.sample(s);
    cap_epss(nx_resident_smp::ready(s),progress.timers,progress.ipis,report);
    if(!report)return;
    unsigned ready=nx_resident_smp::ready(s);
    printf("NX769J RESIDENT SMP cpus=%u avail=%u boot=%x ready=%x timer=%x ipi=%x epss=%x epss_failed=%u\n",
        s.count,s.available,s.boot,ready,progress.timers,progress.ipis,epssDomains,unsigned(epssFailed));
    if(ready!=nx_resident_smp::all)
        for(unsigned i=0;i<nx_resident_smp::cores;i++)
            printf("NX769J RESIDENT CPU logical=%u target=%x seen=%x step=%u psci=%d fail=%u\n",
                i,s.target[i],s.seen[i],s.step[i],s.psci[i],s.fail[i]);
}
static const volatile uint32_t *regs;
static ts::ThermalStop stop;
static uint64_t previous;
static unsigned sequence;
extern "C" int nx769j_resident_sample(void) {
    if (!regs) regs=reinterpret_cast<const volatile uint32_t *>(
        ml_io_map_with_prot(ts::Base,ts::Banks*ts::Stride,VM_PROT_READ));
    if (!regs) {
        nx769j_cdc_thermal_sample(ts::Missing,4);
        return 0;
    }
    uint64_t now=mach_absolute_time(),ns=0;
    if (previous) absolutetime_to_nanoseconds(now-previous,&ns);
    previous=now;
    int peak=ts::Missing;
    unsigned retries=0;
    bool valid=true;
    for (unsigned i=0;i<ts::Groups;i++) {
        int v=ts::hottest(i,[](unsigned off){return regs[off/4];},retries);
        if (v==ts::Missing) valid=false;
        if (v>peak) peak=v;
    }
    bool late=ns>300000000;
    bool trip=stop.update(peak,valid,late,ns) || peak>=700;
    if(peak>=650)
        for(unsigned i=0;i<ts::Groups;i++) {
            unsigned repeat=0;
            int v=ts::hottest(i,[](unsigned off){return regs[off/4];},repeat);
            printf("NX769J resident hot group=%u value_dC=%d retries=%u\n",i,v,repeat);
        }
    nx769j_cdc_thermal_sample(peak,unsigned(trip)|(unsigned(!valid)<<2)|(unsigned(late)<<3));
    if (!sequence++ || !(sequence%50) || trip)
        printf("NX769J resident TSENS peak_dC=%d valid=%u trip=%u retries=%u\n",
               peak,unsigned(valid),unsigned(trip),retries);
    report_smp(!(sequence%50));
    return trip ? -1 : (valid && !late);
}
