// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J Goodix GT9916R (Berlin-D). Bus and power are in GoodixBus.cpp.
// 20F66 uses SweetHID. 24A446 uses one original IOHIDDevice report per frame.
//
// Start: vote L14B, power the chip in the vendor order, run the Berlin
// handshake (0xAA x8 to 0x10000, read back), read the version block (0x10014) and the IC info (0x10070) for the touch
// data address, then start a kernel thread that polls the interrupt latch and reads the event block:
//   header 8 bytes: status (bit 7 touch, bit 6 request), -, request_type (low nibble = contact count), -, checksum
//   contact 8 bytes: status (id 7:4, type 3:0), -, x, y, width (little endian), then a 16-bit byte-sum checksum
// and writes 0 to the status byte to acknowledge it (mainline goodix_berlin_core.c follows the same layout).
//
// Coordinates: the controller reports 16 units per panel pixel (goodix,panel-max-x/y 17856 x 39680 on the 1116 x 2480
// panel). Only 20F66 offsets the 1125 x 2436 canvas by (4, -22).
#include "GoodixBus.h"
#include "GoodixContacts.h"
#ifdef NX769J_HID_27
#include "GoodixDigitizer.h"
#include "../display/Nx769jCanvas.h"
#include "GoodixSwipe.h"
#include "Nx769jTouchRate.h"
#include <mach/mach_time.h>
#endif

#include <stdarg.h>
#include <string.h>
#include <IOKit/IOLib.h>
#include <pexpert/pexpert.h>

extern "C" {
kern_return_t kernel_thread_start(thread_continue_t continuation, void *parameter, thread_t *new_thread);
void thread_deallocate(thread_t thread);
#ifdef NX769J_HID_27
#if defined(KERNEL)
unsigned nx769j_hot_profile(void);
void nx769j_motion_snapshot(uint32_t *);
#else
static unsigned nx769j_hot_profile(void) { return 0; }
#endif
void nx769j_opp_touch(uint64_t now);
#if defined(NX769J_TB_BRIDGE) && NX769J_TB_BRIDGE
void tb710fu_interaction_started(uint64_t);
#endif
uint32_t nx769j_gop_copy_number(void);
int nx769j_hid_touch(const uint8_t *report, unsigned size);
uint32_t nx769j_ui_trace_active(void);
#if defined(KERNEL) || defined(NX769J_SWIPE_FIXTURE)
uint64_t nx769j_swipe_poll(void);
#else
static uint64_t nx769j_swipe_poll(void) { return 0; }
#endif
#else
void sweet_hid_touch(int finger, int down, int x, int y);
void nx769j_dvfs_touch(void);
#endif
void nx769j_touch_start(void);
void nx769j_touch_report(void);
}

