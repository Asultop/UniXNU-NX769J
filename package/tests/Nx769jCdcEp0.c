/* Exercise EP0 SETUP ownership at attach, bus reset and reconnect. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "Dwc3.h"
#include "Dwc3Regs.h"

static uint32_t regs[0x10000 / 4];
static _Alignas(DWC3_DMA_ALIGNMENT) uint8_t arena[DWC3_DMA_BYTES];
static _Alignas(DWC3_CONTEXT_ALIGNMENT) uint8_t context[DWC3_CONTEXT_BYTES];
static unsigned ep0_starts, starts_at_attach, event_offset;

static uint32_t read_reg(void *cookie, uint32_t offset)
{
    (void)cookie;
    return regs[offset / 4];
}

static void write_reg(void *cookie, uint32_t offset, uint32_t value)
{
    (void)cookie;
    if (offset == DWC3_DCTL) {
        if (value & DWC3_DCTL_RUN_STOP) starts_at_attach = ep0_starts;
        value &= ~DWC3_DCTL_CSFTRST;
    }
    for (unsigned ep = 0; ep < 6; ++ep) {
        if (offset != DWC3_DEPCMD(ep)) continue;
        if (ep == 0 && (value & 15u) == DWC3_DEPCMD_STARTTRANSFER) ++ep0_starts;
        value &= ~DWC3_DEPCMD_CMDACT;
    }
    if (offset == DWC3_GEVNTCOUNT(0)) regs[offset / 4] -= value;
    else regs[offset / 4] = value;
}

static void barrier(void *cookie) { (void)cookie; }
static void delay(void *cookie, uint32_t us) { (void)cookie; (void)us; }
static void sync_dma(void *cookie, void *buffer, size_t size, enum dwc3_sync_direction direction)
{
    (void)cookie; (void)buffer; (void)size; (void)direction;
}

static void device_event(struct dwc3 *dev, unsigned type)
{
    uint32_t word = (type << 8) | 1;
    memcpy(arena + event_offset, &word, sizeof(word));
    event_offset += sizeof(word);
    regs[DWC3_GEVNTCOUNT(0) / 4] = sizeof(word);
    assert(dwc3_poll(dev, 1) == 1);
}

int main(void)
{
    const struct dwc3_platform io = {NULL, read_reg, write_reg, delay, sync_dma, barrier, NULL};
    const struct dwc3_identity id = {0x1209, 0x316d, "UniXNU", "CDC", "NX769J"};
    struct dwc3 *dev = (void *)context;
    regs[DWC3_GSNPSID / 4] = 0x33310000;
    regs[DWC3_GHWPARAMS1 / 4] = 1u << 15;
    regs[DWC3_GHWPARAMS3 / 4] = (6u << 12) | (3u << 18);
    regs[DWC3_DSTS / 4] = DWC3_DSTS_DEVCTRLHLT;
    assert(dwc3_init(dev, sizeof(context), &io, &id, arena, 0x90000000, sizeof(arena)) == 0);
    assert(dwc3_start(dev) == 0);
    assert(starts_at_attach == 1);
    device_event(dev, DWC3_DEVT_USBRST);
    device_event(dev, DWC3_DEVT_CONNECTDONE);
    assert(ep0_starts == 1);
    device_event(dev, DWC3_DEVT_DISCONN);
    device_event(dev, DWC3_DEVT_USBRST);
    device_event(dev, DWC3_DEVT_CONNECTDONE);
    assert(ep0_starts == 2);
    puts("EP0 attach, reset and reconnect passed");
    return 0;
}
