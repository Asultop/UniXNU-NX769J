// SPDX-License-Identifier: BSD-2-Clause-Patent
//
// NX769J side keys. The three side keys are behind the SPMI PMIC
// arbiter, not on a GPIO the kernel drives directly:
//
//   power       PON peripheral 0x13, INT_RT_STS at 0x10, GEN3 KPDPWR_N bit 7
//   volume down same register, GEN3 RESIN_N bit 6
//   volume up   PM8550 slave 1 GPIO6 (peripheral 0x88 + 5), RT_STS at 0x10 bit 0
//
// The bit positions and peripherals are the ones the board's own UEFI key
// driver reads (firmware/Platforms/ZTE/nx769jPkg/Drivers/Nx769jKeysDxe/
// ShengSpmiKeys.h), which is the only code in this repository that has run the
// keys on the handset. The arbiter windows come from sm8650.dtsi: core
// 0x0c400000, obsrvr 0x0c440000, version 7 layout with the APID table at
// core + 0x2000 and 0x20-byte observer channels of the executing environment.
//
//   nx769j-keys=1  poll every 25 ms with a shorter confirmation interval
//   nx769j-hid=1   forward 24A446 RAM boot edges to the original HID stack
//   nx769j-keys=0  nothing, and that is the default
//
// The sampler runs on its own kernel thread rather than a thread call: the HID
// button service takes an IOLock and runs a command gate, both of which may
// sleep, and the console worker is polled by another thread, so a sampler that
// can block must be able to be scheduled out. A failed read backs off for a
// second, as the UEFI driver does, releases anything held down, and parks the
// sampler after sixteen consecutive faults instead of hammering a wedged bus.
//
// On 20F66 edges are forwarded to the HID button service in package/hid/SweetHID.cpp:
// key 0 power, 1 volume up, 2 volume down.
#include <IOKit/IOLib.h>
#include <kern/thread.h>
#include <mach/mach_time.h>
#include <pexpert/pexpert.h>
#include <stddef.h>
#include <stdint.h>
#include "SideKeyDebounce.h"
#ifdef NX769J_KEY_HID
#include "GameSlider.h"
#include <sys/sysctl.h>
static unsigned nxSliderEvent;
SYSCTL_UINT(_hw, OID_AUTO, nx769j_slider_event, CTLFLAG_RD | CTLFLAG_LOCKED,
    &nxSliderEvent, 0, "NX769J game switch position and sequence");
#endif
#ifdef NX769J_KEY_MONITOR
#include "PonHistory.h"
#include "Qbg.h"
#include "Scpq.h"
#include "../cpu/Bcl.h"
#include "../cpu/FanLpg.h"
#endif

#ifndef NX769J_KEY_MONITOR
extern "C" int sweet_hid_buttons_ready(void);
extern "C" int sweet_hid_key_ex(int key, int down);
extern "C" int sweet_hid_key_at(int key, int down, uint64_t timestamp);
extern "C" void sweet_hid_button_stats(uint32_t *delivered, uint32_t *refused);
#endif

extern "C" {
vm_offset_t ml_io_map(vm_offset_t phys_addr, vm_size_t size);
}

extern "C" void nx769j_keys_report(void);
#ifdef NX769J_KEY_HID
extern "C" void nx769j_hid_start(void);
extern "C" int nx769j_hid_keys(uint32_t down);
extern "C" void nx769j_hid_flush_keys(void);
extern "C" void nx769j_hid_status(void);
#endif

