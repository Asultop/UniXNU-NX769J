// SPDX-License-Identifier: BSD-2-Clause-Patent
// One kernel-lifetime worker publishes a clearly identified voltage estimate.
// It never starts ADSP, writes PMIC state or supplies unmeasured current data.
#include <IOKit/IOLib.h>
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/pwr_mgt/IOPMPowerSource.h>
#include <kern/clock.h>
#include <kern/thread_call.h>
#include <mach/mach_time.h>
#include <libkern/c++/OSBoolean.h>
#include <libkern/c++/OSString.h>
#include <libkern/c++/OSSymbol.h>
#include "Nx769jLocalPower.h"

extern "C" void nx769j_resident_peers(void);
extern "C" bool nx769j_report_start(void);
extern "C" void nx769j_report_event(bool, bool);
#if defined(NX769J_Q6_PREPARE) && NX769J_Q6_PREPARE
extern "C" void nx769j_q6_observe(unsigned, bool, uint64_t sampledMs);
#endif
using nx_local_power::Reading;

class AppleSmartBattery : public IOPMPowerSource {
    OSDeclareDefaultStructors(AppleSmartBattery);
public:
    // terminate() can fail before the service becomes inactive. Clear
    // positive charger claims while retaining ownership for a later retry.
    void markStale() {
        setProperty("NX769JLocalPowerStale", kOSBooleanTrue);
        removeProperty("NX769JUSBPresent");
        removeProperty("NX769JSCPQPhase");
        setProperty("AppleRawExternalConnected", kOSBooleanFalse);
        setExternalConnected(false);
        setExternalChargeCapable(false);
        setIsCharging(false);
        updateStatus();
    }
    void apply(const Reading &sample) {
        setProperty("NX769JLocalPowerStale", kOSBooleanFalse);
        setBatteryInstalled(true);
        // The iOS 27 status bar treated a bare USB plug as charging even
        // with IsCharging clear. Preserve physical presence independently.
        setProperty("NX769JUSBPresent", sample.external ? kOSBooleanTrue : kOSBooleanFalse);
        setProperty("AppleRawExternalConnected", sample.capable ? kOSBooleanTrue : kOSBooleanFalse);
        setExternalConnected(sample.capable);
        setExternalChargeCapable(sample.capable);
        setIsCharging(sample.charging);
        setMaxCapacity(100);
        setCurrentCapacity(sample.percent);
        setProperty("NX769JCapacityEstimated", kOSBooleanTrue);
        setProperty("NX769JCapacitySource", "PM8550B BCL voltage");
        setProperty("NX769JLocalVoltageMV", static_cast<unsigned long long>(sample.cellMv), 32);
        // Show the model's sensitivity to one SID7 code (49.827 mV).
        // These are diagnostic estimates, never measured charge limits.
        setProperty("NX769JCapacityAtMinus50mV",
            static_cast<unsigned long long>(nx_local_power::estimate(sample.cellMv - 50)), 32);
        setProperty("NX769JCapacityAtPlus50mV",
            static_cast<unsigned long long>(nx_local_power::estimate(sample.cellMv + 50)), 32);
        setProperty("NX769JSCPQPhase", static_cast<unsigned long long>(sample.phase), 32);
        updateStatus();
    }
};
OSDefineMetaClassAndStructors(AppleSmartBattery, IOPMPowerSource);

