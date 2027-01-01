/* SPDX-License-Identifier: MIT */
/* Shared by the XNU worker and the freestanding, single-owner observer.
 * The caller supplies the MMIO and static-address translations. */
#ifndef NX769J_CDC_HARDWARE_H
#define NX769J_CDC_HARDWARE_H
#include "Dwc3.h"
#include "Dwc3Regs.h"
#include "QcomUsbDmaDomain.h"

/* Single CDC ACM console. Keep its context and event buffers alive through panic. */
static uint8_t context[DWC3_CONTEXT_BYTES] __attribute__((aligned(DWC3_CONTEXT_ALIGNMENT)));
static uint8_t dma[DWC3_DMA_BYTES] __attribute__((aligned(DWC3_DMA_ALIGNMENT)));
_Static_assert(DWC3_DMA_BYTES == QUSB_DOMAIN_DMA_BYTES, "CDC DMA table extent");
static uint8_t tables[QUSB_DOMAIN_PT_BYTES] __attribute__((aligned(QUSB_DOMAIN_PAGE_BYTES)));
static QUSB_DOMAIN_LEASE domain;
static struct dwc3 *const dev = (struct dwc3 *)(void *)context;
static volatile uint8_t *gcc, *usb, *smmu;
static unsigned line_size;
static uint32_t last_setup;
static volatile uint32_t *qscratch;
static uint32_t saved_clock, saved_vbus, init_timeout;
static volatile uint32_t *usb2_refclk;
static uint32_t inherited_refclk, inherited_phy_reset;
static uint64_t counter_hz;
/* Last completed check for the panic screen, including failures before enumeration. */
volatile uint32_t nx769j_cdc_stage;
/* The stage selects the six register labels on the panic panel. */
uint32_t nx769j_cdc_smmu[6];
static uint32_t read_core(void *cookie, uint32_t offset)
{
    return *(volatile uint32_t *)(usb + offset);
}

static void write_core(void *cookie, uint32_t offset, uint32_t value)
{
    *(volatile uint32_t *)(usb + offset) = value;
    __asm__ volatile("dsb sy" ::: "memory");
}

static int read_resource(void *cookie, QUSB_U64 address, QUSB_U32 *value)
{
    const volatile uint8_t *base;
    if (address & 3) return 0;
    if (address >= QUD_GCC_BASE && address < QUD_GCC_BASE + QUD_GCC_BYTES) {
        base = gcc; address -= QUD_GCC_BASE;
    } else if (address >= QUD_DWC3_BASE && address < QUD_DWC3_BASE + 0x10000) {
        base = usb; address -= QUD_DWC3_BASE;
    } else if (address >= QUD_SMMU_BASE && address < QUD_SMMU_BASE + QUD_SMMU_BYTES) {
        base = smmu; address -= QUD_SMMU_BASE;
    } else return 0;
    if (!base) return 0;
    *value = *(const volatile uint32_t *)(base + address);
    return 1;
}

static void barrier(void *cookie) { __asm__ volatile("dsb sy" ::: "memory"); }
static uint64_t counter_ticks(void)
{
    uint64_t value;
    __asm__ volatile("isb\n\tmrs %0, cntvct_el0" : "=r"(value));
    return value;
}

static void delay_us(void *cookie, uint32_t usec)
{
    uint64_t start = counter_ticks();
    uint64_t ticks = (counter_hz * usec + 999999) / 1000000;
    while (counter_ticks() - start < ticks) {}
}

static void sync_dma(void *cookie, void *ptr, size_t bytes, enum dwc3_sync_direction dir)
{
    uintptr_t start = (uintptr_t)ptr, end = start + bytes;
    if (!bytes || start < (uintptr_t)dma || end < start || end > (uintptr_t)(dma + sizeof(dma))) return;
    for (start &= ~(uintptr_t)(line_size - 1); start < end; start += line_size) {
        if (dir == DWC3_TO_DEVICE) __asm__ volatile("dc cvac, %0" :: "r"(start) : "memory");
        else __asm__ volatile("dc ivac, %0" :: "r"(start) : "memory");
    }
    barrier(NULL);
}

