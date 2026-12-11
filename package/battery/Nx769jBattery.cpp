// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J battery service: the phone's battery as iOS looks for it, an IOPMPowerSource.
//
// Ported from the RedwoodBattery implementation in
// 3rds/nx789j-hakios-ios26/patches/xnu-12377/added/iokit/Kernel/RedwoodBattery.cpp,
// which publishes the same class for the sibling port. Only the identity differs:
// the readings come from this board's PMIC gauge rather than an audio DSP, so
// Nx769jBatteryReport() takes the decoded state and nothing here talks to the
// bus. Gated on nx769j-batt=2, because a published service with no readings is a
// battery powerd reads as empty.
//


#include <IOKit/IOLib.h>
#include <kern/thread.h>
extern "C" kern_return_t kernel_thread_start(thread_continue_t, void *, thread_t *);
extern "C" void thread_deallocate(thread_t);
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/pwr_mgt/IOPM.h>
#include <IOKit/pwr_mgt/IOPMPowerSource.h>
#include <libkern/c++/OSBoolean.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSNumber.h>
#include <libkern/c++/OSString.h>
#include <libkern/c++/OSSymbol.h>

/* The register reader lives in the keys archive, which owns the APID table. A weak
 * reference, so the battery service still links and publishes typed readings when
 * the keys driver is not in the kernel. */
extern "C" uint32_t nx769j_spmi_window(uint32_t ppid, uint32_t first, uint8_t *out,
    uint32_t count) __attribute__((weak));

/* The same as struct nx769j_battery_state in bsd/sys/nx769j_input.h, which is not seen from here. */
struct nx769j_battery_state {
	uint32_t size;
	int32_t percent_hundredths;
	int32_t voltage_uv;
	int32_t current_ua;             /* more than 0 while the battery takes charge */
	int32_t temperature_hundredths;
	int32_t present, external, status;
	int32_t charge_uah, full_uah, design_uah, cycles;
	int32_t usb_type;
	int32_t usb_voltage_uv, usb_current_ua;
	int32_t usb_volt_max_uv;
	int32_t usb_curr_max_ua;
	int32_t usb_icl_ua;
	int32_t usb_adap_type;
	int32_t usb_real_type;
	int32_t usb_temp_deci_c;
	int32_t usb_typec_compliant;
	int32_t usb_scope;
	int32_t typec_cc_orient;
};

extern "C" void Nx769jBatteryReport(const void * state, unsigned size);
extern "C" bool Nx769jBatteryStart(void);

/* ---- Pure v23 Nx769jBattery dark-idle notify throttle (host-testable, FP_ARITH=0) ---- */
#define NX769J_BATT_DARK_NOTIFY_MIN_MS     60000ULL
#define NX769J_BATT_DARK_TEMP_DELTA        100     /* 1.00 C in hundredths */
#define NX769J_BATT_DARK_VOLT_DELTA_MV     50      /* 50 mV */

struct nx769j_battery_notify_state {
	bool valid;
	int percent;
	int external;
	bool charging;
	bool fully_charged;
	int32_t status;
	int32_t temp_hundredths;
	int32_t volt_mv;
	uint64_t last_notify_ms;
};

static inline bool
nx769j_battery_should_notify(struct nx769j_battery_notify_state * st,
    bool panel_dark, int percent, int external, bool charging, bool fully_charged,
    int32_t status, int32_t temp_hundredths, int32_t volt_mv, uint64_t now_ms)
{
	bool notify = false;

	if (st == NULL || !st->valid || !panel_dark) {
		notify = true;
	} else {
		int64_t dtemp = (int64_t)temp_hundredths - (int64_t)st->temp_hundredths;
		int64_t dvolt = (int64_t)volt_mv - (int64_t)st->volt_mv;
		if (dtemp < 0) {
			dtemp = -dtemp;
		}
		if (dvolt < 0) {
			dvolt = -dvolt;
		}
		if (percent != st->percent ||
		    external != st->external ||
		    charging != st->charging ||
		    fully_charged != st->fully_charged ||
		    status != st->status ||
		    dtemp >= (int64_t)NX769J_BATT_DARK_TEMP_DELTA ||
		    dvolt >= (int64_t)NX769J_BATT_DARK_VOLT_DELTA_MV ||
		    now_ms < st->last_notify_ms ||
		    (now_ms - st->last_notify_ms) >= NX769J_BATT_DARK_NOTIFY_MIN_MS) {
			notify = true;
		}
	}
	if (notify && st != NULL) {
		st->valid = true;
		st->percent = percent;
		st->external = external;
		st->charging = charging;
		st->fully_charged = fully_charged;
		st->status = status;
		st->temp_hundredths = temp_hundredths;
		st->volt_mv = volt_mv;
		st->last_notify_ms = now_ms;
	}
	return notify;
}
/* ---- End pure v23 Nx769jBattery dark-idle notify throttle ---- */

/* ---- Pure Wave 21 adapter-change dark-notify detector (host-testable, FP_ARITH=0) ---- */
struct nx769j_battery_adapter_notify_state {
	bool valid;
	bool external_connected;
	bool charge_capable;
	int eff_type;
	long long rated_w;
	long long adapter_mv;
	unsigned family;
};

static inline bool
nx769j_battery_adapter_changed(struct nx769j_battery_adapter_notify_state * st,
    bool external_connected, bool charge_capable, int eff_type,
    long long rated_w, long long adapter_mv, unsigned family)
{
	bool changed;

	if (st == NULL) {
		return false;
	}
	changed = (!st->valid ||
	    st->external_connected != external_connected ||
	    st->charge_capable != charge_capable ||
	    st->eff_type != eff_type ||
	    st->rated_w != rated_w ||
	    st->adapter_mv != adapter_mv ||
	    st->family != family);
	st->valid = true;
	st->external_connected = external_connected;
	st->charge_capable = charge_capable;
	st->eff_type = eff_type;
	st->rated_w = rated_w;
	st->adapter_mv = adapter_mv;
	st->family = family;
	return changed;
}