namespace {
static IOLock *powerGate;
static thread_call_t worker;
static nx_local_power::Window samples;
static bool pending, desired;
static unsigned retry;
static Reading latest;

// Only the thread call owns the IOService. Neither matching nor notification
// runs in the side-key poller or under an SPMI or sample lock.
static void drainSamples(bool once)
{
    static AppleSmartBattery *source;
    do {
        IOLockLock(powerGate);
        bool enabled = desired;
        const auto value = latest;
        bool work = pending;
        pending = false;
        IOLockUnlock(powerGate);
        if (!work) return;
        __atomic_store_n(&retry, 0u, __ATOMIC_RELEASE);
        if (!enabled) {
            if (!source) continue;
            if (!source->terminate()) {
                source->markStale();
                __atomic_store_n(&retry, 1u, __ATOMIC_RELEASE);
                continue;
            }
            source->release();
            source = nullptr;
            IOLog("NX769J LOCALPS withdrawn reason=stale\n");
            continue;
        }
        if (!source) {
            auto *platform = IOService::getPlatform();
            auto *battery = OSTypeAlloc(AppleSmartBattery);
            if (!battery || !platform || !battery->init() || !battery->attach(platform)) {
                OSSafeReleaseNULL(battery);
                __atomic_store_n(&retry, 1u, __ATOMIC_RELEASE);
                IOLog("NX769J LOCALPS attach failed\n");
                continue;
            }
            battery->setName("AppleSmartBattery");
            if (!battery->start(platform)) {
                battery->detach(platform);
                battery->release();
                __atomic_store_n(&retry, 1u, __ATOMIC_RELEASE);
                IOLog("NX769J LOCALPS start failed\n");
                continue;
            }
            source = battery;
            source->apply(value);
            source->registerService();
            IOLog("NX769J LOCALPS published id=%llu class=AppleSmartBattery estimate=1\n",
                source->getRegistryEntryID());
        } else {
            source->apply(value);
        }
        IOLog("NX769J LOCALPS cell_mv=%u estimated_pct=%u external=%u capable=%u phase=%u charging=%u\n",
            value.cellMv, value.percent, unsigned(value.external), unsigned(value.capable),
            value.phase, unsigned(value.charging));
    } while (!once);
}

static void publish(thread_call_param_t, thread_call_param_t)
{
    static bool inspected;
    if (!inspected) {
        inspected = true;
        if (!nx769j_report_start()) IOLog("NX769J IOREPORT registration failed\n");
        // The first local reading is independent of slow firmware checks.
        // Limit this pass to one item so a retry cannot delay inspection.
        drainSamples(true);
        nx769j_resident_peers();
    }
    drainSamples(false);
}
}

// Called by one sampler. The initial observation precedes thread creation.
extern "C" void nx769j_local_power_sample(unsigned cellMv, const nx769j_scpq::Snapshot *power,
                                          uint64_t sampledNs)
{
    if (!powerGate) powerGate = IOLockAlloc();
    if (!powerGate) return;
    if (!worker) worker = thread_call_allocate_with_options(publish, nullptr,
        THREAD_CALL_PRIORITY_USER, THREAD_CALL_OPTIONS_ONCE);
    if (!worker) return;
    static unsigned ticks;
    const bool wasLive = samples.live;
    const bool plugged = samples.last.external;
    uint64_t nowNs = 0;
    absolutetime_to_nanoseconds(mach_absolute_time(), &nowNs);
    const auto result = samples.receive(cellMv, power, sampledNs, nowNs);
#if defined(NX769J_Q6_PREPARE) && NX769J_Q6_PREPARE
    nx769j_q6_observe(cellMv, samples.count && power && power->batteryMissing() == 0 &&
        power->usbValid() && power->plugged() == 1 && !power->usbSuspended(), sampledNs/1000000);
#endif
    nx769j_report_event(samples.count != 0, wasLive && result == nx_local_power::Publish &&
        plugged != samples.last.external);
    // Retry only on an existing poll. A failed start still needs a full
    // voltage window. Withdrawal does not require a fresh sensor reading.
    if (!__atomic_load_n(&retry, __ATOMIC_ACQUIRE) || (samples.live && samples.count < 3)) {
        if (result == nx_local_power::Hold && (++ticks < 12 || samples.count < 3)) return;
    }
    ticks = 0;
    IOLockLock(powerGate);
    pending = true;
    desired = samples.live;
    latest = samples.last;
    IOLockUnlock(powerGate);
    thread_call_enter(worker);
}