static int read_smmu64(void *cookie, QUSB_U64 address, QUSB_U64 *value)
{
    if (!smmu || (address & 7) || address < QUD_SMMU_BASE ||
        address > QUD_SMMU_BASE + QUD_SMMU_BYTES - 8) return 0;
    *value = *(const volatile QUSB_U64 *)(smmu + (address - QUD_SMMU_BASE));
    return 1;
}

static int write_smmu32(void *cookie, QUSB_U64 address, QUSB_U32 value)
{
    if (!smmu || address < QUD_SMMU_BASE || address > QUD_SMMU_BASE + QUD_SMMU_BYTES - 4 ||
        (address & 3) || !QcomUsbDomainWriteAllowed(&domain, address, value, 4)) return 0;
    *(volatile QUSB_U32 *)(smmu + (address - QUD_SMMU_BASE)) = value;
    return 1;
}

static int write_smmu64(void *cookie, QUSB_U64 address, QUSB_U64 value)
{
    if (!smmu || address < QUD_SMMU_BASE || address > QUD_SMMU_BASE + QUD_SMMU_BYTES - 8 ||
        (address & 7) || !QcomUsbDomainWriteAllowed(&domain, address, value, 8)) return 0;
    *(volatile QUSB_U64 *)(smmu + (address - QUD_SMMU_BASE)) = value;
    return 1;
}

static int clean_tables(void *cookie, void *base, QUSB_U32 bytes)
{
    if (base != tables || bytes != sizeof(tables)) return 0;
    for (size_t i = 0; i < bytes; i += line_size)
        __asm__ volatile("dc cvac, %0" :: "r"(tables + i) : "memory");
    barrier(NULL);
    return 1;
}

static QUSB_DOMAIN_PLATFORM domain_platform;

static uint64_t contiguous_pa(uint8_t *buffer, size_t bytes)
{
    uint64_t pa = nx_cdc_pa((uintptr_t)buffer);
    if (!pa || (pa & (QUSB_DOMAIN_PAGE_BYTES - 1))) return 0;
    for (size_t i = QUSB_DOMAIN_PAGE_BYTES; i < bytes; i += QUSB_DOMAIN_PAGE_BYTES) {
        if (nx_cdc_pa((uintptr_t)(buffer + i)) != pa + i) return 0;
    }
    return pa;
}

/* Keep both static allocations pinned even if hardware refuses a rollback. */
static void restore_domain(void)
{
    if (domain.active) (void)QcomUsbDomainRestore(&domain_platform, &domain);
}

/* SM8650 DWC3 wrapper, QSCRATCH at core + 0xf8800. The console only
 * advertises USB2 high speed, so its PIPE clock can use the active UTMI clock. */
enum { ScratchClock = 0x08 / 4, ScratchHs = 0x10 / 4 };
#define PIPE_UTMI_SELECT 1u
#define PIPE_PHYSTATUS_SW (1u << 3)
#define PIPE_UTMI_DISABLE (1u << 8)
#define HS_VBUS_VALID (1u << 20)

static void update_scratch(unsigned reg, uint32_t mask, uint32_t value)
{
    qscratch[reg] = (qscratch[reg] & ~mask) | (value & mask);
    (void)qscratch[reg];
    barrier(NULL);
}

static void switch_pipe_clock(uint32_t selection)
{
    update_scratch(ScratchClock, PIPE_UTMI_DISABLE, PIPE_UTMI_DISABLE);
    delay_us(NULL, 100);
    update_scratch(ScratchClock, PIPE_UTMI_SELECT | PIPE_PHYSTATUS_SW, selection);
    delay_us(NULL, 100);
    update_scratch(ScratchClock, PIPE_UTMI_DISABLE, selection);
}

/* HyperOS4 TCSR base 0x01f40000, Pineapple TCSR_USB2_CLKREF_EN +0xb1118.
 * The branch uses a settling delay rather than a hardware halt indication. */