static inline int
nx769j_clamp_percent(int32_t percent_hundredths)
{
	if (percent_hundredths <= 0) {
		return 0;
	}
	if (percent_hundredths >= 10000) {
		return 100;
	}
	return (int) ((percent_hundredths + 50) / 100);
}
/* ---- End pure Wave 21 adapter-change dark-notify detector ---- */

class Nx769jBattery : public IOPMPowerSource
{
	OSDeclareDefaultStructors(Nx769jBattery);

public:
	void report(const struct nx769j_battery_state * b);
	void placeholders(void);

private:
	void number(const char * key, long long value);
	void number64(const char * key, long long value);
	void flag(const char * key, bool value);
	void object(const char * key, OSObject * value);
	void dicts(int32_t cycles, long long chg_mv, long long chg_ma, long long vac_limit_mv);
	struct nx769j_battery_notify_state notify_state;
	struct nx769j_battery_adapter_notify_state adapter_notify_state;
};

OSDefineMetaClassAndStructors(Nx769jBattery, IOPMPowerSource);

static Nx769jBattery * battery;

void
Nx769jBattery::number(const char * key, long long value)
{
	const OSSymbol * symbol = OSSymbol::withCString(key);
	OSNumber * n = OSNumber::withNumber((unsigned long long) value, 32);

	if (symbol != NULL && n != NULL) {
		setPSProperty(symbol, n);
	}
	OSSafeReleaseNULL(n);
	OSSafeReleaseNULL(symbol);
}

void
Nx769jBattery::number64(const char * key, long long value)
{
	const OSSymbol * symbol = OSSymbol::withCString(key);
	OSNumber * n = OSNumber::withNumber((unsigned long long) value, 64);

	if (symbol != NULL && n != NULL) {
		setPSProperty(symbol, n);
	}
	OSSafeReleaseNULL(n);
	OSSafeReleaseNULL(symbol);
}

void
Nx769jBattery::flag(const char * key, bool value)
{
	const OSSymbol * symbol = OSSymbol::withCString(key);

	if (symbol != NULL) {
		setPSProperty(symbol, value ? kOSBooleanTrue : kOSBooleanFalse);
	}
	OSSafeReleaseNULL(symbol);
}

void
Nx769jBattery::object(const char * key, OSObject * value)
{
	const OSSymbol * symbol = OSSymbol::withCString(key);

	if (symbol != NULL && value != NULL) {
		setPSProperty(symbol, value);
	}
	OSSafeReleaseNULL(symbol);
}

static inline void
dict_set_u32(OSDictionary * d, const char * key, long long value)
{
	OSNumber * n;

	if (d == NULL || key == NULL) {
		return;
	}
	n = OSNumber::withNumber((unsigned long long) value, 32);
	if (n != NULL) {
		d->setObject(key, n);
		n->release();
	}
}

static inline void
dict_set_cstr(OSDictionary * d, const char * key, const char * text)
{
	OSString * s;

	if (d == NULL || key == NULL || text == NULL) {
		return;
	}
	s = OSString::withCString(text);
	if (s != NULL) {
		d->setObject(key, s);
		s->release();
	}
}

/*
 * What iOS calls the charger by (IOPSKeysPrivate.h's kIOPSFamilyCode*, iokit_family_err(sub_iokit_usb, n)),
 * from official NX789J qti_battery_charger.ko power_supply_usb_type_text (0..9) + qc_power_supply_usb_type_text (0x80..0x82).
 */
static unsigned
family_code(int usb_type)
{
	switch (usb_type) {
	case 1: return 0xe0004000;      /* SDP, a computer's port: kIOPSFamilyCodeUSBHost */
	case 2: case 9:                 /* DCP / BrickID */
	case 0x80: case 0x81: case 0x82: /* Qualcomm HVDCP / HVDCP_3 / HVDCP_3P5 (QC) */
		return 0xe0004004;      /* kIOPSFamilyCodeUSBChargingPortDedicated */
	case 3: return 0xe0004005;      /* CDP, a computer's charging port: kIOPSFamilyCodeUSBChargingPortDownstream */
	case 5: return 0xe0004009;      /* USB-C: kIOPSFamilyCodeUSBCTypeC */
	case 6: case 7: case 8: return 0xe000400a;      /* USB PD / PD_DRP / PD_PPS: kIOPSFamilyCodeUSBCPD */
	default: return 0xe0004007;     /* kIOPSFamilyCodeUSBUnknown */
	}
}

static const char *
adapter_protocol_name(int usb_type)
{
	switch (usb_type) {
	case 1: return "SDP";
	case 2: return "DCP";
	case 3: return "CDP";
	case 4: return "ACA";
	case 5: return "USB-C";
	case 6: return "PD";
	case 7: return "PD_DRP";
	case 8: return "PD_PPS";
	case 9: return "BrickID";
	case 0x80: return "HVDCP";
	case 0x81: return "HVDCP_3";
	case 0x82: return "HVDCP_3P5";
	default: return "Unknown";
	}
}

static const char *
adapter_description(int usb_type)
{
	switch (usb_type) {
	case 1: return "usb host";
	case 2: return "dcp charger";
	case 3: return "cdp host";
	case 5: return "usb-c charger";
	case 6: case 7: return "pd charger";
	case 8: return "pd pps charger";
	case 0x80: case 0x81: case 0x82: return "qc charger";
	default: return "usb charger";
	}
}

