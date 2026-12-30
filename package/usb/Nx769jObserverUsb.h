/* SPDX-License-Identifier: MIT */
#ifndef NX769J_OBSERVER_USB_H
#define NX769J_OBSERVER_USB_H
#include <stdint.h>
#include <stddef.h>
#define NX_OBSERVER_USB_REQUEST 0x31515355u /* USQ1 */
#define NX_OBSERVER_USB_MAGIC 0x31545355u /* UST1 */
#define NX_OBSERVER_USB_LIVE 1u
#define NX_OBSERVER_USB_CONFIGURED 2u
#define NX_OBSERVER_USB_DTR 4u
#define NX_OBSERVER_USB_EDL 8u
#define NX_OBSERVER_USB_XNU_WD 16u
#define NX_OBSERVER_USB_FAILED 32u
// Observer-owned, separate cache line. XNU never writes this line.
struct nx_observer_usb_status {
    uint32_t magic, sequence, state, rx_generation;
    uint64_t sample_ticks, tx_completed;
    uint32_t console_tail, rx_processed;
    int32_t error;
    uint32_t kernel_heartbeat;
    int32_t peak_dC;
    uint32_t thermal_flags,reserved[2];
};
_Static_assert(sizeof(struct nx_observer_usb_status)==64,"observer status cache line");
_Static_assert(offsetof(struct nx_observer_usb_status,sequence)==4 &&
               offsetof(struct nx_observer_usb_status,sample_ticks)==16 &&
               offsetof(struct nx_observer_usb_status,tx_completed)==24 &&
               offsetof(struct nx_observer_usb_status,reserved)==56,
               "aligned observer status fields");

// Both endpoints use the declared widths. CPU1 writes uncached memory.
// A byte loop held the publication open across 60 uncached stores. Keep
// the sequence word exclusively under the caller's publication protocol.
static inline void nx_observer_usb_fields(volatile struct nx_observer_usb_status *dst,
    const volatile struct nx_observer_usb_status *src) {
    dst->magic=src->magic;
    dst->state=src->state;
    dst->rx_generation=src->rx_generation;
    dst->sample_ticks=src->sample_ticks;
    dst->tx_completed=src->tx_completed;
    dst->console_tail=src->console_tail;
    dst->rx_processed=src->rx_processed;
    dst->error=src->error;
    dst->kernel_heartbeat=src->kernel_heartbeat;
    dst->peak_dC=src->peak_dC;
    dst->thermal_flags=src->thermal_flags;
    dst->reserved[0]=src->reserved[0];
    dst->reserved[1]=src->reserved[1];
}
static inline int nx_observer_usb_requested(const volatile uint8_t *pad) {
    uint32_t request=0;
    if (!pad) return 0;
    for (unsigned i=0;i<4;++i) request|=(uint32_t)pad[i]<<(i*8);
    return request==NX_OBSERVER_USB_REQUEST;
}
static inline int nx_observer_usb_publish(volatile struct nx_observer_usb_status *out,
    const struct nx_observer_usb_status *value,void (*order)(void *)) {
    uint32_t sequence;
    if (!out || !value || !order || value->magic!=NX_OBSERVER_USB_MAGIC) return 0;
    sequence=(out->sequence&~1u)+1;
    out->sequence=sequence;order(0);
    nx_observer_usb_fields(out,value);
    order(0);out->sequence=sequence==UINT32_MAX ? 2:sequence+1;order(0);
    return 1;
}

// Only a concurrent publication permits the fan worker to try a fresh read.
// A missing or malformed publication never qualifies as contention.
enum nx_usb_snapshot { NX_USB_INVALID, NX_USB_CURRENT, NX_USB_PUBLISHING };
static inline void nx_observer_read_order(void) {
    // CPU1 writes this line with its MMU off. Order the reader's sequence
    // and payload loads across the system, including the final invalidate.
#if defined(__aarch64__) || defined(__arm64__)
    __asm__ volatile("dsb sy" ::: "memory");
#else
    __atomic_thread_fence(__ATOMIC_ACQUIRE);
#endif
}
static inline enum nx_usb_snapshot nx_observer_usb_sample(const volatile struct nx_observer_usb_status *source,
    struct nx_observer_usb_status *out,void (*invalidate)(const void *)) {
    unsigned attempt,i;
    if (!source || !out || !invalidate) return NX_USB_INVALID;
    for (attempt=0;attempt<3;++attempt) {
        struct nx_observer_usb_status value;
        uint32_t before,after;
        invalidate((const void *)source);before=source->sequence;
        if (!before) return NX_USB_INVALID;
        if (before&1) continue;
        nx_observer_read_order();
        value.sequence=source->sequence;
        nx_observer_usb_fields(&value,source);
        nx_observer_read_order();
        invalidate((const void *)source);after=source->sequence;
        if (before!=after || (after&1) || value.sequence!=before) continue;
        if (value.magic!=NX_OBSERVER_USB_MAGIC) return NX_USB_INVALID;
        for (i=0;i<2;++i) if (value.reserved[i]) return NX_USB_INVALID;
        if (value.state&~63u) return NX_USB_INVALID;
        *out=value;
        return NX_USB_CURRENT;
    }
    return NX_USB_PUBLISHING;
}
// Invalidate must not clean/write back an observer-owned cache line. It also
// supplies a read barrier. The bounded reader does not wait on the other CPU.
static inline int nx_observer_usb_read(const volatile struct nx_observer_usb_status *source,
    struct nx_observer_usb_status *out,void (*invalidate)(const void *)) {
    return nx_observer_usb_sample(source,out,invalidate)==NX_USB_CURRENT;
}
#ifdef NX769J_FAN_AUTO
enum nx_usb_snapshot nx769j_cdc_fan_sample(struct nx_observer_usb_status *);
#endif
int nx769j_cdc_observer_probe(void);
int nx769j_cdc_observer_status(struct nx_observer_usb_status *);
int nx769j_cdc_observer_wait(struct nx_observer_usb_status *,uint64_t deadline_ms);
int nx769j_driver_usb_status(struct nx_observer_usb_status *);
void nx769j_cdc_start(void);
void nx769j_cdc_console(const char *,unsigned);
void nx769j_cdc_panic_wait(void);
void nx769j_cdc_panic(const char *,unsigned);
int nx769j_cdc_heartbeat_start(void);
void nx769j_cdc_heartbeat_stop(void);
void nx769j_cdc_kernel_heartbeat(unsigned trip);
void nx769j_cdc_thermal_sample(int peak, unsigned flags);
void nx769j_early_stage(unsigned);
unsigned long nx769j_early_vectors_begin(void);
#endif