namespace nx769j_touch {
namespace {
constexpr unsigned kLines = 12, kWidth = 168;
constexpr uint32_t kBootOption = 0x10000, kVersion = 0x10014, kIcInfo = 0x10070;
constexpr unsigned kHeader = 8, kInitial = kHeader + 2 * kContact + kChecksum;
#ifndef NX769J_HID_27
constexpr int kUnitsPerPixel = 16, kPanelW = 1116, kPanelH = 2480, kCanvasW = 1125, kCanvasH = 2436;
constexpr int kOffX = (kCanvasW - kPanelW) / 2, kOffY = (kCanvasH - kPanelH) / 2;
#endif
constexpr unsigned kIdlePollMs = 4, kActivePollMs = 1;

char gLines[kLines][kWidth];
unsigned gCount;
uint32_t gTouchAddr;
// Counters for the heartbeat line.
volatile uint32_t gPolls, gFrames, gContacts, gBadHead, gBadData, gResets, gDowns;
volatile int gLastX = -1, gLastY = -1;
volatile unsigned gTouchStop, gTouchWorkerReady;

size_t hex(char *out, size_t room, const uint8_t *buf, size_t len)
{
	size_t at = 0;
	for (size_t i = 0; i < len && at + 3 < room; i++) {
		at += (size_t)snprintf(out + at, room - at, "%02x", buf[i]);
	}
	return at;
}

bool handshake()
{
	uint8_t confirm[8], back[8] = {0};
	memset(confirm, 0xaa, sizeof(confirm));
	for (int tries = 0; tries < 5; tries++) {
		spi_write(kBootOption, confirm, sizeof(confirm));
		spi_read(kBootOption, back, sizeof(back));
		if (!memcmp(confirm, back, sizeof(back))) {
			return true;
		}
		IOSleep(5);
	}
	char text[32];
	hex(text, sizeof(text), back, sizeof(back));
	line("handshake FAIL (%s)", text);
	return false;
}

bool read_version()
{
	uint8_t ver[28] = {0};                                         // rom_pid[6] rom_vid[3] . patch_pid[8] patch_vid[4] ...
	spi_read(kVersion, ver, sizeof(ver));
	char pid[9] = {0};
	for (unsigned i = 0; i < 8; i++) {
		pid[i] = (ver[10 + i] >= 0x20 && ver[10 + i] < 0x7f) ? (char)ver[10 + i] : '.';
	}
	line("chip %.6s patch %s vid %02x%02x%02x%02x sensor %u%s", reinterpret_cast<const char *>(ver), pid, ver[18],
	    ver[19], ver[20], ver[21], ver[23], sum_ok(ver, sizeof(ver)) ? "" : " (checksum bad)");
	return sum_ok(ver, sizeof(ver)) && !memcmp(ver, "BERLIN", 6) && !memcmp(ver + 10, "9916R", 5);
}

// IC info: le16 length, version block (16), feature block (10), drv/sen/button/force counts (4), then five
// count-prefixed le16 arrays, then the misc block whose touch_data_addr sits 44 bytes in.
uint32_t read_touch_addr()
{
	static uint8_t info[1024];
	spi_read(kIcInfo, info, 2);
	unsigned length = le16(info);
	if (length < 64 || length > sizeof(info)) {
		line("ic info length %u invalid", length);
		return 0;
	}
	spi_read(kIcInfo, info, length);
	if (!sum_ok(info, length)) {
		line("ic info checksum bad (length %u)", length);
		return 0;
	}
	unsigned offset = 2 + 16 + 10 + 4;
	for (int array = 0; array < 5; array++) {
		if (offset >= length) {
			break;
		}
		offset += 1 + 2u * info[offset];
	}
	if (offset + 48 > length) {
		line("ic info misc block out of range (offset %u length %u)", offset, length);
		return 0;
	}
	uint32_t addr = le32(info + offset + 44);
	line("ic info %u bytes: drv %u sen %u, touch data 0x%x", length, info[28], info[29], addr);
#ifdef NX769J_HID_27
	// Only acknowledge the event buffer observed on this NX769J. Never use
	// an unknown controller's suggestion as a write address.
	if (info[28] != 18 || info[29] != 40 || addr != 0x10308) return 0;
#endif
	return addr;
}

#ifdef NX769J_HID_27
DigitizerDelivery delivery;
TouchRate rate{};
uint64_t lastTouchAbs;
// The Goodix worker publishes one word for readers on other CPUs. An
// active contact has no deadline. A lift publishes its time in Mach ticks.
uint64_t physicalContact;

unsigned long long micros(uint64_t ticks)
{
	uint64_t ns = 0;
	absolutetime_to_nanoseconds(ticks, &ns);
	return ns / 1000;
}

void report_rate()
{
	auto &w = rate.window;
	if (w.samples) {
		auto avg = [](const TouchInterval &t) { return t.count ? micros(t.sum) / t.count : 0ULL; };
		printf("NX769J TOUCH rate polls=%u samples=%u accepted=%u updates=%u "
		    "poll_gap_us=%u/%llu/%llu sample_gap_us=%u/%llu/%llu hid_gap_us=%u/%llu/%llu\n",
		    w.polls, w.samples, w.accepted, w.updates,
		    w.pollGap.count, avg(w.pollGap), micros(w.pollGap.peak),
		    w.sampleGap.count, avg(w.sampleGap), micros(w.sampleGap.peak),
		    w.hidGap.count, avg(w.hidGap), micros(w.hidGap.peak));
		printf("NX769J TOUCH latency poll_sample_us=%u/%llu/%llu sample_hid_us=%u/%llu/%llu "
		    "poll_hid_us=%u/%llu/%llu\n",
		    w.pollSample.count, avg(w.pollSample), micros(w.pollSample.peak),
		    w.sampleHid.count, avg(w.sampleHid), micros(w.sampleHid.peak),
		    w.pollHid.count, avg(w.pollHid), micros(w.pollHid.peak));
	}
	w = {};
}

bool send_report(const DigitizerReport &report)
{
	if (nx769j_logical_canvas()) {
		auto logical = report;
		if (logical.count() > kMaxContacts) return false;
		for (unsigned i = 0; i < logical.count(); ++i) {
			auto *p = logical.bytes + 3 + 6 * i;
			const auto x = NxCanvas::hidX(uint16_t(p[0] | (uint16_t(p[1]) << 8)));
			p[0] = uint8_t(x);
			p[1] = uint8_t(x >> 8);
		}
		return nx769j_hid_touch(logical.bytes, sizeof(logical.bytes));
	}
	return nx769j_hid_touch(report.bytes, sizeof(report.bytes));
}

// Only the Goodix poll thread sends HID reports, including synthetic ones.
// Preserve the existing delivery queue so a rejected lift is retried before
// the corresponding ID can be used for either kind of input.
// Like the DPSK motion windows, measure from accepted down to accepted
// lift. Do not log each physical move or count a blank as a visible frame.
struct MotionWindow {
	uint32_t start[4], logged;
	uint64_t began;
	bool live;
	void update(bool active, bool valid, uint64_t now, unsigned token) {
#if defined(KERNEL)
		if (!valid) { live = false; return; }
		if (active == live || logged >= 64) return;
		live = active;
		if (active) {
			began = now;
			nx769j_motion_snapshot(start);
			return;
		}
		uint32_t end[4];
		nx769j_motion_snapshot(end);
		printf("NX769J motion n=%u replay=%u start_us=%llu end_us=%llu accepted=%u retired=%u copies=%u blanks=%u\n",
		    ++logged, token, micros(began), micros(now), end[0]-start[0], end[1]-start[1],
		    end[2]-start[2], end[3]-start[3]);
#else
		(void)active; (void)valid; (void)now; (void)token;
#endif
	}
};
MotionWindow motion{};
struct Replay {
	SwipePath path;
	uint64_t armedUntil, began;
	unsigned id, samples, next, x, y;
	uint32_t trace;
	uint64_t traceUntil;

