// SPDX-License-Identifier: BSD-2-Clause-Patent
// One bounded operation on a supervised volatile image. Only the supply
// switch is shared with the independent timeout. No IRQ ownership changes.
namespace nx_pulse {
using namespace nx_fan_route;
static uint64_t nowNs()
{
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    return ns;
}

#ifdef NX769J_FAN_AUTO
static thread_call_t controller;
static uint32_t halted;
static volatile uint32_t *emergencyPads;
static unsigned collisions;
static nx_usb_snapshot sampleStatus;
#endif

struct Bus {
    const volatile uint32_t *owners = nullptr;
    volatile uint32_t *pads = nullptr, *gpio = nullptr, *pwm = nullptr;
    IOSimpleLock *cutoff = nullptr;
    thread_call_t timer = nullptr;
    uint64_t until = 0, seen = 0;
    uint32_t generation = 0;
    unsigned expired = 0, failedRegister = 0;
    bool active = false;

    static bool observed(nx_observer_usb_status &s) {
        constexpr unsigned required = NX_OBSERVER_USB_LIVE | NX_OBSERVER_USB_CONFIGURED |
            NX_OBSERVER_USB_DTR | NX_OBSERVER_USB_EDL | NX_OBSERVER_USB_XNU_WD;
#ifdef NX769J_FAN_AUTO
        sampleStatus = sampleOnceMore(NX_USB_PUBLISHING,
            [&] { return nx769j_cdc_fan_sample(&s); },
            [] { return hallInterval(stepMicros,clockHz(),clockTicks,[] { __asm__ volatile("yield"); }); },
            collisions);
        if (sampleStatus != NX_USB_CURRENT) return false;
#else
        if (!nx769j_cdc_observer_status(&s)) return false;
#endif
        return s.state == required && !s.error &&
            s.kernel_heartbeat && s.kernel_heartbeat != UINT32_MAX &&
            !s.thermal_flags && s.peak_dC > 0 && s.peak_dC < 650;
    }
    bool live() const {
        nx_observer_usb_status s{};
#ifdef NX769J_FAN_AUTO
        constexpr uint64_t limit = 8500000000ULL;
#else
        constexpr uint64_t limit = 3000000000ULL;
#endif
        if (!observed(s) || generation != s.rx_generation) return false;
#ifdef NX769J_FAN_AUTO
        if (__atomic_load_n(&halted,__ATOMIC_ACQUIRE)) return false;
#endif
        const auto ns = nowNs();
        return seen && ns >= seen && ns - seen <= limit &&
            (!until || ns < until) && !__atomic_load_n(&expired, __ATOMIC_ACQUIRE);
    }
    static void barrier() { __asm__ volatile("dsb sy" ::: "memory"); }
    static volatile uint32_t *mapping(uint64_t address, unsigned bytes) {
        return reinterpret_cast<volatile uint32_t *>(ml_io_map_with_prot(address, bytes,
            VM_PROT_READ | VM_PROT_WRITE));
    }
    bool identity(unsigned ppid, unsigned id, unsigned &ee) const {
        if (!owners || !fCore || !((ppid == pwmGPIO && id == 560) ||
                                  (ppid == pwmLPG && id == 566))) return false;
        const uint32_t base = readReg(fCore, 0);
        const uint32_t apid = readReg(fCore, kApidMapOffset + 4 * id);
        const uint32_t word = owners[id];
        barrier();
        ee = word & 7;
        return base >= 0x70000000u && base < 0x80000000u &&
            ((apid >> 8) & 0xfff) == ppid && word != UINT32_MAX && !ee;
    }
    bool peripheral(unsigned ppid, unsigned id, Peripheral &result) const {
        return observe(ppid, id, [this](unsigned p, unsigned i, unsigned &ee) {return identity(p, i, ee);},
            [](int i, unsigned r, uint8_t &v) {return read8(i,r,&v) == READ_OK;}, result);
    }
    bool capture(Image &out) const {
        uint8_t check = 0;
        if (!pads || findApid(pwmGPIO) != 560 || findApid(pwmLPG) != 566 ||
            !peripheral(pwmGPIO,560,out.gpio) || !peripheral(pwmLPG,566,out.lpg) ||
            read8(566,0x43,&out.glitch) != READ_OK || read8(566,0x43,&check) != READ_OK ||
            check != out.glitch) return false;
        out.pins = {pads[0], pads[1] & 2u, pads[1024]};
        barrier();
        return out.pins.supply == pads[0] && out.pins.output == (pads[1] & 2u) &&
               out.pins.hall == pads[1024];
    }
    bool put(unsigned ppid, unsigned reg, uint8_t value) {
        if (!allowed(ppid,reg) || !fBusLock) return false;
        const unsigned id = ppid == pwmGPIO ? 560 : 566;
        auto *port = ppid == pwmGPIO ? gpio : pwm;
        if (!port || (reg == 0x47 && value != 1)) return false;
        unsigned owner = 7;
        bool ok = false;
        IOLockLock(fBusLock);
        const uint32_t before = port[kRegStatus / 4];
        if ((before == 0 || ((before & kStatusDone) && !(before & kStatusErrors))) &&
            identity(ppid,id,owner)) {
            port[0x10/4] = value;
            barrier();
            port[kRegCmd/4] = reg << 4; // v7 EXT_WRITEL, one byte
            barrier();
            for (unsigned i = 0; i < kPolls; ++i) {
                const uint32_t status = port[kRegStatus/4];
                if (status & kStatusErrors) break;
                if (status & kStatusDone) { ok = true; break; }
            }
        }
        IOLockUnlock(fBusLock);
        uint8_t actual = 0;
        if (ok && identity(ppid,id,owner) &&
            (reg == 0x47 || (read8(id,reg,&actual) == READ_OK && actual == value))) return true;
        if (!failedRegister) failedRegister = ppid * 256 + reg;
        return false;
    }

