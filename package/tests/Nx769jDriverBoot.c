// SPDX-License-Identifier: BSD-2-Clause-Patent
// Exercise the production boot coordinator with controlled kernel services.
#include "Nx769jDriverManager.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
static const char *requested,*mode;
static uint64_t ticks;
static unsigned calls,stops,reentered;
uint64_t mach_absolute_time(void) { return ticks; }
void absolutetime_to_nanoseconds(uint64_t value,uint64_t *out) { *out=value; }
uint32_t nx769j_resident_driver_pack_mask(void) { return strcmp(mode,"pack-missing") ? 1u : 0u; }
int PE_parse_boot_argn(const char *key,void *value,int size) {
    assert(!strcmp(key,"nx769j-bringup"));
    if (!strcmp(requested,"default")) return 0;
    snprintf(value,(size_t)size,"%s",requested);
    return 1;
}
static int advance(void *context,unsigned stage,uint64_t deadline) {
    (void)context; (void)deadline;
    ++calls;
    assert(nx769j_native_driver_startup()==0);
    assert(nx769j_native_driver_quiesce()==0);
    ++reentered;
    if (!strcmp(mode,"timeout")) ticks=60000000000ULL;
    return strcmp(mode,"failure") || stage!=NX_DRIVER_PROBE;
}
static int quiesce(void *context,unsigned stage,uint64_t deadline) {
    (void)context; (void)stage;
    ++stops;
    assert(nx769j_native_driver_startup()==0);
    assert(nx769j_native_driver_quiesce()==0);
    if (!strcmp(mode,"stop-timeout")) ticks=deadline*1000000;
    return strcmp(mode,"dirty")!=0;
}
static const struct nx_driver_ops ops={advance,quiesce,0};
const struct nx_driver_ops *const nx769j_native_driver_adapters[]={
    &ops,&ops,&ops,&ops,&ops,&ops,&ops,&ops,
    &ops,&ops,&ops,&ops,&ops,&ops,&ops,&ops
};
int main(int argc,char **argv) {
    assert(argc==3);requested=argv[1];mode=argv[2];
    assert(nx769j_native_driver_quiesce()==0);
    int valid=!strcmp(requested,"pack") ? nx769j_resident_driver_pack_mask()!=0 :
        nx769j_drivers_profile(!strcmp(requested,"default") ? "all" : requested)!=0;
    int expected=valid && strcmp(mode,"failure") && strcmp(mode,"timeout");
    assert(nx769j_native_driver_startup()==expected);
    assert(nx769j_native_driver_startup()==0);
    if (!valid) assert(!calls);
    else assert(calls && calls==reentered);
    if (expected && (!strcmp(requested,"platform") || !strcmp(requested,"pack"))) assert(calls==3);
    if (expected && !strcmp(requested,"usb")) assert(calls==8);
    if (expected && (!strcmp(requested,"all") || !strcmp(requested,"default"))) assert(calls>80);
    int stopped=strcmp(mode,"dirty") && strcmp(mode,"stop-timeout");
    assert(nx769j_native_driver_quiesce()==stopped);
    if (stopped) {
        unsigned before=stops;
        assert(nx769j_native_driver_quiesce()==1 && stops==before);
    } else {
        // Retry dirty ownership with a new deadline and a healthy backend.
        mode="success";
        assert(nx769j_native_driver_quiesce()==1);
    }
    assert(nx769j_native_driver_startup()==0);
    puts("boot coordinator: admission, reentry exclusion and shutdown passed");
    return 0;
}
