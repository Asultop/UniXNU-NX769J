// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

namespace nx769j_keys {
// NX769J factory game_sw: gpios = GPIO65, gpion = GPIO182, debounce = 30 ms.
// Accept only complementary inputs. The initial position never generates a toggle.
struct GameSlider {
	enum class Change { None, Initial, Toggle };
	static constexpr unsigned primary = 65, secondary = 182;
	static constexpr uint64_t debounceNs = 30000000;
	static constexpr uint64_t pinBase(unsigned gpio) { return 0xf100000ull + gpio * 0x1000ull; }
	static bool input(uint32_t cfg) { return !(cfg & ((15u << 2) | (1u << 9))); }
	unsigned candidate, stable, sequence;
	bool pending, initialized;
	uint64_t since;

	Change observe(unsigned a, unsigned b, uint64_t ns) {
		if (a > 1 || b > 1 || a == b) {
			pending = false;
			return Change::None;
		}
		if (!pending || candidate != a || ns < since) {
			pending = true;
			candidate = a;
			since = ns;
			return Change::None;
		}
		if (ns - since < debounceNs || (initialized && stable == a)) return Change::None;
		stable = a;
		if (!initialized) {
			initialized = true;
			return Change::Initial;
		}
		++sequence;
		return Change::Toggle;
	}

	// Zero means unknown. Bits 31:2 are the sequence. Bit 1 marks a stable pair.
	unsigned event() const { return initialized ? (sequence << 2) | 2u | stable : 0u; }
};
}
