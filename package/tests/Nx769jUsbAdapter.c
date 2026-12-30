// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jDriverManager.h"
#include "Nx769jObserverUsb.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
extern const struct nx_driver_ops nx769j_driver_ops_usb;
static struct nx_observer_usb_status sample;
static unsigned owner,available;
static unsigned heartbeat_starts,heartbeat_stops;
int nx769j_cdc_observer_probe(void) { return owner; }
int nx769j_cdc_observer_status(struct nx_observer_usb_status *out) {
    if (!available)return 0;
    *out=sample;return 1;
}
int nx769j_cdc_observer_wait(struct nx_observer_usb_status *out,uint64_t deadline) {
    (void)deadline;return nx769j_cdc_observer_status(out);
}
int nx769j_cdc_heartbeat_start(void) { ++heartbeat_starts;return 1; }
void nx769j_cdc_heartbeat_stop(void) { ++heartbeat_stops; }
void nx769j_cdc_kernel_heartbeat(unsigned trip) { (void)trip; }
void nx769j_cdc_thermal_sample(int peak,unsigned flags) { (void)peak;(void)flags; }
int main(void) {
    const struct nx_driver_ops *ops=&nx769j_driver_ops_usb;
#ifdef NX_USB_DRIVER_GRAPH
    (void)ops;
    extern uint64_t nx_test_usb_now(void *);
    owner=available=1;sample.magic=NX_OBSERVER_USB_MAGIC;
    sample.state=NX_OBSERVER_USB_LIVE|NX_OBSERVER_USB_EDL|NX_OBSERVER_USB_XNU_WD;
    struct nx_driver_manager bad={0},good={0};
    struct nx_driver_ops a[NX_DRIVER_MAX]={0},b[NX_DRIVER_MAX]={0};
    struct nx_driver_environment env={nx_test_usb_now,0,0};
    assert(nx769j_drivers_initialize_native(&bad,a,env)==NX_DRIVER_OK);
    assert(nx769j_drivers_start(&bad,nx769j_drivers_profile("all"),100)==NX_DRIVER_UNBOUND);
    assert(!bad.active);
    assert(nx769j_drivers_initialize_native(&good,b,env)==NX_DRIVER_OK);
    uint32_t usb=nx769j_drivers_profile("usb"),platform=nx769j_drivers_profile("platform");
    assert(nx769j_drivers_start(&good,usb,100)==NX_DRIVER_OK && good.ready==(usb|platform));
    struct nx_observer_usb_status out;
    assert(nx769j_driver_usb_status(&out));
    assert(nx769j_drivers_quiesce(&good,100)==NX_DRIVER_OK && !good.active);
    assert(!nx769j_driver_usb_status(&out) && owner==1);
    puts("native USB graph: generated strong bindings, platform+USB closure without memory adapter and reverse retirement passed");
    return 0;
#else
    struct nx_observer_usb_status out,unchanged;
    memset(&unchanged,0x5a,sizeof(unchanged));out=unchanged;
    assert(!ops->advance(0,NX_DRIVER_PROBE,100));owner=1;
    assert(ops->advance(0,NX_DRIVER_PROBE,100)==1);
    assert(!ops->advance(0,NX_DRIVER_PROBE,100));
    assert(!ops->advance(0,NX_DRIVER_CONTROLLER,100));available=1;
    sample.magic=NX_OBSERVER_USB_MAGIC;
    sample.state=NX_OBSERVER_USB_LIVE|NX_OBSERVER_USB_EDL|NX_OBSERVER_USB_XNU_WD;
    assert(ops->advance(0,NX_DRIVER_CONTROLLER,100)==1);
    assert(!ops->advance(0,NX_DRIVER_POWER,100));
    assert(!ops->advance(0,NX_DRIVER_READY,100));
    assert(!nx769j_driver_usb_status(&out) && !memcmp(&out,&unchanged,sizeof(out)));
    assert(ops->advance(0,NX_DRIVER_PROTOCOL,100)==1);
    assert(ops->advance(0,NX_DRIVER_SERVICE,100)==1);
    assert(heartbeat_starts==1);
    assert(ops->advance(0,NX_DRIVER_READY,100)==1);
    // A powered listener can be ready before a host opens its CDC port.
    assert(nx769j_driver_usb_status(&out) && !(out.state&NX_OBSERVER_USB_DTR));
    sample.state|=NX_OBSERVER_USB_FAILED;assert(!nx769j_driver_usb_status(&out));
    sample.state&=~NX_OBSERVER_USB_FAILED;
    sample.error=-7;assert(!ops->advance(0,NX_DRIVER_READY,100));sample.error=0;
    sample.state&=~NX_OBSERVER_USB_XNU_WD;assert(!ops->advance(0,NX_DRIVER_READY,100));
    sample.state|=NX_OBSERVER_USB_XNU_WD;
    assert(ops->quiesce(0,NX_DRIVER_READY,100)==1);
    assert(heartbeat_stops==1);
    assert(!nx769j_driver_usb_status(&out) && !ops->advance(0,NX_DRIVER_PROBE,100));
    assert(owner==1); // No controller/DMA ownership release was attempted.
    puts("USB adapter: real provider contract, no-host listener, unavailable/fault/WD checks and client retirement passed");
    return 0;
#endif
}
#ifdef NX_USB_DRIVER_GRAPH
uint64_t nx_test_usb_now(void *context) { (void)context;return 0; }
#endif
