// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "GoodixDigitizer.h"

namespace nx769j_touch {

// Single writer in the Goodix worker. Keep durations in Mach ticks until the
// heartbeat so that an active finger does not cause a division on each poll.
struct TouchInterval {
	uint64_t sum, peak;
	unsigned count;
	void add(uint64_t start, uint64_t end) {
		if (!start || end < start) return;
		const uint64_t delta = end - start;
		sum += delta;
		if (peak < delta) peak = delta;
		++count;
	}
};

struct TouchWindow {
	TouchInterval pollGap, sampleGap, hidGap;
	TouchInterval pollSample, sampleHid, pollHid;
	unsigned polls, samples, accepted, updates;
};

struct TouchRate {
	TouchWindow window;
	uint64_t lastPoll, lastSample, lastHid;
	uint16_t sampleMask, hidMask;
	uint16_t x[kMaxContacts], y[kMaxContacts];

	void poll(uint64_t now) {
		window.pollGap.add(lastPoll, now);
		lastPoll = now;
		++window.polls;
	}

	// Only compare samples within a gesture. Empty reports and controller
	// resets break both histories even if HID initially refuses a lift.
	void sample(uint64_t now, uint16_t mask) {
		hidMask &= mask;
		if (!hidMask) lastHid = 0;
		if (mask) {
			++window.samples;
			window.pollSample.add(lastPoll, now);
			if (mask & sampleMask) window.sampleGap.add(lastSample, now);
		}
		sampleMask = mask;
		lastSample = now;
	}

	// Called only for a successful submit of a new sensor frame. Exclude
	// stationary repeats, lift-only reports and reordered fingers from the
	// cross-thread timestamp. Compare the actual 15-bit report coordinates.
	bool delivered(uint64_t now, const ContactFrame &frame) {
		bool changed = false;
		for (unsigned i = 0; i < frame.count; ++i) {
			const auto &p = frame.points[i];
			const uint16_t px = DigitizerReport::normalize(p.x, 1116 * 16);
			const uint16_t py = DigitizerReport::normalize(p.y, 2480 * 16);
			if (!(hidMask & (1u << p.id)) || x[p.id] != px || y[p.id] != py) changed = true;
			x[p.id] = px;
			y[p.id] = py;
		}
		if (frame.count) {
			++window.accepted;
			if (changed) ++window.updates;
			if (frame.mask & hidMask) window.hidGap.add(lastHid, now);
			window.sampleHid.add(lastSample, now);
			window.pollHid.add(lastPoll, now);
			lastHid = now;
		}
		hidMask = frame.mask;
		return changed;
	}
};
} // namespace nx769j_touch
