// SPDX-License-Identifier: BSD-2-Clause-Patent
// Match the resident order and distinguish an idle, pinned GPU from release.
#include "Nx769jDriverManager.h"
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>

static const char *scenario;
static uint64_t ms;
static unsigned votes, stopped, count;
static int draining;
static const char *order[]={"power","gpu","storage","memory","display","touch","usb","platform"};
extern const struct nx_driver_definition nx769j_driver_definitions[];
uint64_t mach_absolute_time(void) { return ms*1000000; }
void absolutetime_to_nanoseconds(uint64_t n,uint64_t *ns) { *ns=n; }
int PE_parse_boot_argn(const char *key,void *value,int size) {
    assert(!strcmp(key,"nx769j-bringup") && size>4);
    memcpy(value,"pack",5); return 1;
}
uint32_t nx769j_resident_driver_pack_mask(void) { return nx769j_drivers_profile("gpu"); }
bool nx769j_amfi_service_start(void) { return true; }
int nx769j_keystore_publish(void) { return 0; }
void nx769j_keys_start(void) {}
int nx769j_cooling_bind(void) { return 1; }
int nx769j_cooling_input_pending(void) { return 0; }
void IOSleep(unsigned delay) { (void)delay; assert(0); }
void nx769j_fan_cutoff(void) { assert(0); }
unsigned nx769j_gpu_supply_mv(int unused) { (void)unused; return 3800; }
void nx769j_resident_gpu_vote_start(unsigned (*supply)(int)) { assert(supply(0)==3800); votes=1; }
int nx769j_resident_gpu_vote_stop(void) {
    assert(votes==1 && count==0);
    votes=2; return strcmp(scenario,"lost-vote")!=0;
}
void nx769j_resident_stop(void) { ++stopped; }
static int advance(void *cookie,unsigned stage,uint64_t deadline) {
    (void)cookie; (void)stage; (void)deadline;
    assert(!nx769j_driver_resetting() && !nx769j_driver_parked());
    assert(!nx769j_native_driver_final_stop());
    return 1;
}
static int retire(void *cookie,unsigned stage,uint64_t deadline) {
    const char *name=nx769j_driver_definitions[(uintptr_t)cookie].name;
    assert(votes==2 && stage==NX_DRIVER_READY && count<8 && !strcmp(name,order[count++]));
    assert(nx769j_driver_resetting()==draining && !nx769j_driver_parked());
    assert(!nx769j_native_driver_final_stop() && !nx769j_native_driver_quiesce());
    if (!strcmp(name,"gpu")) {
        if (!strcmp(scenario,"timeout")) ms=deadline;
        if (!strcmp(scenario,"dirty")) return 0;
        return NX_DRIVER_PARKED;
    }
    if (!strcmp(name,"power") && !strcmp(scenario,"foreign")) return NX_DRIVER_PARKED;
    if (!strcmp(name,"storage") && !strcmp(scenario,"disk")) return 0;
    return 1;
}
#define SLOT(n) &(const struct nx_driver_ops){advance,retire,(void *)(uintptr_t)(n)}
const struct nx_driver_ops *const nx769j_native_driver_adapters[]={
    SLOT(0),SLOT(1),SLOT(2),SLOT(3),SLOT(4),SLOT(5),SLOT(6),SLOT(7),
    SLOT(8),SLOT(9),SLOT(10),SLOT(11),SLOT(12),SLOT(13),SLOT(14),SLOT(15)
};
int main(int argc,char **argv) {
    assert(argc==2); scenario=argv[1];
    assert(nx769j_native_driver_startup() && votes==1);
    draining=strcmp(scenario,"normal")!=0;
    int success=draining ? nx769j_native_driver_final_stop() : nx769j_native_driver_quiesce();
    assert(!nx769j_driver_resetting());
    assert(success==!strcmp(scenario,"reset") && success==nx769j_driver_parked());
    assert(stopped==(unsigned)success && !nx769j_native_driver_startup());
    if (success) {
        assert(nx769j_native_driver_final_stop() && !nx769j_native_driver_quiesce());
        assert(count==8 && stopped==1);
    } else if (!strcmp(scenario,"foreign")) assert(count==1);
    else if (!strcmp(scenario,"disk")) assert(count==3);
    else if (!strcmp(scenario,"lost-vote")) assert(count==8);
    else assert(count==2);
    return 0;
}