namespace {

constexpr uint64_t kSpmiCore = 0x0c400000;   /* version, features and the APID table */
constexpr uint64_t kSpmiObsrvr = 0x0c440000; /* observer channels of this execution environment */
constexpr uint32_t kApidMapOffset = 0x2000;
constexpr uint32_t kFeaturesOffset = 0x04;
constexpr uint32_t kApidMask = 0x7ff;
constexpr uint32_t kObsChannelStride = 0x20;
constexpr uint32_t kRegCmd = 0x00;
constexpr uint32_t kRegStatus = 0x08;
constexpr uint32_t kRegRdata = 0x18;
constexpr uint32_t kOpExtReadLong = 1u << 27;
constexpr uint32_t kStatusDone = 1u << 0;
constexpr uint32_t kStatusErrors = 0x0e;

/* One command is a handful of arbiter reads. The UEFI driver bounds this in
 * microseconds; a count that big would spin for tens of milliseconds. */
constexpr uint32_t kPolls = 2000;

constexpr uint32_t kPpidPon = 0x0013;   /* SID 0, PON */
constexpr uint32_t kPpidGpio6 = 0x018d; /* SID 1, PM8550 GPIO6 */
constexpr uint32_t kRegRtSts = 0x10;
constexpr uint32_t kPonKpdpwr = 1u << 7;
constexpr uint32_t kPonResin = 1u << 6;

constexpr uint32_t kTickMs = nx769j_keys::kIdleMs;
constexpr uint32_t kRetryMs = 1000;    /* backoff after a failed sample, as the UEFI driver does */
constexpr uint32_t kFaultBudget = 16;  /* consecutive faults before parking the sampler */
constexpr uint32_t kStuckSamples = 3;  /* failed samples before a held key is released */
constexpr uint32_t kReportMs = 5000;   /* state line cadence */

constexpr int kKeyPower = 0;
constexpr int kKeyVolumeUp = 1;
constexpr int kKeyVolumeDown = 2;
constexpr const char *kKeyNames[] = { "power", "volume up", "volume down" };
constexpr unsigned kKeyCount = sizeof(kKeyNames) / sizeof(kKeyNames[0]);
nx769j_keys::SideKeyDebounce fKeys[kKeyCount];

IOLock *fBusLock;
volatile uint32_t *fCore;
volatile uint32_t *fObs;
bool fRunning;
int fMode;
int fPonApid = -1;
int fGpioApid = -1;
uint32_t fPolls;
uint32_t fEvents;
uint32_t fFaults;
uint32_t fStreak;
uint32_t fGpioStreak;
uint32_t fGpioRetry;
uint32_t fDownMask;
uint32_t fWorstTickMs;
uint8_t fPonState;
uint8_t fGpioState;
bool fParked;
bool fBaselined;

static inline uint32_t
readReg(volatile uint32_t *base, uint32_t offset)
{
	return base[offset / 4];
}

/* APID of one PPID (slave << 8 | peripheral) in the arbiter's table. */
int
findApid(uint32_t ppid)
{
	if (!fCore) return -1;
	uint32_t version = readReg(fCore, 0);
	uint32_t apids = readReg(fCore, kFeaturesOffset) & kApidMask;
	if (version < 0x70000000u || version >= 0x80000000u || !apids || apids > 1024) {
		IOLog("NX769J KEYS unexpected arbiter %08x apids %u\n", version, apids);
		return -1;
	}
	for (uint32_t apid = 0; apid < apids; apid++) {
		uint32_t map = readReg(fCore, kApidMapOffset + 4 * apid);
		if (map && ((map >> 8) & 0xfff) == ppid) {
			return (int)apid;
		}
	}
	return -1;
}

enum readStatus { READ_OK, READ_TIMEOUT, READ_ERROR };

// The observer command encodes length minus one in the low bits. See
// UniXNU-sheng BoardClock.h and BootResetCore.h. Never write a PMIC register.
template<class Word> readStatus
readObserver(int apid, uint32_t reg, Word *value)
{
	static_assert(sizeof(Word) == 1 || sizeof(Word) == 2, "SPMI read size");
	if (apid < 0 || apid >= 1024 || reg > 0x100 - sizeof(Word) || !value || !fObs || !fBusLock) {
		return READ_ERROR;
	}
	volatile uint32_t *channel = fObs + (uint32_t)apid * (kObsChannelStride / 4);
	// Boot sweeps, CDC and the sampler share the observer. Hold the lock only for one transaction.
	readStatus result = READ_TIMEOUT;
	IOLockLock(fBusLock);
	channel[kRegCmd / 4] = kOpExtReadLong | (reg << 4) | uint32_t(sizeof(Word) - 1);
	for (uint32_t poll = 0; poll < kPolls; poll++) {
		const uint32_t status = channel[kRegStatus / 4];
		if (!(status & kStatusDone)) continue;
		if (status & kStatusErrors) {
			result = READ_ERROR;
		} else {
			*value = static_cast<Word>(channel[kRegRdata / 4]);
			result = READ_OK;
		}
		break;
	}
	IOLockUnlock(fBusLock);
	return result;
}

readStatus
read8(int apid, uint32_t reg, uint8_t *value)
{
	return readObserver(apid, reg, value);
}

#ifdef NX769J_KEY_MONITOR
int fQbgApid = -1;
unsigned fPowerSamples;
int fScpqApid[nx769j_scpq::Count];
bool fScpqEnabled;

// One snapshot before starting the key worker. All accesses use the AP
// observer. Do not request a tachometer reading or reconfigure the fan.
void
reportFan()
{
	namespace lpg = nx769j_fan::lpg;
	const int apid = findApid(lpg::Ppid);
	lpg::Snapshot s{};
	lpg::Raw raw{};
	const auto status = lpg::sample([apid](unsigned offset, uint8_t &v) {
		return apid >= 0 && read8(apid, offset, &v) == READ_OK;
	}, s, &raw);
	if (status == lpg::Result::Invalid) {
		const auto &r = raw.regs;
		IOLog("NX769J FAN unavailable apid=%d status=%u subtype=%x size_clk=%02x freq=%02x high=%02x low=%02x ctrl=%02x\n",
		    apid, unsigned(status), raw.subtype, unsigned(r.sizeClock), unsigned(r.frequency),
		    unsigned(r.high), unsigned(r.low), unsigned(r.control));
		return;
	}
	if (status != lpg::Result::Ok) {
		IOLog("NX769J FAN unavailable apid=%d status=%u\n", apid, unsigned(status));
		return;
	}
	const auto &c = s.config;
	const auto &r = s.regs;
	IOLog("NX769J FAN lpg apid=%d subtype=%x bits=%u hz=%u div=%u exp=%u count=%u ctrl=%02x direct=%u enabled=%u\n",
	    apid, c.subtype, c.bits, c.hz, c.divider, c.exponent, s.count, unsigned(r.control),
	    unsigned((r.control & 6) == 4), unsigned(r.control >> 7));
}

bool
readScpq(nx769j_scpq::Field field, uint16_t &value)
{
	if (field >= nx769j_scpq::Count || fScpqApid[field] < 0) return false;
	const auto &reg = nx769j_scpq::Registers[field];
	if (reg.bytes == 2) return readObserver(fScpqApid[field], reg.offset, &value) == READ_OK;
	uint8_t byte;
	if (reg.bytes != 1 || read8(fScpqApid[field], reg.offset, &byte) != READ_OK) return false;
	value = byte;
	return true;
}

// Cover late GOP startup with up to 40 samples. Neither reader controls
// charging, BCL or key delivery. A transport error parks the affected reader.
void
reportPower()
{
	namespace sc = nx769j_scpq;
	namespace bg = nx769j_qbg;
	if ((fQbgApid < 0 && !fScpqEnabled) || fPowerSamples >= 40 || fStreak || fParked) return;
	const unsigned n = ++fPowerSamples;
	bg::Sample value = {};
	bg::Status result = bg::Transport;
	auto gauge = [&]() {
		if (fQbgApid < 0) return;
		result = bg::sample([](unsigned reg, uint16_t &out) {
			return bg::allowed(reg) && readObserver(fQbgApid, reg, &out) == READ_OK;
		}, [](uint8_t &mode) {
			return read8(fQbgApid, bg::Mode, &mode) == READ_OK;
		}, value);
	};
	if (fScpqEnabled) {
		sc::Snapshot power;
		const auto status = sc::sample(readScpq, gauge, power);
		if (status == sc::Ok) {
			IOLog("NX769J SCPQ n=%u usb=%u dc=%u path=%s state=%s check=%u sel=%d raw=%02x,%02x,%02x,%04x"
			    " plug=%d sts4=%d wcfg=%d cmd_en=%d s0f_b0=%d us=%u bt=%d ft=%d icl=%d ra=%d ts=%d\n",
			    n, unsigned(power.usbValid()), unsigned(power.dcValid()), power.source(), power.phase(),
			    unsigned(power.recheck()), power.selector, unsigned(power.usb), unsigned(power.dc),
			    unsigned(power.path), unsigned(power.state), power.plugged(),
			    power.reason, power.watchdog, power.commandEnabled(), power.status0fBit0(),
			    unsigned(power.usbSuspended()), power.batteryTempCode(), power.fastTimerConfig(),
			    power.inputCurrentLimited(), power.regulationActive(), power.tempRange());
			// The numbered CDC row can already fill its 160-byte suffix. Pair by n in the raw log.
			IOLog("NX769J SCPQ input n=%u icl_max_ma=%d icl_final_ma=%d batif_rt=%d missing=%d\n",
			    n, power.iclMaxMa(), power.iclFinalMa(), power.batifRt, power.batteryMissing());
			IOLog("NX769J SCPQ usbin n=%u rt=%d plug=%d collapse=%d uv=%d ov=%d\n",
			    n, power.usbinRt, power.usbinPlugged(), power.usbinCollapse(),
			    power.usbinUndervoltage(), power.usbinOvervoltage());
		} else {
			IOLog("NX769J SCPQ n=%u unavailable status=%u\n", n, unsigned(status));
			if (status != sc::Changed) fScpqEnabled = false;
		}
	} else {
		gauge();
	}
	if (fQbgApid < 0) return;
	if (result != bg::Ok) {
		IOLog("NX769J QBG unavailable apid=%d status=%u\n", fQbgApid, unsigned(result));
		fQbgApid = -1;
		return;
	}
	IOLog("NX769J QBG n=%u apid=%d ocv=%04x,%04x pon_mv=%d,%d ibat_raw=%04x ibat2=%04x present2=%u mode=%02x\n",
	    n, fQbgApid, unsigned(value.ocv[0]), unsigned(value.ocv[1]),
	    bg::millivolts(value.ocv[0]), bg::millivolts(value.ocv[1]), unsigned(value.ibat),
	    unsigned(value.ibat2), unsigned(value.secondPresent()), unsigned(value.mode));
}
#endif

void
reportEdge(unsigned key, bool down, bool recovery)
{
	const uint32_t bit = 1u << key;
	if (down) {
		__atomic_fetch_or(&fDownMask, bit, __ATOMIC_RELAXED);
	} else {
		__atomic_fetch_and(&fDownMask, ~bit, __ATOMIC_RELAXED);
	}
	const uint64_t stamp = mach_absolute_time();
#ifndef NX769J_KEY_MONITOR
	const int callback = sweet_hid_key_at(key, down, stamp);
#elif defined(NX769J_KEY_HID)
	const int callback = nx769j_hid_keys(__atomic_load_n(&fDownMask, __ATOMIC_RELAXED));
#else
	const int callback = 0;
#endif
	fEvents++;
	IOLog("NX769J KEYS %s%s %s ts %llu callback %s\n", recovery ? "recovery " : "", kKeyNames[key],
	    down ? "down" : "up", (unsigned long long)stamp, callback ? "yes" : "no");
}

void
edge(int key, bool down)
{
	const auto changed = fKeys[key].sample(down);
	if (changed != nx769j_keys::Edge::None) reportEdge(key, down, false);
}

void
sample(void)
{
	uint8_t pon = 0;
	uint8_t gpio = 0;
	if (fGpioApid < 0) {
		if (!fGpioRetry) {
			fGpioApid = findApid(kPpidGpio6);
			if (fGpioApid < 0) fGpioRetry = kRetryMs;
		}
	}
	bool haveGpio = fGpioApid >= 0;
	readStatus ponStatus = read8(fPonApid, kRegRtSts, &pon);
	readStatus gpioStatus = haveGpio ? read8(fGpioApid, kRegRtSts, &gpio) : READ_OK;
	bool okPon = ponStatus == READ_OK;
	bool okGpio = !haveGpio || gpioStatus == READ_OK;

	if (!okPon || (haveGpio && !okGpio)) {
		fFaults++;
		if (fStreak == 0) {
			IOLog("NX769J KEYS fault pon %d/%d gpio %d/%d\n",
			    (int)ponStatus, (int)fPonApid, (int)gpioStatus, (int)fGpioApid);
		}
		if (!okPon) {
			for (auto &key : fKeys) key.invalidate();
			if (++fStreak == kStuckSamples) {
				for (unsigned key = 0; key < kKeyCount; key++) {
					if (fKeys[key].disarm() == nx769j_keys::Edge::Up) reportEdge(key, false, true);
				}
			}
		}
		if (haveGpio && !okGpio) {
			fKeys[kKeyVolumeUp].invalidate();
			if (++fGpioStreak == kStuckSamples &&
			    fKeys[kKeyVolumeUp].disarm() == nx769j_keys::Edge::Up)
				reportEdge(kKeyVolumeUp, false, true);
			fGpioApid = -1;
			fGpioRetry = kRetryMs;
		}
		if (fStreak >= kFaultBudget && !fParked) {
			fParked = true;
			IOLog("NX769J KEYS parked after %u faults\n", fFaults);
		}
		if (!okPon) return;
	}
	if (fStreak) {
		IOLog("NX769J KEYS recovered after %u faults\n", fStreak);
		fStreak = 0;
	}
	fPonState = pon;
	if (haveGpio) {
		fGpioState = gpio;
		fGpioStreak = 0;
	}
	/* Log the raw boot state before debouncing. Each key arms independently. */
	if (!fBaselined) {
		fBaselined = true;
		IOLog("NX769J KEYS baseline pon %02x gpio %02x -> power %d volume-down %d volume-up %d\n",
		    pon, gpio, (pon & kPonKpdpwr) != 0, (pon & kPonResin) != 0,
		haveGpio ? (gpio & 1) == 0 : -1);
	}
	/* PON bits set mean pressed; the PM8550 GPIO is active low. */
	edge(kKeyPower, (pon & kPonKpdpwr) != 0);
	edge(kKeyVolumeDown, (pon & kPonResin) != 0);
	if (haveGpio) {
		edge(kKeyVolumeUp, (gpio & 1) == 0);
	}
}

/* Defined below the sampler; the self test asks for its boot argument here. */
int bootArg(const char *name);

#ifdef NX769J_KEY_HID
using nx769j_keys::GameSlider;
static GameSlider slider{};
static volatile uint32_t *sliderA, *sliderB;

void pollSlider()
{
	if (!sliderA || !sliderB) return;
	const uint32_t ca = sliderA[0], cb = sliderB[0];
	if (!GameSlider::input(ca) || !GameSlider::input(cb)) {
		IOLog("NX769J SLIDER disabled cfg=%x/%x\n", ca, cb);
		sliderA = sliderB = nullptr;
		return;
	}
	const unsigned a = sliderA[1] & 1u, b = sliderB[1] & 1u;
	static unsigned last = ~0u, reports;
	if (last != (a | b << 1) && reports < 24) {
		last = a | b << 1;
		++reports;
		IOLog("NX769J SLIDER gpio65=%u gpio182=%u cfg=%x/%x\n", a, b, ca, cb);
	}
	uint64_t ns;
	absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
	if (slider.observe(a, b, ns) != GameSlider::Change::None) {
		__atomic_store_n(&nxSliderEvent, slider.event(), __ATOMIC_RELEASE);
		IOLog("NX769J SLIDER stable=%u seq=%u\n", slider.stable, slider.sequence);
	}
}
#endif

void
loop(void *, wait_result_t)
{
#ifdef NX769J_KEY_HID
	// Do not hold the PMIC lock or delay display registration while matching.
	nx769j_hid_start();
	sliderA = reinterpret_cast<volatile uint32_t *>(ml_io_map(GameSlider::pinBase(GameSlider::primary), 8));
	sliderB = reinterpret_cast<volatile uint32_t *>(ml_io_map(GameSlider::pinBase(GameSlider::secondary), 8));
	if (!sliderA || !sliderB) IOLog("NX769J SLIDER mapping unavailable\n");
#endif
	uint64_t last = mach_absolute_time();
	uint32_t reported = 0;
#ifndef NX769J_KEY_MONITOR
	// The user client opens well after the service registers. Allow one more tick for its queue.
	bool pending = bootArg("nx769j-keyinject") >= 2;
	bool ready = false;
	bool syntheticDown = false;
	int syntheticCallback = 0;
#endif
	while (fRunning) {
#ifndef NX769J_KEY_MONITOR
		if (syntheticDown) {
			int up = sweet_hid_key_ex(kKeyVolumeUp, 0);
			IOLog("NX769J KEYS selftest volume up down %s up %s\n",
			    syntheticCallback ? "delivered" : "refused", up ? "delivered" : "refused");
			syntheticDown = false;
		}
#endif
		if (!fParked) {
			sample();
			fPolls++;
#ifndef NX769J_KEY_MONITOR
			if (pending && ready && !fStreak && fKeys[kKeyPower].idle() &&
			    fKeys[kKeyVolumeDown].idle() && fKeys[kKeyVolumeUp].idle() && sweet_hid_buttons_ready()) {
				syntheticCallback = sweet_hid_key_ex(kKeyVolumeUp, 1);
				syntheticDown = true;
				pending = false;
			}
			ready = pending && sweet_hid_buttons_ready();
#endif
		}
#ifdef NX769J_KEY_HID
		pollSlider();
		nx769j_hid_flush_keys();
#endif
		uint32_t period = fStreak ? kRetryMs :
		    nx769j_keys::pollMs(fKeys[kKeyPower], fKeys[kKeyVolumeDown], fKeys[kKeyVolumeUp]);
		IOSleep(period);
		fGpioRetry = fGpioRetry > period ? fGpioRetry - period : 0;
		uint64_t now = mach_absolute_time();
		uint64_t nanoseconds = 0;
		absolutetime_to_nanoseconds(now - last, &nanoseconds);
		last = now;
		uint32_t took = (uint32_t)(nanoseconds / 1000000ull);
		if (took > fWorstTickMs) {
			fWorstTickMs = took;
		}
		reported += period;
		if (reported >= kReportMs) {
			reported = 0;
#ifndef NX769J_KEY_MONITOR
			uint32_t delivered = 0, refused = 0;
			sweet_hid_button_stats(&delivered, &refused);
			IOLog("NX769J KEYS pon %02x gpio %02x events %u faults %u worst %u ms"
			    " delivered %u refused %u%s\n",
			    fPonState, fGpioState, fEvents, fFaults, fWorstTickMs, delivered, refused,
			    fParked ? " parked" : "");
#else
			nx769j_keys_report();
			reportPower();
#ifdef NX769J_KEY_HID
			nx769j_hid_status();
#endif
#endif
		}
	}
}

int
bootArg(const char *name)
{
	int value = 0;
	PE_parse_boot_argn(name, &value, sizeof(value));
	return value;
}

#ifdef NX769J_KEY_MONITOR
// The SMP worker can start before display/HID. Publish both routes only after
// the shared observer mappings and lock are live. Neither route is required for keys.
int fBclApid[2];
bool fBclReady;

// One bounded observer read before starting HID. Never acknowledge, clear or
// write the PMIC log. An unavailable history must not disable the keys.
void
reportPonHistory()
{
	if (bootArg("nx769j-pon-log") != 1) return;
	const int apid[] = { findApid(0x74), findApid(0x75) };
	nx769j_pon::History h = {};
	const auto status = nx769j_pon::snapshot([&](unsigned bank, unsigned reg, uint8_t *out) {
		return read8(apid[bank], reg, out) == READ_OK;
	}, h);
	if (status != nx769j_pon::Ok) {
		IOLog("NX769J PON unavailable status=%u\n", (unsigned)status);
		return;
	}
	IOLog("NX769J PON history banks=%u end=%u entries=%u\n", h.banks, h.end, h.count);
	for (unsigned i = 0; i < h.count; ++i) {
		const uint32_t word = h.entries[i];
		if (!word) continue;
		IOLog("NX769J PON i=%u state=%u event=%02x data=%04x\n",
		    i, word >> 24, (word >> 16) & 0xff, word & 0xffff);
	}
}
#endif

}  /* namespace */