	void reply(unsigned token, const char *event, unsigned count) {
		printf("NX769J SWIPE id=%u event=%s us=%llu samples=%u\n", token, event,
		    micros(mach_absolute_time()), count);
	}

	void point(unsigned phase, unsigned long long us) {
		printf("NX769J TL p id=%u phase=%u x=%u y=%u us=%llu\n", id, phase, x, y, us);
	}

	void stop(bool cancel) {
		if (cancel) {
			armedUntil = 0;
			__atomic_store_n(&trace, 0, __ATOMIC_RELEASE);
		}
		if (!id) return;
		bool lifted = delivery.submit(ContactFrame{}, send_report);
		const auto stamp = mach_absolute_time();
		auto done = micros(stamp);
		motion.update(false, lifted && !cancel, stamp, id);
		if (!lifted) {
			armedUntil = 0;
			__atomic_store_n(&trace, 0, __ATOMIC_RELEASE);
			cancel = true;
		}
		if (!cancel) {
			armedUntil = done + 60000000;
			__atomic_store_n(&traceUntil, done + 2000000, __ATOMIC_RELEASE);
		}
		point(cancel ? 4 : 3, done);
		reply(id, cancel ? "cancel" : "end", samples + unsigned(lifted));
		id = 0;
	}

	void tick(uint64_t word, bool physical) {
		const auto now = micros(mach_absolute_time());
		if (!id && __atomic_load_n(&trace, __ATOMIC_RELAXED) && now >= traceUntil)
			__atomic_store_n(&trace, 0, __ATOMIC_RELEASE);
		if (word) {
			const unsigned token = unsigned((word >> 4) & 0x3fffffff);
			const unsigned op = unsigned(word & 15);
			if (op == NX_SWIPE_CANCEL && (!token || token == id)) {
				stop(true);
				return;
			}
			if (id || physical || delivery.pending || delivery.delivered.count) {
				reply(token, "busy", 0);
			} else if (op == NX_SWIPE_PING) {
				armedUntil = now + 60000000;
				reply(token, "ready", 0);
			} else if (!token || now >= armedUntil || !SwipePath::get(op).duration()) {
				reply(token, "refused", 0);
			} else {
				path = SwipePath::get(op);
				id = token;
				samples = next = 0;
				began = now;
			}
		}
		if (!id || now - began < next) return;
		if (now - began > path.duration() + 50000) {
			stop(true);
			return;
		}
		// Skip missed ticks instead of bursting through stale coordinates.
		const unsigned at = now - began >= path.duration() ? path.duration() :
		    unsigned(now - began) / 8000 * 8000;
		const unsigned px = path.position(path.x0, path.x1, at);
		const unsigned py = path.position(path.y0, path.y1, at);
		ContactFrame frame{};
		frame.points[0] = {0, uint16_t((px * (1116 * 16 - 1) + 500) / 1000),
		    uint16_t((py * (2480 * 16 - 1) + 500) / 1000)};
		frame.count = frame.mask = 1;
		if (!delivery.submit(frame, send_report)) {
			if (samples) stop(true);
			else {
				reply(id, "refused", 0);
				id = 0;
				armedUntil = 0;
			}
			return;
		}
		const auto done = mach_absolute_time();
		__atomic_store_n(&lastTouchAbs, done, __ATOMIC_RELEASE);
		if (!samples) {
			motion.update(true, true, done, id);
			traceUntil = began + path.duration() + 2050000;
			__atomic_store_n(&trace, id, __ATOMIC_RELEASE);
#if defined(NX769J_TB_BRIDGE) && NX769J_TB_BRIDGE
			tb710fu_interaction_started(done);
#endif
		}
		x = px;
		y = py;
		point(++samples == 1 ? 1 : 2, micros(done));
		nx769j_opp_touch(done);
		if (at == path.duration()) stop(false);
		else next = at + 8000 < path.duration() ? at + 8000 : path.duration();
	}
};
Replay replay{};

void publish(ContactTracker &contacts, const ContactFrame &frame, bool reset = false)
{
	// Real input always wins. A valid sensor report also disarms the host.
	if (frame.count || reset) replay.stop(true);
	else if (replay.id) return;
	static EdgeContact edges[kMaxContacts];
	static unsigned logged;
	const uint64_t now = mach_absolute_time();
	if (!reset && frame.count)
		__atomic_store_n(&physicalContact, UINT64_MAX, __ATOMIC_RELEASE);
	else if (__atomic_load_n(&physicalContact, __ATOMIC_RELAXED) == UINT64_MAX)
		__atomic_store_n(&physicalContact, now, __ATOMIC_RELEASE);
	rate.sample(now, reset ? 0 : frame.mask);
	DigitizerReport report;
	contacts.update(frame, [&](const Contact &contact, bool down, bool first) {
		report.append(contact, down);
		if (first) gDowns = gDowns + 1;
		if (down) {
			gContacts = gContacts + 1;
			gLastX = contact.x / 16;
			gLastY = contact.y / 16;
			edges[contact.id].observe(contact, first, now);
		}
	});
	if (!report.count()) return;
	bool accepted = delivery.submit(frame, send_report);
	motion.update(frame.count != 0, accepted && !reset, mach_absolute_time(), 0);
	if (accepted && !reset) {
		const uint64_t done = mach_absolute_time();
#if defined(NX769J_TB_BRIDGE) && NX769J_TB_BRIDGE
		const bool first = !rate.hidMask;
#endif
		if (rate.delivered(done, delivery.delivered)) {
			__atomic_store_n(&lastTouchAbs, done, __ATOMIC_RELEASE);
#if defined(NX769J_TB_BRIDGE) && NX769J_TB_BRIDGE
			if (first) tb710fu_interaction_started(done);
#endif
		}
		if (delivery.delivered.count) nx769j_opp_touch(now);
	}
	for (unsigned i = 0; i < report.count(); ++i) {
		const auto *finger = report.bytes + 1 + 6 * i;
		EdgeContact &edge = edges[finger[1]];
		if (!edge.active) continue;
		if (!accepted) edge.missed++;
		if (finger[0] & 1) continue;
		edge.active = false;
		if (logged >= 16) continue;
		logged++;
		uint64_t elapsed = 0;
		absolutetime_to_nanoseconds(now - edge.began, &elapsed);
		printf("NX769J EDGE id=%u start=%u,%u end=%u,%u up=%u moves=%u ms=%u missed=%u reset=%u copy=%u\n",
		    unsigned(finger[1]), edge.startX, edge.startY, unsigned(contact_word(finger + 2)) * 1116 / 32768,
		    unsigned(contact_word(finger + 4)) * 2480 / 32768, edge.startY - edge.lowestY, edge.moves,
		    unsigned(elapsed / 1000000), edge.missed, unsigned(reset), nx769j_gop_copy_number());
	}
}
#else
int canvas_x(int raw) { return raw / kUnitsPerPixel + kOffX; }
int canvas_y(int raw) { return raw / kUnitsPerPixel + kOffY; }

void deliver(const Contact &contact, bool down, bool first)
{
	const int x = canvas_x(contact.x), y = canvas_y(contact.y);
	if (down) {
		gLastX = x;
		gLastY = y;
		gContacts = gContacts + 1;
	}
	if (first) {
		gDowns = gDowns + 1;
		nx769j_dvfs_touch();
	}
	sweet_hid_touch(int(contact.id), down, x, y);
}

void publish(ContactTracker &contacts, const ContactFrame &frame, bool = false)
{
	contacts.update(frame, deliver);
}
#endif

void handle_event(ContactTracker &contacts)
{
	static uint8_t buf[kHeader + kMaxContacts * kContact + kChecksum];
	spi_read(gTouchAddr, buf, kInitial);
	if (buf[0] == 0) {
		return;
	}
	const uint8_t zero = 0;
	if (!sum_ok(buf, kHeader)) {
		gBadHead = gBadHead + 1;
		spi_write(gTouchAddr, &zero, 1);
		return;
	}
	gFrames = gFrames + 1;
	if (buf[0] & 0x80) {
		const unsigned n = buf[2] & 0x0f;
		size_t size = kInitial;
		if (n > 2 && n <= kMaxContacts) {
			const size_t extra = (n - 2) * kContact;
			spi_read(gTouchAddr + kInitial, buf + kInitial, extra);
			size += extra;
		}
		ContactFrame frame;
		if (!decode_contacts(buf + kHeader, size - kHeader, n, frame)) {
			gBadData = gBadData + 1;
		} else {
			publish(contacts, frame);
		}
	}
	if ((buf[0] & 0x40) && buf[2] == 3) {                          // request: reset
		publish(contacts, ContactFrame{}, true);
		gResets = gResets + 1;
		chip_reset_pulse();
	}
	spi_write(gTouchAddr, &zero, 1);
}

void worker(void *, wait_result_t)
{
	ContactTracker contacts;
#ifdef NX769J_HID_27
	unsigned warm = 0;
#endif
	for (;;) {
		if (__atomic_load_n(&gTouchStop, __ATOMIC_ACQUIRE)) break;
		gPolls = gPolls + 1;
#ifdef NX769J_HID_27
		delivery.retry(send_report);
		if (gPolls % 2500 == 0) {
			report_rate();
			nx769j_touch_report();
			printf("NX769J TOUCH delivery presses=%u lifts=%u active=%u pending=%x refused=%u retries=%u\n",
			    delivery.presses, delivery.lifts, delivery.delivered.count, unsigned(delivery.pending),
			    delivery.refused, delivery.retries);
		}
		rate.poll(mach_absolute_time());
#endif
		bool active = irq_pending();
		if (active) handle_event(contacts);
#ifdef NX769J_HID_27
		replay.tick(nx769j_swipe_poll(), contacts.touching());
		active = active || replay.id;
		// Keep rapid polling through a lift and the next finger landing.
		// Return to the original idle interval after a short quiet window.
		if (nx769j_hot_profile() & 1u) {
			if (active || contacts.touching()) warm = 96;
			else if (warm) --warm;
			if (warm) {
				IOSleep(kActivePollMs);
				continue;
			}
		} else warm = 0;
#endif
		IOSleep(active || contacts.touching() ? kActivePollMs : kIdlePollMs);
	}
	__atomic_store_n(&gTouchWorkerReady, 0u, __ATOMIC_RELEASE);
	thread_terminate(current_thread());
}

void start()
{
	static unsigned started;
	if (started) return;
	started = 1;
	if (!bus_init() || !avdd_on()) {
		line("bus or L14B unavailable");
		return;
	}
	chip_power(true);
	if (!handshake()) {
		chip_power(false);
		return;
	}
	IOSleep(100);                                                   // the firmware finishes booting
#ifdef NX769J_HID_27
	if (!read_version()) {
		line("unexpected version, stopping");
		chip_power(false);
		return;
	}
#else
	read_version();
#endif
	gTouchAddr = read_touch_addr();
	if (!gTouchAddr) {
		line("unverified event buffer, stopping");
		chip_power(false);
		return;
	}
	const uint8_t zero = 0;
	spi_write(gTouchAddr, &zero, 1);
	thread_t thread;
	__atomic_store_n(&gTouchStop, 0u, __ATOMIC_RELEASE);
	if (kernel_thread_start(worker, nullptr, &thread) != KERN_SUCCESS) {
		line("worker thread not started");
		chip_power(false);
		return;
	}
	thread_deallocate(thread);
	__atomic_store_n(&gTouchWorkerReady, 1u, __ATOMIC_RELEASE);
	line("running: irq level %d", irq_level());
}
} // namespace

void line(const char *fmt, ...)
{
	va_list ap;
	va_start(ap, fmt);
	char *out = gLines[gCount < kLines ? gCount : kLines - 1];
	vsnprintf(out, kWidth, fmt, ap);
	va_end(ap);
	if (gCount < kLines) {
		gCount++;
	}
	printf("NX769J TOUCH %s\n", out);
}

} // namespace nx769j_touch