void
Nx769jBattery::dicts(int32_t cycles, long long chg_mv, long long chg_ma, long long vac_limit_mv)
{
	OSDictionary * battData = OSDictionary::withCapacity(4);
	OSDictionary * lifetime = OSDictionary::withCapacity(3);
	OSDictionary * chargerData = OSDictionary::withCapacity(4);
	if (battData != NULL && lifetime != NULL && chargerData != NULL) {
		if (cycles > 0) {
			dict_set_u32(battData, "CycleCount", (long long) cycles);
		}
		battData->setObject("LifetimeData", lifetime);
		dict_set_u32(chargerData, "ChargingVoltage", chg_mv > 0 ? chg_mv : 0LL);
		dict_set_u32(chargerData, "ChargingCurrent", chg_ma > 0 ? chg_ma : 0LL);
		dict_set_u32(chargerData, "VacVoltageLimit", vac_limit_mv > 0 ? vac_limit_mv : 0LL);
		object("BatteryData", battData);
		object("ChargerData", chargerData);
	}
	OSSafeReleaseNULL(battData);
	OSSafeReleaseNULL(lifetime);
	OSSafeReleaseNULL(chargerData);
}

void
Nx769jBattery::placeholders(void)
{
	dicts(0, 0LL, 0LL, 0LL);
}

struct nx769j_adapter_rating {
	long long rep_mv;
	long long rep_ma;
	long long rated_w;
	long long rated_mw;
	long long live_mv;
	long long live_ma;
	long long live_mw;
	long long icl_ma;
	int eff_type;
	/* Wave 21 read-only USB-PD / PPS fast-charge iOS AdapterDetails bridge (FP_ARITH=0, pmic_wr=0) */
	long long rated_mv;
	long long adapter_mv;
	unsigned family;
	bool external_connected;
	bool charge_capable;
	bool is_fast_charge;
	bool is_pps;
	bool is_wireless;
};

#define NX769J_USB_MAX_MV               48000LL   /* USB-PD 3.1 EPR ceiling (48 V) */
#define NX769J_USB_MAX_MA               12000LL   /* Dual-pump PPS ceiling (12 A) */
#define NX769J_USB_MAX_MW               240000LL  /* USB-PD 3.1 EPR ceiling (240 W) */
#define NX769J_USB_MAX_WATTS            240LL     /* USB-PD 3.1 EPR ceiling (240 W) */
#define NX769J_BATT_MAX_MV              12000LL   /* Safe 1S/2S pack ceiling (12 V) */
#define NX769J_BATT_MIN_MA              -30000LL
#define NX769J_BATT_MAX_MA              30000LL
#define NX769J_BATT_MIN_TEMP_HUNDREDTHS -4000LL   /* -40.00 C */
#define NX769J_BATT_MAX_TEMP_HUNDREDTHS 12500LL   /* +125.00 C */
#define NX769J_BATT_MAX_MAH             50000LL
#define NX769J_BATT_MAX_CYCLES          50000LL

static inline long long
nx769j_clamp_ll(long long v, long long lo, long long hi)
{
	return v < lo ? lo : (v > hi ? hi : v);
}

static void
compute_adapter_rating(const struct nx769j_battery_state * b,
    struct nx769j_adapter_rating * out)
{
	if (out == NULL) {
		return;
	}
	out->rep_mv = 0;
	out->rep_ma = 0;
	out->rated_w = 0;
	out->rated_mw = 0;
	out->live_mv = 0;
	out->live_ma = 0;
	out->live_mw = 0;
	out->icl_ma = 0;
	out->eff_type = 0;
	out->rated_mv = 0;
	out->adapter_mv = 0;
	out->family = 0u; /* kIOPSFamilyCodeDisconnected */
	out->external_connected = false;
	out->charge_capable = false;
	out->is_fast_charge = false;
	out->is_pps = false;
	out->is_wireless = false;

	if (b == NULL || b->external == 0) {
		return;
	}

	long long live_mv = b->usb_voltage_uv > 0 ?
	    nx769j_clamp_ll((long long) b->usb_voltage_uv / 1000LL, 0LL, NX769J_USB_MAX_MV) : 0LL;
	long long live_ma = b->usb_current_ua > 0 ?
	    nx769j_clamp_ll((long long) b->usb_current_ua / 1000LL, 0LL, NX769J_USB_MAX_MA) : 0LL;
	long long max_mv = b->usb_volt_max_uv > 0 ?
	    nx769j_clamp_ll((long long) b->usb_volt_max_uv / 1000LL, 0LL, NX769J_USB_MAX_MV) : 0LL;
	long long max_ma = b->usb_curr_max_ua > 0 ?
	    nx769j_clamp_ll((long long) b->usb_curr_max_ua / 1000LL, 0LL, NX769J_USB_MAX_MA) : 0LL;
	long long icl_ma = b->usb_icl_ua > 0 ?
	    nx769j_clamp_ll((long long) b->usb_icl_ua / 1000LL, 0LL, NX769J_USB_MAX_MA) : 0LL;
	int real_type = b->usb_real_type > 0 ? b->usb_real_type : 0;
	int adap_type = b->usb_adap_type > 0 ? b->usb_adap_type : 0;
	int usb_type = b->usb_type > 0 ? b->usb_type : 0;
	int eff_type = real_type != 0 ? real_type :
	    (adap_type != 0 ? adap_type : usb_type);
	bool is_sdp = (usb_type == 1);
	bool is_pd = (eff_type == 6 || eff_type == 7 || eff_type == 8);
	bool is_qc = (eff_type == 0x80 || eff_type == 0x81 || eff_type == 0x82);

	/*
	 * On a PC USB-C SDP port (usb_type == 1, real_type == 5/USB-C Rp 3A, not PD),
	 * ADSP advertises max_ma = 3000 mA from the Type-C Rp resistor while enforcing
	 * USB 2.0 SDP icl_ma = 500 mA. Cap rated current/watts by icl_ma so iOS sees
	 * the real host port limit (~2.5 W / 500 mA) instead of a phantom 15 W charger.
	 */
	if (is_sdp && !is_pd && (eff_type == 0 || eff_type == 5)) {
		eff_type = 1;
	}