#ifdef NX769J_KEY_MONITOR
// Preserve the transaction status. The stock driver substitutes a cached
// value on a successful zero. XNU leaves that observation unavailable.
extern "C" nx769j_bcl::Current nx769j_bcl_current(uint8_t *value);
extern "C" nx769j_bcl::Current
nx769j_bcl_current(uint8_t *value)
{
	using Current = nx769j_bcl::Current;
	if (!value || !__atomic_load_n(&fBclReady, __ATOMIC_ACQUIRE) || fBclApid[1] < 0) return Current::Skipped;
	const auto status = read8(fBclApid[1], 0x86, value);
	if (status == READ_TIMEOUT) return Current::Timeout;
	return status == READ_OK ? Current::Valid : Current::Error;
}

extern "C" bool
nx769j_bcl_read(unsigned sid, unsigned offset, uint8_t *value)
{
	if (!value || (sid != 1 && sid != 7) || !__atomic_load_n(&fBclReady, __ATOMIC_ACQUIRE)) return false;
	switch (offset) {
	case 0x01: case 0x0e: case 0x46: case 0x08: case 0x76:
		return read8(fBclApid[sid == 7], offset, value) == READ_OK;
	default:
		return false;
	}
}
#endif

extern "C" void
nx769j_keys_start(void)
{
	thread_t thread = THREAD_NULL;
	if (fRunning) {
		return;
	}
	fMode = bootArg("nx769j-keys");
	if (fMode == 0) {
		return;
	}
	if (!fBusLock) fBusLock = IOLockAlloc();
	if (!fBusLock) {
		IOLog("NX769J KEYS no observer lock\n");
		return;
	}
	fCore = reinterpret_cast<volatile uint32_t *>(ml_io_map(kSpmiCore, 0x10000));
	fObs = reinterpret_cast<volatile uint32_t *>(ml_io_map(kSpmiObsrvr, 0x80000));
	if (!fCore || !fObs) {
		IOLog("NX769J KEYS no arbiter mapping: core %d obs %d\n", fCore != nullptr, fObs != nullptr);
		return;
	}
	fPonApid = findApid(kPpidPon);
	fGpioApid = findApid(kPpidGpio6);
	if (fPonApid < 0) {
		IOLog("NX769J KEYS PON ppid %04x is not mapped\n", kPpidPon);
		return;
	}
	uint8_t pon = 0;
	readStatus status = read8(fPonApid, kRegRtSts, &pon);
	if (status != READ_OK) {
		IOLog("NX769J KEYS PON apid %d read %d\n", fPonApid, (int)status);
		return;
	}
	fPonState = pon;
	uint8_t gpio = 0;
	if (fGpioApid >= 0 && read8(fGpioApid, kRegRtSts, &gpio) == READ_OK) {
		fGpioState = gpio;
	} else {
		fGpioApid = -1;
	}
#ifdef NX769J_KEY_MONITOR
	const bool powerSurvey = bootArg("nx769j-power-ro") == 1 && bootArg("nx769j-kick") == 1 &&
	    bootArg("nx769j-epss") == 1 && bootArg("native-ufs-root") == 1;
	if (bootArg("nx769j-bcl") == 1 || powerSurvey) {
		fBclApid[0] = findApid(0x147);
		fBclApid[1] = findApid(0x747);
		__atomic_store_n(&fBclReady, true, __ATOMIC_RELEASE);
		IOLog("NX769J BCL routes sid1=%d sid7=%d\n", fBclApid[0], fBclApid[1]);
		if ((powerSurvey || bootArg("nx769j-qbg-ro") == 1) && bootArg("nx769j-cdc-wd") == 1 &&
		    bootArg("nx769j-cdc-early") == 1 && bootArg("nx769j-ufs-ro") == 1) {
			if (bootArg("nx769j-fan-ro") == 1) reportFan();
			fQbgApid = findApid(nx769j_qbg::Ppid);
			if (fQbgApid < 0) IOLog("NX769J QBG unavailable no route\n");
			if (powerSurvey || bootArg("nx769j-scpq-ro") == 1) {
				for (unsigned i = 0; i < nx769j_scpq::Count; ++i) {
					unsigned j = 0;
					while (j < i && nx769j_scpq::Registers[j].ppid != nx769j_scpq::Registers[i].ppid) ++j;
					fScpqApid[i] = j < i ? fScpqApid[j] : findApid(nx769j_scpq::Registers[i].ppid);
				}
				IOLog("NX769J SCPQ routes id=%d state=%d path=%d dc=%d usb=%d sel=%d batif=%d misc=%d\n",
				    fScpqApid[0], fScpqApid[1], fScpqApid[2], fScpqApid[3], fScpqApid[4], fScpqApid[5],
				    fScpqApid[nx769j_scpq::BatifIdentity], fScpqApid[nx769j_scpq::MiscIdentity]);
				fScpqEnabled = true;
			}
			reportPower();
		}
	}
	reportPonHistory();
#endif
	fRunning = true;
	if (kernel_thread_start(&loop, nullptr, &thread) != KERN_SUCCESS) {
		fRunning = false;
		IOLog("NX769J KEYS no sampler thread\n");
		return;
	}
	thread_deallocate(thread);
	IOLog("NX769J KEYS start mode %d pon apid %d rt %02x gpio apid %d rt %02x tick %u ms\n",
	    fMode, fPonApid, fPonState, fGpioApid, fGpioState, kTickMs);
}