#define SM8650_USB2_CLKREF 0x01ff1118u
#define CLKREF_ENABLE 1u
#define QUSB2PHY_PRIM_BCR 0x12000u

static int prepare_refclk(void)
{
    nx769j_cdc_stage = 0x506;
    usb2_refclk = (void *)nx_cdc_map(SM8650_USB2_CLKREF, sizeof(*usb2_refclk));
    if (!usb2_refclk) return 0;
    inherited_refclk = *usb2_refclk;
    if (!(inherited_refclk & CLKREF_ENABLE)) {
        *usb2_refclk = inherited_refclk | CLKREF_ENABLE;
        barrier(NULL);
        delay_us(NULL, 10);
    }
    nx769j_cdc_stage = 0x507;
    nx769j_cdc_smmu[0] = inherited_refclk;
    nx769j_cdc_smmu[1] = *usb2_refclk;
    return (nx769j_cdc_smmu[1] & CLKREF_ENABLE) != 0;
}

/* GCC_QUSB2PHY_PRIM_BCR bit 0 is active high. Preserve a running PHY. */
#define PHY_RESET_ASSERTED 1u
_Static_assert(QUD_OFFSET_OK(QUSB2PHY_PRIM_BCR, QUD_GCC_BYTES), "USB2 reset outside GCC mapping");

static volatile uint32_t *usb2_reset_reg(void)
{
    return (volatile uint32_t *)(gcc + QUSB2PHY_PRIM_BCR);
}

static int release_usb2_reset(void)
{
    volatile uint32_t *reg = usb2_reset_reg();
    inherited_phy_reset = *reg;
    if (inherited_phy_reset & PHY_RESET_ASSERTED) {
        /* msm_eusb2_phy_reset holds reset for 100-150 us with ref_clk on. */
        delay_us(NULL, 100);
        *reg &= ~PHY_RESET_ASSERTED;
        barrier(NULL);
    }
    nx769j_cdc_stage = 0x508;
    nx769j_cdc_smmu[0] = inherited_phy_reset;
    nx769j_cdc_smmu[1] = *reg;
    return !(nx769j_cdc_smmu[1] & PHY_RESET_ASSERTED);
}

static int prepare_usb2(void)
{
    if (!prepare_refclk() || !release_usb2_reset()) return 0;
    nx769j_cdc_stage = 0x505;
    qscratch = (void *)nx_cdc_map(QUD_DWC3_BASE + 0xf8800, 0x400);
    if (!qscratch) return 0;
    saved_clock = qscratch[ScratchClock];
    saved_vbus = qscratch[ScratchHs];
    uint32_t select = PIPE_UTMI_SELECT | PIPE_PHYSTATUS_SW;
    if ((saved_clock & (select | PIPE_UTMI_DISABLE)) != select) switch_pipe_clock(select);
    update_scratch(ScratchHs, HS_VBUS_VALID, HS_VBUS_VALID);
    return (qscratch[ScratchClock] & (select | PIPE_UTMI_DISABLE)) == select &&
           (qscratch[ScratchHs] & HS_VBUS_VALID);
}

static void restore_usb2(void)
{
    uint32_t dctl = read_core(NULL, DWC3_DCTL);
    if ((dctl & (DWC3_DCTL_RUN_STOP | DWC3_DCTL_CSFTRST)) ||
        !(read_core(NULL, DWC3_DSTS) & DWC3_DSTS_DEVCTRLHLT)) return;
    if (qscratch) {
        update_scratch(ScratchHs, HS_VBUS_VALID, saved_vbus);
        if ((qscratch[ScratchClock] ^ saved_clock) & (PIPE_UTMI_SELECT | PIPE_PHYSTATUS_SW | PIPE_UTMI_DISABLE))
            switch_pipe_clock(saved_clock);
    }
    if (inherited_phy_reset & PHY_RESET_ASSERTED) {
        *usb2_reset_reg() |= PHY_RESET_ASSERTED;
        barrier(NULL);
    }
    if (usb2_refclk && !(inherited_refclk & CLKREF_ENABLE)) {
        *usb2_refclk &= ~CLKREF_ENABLE;
        barrier(NULL);
    }
}

