// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../GoodixVote.h"
#include <cassert>
#include <cstdio>

using nx769j_power::Drv2;
namespace {
constexpr unsigned IrqEn = 0xd00, Irq = 0xd04, Clear = 0xd08, L14B = 0x41600;
constexpr uint32_t Mode = 1u << 16, Trigger = 1u << 24;
enum Fault { Clean, Stale, Missing, Busy, Incomplete, Unknown, Changed, Lost, DropAck, DropSetup, DropRestore };

struct Bus {
	Drv2 lock{};
	uint32_t regs[0x1400 / 4]{};
	unsigned bit, wait, ctl, idle, en, msg, stride;
	unsigned writes = 0, triggers = 0, acks = 0, delays = 0, atTrigger = 0, bad = 0;
	Fault fault = Clean;
	uint32_t &operator[](unsigned off) { assert(!(off & 3) && off < sizeof(regs)); return regs[off / 4]; }
	unsigned cmd(unsigned i) const { return msg + stride * i; }

	Bus(unsigned version = 3, unsigned slot = 0, bool enabled = false)
	{
		auto &r = *this;
		const unsigned base = 0xd00 + slot * 0x2a0;
		bit = 1u << slot;
		wait = base + (version == 3 ? 0x20 : 0x10);
		ctl = wait + 4; idle = wait + 8; en = wait + 12;
		msg = base + (version == 3 ? 0x34 : 0x30);
		stride = version == 3 ? 24 : 20;
		r[0] = (version << 16) | 0x200;
		r[IrqEn] = 0x80 | (enabled ? bit : 0);
		r[Irq] = 0x40;
		for (unsigned i = 0; i < 3; ++i) {
			const unsigned control = 0xd00 + 0x2a0 * i + (version == 3 ? 0x24 : 0x14);
			r[control + 4] = 1;
			if (i < slot) r[control] = Trigger | Mode;
		}
		r[ctl] = enabled ? Mode : 0;
		r[wait] = 0x51;
		for (unsigned i = 0; i < 3; ++i) {
			for (unsigned j = 0; j < 3; ++j) r[cmd(i) + 4 * j] = 0x200 + 3 * i + j;
			r[cmd(i) + 12] = 0x10101; // Old statuses alone never authorize cleanup.
		}
	}
	uint32_t read(unsigned off)
	{
		assert(lock.owned(Drv2::Touch));
		return (*this)[off];
	}
	void delay(unsigned us)
	{
		assert(us == 10 && lock.owned(Drv2::Touch) && triggers == 1 && !acks);
		auto &r = *this;
		++delays;
		if (delays == 1 && fault != Missing) r[Irq] |= bit;
		if (delays == 2 && fault != Busy) {
			r[idle] = 1;
			r[cmd(bad) + 12] = 0x100;
		}
		if (delays == 3 && fault != Incomplete) {
			r[cmd(bad) + 12] = fault == Unknown ? 0x10103 : 0x10100;
			if (fault == Changed) ++r[cmd(bad) + 4];
			if (fault == Lost) assert(lock.release(Drv2::Touch) && lock.acquire(Drv2::Adsp));
		}
	}
	void write(unsigned off, uint32_t value)
	{
		auto &r = *this;
		assert(lock.owned(Drv2::Touch));
		++writes;
		if (off == Clear) {
			assert(value == bit && (r[Irq] & bit) && r[idle] == 1 && !r[en] && !r[wait]);
			assert(!(r[ctl] & (Trigger | Mode)) && delays == 3);
			++acks;
			if (fault != DropAck) r[Irq] &= ~value;
			return;
		}
		if (off == IrqEn) assert(!((value ^ r[IrqEn]) & ~bit));
		if (off == ctl && value == Mode && !triggers && fault == Stale) r[Irq] |= bit;
		if (off == ctl && (value & Trigger)) {
			assert(!triggers && value == (Mode | Trigger) && r[ctl] == Mode);
			assert(!(r[Irq] & 7) && (r[IrqEn] & bit) && r[idle] == 1 && r[en] == 7 && r[wait] == 7);
			const unsigned addr[] = {L14B, L14B + 8, L14B + 4}, data[] = {3200, 7, 1};
			for (unsigned i = 0; i < 3; ++i) {
				assert(r[cmd(i)] == 0x10108 && r[cmd(i) + 4] == addr[i] && r[cmd(i) + 8] == data[i]);
			}
			assert(!lock.acquire(Drv2::Adsp));
			++triggers;
			atTrigger = writes;
			r[idle] = 0;
			r[IrqEn] |= 0x100; // Another IRQ bit changes during the vote.
		}
		if (off == msg && ((fault == DropSetup && !triggers) || (fault == DropRestore && acks))) return;
		r[off] = value;
	}
	bool run() { return nx769j_touch::GoodixVote<Bus>(*this, lock).run(L14B); }
};

void success(unsigned version, unsigned slot, bool enabled)
{
	Bus b(version, slot, enabled), expected = b;
	assert(b.run() && b.lock.owned(Drv2::Free) && b.lock.touchAddress == L14B);
	assert(b.triggers == 1 && b.acks == 1 && b.delays == 3);
	expected[IrqEn] |= 0x100;
	expected[b.cmd(0) + 12] = 0x10100;
	for (unsigned i = 0; i < sizeof(b.regs) / 4; ++i) assert(b.regs[i] == expected.regs[i]);
}

void refuse(Bus &b)
{
	assert(!b.run() && !b.writes && b.lock.owned(Drv2::Free));
}

void uncertain(Fault fault, unsigned bad = 0)
{
	Bus b;
	b.fault = fault;
	b.bad = bad;
	assert(!b.run() && !b.lock.touchAddress);
	if (fault == Lost) assert(b.lock.owned(Drv2::Adsp));
	else assert(b.lock.owned(Drv2::Touch) && !b.lock.acquire(Drv2::Adsp));
	if (fault == Stale || fault == DropSetup) assert(!b.triggers && !b.acks);
	else if (fault == DropAck || fault == DropRestore) assert(b.acks == 1);
	else {
		assert(b.triggers == 1 && !b.acks && b.writes == b.atTrigger);
		if (fault != Lost && fault != Changed) assert(b.delays == 9999);
	}
	const unsigned writes = b.writes;
	assert(!b.run() && b.writes == writes);
}
} // namespace