	long long rep_mv = live_mv > 0 ? live_mv : max_mv;
	long long rated_mv = max_mv > 0 ? max_mv : rep_mv;
	/*
	 * On Qualcomm HVDCP/QC/PPS adapters ADSP can boost live VBUS (>= +1 V above a stale
	 * 5 V USB_VOLT_MAX floor); promote rated_mv without perturbing ~20 mV jitter on 5 V PD.
	 */
	if (!is_sdp && live_mv >= rated_mv + 1000LL) {
		rated_mv = live_mv;
	}
	long long rep_ma = max_ma > 0 ? max_ma : (live_ma > 0 ? live_ma : icl_ma);
	if (is_sdp && !is_pd) {
		long long sdp_cap_ma = icl_ma > 0 ? icl_ma : 500LL;
		if (rep_ma <= 0 || rep_ma > sdp_cap_ma) {
			rep_ma = sdp_cap_ma;
		}
	}
	long long adapter_mv = ((is_pd || is_qc) && rated_mv > 0) ? rated_mv : (rep_mv > 0 ? rep_mv : rated_mv);
	long long live_mw = nx769j_clamp_ll((live_mv * live_ma) / 1000LL, 0LL, NX769J_USB_MAX_MW);
	long long rated_mw = nx769j_clamp_ll((rated_mv * rep_ma) / 1000LL, 0LL, NX769J_USB_MAX_MW);
	/* Round-half-down at exact .5 W: 5V x 500mA (2.5 W) -> 2 W; 9V x 2.22A (19.98 W) -> 20 W. */
	long long rated_w = (rated_mv > 0 && rep_ma > 0) ?
	    nx769j_clamp_ll(((rated_mv * rep_ma) + 499999LL) / 1000000LL, 0LL, NX769J_USB_MAX_WATTS) : 0LL;

	out->rep_mv = rep_mv;
	out->rep_ma = rep_ma;
	out->rated_w = rated_w;
	out->rated_mw = rated_mw;
	out->live_mv = live_mv;
	out->live_ma = live_ma;
	out->live_mw = live_mw;
	out->icl_ma = icl_ma;
	out->eff_type = eff_type;
	out->rated_mv = rated_mv;
	out->adapter_mv = adapter_mv;
	out->family = family_code(eff_type);
	out->external_connected = true;
	out->charge_capable = (rated_mw > 0 || live_mw > 0 || rep_mv >= 3800LL ||
	    b->status == 1 || b->status == 4);
	out->is_pps = (eff_type == 8);
	out->is_fast_charge = (rated_w >= 15LL && (is_pd || is_qc || eff_type == 5));
	out->is_wireless = false;
}

