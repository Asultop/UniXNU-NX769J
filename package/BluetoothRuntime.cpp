// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J WCN7850 Bluetooth board transport over QUP2 SE6 UART14.
// The hardware route matches the stock tree: GPIO24..27, GIC SPI 461,
// apps-SMMU SID 0x423 for the engine, and GPIO17 for the BT reset line.
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IODeviceTreeSupport.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOLocks.h>
#include <IOKit/IOPlatformExpert.h>
#include <libkern/c++/OSData.h>
#include <pexpert/pexpert.h>
#include <kern/clock.h>
#include <kern/thread.h>
#include <sys/errno.h>
#include "qbt.h"
#include "qbt_transport.h"
#include "qbt_geni_regs.h"
#include "BluetoothFirmware.h"
#include "BluetoothRuntime.h"
#include "WcnPower.h"
#include "Sm8650GeniUart.h"

extern "C" int armcpu_spi_attach(uint32_t, bool, void (*)(void *), void *, uint32_t *, uint64_t *);
extern "C" int armcpu_spi_mask(uint32_t, bool);

namespace {
using Registers = volatile uint32_t *;
constexpr unsigned kIrq = SM8650_UART14_INTID + 32;
constexpr unsigned kRcg = 0x1e760;
constexpr uint32_t kRxEvents = (1u << 26) | (1u << 27);
constexpr uint32_t kTxDone = 1;
constexpr uint32_t kTxFaults = G_CMD_ERRORS | (3u << 28);
constexpr uint32_t kRxFaults = G_CMD_ERRORS | G_LINE_ERRORS;

struct Region {
    IOMemoryMap *map;
    Registers va;
};

struct Stats {
    uint32_t stage, fw, mode, status, dfs, baud, div, lines, tx, rx, irqs;
    uint32_t product, soc, rom, patch, segments, acks, state, errors;
    uint32_t rx_pauses, rx_resumes, tx_sleeps, tx_wakes, fifo_faults;
    int error;
};

Region gGcc, gUart, gPins;
qbt *gController;
IOLock *gStateLock;
IOService *gRadio;
unsigned gDepth, gRxDepth, gPending;
nx769j_bt::UartInterrupt gInterrupt;
bool gIrqAttached, gConfigured, gPinOwner, gPowerOwner, gReceiver, gReady;
bool gFlowEnabled, gRxPaused, gVoteOwner, gWcnOwner;
volatile unsigned gPowerRequest;
uint32_t gOldPower[2], gOldPins[4], gBaud;
uint8_t gAddress[6];
nx769j_bt::RxWord gRx;
Stats gStats;

#define SET(field, value) __atomic_store_n(&gStats.field, (value), __ATOMIC_RELAXED)
#define GET(field) __atomic_load_n(&gStats.field, __ATOMIC_RELAXED)
#define ADD(field, value) __atomic_add_fetch(&gStats.field, (value), __ATOMIC_RELAXED)

Registers map(Region &region, uint64_t address, size_t length) {
    IOMemoryDescriptor *descriptor = IOMemoryDescriptor::withPhysicalAddress(
        address, length, kIODirectionInOut);
    IOMemoryMap *mapping = descriptor ? descriptor->map(kIOMapInhibitCache) : nullptr;
    OSSafeReleaseNULL(descriptor);
    region.map = mapping;
    return mapping ? reinterpret_cast<Registers>(mapping->getVirtualAddress()) : nullptr;
}

void write(Registers regs, unsigned offset, uint32_t value) {
    regs[offset / 4] = value;
    __asm__ volatile("dsb sy" ::: "memory");
}

void setBits(Registers regs, unsigned offset, uint32_t mask, uint32_t value) {
    write(regs, offset, (regs[offset / 4] & ~mask) | (value & mask));
}

uint64_t nowNs(void *) {
    uint64_t ns;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    return ns;
}

void wake(void *) {
    __atomic_store_n(&gPending, 1, __ATOMIC_RELEASE);
    thread_wakeup((event_t)&gPending);
}

void waitUntil(void *, uint64_t deadline) {
    if (__atomic_exchange_n(&gPending, 0, __ATOMIC_ACQ_REL)) return;
    if (deadline == UINT64_MAX) {
        assert_wait((event_t)&gPending, THREAD_UNINT);
    } else {
        uint64_t absolute;
        nanoseconds_to_absolutetime(deadline, &absolute);
        assert_wait_deadline((event_t)&gPending, THREAD_UNINT, absolute);
    }
    if (__atomic_exchange_n(&gPending, 0, __ATOMIC_ACQ_REL))
        clear_wait(current_thread(), THREAD_AWAKENED);
    else
        thread_block(THREAD_CONTINUE_NULL);
}

int maskInterrupt(bool masked) { return armcpu_spi_mask(kIrq, masked); }

void interrupt(void *) {
    gInterrupt.interrupt(maskInterrupt(true));
    ADD(irqs, 1);
    wake(nullptr);
}

bool idleTx(void *) {
    return !(gUart.va[G_STATUS / 4] & 1) &&
           !(gUart.va[G_TX_FIFO_STATUS / 4] & 0xffffffu);
}

int setBaud(void *, uint32_t baud) {
    if (baud != 115200 && baud != 3000000 && baud != 3200000 && baud != 4000000)
        return -EINVAL;
    // The SoC clock helper requires both sequencers stopped. QcaBluetooth
    // deasserts flow and drains TX before requesting the post-ROM rate.
    const bool restartRx = gReceiver;
    if (restartRx) {
        if (gFlowEnabled || !idleTx(nullptr)) return -EBUSY;
        write(gUart.va, G_S_CTRL, G_CANCEL);
        for (unsigned i = 0; i < 1000 && (gUart.va[G_STATUS / 4] & G_S_ACTIVE); ++i)
            IODelay(1);
        if (gUart.va[G_STATUS / 4] & G_S_ACTIVE) return -ETIMEDOUT;
        gReceiver = false;
    }
    if (gUart.va[G_STATUS / 4] & (G_M_ACTIVE | G_S_ACTIVE)) return -EBUSY;
    uint32_t source = 0;
    const struct sm8650_geni_clock_io io = {
        &gGcc,
        [](void *context, uint32_t offset) {
            return static_cast<Region *>(context)->va[offset / 4];
        },
        [](void *context, uint32_t offset, uint32_t value) {
            write(static_cast<Region *>(context)->va, offset, value);
        },
        [](void *, unsigned us) { IODelay(us); },
    };
    const int error = sm8650_geni_uart14_source(&io, baud, &source);
    if (error) return error;
    const unsigned divisor = source / (baud * 16u);
    if (!divisor || divisor > 0xfffu) return -ENOTSUP;
    write(gUart.va, G_M_CLK, (divisor << 4) | 1u);
    write(gUart.va, G_S_CLK, (divisor << 4) | 1u);
    write(gUart.va, G_CLK_SEL, 0);
    if (restartRx) {
        write(gUart.va, G_S_CLEAR, 1u << 4);
        write(gUart.va, G_S_CMD, (1u << 27) | (1u << 7));
        gReceiver = true;
    }
    SET(dfs, gGcc.va[(kRcg + 0x14) / 4]);
    gBaud = baud;
    SET(baud, baud);
    SET(div, divisor);
    return 0;
}

unsigned lineState() {
    unsigned bits = 0;
    constexpr unsigned gpios[] = {24, 25, 26, 27, 17, 18};
    for (unsigned i = 0; i < 6; ++i)
        bits |= (gPins.va[(0x1000u * gpios[i] + 4) / 4] & 1u) << i;
    return bits;
}

size_t uartWrite(void *, const uint8_t *data, size_t length) {
    if (!length || !idleTx(nullptr)) return 0;
    const size_t count = length < gDepth * 4u ? length : gDepth * 4u;
    if (gUart.va[G_M_IRQ / 4] & kTxFaults) {
        wake(nullptr);
        return 0;
    }
    write(gUart.va, G_M_CLEAR, kTxDone);
    write(gUart.va, G_TX_LEN, count);
    write(gUart.va, G_M_CMD, 1u << 27);
    for (size_t at = 0; at < count; at += 4) {
        uint32_t word = 0;
        for (unsigned byte = 0; byte < 4 && at + byte < count; ++byte)
            word |= uint32_t(data[at + byte]) << (8 * byte);
        write(gUart.va, 0x700, word);
    }
    ADD(tx, count);
    return count;
}

void writeRfrLocked() {
    const uint32_t off = (!gFlowEnabled || gRxPaused || !gReceiver) ? 0x80000002u : 0;
    setBits(gUart.va, G_MANUAL_RFR, 0x80000002u, off);
}

void setRxPaused(bool paused) {
    IOLockLock(gStateLock);
    if (gRxPaused != paused) {
        gRxPaused = paused;
        ADD(rx_pauses, paused ? 1 : 0);
        ADD(rx_resumes, paused ? 0 : 1);
        writeRfrLocked();
    }
    IOLockUnlock(gStateLock);
}

void pump(void *) {
    if (!gInterrupt.healthy()) {
        qbt_fail(gController, -EIO);
        return;
    }
    const uint32_t master = gUart.va[G_M_IRQ / 4];
    const uint32_t secondary = gUart.va[G_S_IRQ / 4];
    if (secondary) write(gUart.va, G_S_CLEAR, secondary);
    if (master) write(gUart.va, G_M_CLEAR, master);
    if ((master & kTxFaults) || (secondary & kRxFaults)) {
        ADD(fifo_faults, 1);
        qbt_fail(gController, (secondary & (1u << 25)) ? -EOVERFLOW : -EIO);
        return;
    }
    // Bound work even if the peer keeps filling the FIFO. A pending suffix
    // must be retried on a transport wake even when RX_LAST has cleared.
    for (unsigned i = 0;; ++i) {
        if (!gRx.flush([](const uint8_t *bytes, unsigned count) {
                return qbt_receive(gController, bytes, count);
            })) {
            setRxPaused(true);
            return;
        }
        setRxPaused(false);
        const uint32_t status = gUart.va[0x804 / 4];
        const unsigned words = status & 0x1ffffffu;
        if (!words) break;
        if (i == gRxDepth) {
            wake(nullptr);
            break;
        }
        if (words > gRxDepth || !gRx.load(status, gUart.va[0x780 / 4])) {
            ADD(fifo_faults, 1);
            qbt_fail(gController, -EIO);
            return;
        }
        ADD(rx, gRx.length);
    }
    if (!gInterrupt.resume(maskInterrupt)) qbt_fail(gController, -EIO);
}

int flow(void *, bool enabled) {
    IOLockLock(gStateLock);
    gFlowEnabled = enabled;
    writeRfrLocked();
    IOLockUnlock(gStateLock);
    return 0;
}

int clockControl(void *, bool enabled) {
    // GPIO27 is not armed as a wake source. Keep RX clocked through IBS idle.
    return enabled ? 0 : -EBUSY;
}

void *allocate(void *, size_t size) { return IOMallocData(size); }
void release(void *, void *memory, size_t size) { IOFreeData(memory, size); }

size_t nativeRx(void *, const uint8_t *data, size_t length) {
    return qbt_transport_receive(data, uint32_t(length));
}

void logBluetooth(void *, int level, const char *line) {
    if (level <= 3) printf("[nx769j bluetooth] %s\n", line);
}

int powerRequest(void *, bool on) {
    __atomic_store_n(&gPowerRequest, on ? 1u : 2u, __ATOMIC_RELEASE);
    wake(nullptr);
    return 0;
}

bool readPublicAddress() {
    OSSharedPtr<IORegistryEntry> node(
        IORegistryEntry::fromPath("/arm-io/bluetooth", gIODTPlane), OSNoRetain);
    OSSharedPtr<IORegistryEntry> chosen(
        IORegistryEntry::fromPath("/chosen", gIODTPlane), OSNoRetain);
    const IORegistryEntry *entries[] = {node.get(), chosen.get()};
    const char *properties[] = {"local-mac-address", "mac-address-bluetooth0"};
    for (unsigned i = 0; i < 2; ++i) {
        OSData *data = entries[i] ? OSDynamicCast(OSData, entries[i]->getProperty(properties[i])) : nullptr;
        if (data && data->getLength() == sizeof(gAddress)) {
            memcpy(gAddress, data->getBytesNoCopy(), sizeof(gAddress));
            return nx769j_bt::validAddress(gAddress);
        }
    }
    return false;
}

int prepare() {
    if (!gGcc.va) gGcc.va = map(gGcc, 0x100000, 0x80000);
    if (!gUart.va) gUart.va = map(gUart, SM8650_UART14_BASE, 0x4000);
    if (!gPins.va) gPins.va = map(gPins, 0xf100000, 0x20000);
    if (!gGcc.va || !gUart.va || !gPins.va) return -ENOMEM;
    // The board supplies this vote. Never substitute reset GPIO writes for
    // shared WCN rail ownership or adopt a pre-existing SE6 vote.
    if (gGcc.va[0x52010 / 4] & 0x400u) return -EBUSY;
    const int vote = sheng_wcn_power_get(SHENG_WCN_BLUETOOTH);
    if (vote) return -vote;
    gWcnOwner = true;
    gVoteOwner = true;
    SET(stage, 2);
    if (!sm8650_geni_uart14_vote(gGcc.va + 0x52010 / 4, true)) return -ENODEV;
    bool clocks = false;
    for (unsigned attempt = 0; attempt < 50 && !clocks; ++attempt) {
        clocks = true;
        constexpr unsigned branches[] = {0x232a4, 0x23294, 0x2328c, 0x23290, 0x1e754};
        for (unsigned i = 0; i < 5; ++i) {
            const uint32_t value = gGcc.va[branches[i] / 4];
            if (value == UINT32_MAX || ((value >> 31) && !((i == 2 || i == 3) && (value & 2))))
                clocks = false;
        }
        if (!clocks) IODelay(10);
    }
    if (!clocks) return -ETIMEDOUT;
    SET(stage, 3);
    SET(fw, gUart.va[G_FW_REV / 4]);
    SET(mode, gUart.va[0x64 / 4]);
    SET(status, gUart.va[G_STATUS / 4]);
    if (((GET(fw) >> 8) & 255u) != 2u || (GET(mode) & 1u) || (GET(status) & 0x1001u))
        return -ENOTSUP;
    gDepth = (gUart.va[0xe24 / 4] >> 16) & 0xffu;
    gRxDepth = (gUart.va[G_HW_PARAM1 / 4] >> 16) & 0xffu;
    if (gDepth < 4 || gRxDepth < 4) return -ENXIO;
    SET(stage, 4);
    for (unsigned i = 0; i < 4; ++i) {
        gOldPins[i] = gPins.va[(24 + i) * 1024];
        if (((gOldPins[i] >> 2) & 15u) > 1u) return -EBUSY;
    }
    gOldPower[0] = gPins.va[17 * 1024];
    gOldPower[1] = gPins.va[17 * 1024 + 1] & 2u;
    if ((gOldPower[0] & 0x3c) || ((gOldPower[0] & 0x200) && gOldPower[1])) return -EBUSY;
    const int error = setBaud(nullptr, nx769j_bt::kBootBaud);
    if (error) return error;
    write(gPins.va, 17 * 4096 + 4, 0);
    write(gPins.va, 17 * 4096, 0x3c0);
    gPowerOwner = true;
    IOSleep(100);
    write(gUart.va, G_IRQ_EN, 0);
    write(gUart.va, G_GSI_EVENT, 0);
    write(gUart.va, G_DMA_MODE, 0);
    gConfigured = true;
    setBits(gUart.va, G_CGC, 0x7f, 0x7f);
    write(gUart.va, G_OUTPUT, 0x7f);
    write(gUart.va, G_FORCE_DEFAULT, 1);
    write(gUart.va, 0x240, 0x431c);
    write(gUart.va, G_LOOPBACK, 0);
    write(gUart.va, G_TX_CFG, 0);
    write(gUart.va, G_RX_CFG, 0);
    write(gUart.va, G_TX_WORD, 8);
    write(gUart.va, G_RX_WORD, 8);
    write(gUart.va, G_TX_STOP, 0);
    write(gUart.va, G_TX_PARITY, 0);
    write(gUart.va, G_RX_PARITY, 0);
    write(gUart.va, G_RX_STALE, 160);
    write(gUart.va, G_TX_PACK0, 0xe | (0x10eu << 10));
    write(gUart.va, G_TX_PACK1, 0x20e | (0x30fu << 10));
    write(gUart.va, G_RX_PACK0, 0xe | (0x10eu << 10));
    write(gUart.va, G_RX_PACK1, 0x20e | (0x30fu << 10));
    write(gUart.va, G_BYTE_GRAN, 0);
    write(gUart.va, G_RX_WM, 1);
    write(gUart.va, G_RX_RFR_WM, gRxDepth - 2);
    write(gPins.va, 17 * 4096 + 4, 2);
    IOSleep(60);
    constexpr unsigned active[] = {4, 5, 7, 4};
    for (unsigned i = 0; i < 4; ++i) write(gPins.va, (24 + i) * 4096, active[i]);
    gPinOwner = true;
    IOLockLock(gStateLock);
    gFlowEnabled = true;
    gRxPaused = false;
    writeRfrLocked();
    IOLockUnlock(gStateLock);
    if (!gIrqAttached) {
        if (armcpu_spi_attach(kIrq, false, interrupt, nullptr, nullptr, nullptr))
            return -EIO;
        gIrqAttached = true;
    }
    write(gUart.va, G_M_CLEAR, UINT32_MAX);
    write(gUart.va, G_S_CLEAR, UINT32_MAX);
    write(gUart.va, G_M_IRQ_EN, (1u << 31) | kTxDone | kTxFaults);
    write(gUart.va, G_S_IRQ_EN, kRxEvents | kRxFaults);
    write(gUart.va, G_S_CMD, (1u << 27) | (1u << 7));
    gReceiver = true;
    gRx = {};
    writeRfrLocked();
    if (!gInterrupt.resume(maskInterrupt, true)) return -EIO;
    write(gUart.va, G_IRQ_EN, 12);
    SET(lines, lineState());
    SET(stage, 5);
    return 0;
}

int stop() {
    if (gConfigured) {
        write(gUart.va, G_IRQ_EN, 0);
        write(gUart.va, G_M_IRQ_EN, 0);
        write(gUart.va, G_S_IRQ_EN, 0);
        // Keep the UART, vote and rail ownership for a later stop if the
        // route cannot be masked. ArmCpu retains the handler until reset.
        if (gIrqAttached && !gInterrupt.park(maskInterrupt)) return -EIO;
        if (gUart.va[G_STATUS / 4] & G_S_ACTIVE) write(gUart.va, G_S_CTRL, G_CANCEL);
        if (gUart.va[G_STATUS / 4] & G_M_ACTIVE) write(gUart.va, G_M_CTRL, G_CANCEL);
        for (unsigned i = 0; i < 1000 && (gUart.va[G_STATUS / 4] & 0x1001u); ++i) IODelay(1);
        if (gUart.va[G_STATUS / 4] & G_S_ACTIVE) write(gUart.va, G_S_CTRL, G_ABORT);
        if (gUart.va[G_STATUS / 4] & G_M_ACTIVE) write(gUart.va, G_M_CTRL, G_ABORT);
        for (unsigned i = 0; i < 1000 && (gUart.va[G_STATUS / 4] & 0x1001u); ++i) IODelay(1);
        gReceiver = false;
        if (gUart.va[G_STATUS / 4] & 0x1001u) return -ETIMEDOUT;
        for (unsigned i = 0; i < 256 && (gUart.va[0x804 / 4] & 0x1ffffffu); ++i)
            (void)gUart.va[0x780 / 4];
        gRx = {};
        gConfigured = false;
    }
    if (gPowerOwner) {
        write(gPins.va, 17 * 4096 + 4, 0);
        write(gPins.va, 17 * 4096, gOldPower[0]);
        write(gPins.va, 17 * 4096 + 4, gOldPower[1]);
        gPowerOwner = false;
    }
    if (gPinOwner) {
        for (unsigned i = 0; i < 4; ++i) write(gPins.va, (24 + i) * 4096, gOldPins[i]);
        gPinOwner = false;
    }
    if (gVoteOwner) {
        if (!sm8650_geni_uart14_vote(gGcc.va + 0x52010 / 4, false)) return -EIO;
        gVoteOwner = false;
    }
    if (gWcnOwner) {
        const int error = sheng_wcn_power_put(SHENG_WCN_BLUETOOTH);
        if (error) return -error;
        gWcnOwner = false;
    }
    return 0;
}

int publish() {
    if (gRadio) return 0;
    IOService *radio = OSTypeAlloc(IOService);
    if (!radio || !radio->init()) {
        OSSafeReleaseNULL(radio);
        return -ENOMEM;
    }
    radio->setName("bluetooth");
    radio->setProperty("compatible", "qcom,wcn7850-bt");
    radio->setProperty("device_type", "bluetooth");
    uint32_t transport = 1;
    radio->setProperty("transport-encoding", &transport, sizeof(transport));
    radio->setProperty("transport-speed", &gBaud, sizeof(gBaud));
    radio->setProperty("local-mac-address", gAddress, sizeof(gAddress));
    if (!radio->attach(IOService::getPlatform())) {
        radio->release();
        return -EIO;
    }
    OSSharedPtr<IORegistryEntry> node(
        IORegistryEntry::fromPath("/arm-io/bluetooth", gIODTPlane), OSNoRetain);
    OSSharedPtr<IORegistryEntry> chosen(
        IORegistryEntry::fromPath("/chosen", gIODTPlane), OSNoRetain);
    if (node) node->setProperty("local-mac-address", gAddress, sizeof(gAddress));
    if (chosen) chosen->setProperty("mac-address-bluetooth0", gAddress, sizeof(gAddress));
    gRadio = radio;
    radio->registerService();
    return 0;
}

void worker(void *, wait_result_t) {
    const struct qbt_platform platform = {
        nullptr, allocate, release, nowNs, uartWrite, idleTx, setBaud, flow,
        clockControl, pump, waitUntil, nativeRx, nx_bt_firmware_get, nx_bt_firmware_put,
        logBluetooth, nullptr,
    };
    const struct qbt_transport_ops transport = {nullptr, wake, powerRequest};
    gController = qbt_create(&platform);
    const int init = !gController ? ENOMEM : !readPublicAddress() ? ENXIO : qbt_transport_init(&transport);
    if (init) {
        SET(error, init);
        if (gController) qbt_destroy(gController);
        gController = nullptr;
        thread_terminate(current_thread());
        return;
    }
    for (;;) {
        uint64_t deadline = UINT64_MAX;
        const unsigned request = __atomic_exchange_n(&gPowerRequest, 0u, __ATOMIC_ACQ_REL);
        if (request) {
            const bool on = request == 1u;
            int error = 0;
            if (on && !gReady) {
                error = stop();
                if (!error) error = prepare();
                if (!error) error = qbt_boot(gController, nx769j_bt::kRunBaud, gAddress);
                if (!error) {
                    error = publish();
                    if (error) (void)qbt_shutdown(gController);
                }
                if (error) {
                    if (const int cleanup = stop()) error = cleanup;
                }
            } else if (!on) {
                if (gReady) error = qbt_shutdown(gController);
                if (const int cleanup = stop()) error = cleanup;
            }
            gReady = on && !error;
            qbt_info info{};
            qbt_get_info(gController, &info);
            SET(state, info.state);
            SET(product, info.product);
            SET(soc, info.soc);
            SET(rom, info.rom);
            SET(patch, info.patch);
            SET(error, error < 0 ? -error : error);
            qbt_transport_power_result(on, GET(error), gReady ? info.firmware : nullptr, gReady ? gBaud : 0);
        }
        // qbt_deadline calls uart_drained even on a newly created controller.
        if (gReady) {
            qbt_set_service(gController, qbt_transport_active());
            pump(nullptr);
            uint8_t buffer[512];
            while (const size_t space = qbt_transmit_capacity(gController)) {
                const uint32_t count = qbt_transport_tx_take(buffer, space < sizeof(buffer) ? space : sizeof(buffer));
                if (!count) break;
                const int sent = qbt_transmit(gController, buffer, count);
                if (sent < 0) {
                    qbt_fail(gController, sent);
                    break;
                }
            }
            qbt_step(gController);
            qbt_info info{};
            qbt_get_info(gController, &info);
            SET(state, info.state);
            if (info.state == 3) {
                gReady = false;
                const int cleanup = stop();
                const int error = cleanup ? cleanup : info.error;
                SET(error, error < 0 ? -error : EIO);
                qbt_transport_power_result(false, GET(error), nullptr, 0);
            } else {
                deadline = qbt_deadline(gController);
            }
            qbt_stats stats{};
            qbt_get_stats(gController, &stats);
            SET(segments, stats.tlv_sent);
            SET(acks, stats.tlv_acks);
        }
        waitUntil(nullptr, deadline);
    }
}

}  // namespace