#ifndef NX769J_KEY_MONITOR
/* Dump the arbiter's APID to PPID map. The table is what the firmware
 * configured before ExitBootServices, so it is the device's own answer to
 * "which PMIC peripheral is at which address" - the only in-repo way to find
 * the charger, fuel gauge and ADC PPIDs on this board. */
extern "C" void
nx769j_spmi_dump(void)
{
	/* One block at boot, so it rides the keys bring-up switch unless
	 * nx769j-spmi overrides it. */
	int mode = bootArg("nx769j-spmi");
	if (mode == 0 && bootArg("nx769j-keys")) {
		mode = 2;  /* the bring-up switch asks for identities too */
	}
	if (mode == 0) {
		return;
	}
	volatile uint32_t *core =
	    reinterpret_cast<volatile uint32_t *>(ml_io_map(kSpmiCore, 0x10000));
	if (!core) {
		IOLog("NX769J SPMI no arbiter mapping\n");
		return;
	}
	uint32_t version = readReg(core, 0);
	uint32_t apids = readReg(core, kFeaturesOffset) & kApidMask;
	IOLog("NX769J SPMI arbiter %08x apids %u\n", version, apids);
	if (apids > 1024) {
		return;
	}
	/* nx769j-spmi=1 prints the address map, 2 adds the type and revision of
	 * every peripheral, 3 repeats both from the heartbeat. */
	bool identity = mode >= 2;
	for (uint32_t apid = 0; apid < apids; apid++) {
		uint32_t map = readReg(core, kApidMapOffset + 4 * apid);
		if (!map) {
			continue;
		}
		if (!identity) {
			IOLog("NX769J SPMI api %u ppid %04x owner %u\n",
			    apid, (map >> 8) & 0xfff, map & 0x7);
			continue;
		}
		/* QPNP common registers: the peripheral type is a 32-bit field at
		 * 0x00 and the revision is the byte at 0x04. Reading them names the
		 * peripheral instead of guessing from its address. */
		uint32_t type = 0;
		uint8_t revision = 0;
		bool ok = true;
		for (uint32_t byte = 0; byte < 4 && ok; byte++) {
			uint8_t value = 0;
			ok = read8((int)apid, byte, &value) == READ_OK;
			type |= (uint32_t)value << (8 * byte);
		}
		if (ok) {
			ok = read8((int)apid, 4, &revision) == READ_OK;
		}
		IOLog("NX769J SPMI api %u ppid %04x owner %u type %08x rev %02x%s\n",
		    apid, (map >> 8) & 0xfff, map & 0x7, type, revision,
		    ok ? "" : " unreadable");
	}
	IOLog("NX769J SPMI end\n");
}