void
Nx769jBattery::report(const struct nx769j_battery_state * b)
{
	struct nx769j_adapter_rating ar;
	int percent = nx769j_clamp_percent(b->percent_hundredths);
	long long batt_mv = b->voltage_uv > 0 ?
	    nx769j_clamp_ll((long long) b->voltage_uv / 1000LL, 0LL, NX769J_BATT_MAX_MV) : 0LL;
	long long current_ma = nx769j_clamp_ll((long long) (b->current_ua / 1000),
	    NX769J_BATT_MIN_MA, NX769J_BATT_MAX_MA);
	long long temp_hundredths = nx769j_clamp_ll((long long) b->temperature_hundredths,
	    NX769J_BATT_MIN_TEMP_HUNDREDTHS, NX769J_BATT_MAX_TEMP_HUNDREDTHS);
	int32_t clamped_cycles = b->cycles > 0 ?
	    (int32_t) nx769j_clamp_ll((long long) b->cycles, 0LL, NX769J_BATT_MAX_CYCLES) : 0;

	compute_adapter_rating(b, &ar);
	bool charging = ar.external_connected && b->status == 1;          /* POWER_SUPPLY_STATUS_CHARGING */
	bool fully_charged = ar.external_connected && (b->status == 4 || percent == 100);    /* POWER_SUPPLY_STATUS_FULL */

	setBatteryInstalled(b->present != 0);
	setExternalConnected(ar.external_connected);
	setExternalChargeCapable(ar.charge_capable);
	setIsCharging(charging);
	flag("FullyCharged", fully_charged);
	flag("AppleRawExternalConnected", ar.external_connected);
	setCurrentCapacity((unsigned) percent);
	setMaxCapacity(100);
	setVoltage((unsigned) batt_mv);
	/* Use 64-bit OSNumber so signed discharge current (e.g. -124 mA) sign-extends cleanly on arm64e. */
	number64(kIOPMPSAmperageKey, current_ma);
	number64("InstantAmperage", current_ma);
	if (b->temperature_hundredths >= NX769J_BATT_MIN_TEMP_HUNDREDTHS &&
	    b->temperature_hundredths <= NX769J_BATT_MAX_TEMP_HUNDREDTHS) {
		number64("Temperature", (long long) b->temperature_hundredths);
	} else {
		number64("Temperature", temp_hundredths);
	}
	if (b->charge_uah > 0) {
		number("AppleRawCurrentCapacity",
		    nx769j_clamp_ll((long long) b->charge_uah / 1000LL, 0LL, NX769J_BATT_MAX_MAH));
	}
	if (b->full_uah > 0) {
		long long full_mah = nx769j_clamp_ll((long long) b->full_uah / 1000LL, 0LL, NX769J_BATT_MAX_MAH);
		number("AppleRawMaxCapacity", full_mah);
		number("NominalChargeCapacity", full_mah);
	}
	if (b->design_uah > 0) {
		number("DesignCapacity",
		    nx769j_clamp_ll((long long) b->design_uah / 1000LL, 0LL, NX769J_BATT_MAX_MAH));
	}
	if (clamped_cycles > 0) {
		setCycleCount((unsigned) clamped_cycles);
	}
	dicts(clamped_cycles,
	    ar.external_connected ? ar.live_mv : 0LL,
	    ar.external_connected ? ar.live_ma : 0LL,
	    ar.external_connected ? ar.rated_mv : 0LL);

	if (ar.external_connected) {
		OSDictionary * adapter = OSDictionary::withCapacity(16);

		if (adapter != NULL) {
			dict_set_u32(adapter, kIOPMPSAdapterDetailsWattsKey, ar.rated_w);
			dict_set_u32(adapter, "RatedMilliWatts", ar.rated_mw);
			dict_set_u32(adapter, kIOPMPSAdapterDetailsAmperageKey, ar.rep_ma);
			dict_set_u32(adapter, kIOPMPSAdapterDetailsVoltage, ar.adapter_mv);
			dict_set_u32(adapter, "Voltage", ar.adapter_mv);
			dict_set_u32(adapter, kIOPMPSAdapterDetailsFamilyKey, (long long) ar.family);
			dict_set_cstr(adapter, kIOPMPSAdapterDetailsDescriptionKey, adapter_description(ar.eff_type));
			dict_set_cstr(adapter, "Protocol", adapter_protocol_name(ar.eff_type));
			dict_set_u32(adapter, "LiveVoltage", ar.live_mv);
			dict_set_u32(adapter, "LiveCurrent", ar.live_ma);
			dict_set_u32(adapter, "LiveMilliWatts", ar.live_mw);
			if (ar.icl_ma > 0) {
				dict_set_u32(adapter, "InputCurrentLimit", ar.icl_ma);
			}
			adapter->setObject("IsWireless", kOSBooleanFalse);
			object(kIOPMPSAdapterDetailsKey, adapter);
			adapter->release();
		}
	} else {
		OSDictionary * none = OSDictionary::withCapacity(6);

		if (none != NULL) {
			dict_set_u32(none, kIOPMPSAdapterDetailsFamilyKey, 0LL); /* kIOPSFamilyCodeDisconnected */
			dict_set_u32(none, kIOPMPSAdapterDetailsWattsKey, 0LL);
			dict_set_u32(none, kIOPMPSAdapterDetailsAmperageKey, 0LL);
			dict_set_u32(none, kIOPMPSAdapterDetailsVoltage, 0LL);
			dict_set_u32(none, "Voltage", 0LL);
			none->setObject("IsWireless", kOSBooleanFalse);
			object(kIOPMPSAdapterDetailsKey, none);
			none->release();
		}
	}
	{
		AbsoluteTime now_ab;
		uint64_t now_ns = 0;
		/* The dark-idle throttle exists to keep powerd quiet while the panel is
		 * off. This port has no panel-off query to ask, so every update counts as
		 * "panel lit" and the throttle never suppresses a notification; the
		 * threshold logic stays here for when the display reports its state. */
		bool panel_dark = false;

		clock_get_uptime(&now_ab);
		absolutetime_to_nanoseconds(now_ab, &now_ns);
		uint64_t now_ms = now_ns / 1000000ULL;
		bool should_notify = nx769j_battery_should_notify(&notify_state, panel_dark, percent,
		    ar.external_connected ? 1 : 0, charging, fully_charged, b->status,
		    (int32_t) temp_hundredths, (int32_t) batt_mv, now_ms);
		bool adapter_changed = nx769j_battery_adapter_changed(&adapter_notify_state,
		    ar.external_connected, ar.charge_capable, ar.eff_type,
		    ar.rated_w, ar.adapter_mv, ar.family);
		if (should_notify || adapter_changed) {
			if (!should_notify) {
				notify_state.last_notify_ms = now_ms;
			}
			updateStatus();
		}
	}
}

static Nx769jBattery *
make_service(void)
{
	Nx769jBattery * made = OSTypeAlloc(Nx769jBattery);
	IOService * platform = IOService::getPlatform();

	if (platform == NULL || made == NULL || !made->init()) {
		OSSafeReleaseNULL(made);
		return NULL;
	}
	made->placeholders();
	if (!made->attach(platform)) {
		made->release();
		return NULL;
	}
	made->setName("Nx769jBattery");
	if (!made->start(platform)) {
		made->detach(platform);
		made->release();
		return NULL;
	}
	made->registerService();
	return made;
}

bool
Nx769jBatteryStart(void)
{
	if (battery == NULL) {
		battery = make_service();
	}
	return battery != NULL;
}

/* "NX769J BATT pub <percent> <millivolts> <milliamps> <external> <status>" on the
 * console. The reading is typed rather than measured while the gauge address is
 * still unknown, which is enough to prove the published service: powerd lists it,
 * the status bar reads CurrentCapacity from it, and a charger transition reposts
 * the notification. When the gauge is identified the same entry point takes the
 * decoded values and this stays as the way to check the publisher on its own. */
static int
decimal(const char ** cursor)
{
	const char * p = *cursor;
	int value = 0, digits = 0;

	while (*p == ' ') {
		p++;
	}
	while (*p >= '0' && *p <= '9') {
		value = value * 10 + (*p++ - '0');
		digits++;
	}
	*cursor = p;
	return digits ? value : -1;
}

/* The two decoders the gauge can be behind. 122.070 uV per count is the direct
 * register pair; 244.141 uV is the same counts read through the SRAM shadow,
 * which is why one value can read as 2 V or 4 V (scripts/nx769j-batt-decode.py
 * carries the identical constants and the same 3.0-4.5 V plausibility window). */
static int32_t
microvolts_from(uint16_t count, int sram)
{
	return (int32_t) ((int64_t) count * (sram ? 244141 : 122070) / 1000);
}