extern "C" void nx769j_bluetooth_start() {
    unsigned active = 0, other = 0;
    if (!PE_parse_boot_argn("nx769j-bt", &active, sizeof(active)) ||
        !nx769j_bt::allowStart(active,
            PE_parse_boot_argn("nx769j-bt-ro", &other, sizeof(other)),
            PE_parse_boot_argn("nx769j-wifi-ro", &other, sizeof(other)),
            PE_parse_boot_argn("bluetooth", &other, sizeof(other)))) return;
    unsigned expected = 0;
    if (!__atomic_compare_exchange_n(&gStats.stage, &expected, 1u, false,
                                     __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) return;
    if (!gStateLock) gStateLock = IOLockAlloc();
    if (!gStateLock) {
        SET(error, ENOMEM);
        return;
    }
    thread_t thread = nullptr;
    const kern_return_t result = kernel_thread_start(worker, nullptr, &thread);
    if (result == KERN_SUCCESS) thread_deallocate(thread);
    else SET(error, EIO);
}

extern "C" unsigned nx769j_bluetooth_report(char *out, size_t room) {
    if (!out || !room) return 0;
    const int written = snprintf(
        out, room,
        "NX769J bluetooth: stage=%u error=%d fw=%x mode=%x status=%x dfs=%x baud=%u div=%u lines=%x tx=%u rx=%u irq=%u state=%u product=%x soc=%x rom=%x patch=%x segments=%u acks=%u fifo_faults=%u rx_pauses=%u rx_resumes=%u tx_sleeps=%u tx_wakes=%u\n",
        GET(stage), GET(error), GET(fw), GET(mode), GET(status), GET(dfs), GET(baud), GET(div),
        GET(lines), GET(tx), GET(rx), GET(irqs), GET(state), GET(product), GET(soc), GET(rom),
        GET(patch), GET(segments), GET(acks), GET(fifo_faults), GET(rx_pauses), GET(rx_resumes),
        GET(tx_sleeps), GET(tx_wakes));
    return written <= 0 ? 0 : unsigned(written) < room ? unsigned(written) : unsigned(room - 1);
}