/* Runtime SPMI probe: "NX769J SPMI r <ppid> <reg> <count>" reads count bytes of
 * one peripheral and prints them a line at a time; "NX769J SPMI id <ppid>"
 * prints that peripheral's type and revision. Registres are given in hex
 * without a prefix so the request is one short line. */
static uint32_t
hexField(const char **cursor)
{
	const char *p = *cursor;
	while (*p == ' ') {
		p++;
	}
	uint32_t value = 0;
	unsigned digits = 0;
	for (;; p++) {
		char c = *p;
		uint32_t nibble;
		if (c >= '0' && c <= '9') {
			nibble = (uint32_t)(c - '0');
		} else if (c >= 'a' && c <= 'f') {
			nibble = (uint32_t)(c - 'a' + 10);
		} else if (c >= 'A' && c <= 'F') {
			nibble = (uint32_t)(c - 'A' + 10);
		} else {
			break;
		}
		value = (value << 4) | nibble;
		digits++;
	}
	*cursor = p;
	return digits ? value : 0xffffffffu;
}

/* One register window of one peripheral, sixteen bytes a line. Every console
 * request and the boot-time power probe go through this, so a captured console
 * always has the same shape. */
static void
dumpWindow(uint32_t ppid, uint32_t first, uint32_t count)
{
	static const char digits[] = "0123456789abcdef";
	int apid = findApid(ppid);
	if (apid < 0) {
		IOLog("NX769J SPMI ppid %04x is not mapped\n", ppid);
		return;
	}
	if (count > 256) {
		count = 256;
	}
	for (uint32_t row = 0; row < count; row += 16) {
		char text[3 * 16 + 1];
		unsigned used = 0;
		for (uint32_t i = row; i < row + 16 && i < count; i++) {
			uint8_t value = 0;
			readStatus status = read8(apid, first + i, &value);
			text[used++] = digits[(value >> 4) & 0xf];
			text[used++] = status == READ_OK ? digits[value & 0xf] : '?';
			if ((i - row) != 15 && (i + 1) != count) {
				text[used++] = ' ';
			}
		}
		text[used] = 0;
		IOLog("NX769J SPMI p %04x r %02x: %s\n", ppid, first + row, text);
	}
}