    static void timedOff(thread_call_param_t context, thread_call_param_t) {
        auto &b = *static_cast<Bus *>(context);
        IOSimpleLockLock(b.cutoff);
        __atomic_store_n(&b.expired, 1u, __ATOMIC_RELEASE);
        if (b.active) {
            b.pads[1] = 0;
            barrier();
            b.active = false;
        }
        IOSimpleLockUnlock(b.cutoff);
#ifdef NX769J_FAN_AUTO
        if (controller) thread_call_enter(controller);
#endif
    }
#ifdef NX769J_FAN_AUTO
    bool refresh() {
        if (!timer || !live() || !until || !pads) return false;
        IOSimpleLockLock(cutoff);
        const bool powered = active && pads[0]==pinSupply && (pads[1]&2) && pads[1024]==pinHall;
        IOSimpleLockUnlock(cutoff);
        if (!powered) return false;
        uint64_t deadline = 0;
        clock_interval_to_deadline(8500,kMillisecondScale,&deadline);
        if (!thread_call_enter_delayed(timer,deadline)) return false;
        until = nowNs()+8500000000ULL;
        return live();
    }
#endif
    bool arm() {
        if (!cutoff || !live()) return false;
        if (!timer) timer = thread_call_allocate_with_options(timedOff,this,THREAD_CALL_PRIORITY_HIGH,
                                                  THREAD_CALL_OPTIONS_ONCE);
        if (!timer) return false;
        uint64_t deadline = 0;
#ifdef NX769J_FAN_AUTO
        until = nowNs() + 8500000000ULL;
        clock_interval_to_deadline(8500,kMillisecondScale,&deadline);
#else
        until = nowNs() + 1800000000ULL;
        clock_interval_to_deadline(1800,kMillisecondScale,&deadline);
#endif
        if (thread_call_enter_delayed(timer,deadline)) return false;
#ifdef NX769J_FAN_AUTO
        nx769j_fan_arm_observer(1);
#endif
        return true;
    }
    void disarm() {
        if (timer) thread_call_cancel_wait(timer);
#ifdef NX769J_FAN_AUTO
        if (pads && !(pads[1]&2)) nx769j_fan_arm_observer(0);
#endif
        until = 0;
    }
    bool configurePins() {
        if (pads[0]!=pinBoot || pads[1024]!=pinBoot || (pads[1]&2)) return false;
        pads[1]=0;
        barrier();
        pads[1024]=pinHall;
        barrier();
        pads[0]=pinSupply;
        barrier();
        return pads[1024]==pinHall && pads[0]==pinSupply && !(pads[1]&2);
    }
    bool on() {
        IOSimpleLockLock(cutoff);
        if (!__atomic_load_n(&expired,__ATOMIC_ACQUIRE) && pads[0]==pinSupply && !active) {
            active = true;
#ifdef NX769J_FAN_AUTO
            __atomic_store_n(&emergencyPads,pads,__ATOMIC_RELEASE);
#endif
            pads[1] = 2;
            barrier();
#ifdef NX769J_FAN_AUTO
            if (__atomic_load_n(&halted,__ATOMIC_ACQUIRE)) {
                pads[1] = 0;
                barrier();
                active = false;
            }
#endif
        }
        bool ok = active && (pads[1]&2);
        IOSimpleLockUnlock(cutoff);
        return ok;
    }
    bool off() {
        IOSimpleLockLock(cutoff);
        pads[1]=0;
        barrier();
        bool ok = !(pads[1]&2);
        active = !ok;
        IOSimpleLockUnlock(cutoff);
        return ok;
    }
    bool restorePins(Pins origin) {
        if (!origin.safe()) return false;
        IOSimpleLockLock(cutoff);
        pads[1]=0;
        barrier();
        pads[0]=origin.supply;
        pads[1024]=origin.hall;
        barrier();
        const bool ok = !(pads[1]&2) && pads[0]==origin.supply && pads[1024]==origin.hall;
        active = false;
        IOSimpleLockUnlock(cutoff);
        return ok;
    }
    bool waitMs(unsigned amount) const {
        while (amount) {
            if (!live()) return false;
            unsigned step = amount < 25 ? amount : 25;
            IOSleep(step);
            amount -= step;
        }
        return live();
    }
    bool readHall(bool &high) const {
        if (pads[0]!=pinSupply || !(pads[1]&2) || pads[1024]!=pinHall) return false;
        high = (pads[1025]&1) != 0;
        return true;
    }
    uint64_t nowUs() const { return nowNs()/1000; }
    bool delayUs(unsigned us) const {
        return hallInterval(us, clockHz(), clockTicks, [] { __asm__ volatile("yield"); });
    }
};
static Bus device;
#ifdef NX769J_FAN_AUTO
#include "Nx769jFanAuto.inc"
#else
static unsigned attempted;

static void run(thread_call_param_t, thread_call_param_t)
{
    auto &b = device;
    if (!b.live() || !nx769j_hfs_shadow_active()) {
        IOLog("NX769J FAN pulse refused supervision\n");
        return;
    }
    b.owners = reinterpret_cast<const volatile uint32_t *>(
        ml_io_map_with_prot(config, 0x4000, VM_PROT_READ));
    b.pads = Bus::mapping(tlmm + enable*0x1000, 0x2000);
    b.gpio = Bus::mapping(0xc500000ULL + 560*0x1000, 0x1000);
    b.pwm = Bus::mapping(0xc500000ULL + 566*0x1000, 0x1000);
    b.cutoff = IOSimpleLockAlloc();
    if (!b.owners || !b.pads || !b.gpio || !b.pwm || !b.cutoff) {
        IOLog("NX769J FAN pulse refused mapping\n");
        return;
    }
    Pulse<Bus> pulse(b);
    IOLog("NX769J FAN pulse level=3 window_us=500000 cutoff_ms=1800\n");
    const bool ok = pulse.run(3);
    IOLog("NX769J FAN pulse stage=%u measured=%u restored=%u expired=%u failure=%x ok=%u\n",
        unsigned(pulse.step), unsigned(pulse.measured), unsigned(pulse.restored),
        __atomic_load_n(&b.expired,__ATOMIC_ACQUIRE), b.failedRegister, unsigned(ok));
    const auto &t = pulse.edges;
    IOLog("NX769J FAN hall fall=%u rise=%u points=%u elapsed_us=%llu gap_us=%u rpm_est=%u\n",
        t.falling,t.rising,t.points,(unsigned long long)(t.last-t.start),t.gap,t.rpm());
}

static void offer(unsigned sample, unsigned mv, const nx769j_scpq::Snapshot *power)
{
    if (sample < 12 || sample > 17 || attempted || mv <= 3600 || mv > 4650 || !power ||
        !power->usbValid() || power->usbSuspended() || power->batteryMissing() ||
        power->plugged()!=1 || power->usbinPlugged()!=1 || power->usbinCollapse() ||
        power->usbinOvervoltage() || power->usbinUndervoltage()) return;
    nx_observer_usb_status usb{};
    if (!Bus::observed(usb)) return;
    attempted=1;
    device.generation = usb.rx_generation;
    device.seen = nowNs();
    auto work = thread_call_allocate_with_options(run,nullptr,THREAD_CALL_PRIORITY_USER,
                                                  THREAD_CALL_OPTIONS_ONCE);
    if (work) thread_call_enter(work);
}
#endif
} // namespace nx_pulse
