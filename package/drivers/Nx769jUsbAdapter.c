// SPDX-License-Identifier: BSD-2-Clause-Patent
// Native CDC service backed by the existing single-owner physical observer.
#include "Nx769jDriverManager.h"
#include <kern/misc_protos.h>
#include "../usb/Nx769jObserverUsb.h"
static unsigned probed,published,retired;
static int live(struct nx_observer_usb_status *s) {
    return nx769j_cdc_observer_status(s) && s->magic==NX_OBSERVER_USB_MAGIC &&
        (s->state&(NX_OBSERVER_USB_LIVE|NX_OBSERVER_USB_EDL|NX_OBSERVER_USB_XNU_WD))==
        (NX_OBSERVER_USB_LIVE|NX_OBSERVER_USB_EDL|NX_OBSERVER_USB_XNU_WD) &&
        !(s->state&NX_OBSERVER_USB_FAILED) && !s->error;
}
int nx769j_driver_usb_status(struct nx_observer_usb_status *out) {
    struct nx_observer_usb_status s;
    if (!out || !__atomic_load_n(&published,__ATOMIC_ACQUIRE) || !live(&s)) return 0;
    *out=s;return 1;
}
static int advance(void *context,unsigned stage,uint64_t deadline) {
    struct nx_observer_usb_status s;
    (void)context;
    if (retired) return 0;
    if (stage==NX_DRIVER_PROBE) {
        if (probed || !nx769j_cdc_observer_probe()) return 0;
        probed=1;return 1;
    }
    if (!probed) return 0;
    if (stage==NX_DRIVER_CONTROLLER && !nx769j_cdc_observer_wait(&s,deadline)) return 0;
    if ((stage!=NX_DRIVER_CONTROLLER && stage!=NX_DRIVER_PROTOCOL &&
        stage!=NX_DRIVER_SERVICE && stage!=NX_DRIVER_READY) || !live(&s)) return 0;
    if (stage==NX_DRIVER_SERVICE) {
        if (!nx769j_cdc_heartbeat_start()) return 0;
        __atomic_store_n(&published,1,__ATOMIC_RELEASE);
    }
    if (stage==NX_DRIVER_READY && __atomic_load_n(&published,__ATOMIC_ACQUIRE))
        printf("NX769J CDC owner=observer live=1 configured=%u dtr=%u tx_completed=%llu rx_processed=%u "
            "wd_configured=1 heartbeat=%u peak_dC=%d thermal=0x%x scope=listener acceptance=UNVERIFIED\n",
            !!(s.state&NX_OBSERVER_USB_CONFIGURED),!!(s.state&NX_OBSERVER_USB_DTR),
            (unsigned long long)s.tx_completed,s.rx_processed,s.kernel_heartbeat,s.peak_dC,s.thermal_flags);
    return stage!=NX_DRIVER_READY || __atomic_load_n(&published,__ATOMIC_ACQUIRE);
}
static int quiesce(void *context,unsigned stage,uint64_t deadline) {
    (void)context;(void)stage;(void)deadline;
    nx769j_cdc_heartbeat_stop();
    __atomic_store_n(&published,0,__ATOMIC_RELEASE);retired=1;
    // Retire the XNU service. The observer still owns DMA, USB and EDL until
    // reset; do not stop it, free its buffers or disable panic diagnostics.
    return 1;
}
#ifdef NX769J_PACK_MODULE
int nx769j_pack_usb_advance(void *context,unsigned stage,uint64_t deadline) {
    return advance(context,stage,deadline);
}
int nx769j_pack_usb_quiesce(void *context,unsigned stage,uint64_t deadline) {
    return quiesce(context,stage,deadline);
}
#else
const struct nx_driver_ops nx769j_driver_ops_usb={advance,quiesce,0};
#endif
