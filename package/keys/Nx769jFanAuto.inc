// SPDX-License-Identifier: BSD-2-Clause-Patent
// Caller: the resident power sampler. Only the serialized control thread
// performs normal fan operations. The watchdog can only cut the supply.
static Policy policy;
static Pulse<Bus> control(device);
static uint64_t observation;
static unsigned checks;
static uint32_t tachRpm, activeLevel;
static unsigned admitted;
#ifdef NX769J_FAN_TOUCH
static TouchHeat heat;
static bool waitingForFan; // Only the GMU policy worker reads or writes this.
static unsigned qualifying;
#endif
SYSCTL_UINT(_hw, OID_AUTO, nx769j_fan_rpm, CTLFLAG_RD | CTLFLAG_LOCKED,
    &tachRpm, 0, "Last qualified fan RPM while running");
SYSCTL_UINT(_hw, OID_AUTO, nx769j_fan_level, CTLFLAG_RD | CTLFLAG_LOCKED,
    &activeLevel, 0, "Active NX769J fan level");

static void emergencyStop()
{
    __atomic_store_n(&halted, 1u, __ATOMIC_RELEASE);
    auto *p = __atomic_load_n(&emergencyPads, __ATOMIC_ACQUIRE);
    if (p) {
        p[1] = 0;
        Bus::barrier();
    }
    __atomic_store_n(&activeLevel,0u,__ATOMIC_RELEASE);
    __atomic_store_n(&tachRpm,0u,__ATOMIC_RELEASE);
}

static bool bindHardware()
{
    auto &b = device;
    if (b.cutoff) return true;
    b.owners = reinterpret_cast<const volatile uint32_t *>(
        ml_io_map_with_prot(config, 0x4000, VM_PROT_READ));
    b.pads = Bus::mapping(tlmm + enable*0x1000, 0x2000);
    b.gpio = Bus::mapping(0xc500000ULL + 560*0x1000, 0x1000);
    b.pwm = Bus::mapping(0xc500000ULL + 566*0x1000, 0x1000);
    if (!b.owners || !b.pads || !b.gpio || !b.pwm) return false;
    b.cutoff = IOSimpleLockAlloc();
    return b.cutoff != nullptr;
}

static void stopped(const char *why, int peak)
{
    const bool restored = control.stop();
    __atomic_store_n(&emergencyPads,static_cast<volatile uint32_t *>(nullptr),__ATOMIC_RELEASE);
    __atomic_store_n(&activeLevel,0u,__ATOMIC_RELEASE);
    __atomic_store_n(&tachRpm,0u,__ATOMIC_RELEASE);
    if (!restored || __atomic_load_n(&device.expired,__ATOMIC_ACQUIRE)) policy.fail();
    IOLog("NX769J FAN auto off reason=%s peak_dC=%d restored=%u expired=%u failure=%x\n",
        why, peak, unsigned(restored), __atomic_load_n(&device.expired,__ATOMIC_ACQUIRE),device.failedRegister);
    IOLog("NX769J FAN supervision result=%u snapshot=%u collisions=%u\n",
        unsigned(control.failure),unsigned(sampleStatus),collisions);
    if (!control.measured || !restored) {
        const auto &t = control.edges;
        IOLog("NX769J FAN auto rejected stage=%u points=%u fall=%u rise=%u elapsed_us=%llu gap_us=%u breaks=%u skipped_us=%llu periods=%u covered_us=%llu\n",
            unsigned(control.step),t.points,t.falling,t.rising,(unsigned long long)(t.last-t.start),
            t.gap,t.breaks,(unsigned long long)t.skipped,t.periods,(unsigned long long)t.covered);
    }
}

static bool recentPower(uint64_t sampledNs, uint64_t now)
{
    return sampledNs && sampledNs <= now && now-sampledNs < 1000000000ULL;
}

