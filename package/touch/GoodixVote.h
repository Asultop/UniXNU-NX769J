// SPDX-License-Identifier: BSD-2-Clause-Patent
// One synchronous L14B vote on the shared apps RSC. See docs/official-adsp-rails.md.
#pragma once
#include <stdint.h>
#include "../battery/adsp/Drv2.h"

namespace nx769j_touch {

template<class Bus>
class GoodixVote {
	using Drv2 = nx769j_power::Drv2;
	static constexpr unsigned MaxPolls = 10000, PollUs = 10;
	static constexpr unsigned IrqEnable = 0xd00, IrqStatus = 0xd04, IrqClear = 0xd08, Stride = 0x2a0;
	static constexpr uint32_t Mode = 1u << 16, Trigger = 1u << 24, Write = 0x10108, Done = 0x10100;
	// qcom_rpmh.ko .data+0xa28 (v3) and +0xa84 (v2), in bytes.
	struct Layout { unsigned wait, control, idle, enable, message, stride; } r{};
	struct Command { uint32_t message, address, data; };
	Bus &bus;
	Drv2 &lock;
	uint32_t id = 0, bit = 0;
	unsigned base = 0;
	bool lost = false;

	bool owned()
	{
		if (!lock.owned(Drv2::Touch)) lost = true;
		return !lost;
	}
	uint32_t read(unsigned off) { return owned() ? bus.read(off) : ~0u; }
	bool set(unsigned off, uint32_t value)
	{
		if (!owned()) return false;
		bus.write(off, value);
		return read(off) == value && owned();
	}
	bool interrupt(uint32_t desiredBit)
	{
		const uint32_t current = read(IrqEnable);
		const uint32_t next = (current & ~bit) | desiredBit;
		return current != ~0u && (current == next || set(IrqEnable, next));
	}
	bool irqEnabled()
	{
		const uint32_t mask = read(IrqEnable);
		return mask != ~0u && (mask & bit);
	}
	unsigned cmd(unsigned i) const { return base + r.message + i * r.stride; }
	bool program(const Command (&commands)[3])
	{
		for (unsigned i = 0; i < 3; ++i) {
			const unsigned at = cmd(i);
			if (!set(at, commands[i].message) || !set(at + 4, commands[i].address) ||
			    !set(at + 8, commands[i].data)) return false;
		}
		return true;
	}
	bool matches(const Command (&commands)[3])
	{
		for (unsigned i = 0; i < 3; ++i) {
			const unsigned at = cmd(i);
			if (read(at) != commands[i].message || read(at + 4) != commands[i].address ||
			    read(at + 8) != commands[i].data) return false;
		}
		return true;
	}
	// No active transfer may overlap setup. An idle, disabled sibling can
	// retain its trigger, but never select it or replay that trigger.
	bool available(uint32_t enabled)
	{
		if (read(IrqStatus) & 7u) return false;
		for (unsigned i = 0; i < 3; ++i) {
			const unsigned at = IrqEnable + i * Stride;
			if (read(at + r.idle) != 1 || read(at + r.enable) != (i == slot ? enabled : 0)) return false;
		}
		return read(0) == id && !(read(IrqStatus) & 7u);
	}
	bool select()
	{
		id = read(0);
		switch ((id >> 16) & 0xff) {
		case 3: r = {0x20, 0x24, 0x28, 0x2c, 0x34, 24}; break;
		case 2: r = {0x10, 0x14, 0x18, 0x1c, 0x30, 20}; break;
		default: return false;
		}
		if (!available(0)) return false;
		for (unsigned i = 0; i < 3; ++i) {
			base = IrqEnable + i * Stride;
			if (read(base + r.control) & Trigger) continue;
			slot = i;
			bit = 1u << i;
			return true;
		}
		return false;
	}
	bool completed()
	{
		for (unsigned poll = 0; poll < MaxPolls; ++poll) {
			const uint32_t irq = read(IrqStatus);
			if (irq == ~0u || read(0) != id) return false;
			if ((irq & bit) && read(base + r.idle) == 1) {
				bool done = true;
				for (unsigned i = 0; i < 3; ++i) {
					status[i] = read(cmd(i) + 12);
					if ((status[i] & ~1u) != Done) done = false;
				}
				if (done) return true;
			}
			if (!owned()) return false;
			if (poll + 1 < MaxPolls) {
				bus.delay(PollUs);
				waited += PollUs;
			}
		}
		return false;
	}
public:
	unsigned slot = 3, waited = 0;
	uint32_t status[3]{};
	GoodixVote(Bus &b, Drv2 &owner) : bus(b), lock(owner) {}

	bool run(uint32_t res)
	{
		if (lost || !res || (res & 3) || !lock.acquire(Drv2::Touch)) return false;
		if (!select()) {
			if (owned()) lock.release(Drv2::Touch);
			return false;
		}
		const unsigned control = base + r.control, wait = base + r.wait, enable = base + r.enable;
		const uint32_t ctl = read(control), priorWait = read(wait), irq = read(IrqEnable);
		Command saved[3];
		bool valid = true;
		for (unsigned i = 0; i < 3; ++i) {
			const unsigned at = cmd(i);
			saved[i] = {read(at), read(at + 4), read(at + 8)};
			if (saved[i].message == ~0u || saved[i].address == ~0u || saved[i].data == ~0u) valid = false;
		}
		if (!valid || (ctl & Trigger) || priorWait > 0xffff || irq == ~0u || !matches(saved) ||
		    read(control) != ctl || read(wait) != priorWait || !available(0)) {
			if (owned()) lock.release(Drv2::Touch);
			return false;
		}

		// Once setup starts, keep the reservation on any uncertain result.
		// The three writes request voltage in mV, HPM and enable, in that order.
		const Command vote[] = {{Write, res, 3200}, {Write, res + 8, 7}, {Write, res + 4, 1}};
		const uint32_t off = ctl & ~Mode, armed = off | Mode;
		if (!set(control, off) || !program(vote) || !set(wait, 7) || !set(enable, 7) ||
		    !interrupt(bit) || !set(control, armed) || !matches(vote) || read(wait) != 7 ||
		    read(control) != armed || !irqEnabled() || !available(7) || !owned()) return false;
		bus.write(control, armed | Trigger);
		if (!completed()) return false;

		const uint32_t live = read(control);
		if ((live & ~Trigger) != armed || !irqEnabled() || read(enable) != 7 ||
		    read(wait) != 7 || !matches(vote) || read(0) != id || read(base + r.idle) != 1 ||
		    (read(IrqStatus) & 7u) != bit) return false;
		// Stock tcs_tx_done disables commands and clears wait before W1C.
		if (((live & Trigger) && !set(control, armed)) || !set(control, off) ||
		    !set(enable, 0) || !set(wait, 0) || read(base + r.idle) != 1 ||
		    (read(IrqStatus) & 7u) != bit || !owned()) return false;
		bus.write(IrqClear, bit);
		return available(0) && program(saved) && set(wait, priorWait) && set(control, ctl) &&
		       interrupt(irq & bit) && matches(saved) && read(wait) == priorWait && read(control) == ctl &&
		       available(0) && owned() && lock.release(Drv2::Touch);
	}
};

} // namespace nx769j_touch