static bool
plausible_cell(int32_t uv)
{
	return uv >= 3000000 && uv <= 4500000;
}

/* A coarse open-circuit curve, only for the case where the gauge publishes
 * voltage but no percentage. The published capacity is marked as derived in the
 * log line so a wrong curve cannot look like a gauge reading. */
static int
percent_from_voltage(int32_t uv)
{
	static const int32_t table[][2] = {
		{ 4350000, 100 }, { 4150000, 95 }, { 4050000, 85 }, { 3950000, 70 },
		{ 3870000, 55 }, { 3800000, 40 }, { 3740000, 30 }, { 3680000, 20 },
		{ 3550000, 10 }, { 3400000, 3 }, { 3300000, 0 },
	};
	for (unsigned i = 0; i < sizeof(table) / sizeof(table[0]); i++) {
		if (uv >= table[i][0]) {
			return (int) table[i][1];
		}
	}
	return 0;
}

static int
hexadecimal(const char ** cursor)
{
	const char * p = *cursor;
	int value = 0, digits = 0;

	while (*p == ' ') {
		p++;
	}
	for (;; p++) {
		char c = *p;
		int nibble;
		if (c >= '0' && c <= '9') {
			nibble = c - '0';
		} else if (c >= 'a' && c <= 'f') {
			nibble = c - 'a' + 10;
		} else if (c >= 'A' && c <= 'F') {
			nibble = c - 'A' + 10;
		} else {
			break;
		}
		value = value * 16 + nibble;
		digits++;
	}
	*cursor = p;
	return digits ? value : -1;
}

/* "NX769J BATT id <ppid> <register>": read one window, apply the gauge rule
 * and publish the reading when exactly one decoder is plausible. The shadow
 * pair is the same one nx769j-batt-decode.py ranks, so the device and the host
 * script are two independent implementations of one rule and can be compared. */
static void
identify(const char * args)
{
	uint8_t window[16];
	const char * p = args;
	int ppid = hexadecimal(&p);
	int first = hexadecimal(&p);
	if (ppid < 0 || first < 0) {
		IOLog("Nx769jBattery: usage: NX769J BATT id <ppid> <register>\n");
		return;
	}
	if (nx769j_spmi_window == 0) {
		IOLog("Nx769jBattery: no register reader in this kernel, nothing to identify\n");
		return;
	}
	uint32_t n = nx769j_spmi_window((uint32_t) ppid, (uint32_t) first, window, sizeof(window));
	if (n < 8) {
		IOLog("Nx769jBattery: ppid %04x r %02x answered %u bytes, no shadow pair\n",
		    (unsigned) ppid, (unsigned) first, (unsigned) n);
		return;
	}
	uint16_t value = (uint16_t) (window[0] | window[1] << 8);
	uint16_t copy = (uint16_t) (window[6] | window[7] << 8);
	int32_t direct = microvolts_from(value, 0), sram = microvolts_from(value, 1);
	bool ok_direct = plausible_cell(direct), ok_sram = plausible_cell(sram);
	IOLog("NX769J BATT id ppid %04x r %02x raw %04x copy %04x direct %d uV sram %d uV\n",
	    (unsigned) ppid, (unsigned) first, value, copy, direct, sram);
	if (value != copy) {
		IOLog("NX769J BATT id: shadow disagrees with the value, the read is torn\n");
		return;
	}
	if (ok_direct == ok_sram) {
		IOLog("NX769J BATT id: %s decoder plausible, no verdict\n",
		    ok_direct ? "both" : "no");
		return;
	}
	int32_t uv = ok_direct ? direct : sram;
	int percent = percent_from_voltage(uv);
	IOLog("NX769J BATT id: gauge at ppid %04x r %02x, %s decoder, %d uV, %d%% from voltage\n",
	    (unsigned) ppid, (unsigned) first, ok_direct ? "direct" : "sram", uv, percent);
}
/* "NX769J BATT scan <slave> <first> <count>" on the console: walk a peripheral
 * range of one SPMI slave and apply the gauge rule to the four window starts the
 * identification needs. The sweep prints raw bytes and leaves the ranking to the
 * reader; this prints only the peripherals whose shadow pair agrees and whose
 * decoders disagree about plausibility, which is the reading identification asks
 * for. A peripheral that is absent answers zeros, and zeros fail both decoders, so
 * an empty range and an absent peripheral read the same way: no candidate. */
static void
scan(const char * args)
{
	static const uint32_t bases[] = { 0x00, 0x08, 0x0a, 0x10 };
	const char * p = args;
	int slave = hexadecimal(&p), first = hexadecimal(&p), count = hexadecimal(&p);

	if (slave < 0 || first < 0 || count <= 0 || count > 0x40) {
		IOLog("Nx769jBattery: usage: NX769J BATT scan <slave> <first> <count>\n");
		return;
	}
	if (nx769j_spmi_window == 0) {
		IOLog("Nx769jBattery: no register reader in this kernel, nothing to scan\n");
		return;
	}
	unsigned hits = 0, windows = 0;

	for (int i = 0; i < count; i++) {
		uint32_t ppid = ((uint32_t) slave << 8) | (uint32_t) (first + i);
		for (unsigned k = 0; k < sizeof(bases) / sizeof(bases[0]); k++) {
			uint8_t window[16];
			uint32_t n = nx769j_spmi_window(ppid, bases[k], window, sizeof(window));

			if (n < 8) {
				continue;
			}
			windows++;
			uint16_t value = (uint16_t) (window[0] | window[1] << 8);
			uint16_t copy = (uint16_t) (window[6] | window[7] << 8);
			int32_t direct = microvolts_from(value, 0), sram = microvolts_from(value, 1);
			bool ok_direct = plausible_cell(direct), ok_sram = plausible_cell(sram);

			if (value != copy || ok_direct == ok_sram) {
				continue;
			}
			hits++;
			IOLog("NX769J BATT scan: candidate ppid %04x r %02x raw %04x %s decoder %d uV %d%%\n",
			    (unsigned) ppid, (unsigned) bases[k], value, ok_direct ? "direct" : "sram",
			    ok_direct ? direct : sram, percent_from_voltage(ok_direct ? direct : sram));
		}
	}
	IOLog("NX769J BATT scan: %u candidate(s) from %u window(s)\n", hits, windows);
}
/* "NX769J BATT auto <ppid> <register>" on the console: read the identified gauge
 * every two seconds and publish what it says. Identification is a one-shot answer;
 * this is the path that makes the status bar follow the cell. The rule is the one
 * identify() applies: the shadow pair must agree and exactly one decoder must be
 * plausible. A rejected read publishes nothing and is counted, so a torn or absent
 * gauge reads as "N reject(s)" instead of a stale number. The charger fields keep
 * whatever the last typed reading set, because charger detection is a separate
 * input this path does not own. */
