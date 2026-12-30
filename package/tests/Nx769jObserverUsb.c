/* SPDX-License-Identifier: MIT */
#include "Nx769jEarlyConsole.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
static struct nx_observer_usb_status wire;
static unsigned invalidate_calls,torn;
static struct nx_observer_usb_status original, expected;
static unsigned phase;
static void order(void *unused) { (void)unused;__asm__ volatile("" ::: "memory"); }
static void invalidate(const void *line) {
    assert(line==&wire);++invalidate_calls;
    if (torn && !(invalidate_calls&1)) wire.sequence+=2;
    __asm__ volatile("" ::: "memory");
}
static void checked_order(void *arg) {
    assert(!arg && phase<3);
    uint32_t odd=(original.sequence&~1u)+1;
    struct nx_observer_usb_status wanted=phase ? expected : original;
    wanted.sequence=phase==2 ? (odd==UINT32_MAX ? 2 : odd+1) : odd;
    assert(!memcmp(&wire,&wanted,sizeof(wire)));
    struct nx_observer_usb_status local={0};
    invalidate_calls=0;
    enum nx_usb_snapshot state=nx_observer_usb_sample(&wire,&local,invalidate);
    if (phase<2) {
        assert(state==NX_USB_PUBLISHING && invalidate_calls==3 && !local.sequence);
    } else {
        assert(state==NX_USB_CURRENT && invalidate_calls==2);
        assert(!memcmp(&local,&wanted,sizeof(local)));
    }
    ++phase;
}
static void check_publications(void) {
    torn=0;
    for(unsigned i=0;i<256;++i) {
        memset(&original,0xaa,sizeof(original));
        original.sequence=i==255 ? UINT32_MAX-1u : i*2;
        wire=original;
        expected=(struct nx_observer_usb_status){
            .magic=NX_OBSERVER_USB_MAGIC,.sequence=0x44556677,.state=i&63,
            .rx_generation=0x12131400u+i,.sample_ticks=0x11223344fffffff0ULL+i,
            .tx_completed=0x8877665544332200ULL+i,.console_tail=0xffffffffu-i,
            .rx_processed=i*313u,.error=-(int)i,.kernel_heartbeat=10+i,.peak_dC=(int)i-50,
            .thermal_flags=1u<<(i%32),.reserved={0,0}};
        phase=0;
        assert(nx_observer_usb_publish(&wire,&expected,checked_order) && phase==3);
        assert(expected.sequence==0x44556677);
    }
}
int main(void) {
    assert(offsetof(struct nx_early_console,heartbeat)==192);
    assert(offsetof(struct nx_early_console,pad)==224);
#ifdef NX769J_OBSERVER_USB_STATUS
    assert(offsetof(struct nx_early_console,usb)==0x10140);
    assert(sizeof(struct nx_early_console)==0x10180);
#else
    assert(sizeof(struct nx_early_console)==0x10140);
#endif
    uint8_t request[4]={0};
    assert(!nx_observer_usb_requested(request));
    for(unsigned i=0;i<4;++i)request[i]=(uint8_t)(NX_OBSERVER_USB_REQUEST>>(i*8));
    assert(nx_observer_usb_requested(request));request[3]^=1;
    assert(!nx_observer_usb_requested(request));
    struct nx_observer_usb_status good={.magic=NX_OBSERVER_USB_MAGIC,
        .state=NX_OBSERVER_USB_LIVE|NX_OBSERVER_USB_EDL|NX_OBSERVER_USB_XNU_WD,
        .rx_generation=4,.sample_ticks=100,.tx_completed=200,.console_tail=12,.rx_processed=8},out,unchanged;
    memset(&unchanged,0x5a,sizeof(unchanged));out=unchanged;
    assert(nx_observer_usb_sample(&wire,&out,invalidate)==NX_USB_INVALID);
    assert(!nx_observer_usb_read(&wire,&out,invalidate) && !memcmp(&out,&unchanged,sizeof(out)));
    assert(nx_observer_usb_publish(&wire,&good,order));
    assert(wire.sequence==2 && nx_observer_usb_read(&wire,&out,invalidate));
    assert(nx_observer_usb_sample(&wire,&out,invalidate)==NX_USB_CURRENT);
    assert(out.tx_completed==200 && out.sample_ticks==100 && out.rx_generation==4);
    wire.sequence=UINT32_MAX-1;
    assert(nx_observer_usb_publish(&wire,&good,order) && wire.sequence==2);
    for(unsigned failure=0;failure<5;++failure) {
        wire=good;wire.sequence=2;out=unchanged;torn=0;
        if(failure==0)wire.sequence=3;
        if(failure==1)wire.magic=0;
        if(failure==2)wire.reserved[1]=1;
        if(failure==3)wire.state|=64;
        if(failure==4)torn=1;
        invalidate_calls=0;
        assert(!nx_observer_usb_read(&wire,&out,invalidate));
        assert(!memcmp(&out,&unchanged,sizeof(out)) && invalidate_calls<=6);
        invalidate_calls=0;
        enum nx_usb_snapshot expected=(failure==0 || failure==4) ? NX_USB_PUBLISHING : NX_USB_INVALID;
        assert(nx_observer_usb_sample(&wire,&out,invalidate)==expected);
        assert(!memcmp(&out,&unchanged,sizeof(out)) && invalidate_calls<=6);
    }
    check_publications();
    puts("PASS observer ABI, opt-in, 256 three-stage publications, wrap and torn-read rejection");
    return 0;
}