extern "C" void nx769j_spmi_sweep(uint32_t slave, uint32_t first, uint32_t count);

/* One register window of one peripheral into a caller buffer, so a decoder
 * elsewhere does not have to re-implement APID lookup or byte access. Returns
 * the bytes read; a short count means the window ended or the read failed. */
extern "C" uint32_t
nx769j_spmi_window(uint32_t ppid, uint32_t first, uint8_t *out, uint32_t count)
{
	int apid = findApid(ppid);
	if (apid < 0 || out == 0) {
		return 0;
	}
	uint32_t used = 0;
	for (; used < count; used++) {
		if (read8(apid, first + used, &out[used]) != READ_OK) {
			break;
		}
	}
	return used;
}
extern "C" void
nx769j_spmi_command(const char *line)
{
	const char *p = line;
	while (*p == ' ') {
		p++;
	}
	if (p[0] == 'r' && p[1] == ' ') {
		p += 2;
		uint32_t ppid = hexField(&p);
		uint32_t reg = hexField(&p);
		uint32_t count = hexField(&p);
		if (ppid == 0xffffffffu || reg == 0xffffffffu) {
			IOLog("NX769J SPMI usage: r <ppid> <reg> <count>\n");
			return;
		}
		if (count == 0xffffffffu || count == 0) {
			count = 16;
		}
		dumpWindow(ppid, reg, count);
		return;
	}
	if (p[0] == 'i' && p[1] == 'd' && p[2] == ' ') {
		p += 3;
		uint32_t ppid = hexField(&p);
		int apid = findApid(ppid);
		if (apid < 0) {
			IOLog("NX769J SPMI ppid %04x is not mapped\n", ppid);
			return;
		}
		uint32_t type = 0;
		uint8_t revision = 0;
		for (uint32_t byte = 0; byte < 4; byte++) {
			uint8_t value = 0;
			if (read8(apid, byte, &value) != READ_OK) {
				IOLog("NX769J SPMI ppid %04x unreadable\n", ppid);
				return;
			}
			type |= (uint32_t)value << (8 * byte);
		}
		(void)read8(apid, 4, &revision);
		IOLog("NX769J SPMI ppid %04x api %d type %08x rev %02x\n", ppid, apid, type, revision);
		return;
	}
	if (p[0] == 's' && p[1] == ' ') {
		p += 2;
		uint32_t slave = hexField(&p);
		uint32_t count = hexField(&p);
		if (slave == 0xffffffffu) {
			IOLog("NX769J SPMI usage: s <slave> <count>\n");
			return;
		}
		if (count == 0xffffffffu || count == 0) {
			count = 32;
		}
		nx769j_spmi_sweep(slave, 0, count);
		return;
	}
	IOLog("NX769J SPMI usage: r <ppid> <reg> <count> | id <ppid> | s <slave> <count>\n");
}