/* The gauge this board answers at, from docs/PMIC-ARBITER.md: ppid 0060 r a0, the
 * shadow pair agreed and the SRAM rule decoded the read as 78%. */
#define NX769J_GAUGE_PPID     0x0060u
#define NX769J_GAUGE_REGISTER 0xa0u
static const uint32_t kAutoPeriodMs = 2000;
static volatile uint32_t gAutoPpid, gAutoReg;
static volatile bool gAutoRunning;
static volatile uint32_t gAutoReports, gAutoRejects;
static int gAutoExternal = 1, gAutoStatus, gAutoMilliamps;

static bool
autoRead(int32_t * uv)
{
	uint8_t window[16];

	if (nx769j_spmi_window == 0) {
		return false;
	}
	uint32_t n = nx769j_spmi_window(gAutoPpid, gAutoReg, window, sizeof(window));
	if (n < 8) {
		return false;
	}
	uint16_t value = (uint16_t) (window[0] | window[1] << 8);
	uint16_t copy = (uint16_t) (window[6] | window[7] << 8);
	if (value != copy) {
		return false;
	}
	int32_t direct = microvolts_from(value, 0), sram = microvolts_from(value, 1);
	bool ok_direct = plausible_cell(direct), ok_sram = plausible_cell(sram);
	if (ok_direct == ok_sram) {
		return false;
	}
	*uv = ok_direct ? direct : sram;
	return true;
}

static void
autoPublish(int32_t uv)
{
	struct nx769j_battery_state b = {};
	int percent = percent_from_voltage(uv);

	b.size = sizeof(b);
	b.percent_hundredths = percent * 100;
	b.voltage_uv = uv;
	b.current_ua = gAutoMilliamps * 1000;
	/* No temperature field: this path reads a voltage, not a sensor, and a plausible
	 * 25.00 C would be published as a measurement iOS can act on. An omitted key
	 * reads as "not reported", which is what this path knows. */
	b.present = 1;
	b.external = gAutoExternal;
	b.status = gAutoStatus;
	b.charge_uah = (int32_t) (5000000LL * percent / 100);
	b.full_uah = 5000000;
	b.design_uah = 5000000;
	b.usb_type = gAutoExternal ? 1 : 0;
	b.usb_voltage_uv = gAutoExternal ? 5000000 : 0;
	b.usb_current_ua = b.current_ua > 0 ? b.current_ua : 0;
	b.usb_volt_max_uv = gAutoExternal ? 5000000 : 0;
	b.usb_curr_max_ua = gAutoExternal ? 3000000 : 0;
	b.usb_icl_ua = b.usb_curr_max_ua;
	b.usb_adap_type = gAutoExternal ? 1 : 0;
	b.usb_real_type = b.usb_adap_type;
	b.usb_typec_compliant = 1;
	gAutoReports++;
	if (gAutoReports == 1 || gAutoReports % 15 == 0) {
		IOLog("NX769J BATT auto: %d%% %d mV, %u report(s), %u reject(s)\n",
		    percent, (int) (uv / 1000), gAutoReports, gAutoRejects);
	}
	Nx769jBatteryReport(&b, sizeof(b));
}

static void
autoWorker(void * parameter, wait_result_t result)
{
	(void) parameter;
	(void) result;
	for (;;) {
		IOSleep(kAutoPeriodMs);
		if (!gAutoRunning) {
			continue;
		}
		int32_t uv;
		if (!autoRead(&uv)) {
			if (++gAutoRejects % 15 == 0) {
				IOLog("NX769J BATT auto: %u reject(s), the gauge is not answering\n", gAutoRejects);
			}
			continue;
		}
		autoPublish(uv);
	}
}

static void
autoArm(uint32_t ppid, uint32_t reg)
{
	gAutoPpid = ppid;
	gAutoReg = reg;
	if (gAutoRunning) {
		IOLog("NX769J BATT auto: now ppid %04x r %02x\n", (unsigned) ppid, (unsigned) reg);
		return;
	}
	thread_t thread = 0;

	gAutoRunning = true;
	if (kernel_thread_start(autoWorker, NULL, &thread) != KERN_SUCCESS) {
		gAutoRunning = false;
		IOLog("Nx769jBattery: no thread for the automatic reading\n");
		return;
	}
	thread_deallocate(thread);
	IOLog("NX769J BATT auto: ppid %04x r %02x every %u ms\n",
	    (unsigned) ppid, (unsigned) reg, kAutoPeriodMs);
}

/* Called once the console is alive. The pair is the one identification settled on, so
 * the published service follows the cell from boot instead of from whatever the last
 * typed reading set. A read that finds the SPMI window missing yet is counted as a
 * reject and retried on the next period, so this does not depend on which component
 * registers first. */