/* One poll owner at a time. Preserve the last host request on the panic screen. */
static void trace_usb(void *cookie, enum dwc3_trace event, uint32_t a, uint32_t b)
{
    if (event == DWC3_TRACE_TIMEOUT && (a == DWC3_DSTS || a == DWC3_DCTL) && qscratch) {
        init_timeout = a == DWC3_DSTS ? 0x6c1 : 0x6c2;
        nx769j_cdc_smmu[0] = inherited_phy_reset;
        nx769j_cdc_smmu[1] = *usb2_reset_reg();
        nx769j_cdc_smmu[2] = *usb2_refclk;
        nx769j_cdc_smmu[3] = b;
        nx769j_cdc_smmu[4] = 0; /* Reserved in the diagnostic record. */
        nx769j_cdc_smmu[5] = read_core(NULL, DWC3_GUSB3PIPECTL(0));
    } else if (event == DWC3_TRACE_DEVICE_EVENT)
        nx769j_cdc_stage = 0x800 | (a & 0xff);
    else if (event == DWC3_TRACE_SETUP) {
        last_setup = a;
        nx769j_cdc_stage = 0x900 | ((a >> 16) & 0xff);
    }
    else if (event == DWC3_TRACE_READY && a && b)
        nx769j_cdc_stage = 0xa00;
}

