// SPDX-License-Identifier: BSD-2-Clause-Patent
// Registered before IOKitInitializeTime. Later PMIC samples reuse the key lock.
static uint64_t clockOffset;
static unsigned clockProbed;
static int fRtcApid = -1;
static struct nx_boot_clock fClock;

static uint64_t clockTicks()
{
    uint64_t ticks;
    __asm__ volatile("isb\n\tmrs %0, cntpct_el0" : "=r"(ticks) :: "memory");
    return ticks;
}

static uint32_t clockHz()
{
    uint64_t hz;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(hz));
    return static_cast<uint32_t>(hz);
}

static nx769j_rtc::Result rtcRead(uint32_t &raw)
{
    return nx769j_rtc::sample(__atomic_load_n(&fRtcApid, __ATOMIC_ACQUIRE),
        [](int id, unsigned reg, auto *value) {
        return readObserver(id, reg, value) == READ_OK;
    }, raw);
}

static void clockLearn(uint64_t seconds)
{
    const uint32_t hz = clockHz();
    if (!hz || seconds < 1704067200ULL || seconds >= 4102444800ULL) return;
    const uint64_t elapsed = clockTicks() / hz;
    if (seconds > elapsed)
        __atomic_store_n(&clockOffset, seconds - elapsed, __ATOMIC_RELEASE);
}

static int clockRead(uint64_t *seconds)
{
    const uint32_t hz = clockHz();
    if (!seconds || !hz) return -1;
    const uint64_t offset = __atomic_load_n(&clockOffset, __ATOMIC_ACQUIRE);
    if (offset) {
        *seconds = offset + clockTicks() / hz;
        return 0;
    }
    if (__atomic_exchange_n(&clockProbed, 1u, __ATOMIC_ACQ_REL)) return -1;
    DTEntry node = nullptr;
    const void *data = nullptr;
    unsigned bytes = 0;
    if (SecureDTLookupEntry(nullptr, "/chosen", &node) != kSuccess ||
        SecureDTGetProperty(node, "nx769j-clock", &data, &bytes) != kSuccess ||
        bytes != sizeof(fClock) || !data) return -1;
    __builtin_memcpy(&fClock, data, sizeof(fClock));
    if (fClock.version != 1) return -1;

    unsigned pmic = 0;
    PE_parse_boot_argn("nx769j-pmic-ro", &pmic, sizeof(pmic));
    if (pmic == 1 && mapObserver())
        __atomic_store_n(&fRtcApid, findApid(nx769j_rtc::ppid), __ATOMIC_RELEASE);
    uint32_t raw = 0;
    const auto status = rtcRead(raw);
    const auto now = nx769j_rtc::choose(fClock, status, raw, clockTicks(), hz);
    printf("NX769J CLOCK apid=%d status=%u raw=%u efi=%u zone=%d source=%s utc=%llu\n",
        __atomic_load_n(&fRtcApid, __ATOMIC_ACQUIRE), unsigned(status), raw, unsigned(fClock.status), int(fClock.zone),
        now.source, (unsigned long long)now.seconds);
    if (!now.calibrated)
        printf("NX769J CLOCK uncalibrated=1 saved_raw=%u live_raw=%u status=%u\n",
            unsigned(fClock.rtc_at_sample), raw, unsigned(status));
    if (!now.seconds) return -1;
    clockLearn(now.seconds);
    *seconds = now.seconds;
    return 0;
}

struct ClockRegistration {
    ClockRegistration() { armdt_platform_clock_register(clockRead, clockLearn); }
} fClockRegistration;

static void reportRtc(unsigned index)
{
    int id = __atomic_load_n(&fRtcApid, __ATOMIC_ACQUIRE);
    if (id < 0 || (index > 3 && index % 12)) return;
    uint32_t raw = 0;
    const auto status = rtcRead(raw);
    clock_sec_t seconds = 0;
    clock_usec_t micros = 0;
    clock_get_calendar_microtime(&seconds, &micros);
    printf("NX769J RTC n=%u apid=%d status=%u raw=%u ticks=%llu hz=%u\n",
        index, id, unsigned(status), raw, (unsigned long long)clockTicks(), clockHz());
    printf("NX769J WALL n=%u seconds=%llu usec=%u\n", index,
        (unsigned long long)seconds, (unsigned)micros);
    if (status == nx769j_rtc::Bus || status == nx769j_rtc::Disabled)
        __atomic_store_n(&fRtcApid, -1, __ATOMIC_RELEASE);
}

#ifdef NX769J_KEY_HID
// Same read-only seconds ABI as the NX789J time service. Read the hardware
// for each request. Returning the last successful code would hide a reset.
static int rtcSeconds(struct sysctl_oid *, void *, int, struct sysctl_req *req)
{
    uint32_t raw = 0;
    if (rtcRead(raw) != nx769j_rtc::Valid) return ENXIO;
    uint64_t result = raw;
    return SYSCTL_OUT(req, &result, sizeof(result));
}
SYSCTL_PROC(_hw, OID_AUTO, nx769j_rtc_sec, CTLTYPE_QUAD | CTLFLAG_RD | CTLFLAG_LOCKED,
    0, 0, rtcSeconds, "Q", "NX769J PMK8550 counter in seconds");
#endif