/* Injected edges for the console: the PMIC read path and the HID delivery path
 * can then be checked separately, which is the difference between a key that
 * was never pressed and a press that never reached SpringBoard. */
extern "C" void
nx769j_keys_inject(int key, int down)
{
	if (key < 0 || key > 3) {
		return;
	}
	int delivered = sweet_hid_key_ex(key, down ? 1 : 0);
	IOLog("NX769J KEYS inject %d %s %s\n", key, down ? "down" : "up",
	    delivered ? "delivered" : "refused");
}

/* Every mapped peripheral of one slave, in address order. The board carries
 * twelve PMICs, and the charger and fuel gauge are firmware owned on this
 * design, so the register signature of a block is what identifies it: a sweep
 * of the two power PMICs is the only way to name them without the vendor tree. */
extern "C" void
nx769j_spmi_sweep(uint32_t slave, uint32_t first, uint32_t count)
{
	unsigned mapped = 0;
	for (uint32_t peripheral = 0; peripheral < 0x100; peripheral++) {
		if (findApid((slave << 8) | peripheral) < 0) {
			continue;
		}
		mapped++;
		dumpWindow((slave << 8) | peripheral, first, count);
	}
	IOLog("NX769J SPMI sweep slave %u first %02x count %u: %u mapped peripherals\n",
	    slave, first, count, mapped);
}

/* Candidate power peripherals: the single-instance types slave 0 reported next
 * to PON, which is where a charger and a fuel gauge have to be. The window is
 * the first 64 bytes of each, enough to see the common block and the first
 * function registers. Mode 3 additionally sweeps PM8550 (slave 1) and PM8550B
 * (slave 7), the two PMICs whose blocks can hold a charger or a fuel gauge. */
