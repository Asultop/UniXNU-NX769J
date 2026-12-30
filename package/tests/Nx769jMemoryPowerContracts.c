// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../drivers/Nx769jMemoryContract.h"
#include "../drivers/Nx769jPowerContract.h"
#include <assert.h>
#include <stdio.h>
static struct nx769j_memory_accounting good_memory(void) { struct nx769j_memory_accounting a={.version=1,.range_count=3,.page_bytes=4096,.main_base=0x980000000ULL,.main_bytes=0x400000000ULL,.main_excluded_bytes=0x20000000ULL,.outside_owned_bytes=0x20000000ULL,.managed_bytes=0x3e0000000ULL,.usable_bytes=0x400000000ULL,.actual_bytes=0x400000000ULL,.managed_pages=0x3e0000,.outside_adopted_pages=0x20000,.ranges={{0x980000000ULL,0x20000000ULL,2,0},{0x9a0000000ULL,0x3e0000000ULL,1,0},{0x80000000ULL,0x20000000ULL,3,1}}};return a; }
int main(void) {
    struct nx769j_memory_accounting a=good_memory(); if(!nx769j_memory_accounting_validate(&a)){fprintf(stderr,"bad mem fields ex=%llx out=%llx managed=%llx usable=%llx actual=%llx mp=%llx op=%llx ref=%llx\n",(unsigned long long)a.main_excluded_bytes,(unsigned long long)a.outside_owned_bytes,(unsigned long long)a.managed_bytes,(unsigned long long)a.usable_bytes,(unsigned long long)a.actual_bytes,(unsigned long long)a.managed_pages,(unsigned long long)a.outside_adopted_pages,(unsigned long long)a.outside_refused_pages);} assert(nx769j_memory_accounting_validate(&a));
    for(unsigned i=0;i<6;++i){struct nx769j_memory_accounting b=a;if(i==0)b.actual_bytes-=4096;if(i==1)b.outside_refused_pages=1;if(i==2)b.ranges[2].base=0x980000000ULL;if(i==3)b.main_excluded_bytes=0;if(i==4)b.managed_pages++;if(i==5)b.version=2;assert(!nx769j_memory_accounting_validate(&b));}
    struct nx769j_power_snapshot p={.version=1,.rail_count=2,.owner=0,.battery_valid=1,.external_valid=1,.current_ma=500,.charge_state=NX_CHARGE_CHARGING};p.rails[0]=(struct nx769j_rail_readback){1,3200,3200,1,1};p.rails[1]=(struct nx769j_rail_readback){2,1800,1800,1,1};assert(nx769j_power_acquire(&p));
    struct nx769j_power_snapshot bad=p;bad.rails[1].readback_mv=1700;assert(!nx769j_power_snapshot_valid(&bad));bad=p;bad.current_ma=0;assert(!nx769j_power_snapshot_valid(&bad));bad=p;bad.owner=NX_POWER_ADSP;assert(!nx769j_power_snapshot_valid(&bad));assert(nx769j_power_quiesce(&p));
    assert(nx769j_power_snapshot_valid(&p) && !p.rail_count && !p.rails[0].enabled);
    bad=p;
    bad.owner=NX_POWER_UNKNOWN;
    assert(!nx769j_power_acquire(&bad) && bad.owner==NX_POWER_UNKNOWN);
    bad.owner=NX_POWER_XNU;
    bad.reserved=1;
    assert(!nx769j_power_quiesce(&bad) && bad.owner==NX_POWER_XNU);
    puts("memory/power contracts: full accounting, outside ownership, rail readback, fabricated charging and owner refusal passed");return 0;
}