#ifdef NX769J_HID_27
extern "C" uint32_t nx769j_ui_trace_active(void)
{
	return __atomic_load_n(&nx769j_touch::replay.trace, __ATOMIC_ACQUIRE);
}

extern "C" uint64_t nx769j_last_touch_abs(void)
{
	return __atomic_load_n(&nx769j_touch::lastTouchAbs, __ATOMIC_ACQUIRE);
}

extern "C" bool nx769j_touch_busy(void)
{
	const uint64_t physical = __atomic_load_n(&nx769j_touch::physicalContact, __ATOMIC_ACQUIRE);
	if (physical == UINT64_MAX) return true;
	const uint64_t movement = nx769j_last_touch_abs();
	const uint64_t last = physical > movement ? physical : movement;
	if (!last) return false;
	const uint64_t now = mach_absolute_time();
	if (now < last) return true;
	uint64_t ns = 0;
	absolutetime_to_nanoseconds(now - last, &ns);
	return ns < 250000000ULL;
}
#endif

extern "C" void
nx769j_touch_start(void)
{
#ifdef NX769J_HID_27
	int enabled = 0;
	if (!PE_parse_boot_argn("nx769j-touch", &enabled, sizeof(enabled)) || enabled != 1) return;
#else
	int enabled = 1;
	PE_parse_boot_argn("nx769j-touch", &enabled, sizeof(enabled));
	if (!enabled) return;
#endif
	nx769j_touch::start();
}

extern "C" void
nx769j_touch_report(void)
{
	using namespace nx769j_touch;
#ifndef NX769J_HID_27
	for (unsigned i = 0; i < gCount; i++) {
		printf("NX769J TOUCH %s\n", gLines[i]);
	}
#endif
	if (gTouchAddr) {
		printf("NX769J TOUCH polls %u frames %u contacts %u downs %u bad %u/%u resets %u last %d,%d irq %d\n", gPolls,
		    gFrames, gContacts, gDowns, gBadHead, gBadData, gResets, gLastX, gLastY, irq_level());
	}
}

extern "C" int nx769j_touch_ready(void)
{
	return nx769j_touch::gTouchAddr != 0 &&
	    __atomic_load_n(&nx769j_touch::gTouchWorkerReady, __ATOMIC_ACQUIRE);
}

extern "C" uint32_t nx769j_touch_polls(void)
{
	return __atomic_load_n(&nx769j_touch::gPolls, __ATOMIC_ACQUIRE);
}

extern "C" void nx769j_touch_stop(void)
{
	__atomic_store_n(&nx769j_touch::gTouchStop, 1u, __ATOMIC_RELEASE);
}
