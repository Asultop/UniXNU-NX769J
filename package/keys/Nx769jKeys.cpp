// SPDX-License-Identifier: BSD-2-Clause-Patent
//
// NX769J side keys. Both keys that iOS never sees are behind the SPMI PMIC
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
// 0x0c400000, obsrvr 0x0c440000, cnfg 0x0c42d000, version 7 layout with the
// APID table at core + 0x2000 and 0x20-byte observer channels.
//
//   nx769j-keys=1  sample every 20 ms and forward edges to sweet_hid_key()
//   nx769j-keys=0  nothing, and that is the default
//
// Edges are forwarded to the HID button service in package/hid/SweetHID.cpp:
// key 0 power, 1 volume up, 2 volume down.
#include <IOKit/IOLib.h>
#include <kern/thread_call.h>
#include <kern/clock.h>
#include <pexpert/pexpert.h>
#include <stddef.h>
#include <stdint.h>

extern "C" void sweet_hid_key(int key, int down);

extern "C" {
vm_offset_t ml_io_map(vm_offset_t phys_addr, vm_size_t size);
}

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
constexpr uint32_t kPolls = 100000;

constexpr uint32_t kPpidPon = 0x0013;   /* SID 0, PON */
constexpr uint32_t kPpidGpio6 = 0x018d; /* SID 1, PM8550 GPIO6 */
constexpr uint32_t kRegRtSts = 0x10;
constexpr uint32_t kPonKpdpwr = 1u << 7;
constexpr uint32_t kPonResin = 1u << 6;

constexpr uint32_t kTickNs = 20u * 1000u * 1000u;

volatile uint32_t *fCore;
volatile uint32_t *fObs;
thread_call_t fCall;
bool fStarted;
int fMode;
int fPonApid = -1;
int fGpioApid = -1;
uint32_t fPolls;
uint32_t fEvents;
uint32_t fFaults;
uint8_t fPonState;
uint8_t fGpioState;
uint32_t fFraction;  /* milliseconds, for a one-second report cadence */

static inline uint32_t readReg(volatile uint32_t *base, uint32_t offset)
{
	return base[offset / 4];
}

/* APID of one PPID (slave << 8 | peripheral) in the arbiter's table. */
int
findApid(uint32_t ppid)
{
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

/* One register byte through the observer channel of an APID. */
bool
read8(int apid, uint32_t reg, uint8_t *value)
{
	if (apid < 0 || !fObs) {
		return false;
	}
	volatile uint32_t *channel = fObs + (uint32_t)apid * (kObsChannelStride / 4);
	channel[kRegCmd / 4] = (kOpExtReadLong | ((reg & 0xff) << 4));
	for (uint32_t poll = 0; poll < kPolls; poll++) {
		uint32_t status = channel[kRegStatus / 4];
		if (status & kStatusDone) {
			if (status & kStatusErrors) {
				return false;
			}
			*value = (uint8_t)(channel[kRegRdata / 4] & 0xff);
			return true;
		}
	}
	return false;
}

uint64_t
deadlineIn(uint32_t nanoseconds)
{
	uint64_t ticks = 0;
	nanoseconds_to_absolutetime(nanoseconds, &ticks);
	return mach_absolute_time() + ticks;
}

void
sample(void)
{
	uint8_t pon = 0;
	uint8_t gpio = 0;
	bool havePon = read8(fPonApid, kRegRtSts, &pon);
	bool haveGpio = read8(fGpioApid, kRegRtSts, &gpio);
	if (!havePon) {
		fFaults++;
		return;
	}
	/* PON bits set mean pressed; the PM8550 GPIO is active low. */
	bool power = (pon & kPonKpdpwr) != 0;
	bool volumeDown = (pon & kPonResin) != 0;
	bool volumeUp = haveGpio && (gpio & 1) == 0;
	uint8_t previousPon = fPonState;
	uint8_t previousGpio = fGpioState;
	fPonState = pon;
	fGpioState = haveGpio ? gpio : fGpioState;

	if (power != (bool)(previousPon & kPonKpdpwr)) {
		sweet_hid_key(0, power);
		fEvents++;
		IOLog("NX769J KEYS power %s\n", power ? "down" : "up");
	}
	if (volumeDown != (bool)(previousPon & kPonResin)) {
		sweet_hid_key(2, volumeDown);
		fEvents++;
		IOLog("NX769J KEYS volume down %s\n", volumeDown ? "down" : "up");
	}
	if (haveGpio && volumeUp != ((previousGpio & 1) == 0)) {
		sweet_hid_key(1, volumeUp);
		fEvents++;
		IOLog("NX769J KEYS volume up %s\n", volumeUp ? "down" : "up");
	}
}

void
tick(thread_call_param_t, thread_call_param_t)
{
	if (!fStarted) {
		return;
	}
	fPolls++;
	sample();
	fFraction += kTickNs / 1000000u;
	if (fFraction >= 5000u) {
		fFraction = 0;
		IOLog("NX769J KEYS pon %02x gpio %02x events %u\n", fPonState, fGpioState, fEvents);
	}
	thread_call_enter_delayed(fCall, deadlineIn(kTickNs));
}

int
bootArg(const char *name)
{
	int value = 0;
	PE_parse_boot_argn(name, &value, sizeof(value));
	return value;
}

}  /* namespace */

extern "C" void
nx769j_keys_start(void)
{
	if (fStarted) {
		return;
	}
	fMode = bootArg("nx769j-keys");
	if (fMode == 0) {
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
	if (!read8(fPonApid, kRegRtSts, &pon)) {
		IOLog("NX769J KEYS PON apid %d read failed\n", fPonApid);
		return;
	}
	fPonState = pon;
	uint8_t gpio = 0;
	if (fGpioApid >= 0 && read8(fGpioApid, kRegRtSts, &gpio)) {
		fGpioState = gpio;
	} else {
		fGpioApid = -1;
	}
	fCall = thread_call_allocate(&tick, nullptr);
	if (!fCall) {
		IOLog("NX769J KEYS no thread call\n");
		return;
	}
	fStarted = true;
	IOLog("NX769J KEYS start mode %d pon apid %d rt %02x gpio apid %d rt %02x\n",
	    fMode, fPonApid, fPonState, fGpioApid, fGpioState);
	thread_call_enter_delayed(fCall, deadlineIn(kTickNs));
}

extern "C" void
nx769j_keys_report(void)
{
	if (!fStarted) {
		return;
	}
	IOLog("NX769J KEYS polls %u events %u faults %u pon %02x gpio %02x\n",
	    fPolls, fEvents, fFaults, fPonState, fGpioState);
}