static int start_controller(void)
{
    /* Assign the pointers at runtime. An aggregate constant would require
     * an ELF dynamic relocation in the physical monitor. */
    struct dwc3_identity id;
    id.vid = 0x1209;
#ifdef NX769J_DUAL_CDC
    id.pid = 0x316e;
    id.manufacturer = "UniXNU";
    id.product = "NX769J Console and Hot";
    id.serial = "NX769J24A446";
#else
    id.pid = 0x316d;
    id.manufacturer = "UniXNU";
    id.product = "NX769J XNU console";
    id.serial = "NX769J-" NX769J_CDC_BUILD;
#endif
    struct dwc3_platform platform;
    platform.cookie = NULL;
    platform.read32 = read_core;
    platform.write32 = write_core;
    platform.delay_us = delay_us;
    platform.dma_sync = sync_dma;
    platform.barrier = barrier;
    platform.trace = trace_usb;
    QUSB_INHERITED state = {0};
    QUSB_SMMU_STATE mapping = {0};
    domain_platform = (QUSB_DOMAIN_PLATFORM){
        NULL, read_resource, write_smmu32, read_smmu64, write_smmu64, barrier, delay_us, clean_tables
    };
    gcc = (void *)nx_cdc_map(QUD_GCC_BASE, QUD_GCC_BYTES);
    usb = (void *)nx_cdc_map(QUD_DWC3_BASE, 0x10000);
    QUSB_RESULT status = QcomUsbInspectInherited(read_resource, NULL, &state);
    NX_USB_LOG("NX769J CDC clocks=%u cfg=%08x id=%08x role=%u\n", status, state.gcc_cfg_gdscr, state.gsnpsid, (state.gctl >> 12) & 3);
    nx769j_cdc_stage = 0x200 | status;
    if (status == QusbClockOff) {
        unsigned mask = 0;
        for (unsigned i = 0; i < 5; ++i) mask |= (state.gcc_cbcr[i] >> 31) << i;
        nx769j_cdc_stage = 0x220 | mask;
    }
    if (status) return 0;
    unsigned role = (state.gctl >> 12) & 3;
    nx769j_cdc_stage = 0x310 | (state.gcc_gdscr & 3);
    if (state.gcc_gdscr & 3) return 0;
    nx769j_cdc_stage = 0x320 | role;
    if (role != 2) return 0;
    nx769j_cdc_stage = 0x331;
    if (state.dctl & DWC3_DCTL_RUN_STOP) return 0;
    nx769j_cdc_stage = 0x332;
    if (!(state.dsts & DWC3_DSTS_DEVCTRLHLT)) return 0;
    smmu = (void *)nx_cdc_map(QUD_SMMU_BASE, QUD_SMMU_BYTES);
    status = QcomUsbQualifyIdentityDma(read_resource, NULL, &mapping);
    NX_USB_LOG("NX769J CDC DMA result=%u mode=%u\n", status, mapping.mode);
    if (status == QusbNoExplicitStream) {
        nx769j_cdc_smmu[0] = mapping.id0;
        nx769j_cdc_smmu[1] = mapping.id1;
        if (!read_resource(NULL, QUD_SMMU_BASE + 0x28, &nx769j_cdc_smmu[2]))
            nx769j_cdc_smmu[2] = UINT32_MAX;
        nx769j_cdc_smmu[3] = mapping.scr0;
        nx769j_cdc_smmu[4] = mapping.valid_count;
        nx769j_cdc_smmu[5] = mapping.stream_count;
    }
    nx769j_cdc_stage = 0x400 | status;
    if (status != QusbQualified && status != QusbNoExplicitStream) return 0;
    nx769j_cdc_stage = 0x500;
    uint64_t ctr, pa = contiguous_pa(dma, sizeof(dma));
    __asm__ volatile("mrs %0, ctr_el0" : "=r"(ctr));
    nx769j_cdc_stage = 0x501;
    line_size = 4u << ((ctr >> 16) & 15);
    /* The DWC3 transport keeps CPU and DMA ownership on separate 64-byte lines. */
    nx769j_cdc_stage = 0x502;
    if (!pa || line_size > 64) return 0;
    uint64_t device_address = status == QusbNoExplicitStream ? QUD_DMA_IOVA : pa;
    unsigned bits = read_core(NULL, 0xc140) >> 24;
    nx769j_cdc_stage = 0x504;
    if (bits < 32 || bits > 64 || (bits < 64 && device_address + sizeof(dma) > (1ULL << bits))) return 0;
    if (status == QusbNoExplicitStream) {
        nx769j_cdc_stage = 0xd01;
        /* The stock DT register window is 1 MiB. Its upper half contains the
         * context banks on this board. Avoid MMIO if IDR1 reports a conflicting layout. */
        if (mapping.id0 != 0x4c017e6b || nx769j_cdc_smmu[2] != 0x5111 ||
            mapping.id1 != 0x60000047) return 0;
        nx769j_cdc_stage = 0xd02;
        uint64_t table_pa = contiguous_pa(tables, sizeof(tables));
        if (!table_pa) return 0;
        QUSB_DOMAIN_RESULT result = QcomUsbDomainInstall(&domain_platform, tables, table_pa,
            sizeof(tables), pa, sizeof(dma), &domain);
        if (result != QusbDomainOkay) {
            nx769j_cdc_stage = 0x10000 | (domain.stage << 8) | result;
            nx769j_cdc_smmu[0] = (uint32_t)(domain.last_address - QUD_SMMU_BASE);
            nx769j_cdc_smmu[1] = (uint32_t)domain.last_expected;
            nx769j_cdc_smmu[2] = (uint32_t)domain.last_readback;
            nx769j_cdc_smmu[3] = domain.operation;
            nx769j_cdc_smmu[4] = domain.cb;
            nx769j_cdc_smmu[5] = domain.index;
            restore_domain();
            return 0;
        }
        device_address = domain.iova;
    }
    nx769j_cdc_stage = 0x505;
    if (!prepare_usb2()) {
        restore_usb2();
        restore_domain();
        return 0;
    }
    int rc = dwc3_init(context, sizeof(context), &platform, &id, dma, device_address, sizeof(dma));
    if (!rc) rc = dwc3_start(dev);
    NX_USB_LOG("NX769J CDC controller start=%d\n", rc);
    nx769j_cdc_stage = init_timeout ? init_timeout : (0x600 | (unsigned)(-rc));
    if (rc) {
        restore_usb2();
        restore_domain();
        return 0;
    }
    return 1;
}
#endif