int main()
{
	for (unsigned v = 2; v <= 3; ++v) for (unsigned s = 0; s < 3; ++s) {
		success(v, s, false);
		success(v, s, true);
	}
	Bus b;
	assert(b.lock.acquire(Drv2::Adsp) && !b.run() && !b.writes && b.lock.release(Drv2::Adsp));
	b[Irq] |= 1; refuse(b);
	b[Irq] = 0; b[b.idle] = 2; refuse(b);
	b[b.idle] = 1; b[b.en + 0x2a0] = 4; refuse(b);
	b[b.en + 0x2a0] = 0; b[b.cmd(2) + 8] = ~0u; refuse(b);
	b[b.cmd(2) + 8] = 0; b[0] = 0x40000; refuse(b);
	Bus retained;
	for (unsigned i = 0; i < 3; ++i) retained[retained.ctl + i * 0x2a0] = Trigger | Mode;
	refuse(retained);
	for (unsigned i = 0; i < 3; ++i) {
		uncertain(Incomplete, i);
		uncertain(Unknown, i);
		uncertain(Changed, i);
	}
	uncertain(Stale);
	uncertain(Missing);
	uncertain(Busy);
	uncertain(Lost);
	uncertain(DropSetup);
	uncertain(DropAck);
	uncertain(DropRestore);
	std::puts("GoodixVote passed: v2/v3, 3 slots, both IRQ enable states, restoration and failure isolation");
}