extern "C" void
nx769j_spmi_power_probe(void)
{
	static const uint32_t candidates[] = { 0x0013, 0x0050, 0x0051, 0x0060, 0x0061, 0x0062, 0x0063 };
	int mode = bootArg("nx769j-spmi");
	if (mode < 2 && !bootArg("nx769j-keys")) {
		return;
	}
	for (unsigned i = 0; i < sizeof(candidates) / sizeof(candidates[0]); i++) {
		dumpWindow(candidates[i], 0, 64);
	}
	if (mode >= 3) {
		nx769j_spmi_sweep(1, 0, 32);
		/* Slave 2 carries a dense run at 0x99 to 0xac, which is where a
		 * charger's function block sits on this family. */
		nx769j_spmi_sweep(2, 0, 32);
		nx769j_spmi_sweep(7, 0, 32);
	}
	/* Mode 4 is the whole bus, twice: the common block that names the part and
	 * the 0xa0 function window where a gauge or charger keeps its measurements.
	 * One boot then covers every PMIC on the board instead of the three this
	 * probe used to guess at, and scripts/nx769j-spmi-scan.py ranks what came
	 * back. */
	if (mode >= 4) {
		/* Sixteen, not eight: the arbiter on this board reports slave 14, and a
		 * captured map shows peripherals on 8, 10, 12, 13 and 14. Stopping at 7
		 * would have walked half the bus and called it complete. */
		for (uint32_t slave = 0; slave < 16; slave++) {
			nx769j_spmi_sweep(slave, 0, 0x20);
			nx769j_spmi_sweep(slave, 0xa0, 0x20);
		}
	}
	IOLog("NX769J SPMI power probe done\n");
}

/* The gauge window. A fuel gauge answers the batt-info registers at 0xa0 with
 * the same value shadowed six bytes later, and the pair only agrees when the
 * gauge did not update between the two bus reads; a decode from a disagreeing
 * pair is a torn read. Both documented decoders are printed beside the raw
 * count, because one and the same count 0x4000 means 2 V through the direct
 * registers and 4 V through the SRAM path, and only a plausible voltage says
 * which path this block uses. */
static int
pairAt(uint32_t apid, uint32_t first, uint32_t *value, uint32_t *copy)
{
	uint8_t low = 0, high = 0, shadowLow = 0, shadowHigh = 0;
	if (read8(apid, first, &low) != READ_OK || read8(apid, first + 1, &high) != READ_OK ||
	    read8(apid, first + 6, &shadowLow) != READ_OK || read8(apid, first + 7, &shadowHigh) != READ_OK) {
		return 0;
	}
	*value = (uint32_t)low | (uint32_t)high << 8;
	*copy = (uint32_t)shadowLow | (uint32_t)shadowHigh << 8;
	return *value == *copy && *value != 0 && *value != 0xffff;
}

/* Counts to microvolts and microamps. 122.070 uV and 488.281 uA per count are
 * the direct register scales, 244.141 and 488.282 the SRAM scales. */
static unsigned
microVolts(uint32_t count, int sram)
{
	return (unsigned)(((uint64_t)count * (sram ? 244141u : 122070u)) / 1000u);
}

static int
microAmps(uint32_t count, int sram)
{
	int32_t signedCount = (count & 0x8000u) ? (int32_t)count - 0x10000 : (int32_t)count;
	return (int)(((int64_t)signedCount * (sram ? 488282 : 488281)) / 1000);
}

/* Read the batt-info window of every mapped peripheral of the three PMICs that
 * can carry a gauge, and report the pairs that agree. Silence for a peripheral
 * means its window did not answer a consistent pair, which is the answer for a
 * block that is not a gauge. */
extern "C" void
nx769j_batt_probe(void)
{
	static const uint32_t slaves[] = { 1, 2, 7 };
	unsigned scanned = 0, agreed = 0;
	if (!bootArg("nx769j-batt")) {
		return;
	}
	for (unsigned s = 0; s < sizeof(slaves) / sizeof(slaves[0]); s++) {
		for (uint32_t peripheral = 0; peripheral < 0x100; peripheral++) {
			uint32_t ppid = (slaves[s] << 8) | peripheral;
			int apid = findApid(ppid);
			if (apid < 0) {
				continue;
			}
			scanned++;
			uint32_t voltage = 0, voltageCopy = 0;
			if (!pairAt(apid, 0xa0, &voltage, &voltageCopy)) {
				continue;
			}
			agreed++;
			(void)voltageCopy;   /* pairAt already proved the two agree */
			uint32_t current = 0, currentCopy = 0;
			int currentPair = pairAt(apid, 0xa2, &current, &currentCopy);
			IOLog("NX769J BATT p %04x v %04x d %u uV s %u uV%s\n",
			    ppid, voltage, microVolts(voltage, 0), microVolts(voltage, 1),
			    currentPair ? " current follows" : "");
			if (currentPair) {
				(void)currentCopy;
				IOLog("NX769J BATT p %04x i %04x d %d uA s %d uA\n",
				    ppid, current, microAmps(current, 0), microAmps(current, 1));
			}
		}
	}
	IOLog("NX769J BATT scanned %u mapped peripherals, %u consistent voltage pairs\n", scanned, agreed);
}

#endif

#ifdef NX769J_KEY_MONITOR
/* The battery decoder reuses the read-only window interface when the key monitor replaces the diagnostic SPMI block. */
extern "C" uint32_t
nx769j_spmi_window(uint32_t ppid, uint32_t first, uint8_t *out, uint32_t count)
{
	int apid = findApid(ppid);
	if (apid < 0 || out == 0) {
		return 0;
	}
	uint32_t used = 0;
	for (; used < count; used++) {
		if (read8(apid, first + used, &out[used]) != READ_OK) {
			break;
		}
	}
	return used;
}
#endif

extern "C" void
nx769j_keys_report(void)
{
	if (!fRunning) {
		return;
	}
	IOLog("NX769J KEYS polls %u events %u faults %u worst %u ms down %01x pon %02x gpio %02x%s\n",
	    fPolls, fEvents, fFaults, fWorstTickMs, __atomic_load_n(&fDownMask, __ATOMIC_RELAXED), fPonState, fGpioState,
	    fParked ? " parked" : "");
}