static void regulate(thread_call_param_t, thread_call_param_t)
{
    if (__atomic_load_n(&halted,__ATOMIC_ACQUIRE) ||
        !__atomic_load_n(&admitted,__ATOMIC_ACQUIRE)) return;
    uint64_t observed = __atomic_load_n(&observation,__ATOMIC_ACQUIRE);
    const uint64_t stamp = observed >> 16;
    const unsigned mv = unsigned(observed & 0xffffu);
    const uint64_t now = nowNs()/1000000;
    nx_observer_usb_status s{};
    bool supervised = !__atomic_load_n(&halted,__ATOMIC_ACQUIRE) && stamp && now >= stamp && now-stamp < 1000 &&
        Bus::observed(s) && (!control.running || device.generation == s.rx_generation);
    if (supervised && !control.running && s.peak_dC >= 450)
        supervised = nx769j_supervised_data();
#ifdef NX769J_FAN_TOUCH
    if (supervised && !control.running)
        supervised = heat.mayStart(observed,s.rx_generation,s.peak_dC,nowNs()) &&
            observed == __atomic_load_n(&observation,__ATOMIC_ACQUIRE);
#endif
    if (__atomic_load_n(&device.expired,__ATOMIC_ACQUIRE)) {
        policy.fail();
        if (control.running) stopped("expired",s.peak_dC);
        return;
    }
    if (!policy.poll(now,s.peak_dC,mv,supervised)) {
        if (control.running) stopped(supervised && mv>3600 ? "cool" : "guard", s.peak_dC);
        return;
    }
    device.seen = stamp * 1000000;
    if (!control.running) {
        if (!bindHardware()) {
            policy.fail();
            IOLog("NX769J FAN auto map failed\n");
            return;
        }
        // A scheduler delay or replacement sample during mapping cannot
        // turn an expired request into a new supply enable.
        const uint64_t startNs = nowNs();
        if (!recentPower(stamp*1000000,startNs) ||
#ifdef NX769J_FAN_TOUCH
            !heat.mayStart(observed,s.rx_generation,s.peak_dC,startNs) ||
#endif
            observed != __atomic_load_n(&observation,__ATOMIC_ACQUIRE)) {
            policy.running = false;
            policy.hot = 0;
            return;
        }
        device.generation = s.rx_generation;
        control.reset();
        checks = 0;
#ifdef NX769J_FAN_TOUCH
        __atomic_store_n(&qualifying,1u,__ATOMIC_RELEASE);
#endif
        if (!control.start(3)) {
            policy.fail();
#ifdef NX769J_FAN_TOUCH
            __atomic_store_n(&qualifying,0u,__ATOMIC_RELEASE);
#endif
            if (control.attempted && !control.restored) IOLog("NX769J FAN auto refused stage=%u failure=%x\n",
                unsigned(control.step), device.failedRegister);
            stopped("start", s.peak_dC);
            return;
        }
        __atomic_store_n(&activeLevel,3u,__ATOMIC_RELEASE);
        IOLog("NX769J FAN auto on peak_dC=%d mv=%u level=3\n",s.peak_dC,mv);
    } else {
        if (!device.refresh()) {
            policy.fail();
            stopped("expired",s.peak_dC);
            return;
        }
        if (++checks % 2) return;
        if (!control.inspect()) {
            policy.fail();
            stopped("tach",s.peak_dC);
            return;
        }
    }
    const auto &t = control.edges;
    __atomic_store_n(&tachRpm,t.rpm(),__ATOMIC_RELEASE);
#ifdef NX769J_FAN_TOUCH
    __atomic_store_n(&qualifying,0u,__ATOMIC_RELEASE);
#endif
    IOLog("NX769J FAN auto hall fall=%u rise=%u elapsed_us=%llu gap_us=%u rpm_est=%u breaks=%u skipped_us=%llu periods=%u covered_us=%llu collisions=%u\n",
        t.falling,t.rising,(unsigned long long)(t.last-t.start),t.gap,t.rpm(),
        t.breaks,(unsigned long long)t.skipped,t.periods,(unsigned long long)t.covered,collisions);
}

static bool claimCooling(uint64_t deadline)
{
    if (controller || nowNs()/1000000 >= deadline || __atomic_load_n(&halted,__ATOMIC_ACQUIRE)) return false;
    controller = thread_call_allocate_with_options(regulate,nullptr,THREAD_CALL_PRIORITY_KERNEL,
                                                   THREAD_CALL_OPTIONS_ONCE);
    if (!controller) return false;
    __atomic_store_n(&admitted,1u,__ATOMIC_RELEASE);
    IOLog("NX769J FAN auto policy=450/420 level=3 deadline_ms=8500\n");
    return true;
}

static bool releaseCooling(uint64_t deadline)
{
    __atomic_store_n(&admitted,0u,__ATOMIC_RELEASE);
    emergencyStop();
    if (controller) thread_call_cancel_wait(controller);
    if (control.running) stopped("shutdown",0);
    // Keep the work object allocated. A concurrent producer may have
    // observed the previous admission flag. Its callback exits immediately.
    return !device.active && !control.running && (!control.attempted || control.restored) &&
        !__atomic_load_n(&device.expired,__ATOMIC_ACQUIRE) && nowNs()/1000000 < deadline;
}

static void offer(uint64_t sampledNs, unsigned mv, const nx769j_scpq::Snapshot *power,
                  uint32_t generation = 0, uint64_t deadlineNs = 0, bool tail = false)
{
    if (!__atomic_load_n(&admitted,__ATOMIC_ACQUIRE) ||
        __atomic_load_n(&halted,__ATOMIC_ACQUIRE)) return;
    if (!power || !power->usbValid() || power->usbSuspended() || power->batteryMissing() ||
        power->plugged()!=1 || power->usbinPlugged()!=1 || power->usbinCollapse() ||
        power->usbinOvervoltage() || power->usbinUndervoltage()) mv=0;
    // Retain the acquisition time through logging and work-loop delays.
    // Supplemental reads keep their tighter 100 ms limit.
    const auto now = nowNs();
    const uint64_t stamp = sampledNs/1000000;
    const bool fresh = stamp && stamp <= (UINT64_MAX >> 16) && recentPower(sampledNs,now) &&
        (!deadlineNs || (now < deadlineNs && now-sampledNs <= 100000000ULL));
    const uint64_t sample = fresh && mv > 3600 && mv <= 4650 ? (stamp << 16) | mv : 0;
#ifdef NX769J_FAN_TOUCH
    heat.measured(sample,generation,deadlineNs,tail);
#endif
    __atomic_store_n(&observation,sample,__ATOMIC_RELEASE);
    thread_call_enter(controller);
}

// Periodic admission also drives the one late cooling retry. A probe
// that succeeds during this callback must wait for its next observation.
static void periodic(unsigned n, uint64_t sampledNs, unsigned mv, const nx769j_scpq::Snapshot *power)
{
    static uint64_t previous;
    const bool ordered = sampledNs > previous && recentPower(sampledNs,nowNs());
    if (ordered) previous = sampledNs;
    const bool stable = ordered && power && nx_cooling::stableUsb(mv,*power);
    offer(sampledNs,stable ? mv : 0,stable ? power : nullptr);
    nx769j_cooling_sample(n,stable && recentPower(sampledNs,nowNs()));
}