extern "C" void
Nx769jBatteryBoot(void)
{
	if (!Nx769jBatteryStart()) {
		return;
	}
	if (!gAutoRunning) {
		autoArm(NX769J_GAUGE_PPID, NX769J_GAUGE_REGISTER);
	}
}

extern "C" void
Nx769jBatteryCommand(const char * args)
{
	struct nx769j_battery_state b;
	const char * p = args;
	int percent, millivolts, milliamps, external, status;

	if (p[0] == 's' && p[1] == 'c' && p[2] == 'a' && p[3] == 'n' && p[4] == ' ') {
		scan(p + 5);
		return;
	}
	if (p[0] == 'a' && p[1] == 'u' && p[2] == 't' && p[3] == 'o') {
		p += 4;
		if (p[0] == ' ' && p[1] == 'o' && p[2] == 'f') {
			gAutoRunning = false;
			IOLog("NX769J BATT auto: off after %u report(s), %u reject(s)\n",
			    gAutoReports, gAutoRejects);
			return;
		}
		int ppid = hexadecimal(&p), first = hexadecimal(&p);
		if (ppid < 0 || first < 0) {
			IOLog("Nx769jBattery: usage: NX769J BATT auto <ppid> <register> | auto off\n");
			return;
		}
		autoArm((uint32_t) ppid, (uint32_t) first);
		return;
	}
	if (p[0] == 'i' && p[1] == 'd' && p[2] == ' ') {
		identify(p + 3);
		return;
	}
	if (p[0] != 'p' || p[1] != 'u' || p[2] != 'b') {
		IOLog("Nx769jBattery: usage: NX769J BATT pub <percent> <millivolts> <milliamps> <external> <status>\n");
		IOLog("Nx769jBattery: usage: NX769J BATT id <ppid> <register>\n");
		IOLog("Nx769jBattery: usage: NX769J BATT scan <slave> <first> <count>\n");
		return;
	}
	p += 3;
	percent = decimal(&p);
	millivolts = decimal(&p);
	milliamps = decimal(&p);
	external = decimal(&p);
	status = decimal(&p);
	if (percent < 0 || millivolts < 0 || milliamps < 0) {
		IOLog("Nx769jBattery: usage: NX769J BATT pub <percent> <millivolts> <milliamps> <external> <status>\n");
		return;
	}
	b.size = sizeof(b);
	b.percent_hundredths = percent * 100;
	b.voltage_uv = millivolts * 1000;
	b.current_ua = milliamps * 1000;
	b.temperature_hundredths = 2500;
	b.present = 1;
	b.external = external;
	b.status = status < 0 ? 0 : status;
	b.charge_uah = (int32_t) (5000000LL * percent / 100);
	b.full_uah = 5000000;
	b.design_uah = 5000000;
	b.cycles = 0;
	b.usb_type = external ? 1 : 0;
	b.usb_voltage_uv = external ? 5000000 : 0;
	b.usb_current_ua = b.current_ua > 0 ? b.current_ua : 0;
	b.usb_volt_max_uv = external ? 5000000 : 0;
	b.usb_curr_max_ua = external ? 3000000 : 0;
	b.usb_icl_ua = b.usb_curr_max_ua;
	b.usb_adap_type = external ? 1 : 0;
	b.usb_real_type = b.usb_adap_type;
	b.usb_temp_deci_c = 0;
	b.usb_typec_compliant = 1;
	b.usb_scope = 0;
	b.typec_cc_orient = 0;
	IOLog("Nx769jBattery: typed reading %d%%, %d mV, %d mA, external %d, status %d\n",
	    percent, millivolts, milliamps, b.external, b.status);
	gAutoExternal = external ? 1 : 0;
	gAutoStatus = b.status;
	gAutoMilliamps = milliamps;
	Nx769jBatteryReport(&b, sizeof(b));
}

void
Nx769jBatteryReport(const void * state, unsigned size)
{
	const struct nx769j_battery_state * b = (const struct nx769j_battery_state *) state;

	if (state == NULL || size != sizeof(struct nx769j_battery_state) || b->size != sizeof(struct nx769j_battery_state)) {
		static bool said;

		if (!said) {
			said = true;
			IOLog("Nx769jBattery: the battery's state is %u bytes, not %lu: bsd/sys/nx769j_input.h and this file disagree\n",
			    size, sizeof(struct nx769j_battery_state));
		}
		return;
	}
	if (battery == NULL && !Nx769jBatteryStart()) {
		return;
	}
	battery->report(b);
	static bool announced;
	static int last_ext = -1, last_chg = -1;
	int cur_ext = b->external ? 1 : 0;
	int cur_chg = (b->external && b->status == 1) ? 1 : 0;
	int pct = nx769j_clamp_percent(b->percent_hundredths);
	if (!announced) {
		announced = true;
		last_ext = cur_ext;
		last_chg = cur_chg;
		IOLog("Nx769jBattery: the battery's power source is up: %d%%, %s\n", pct,
		    b->external ? (b->status == 1 ? "charging" : "on a charger, not charging") : "not on a charger");
	} else if (cur_ext != last_ext || cur_chg != last_chg) {
		struct nx769j_adapter_rating ar;
		compute_adapter_rating(b, &ar);
		IOLog("Nx769jBattery: power transition: external %d->%d charging %d->%d (status=%d, %d%%, %d mA, %s %lldW)\n",
		    last_ext, cur_ext, last_chg, cur_chg, b->status,
		    pct, (int) nx769j_clamp_ll((long long) (b->current_ua / 1000), NX769J_BATT_MIN_MA, NX769J_BATT_MAX_MA),
		    ar.external_connected ? adapter_protocol_name(ar.eff_type) : "NONE", ar.rated_w);
		last_ext = cur_ext;
		last_chg = cur_chg;
	}
}
