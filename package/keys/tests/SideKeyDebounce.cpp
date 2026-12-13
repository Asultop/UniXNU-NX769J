// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../SideKeyDebounce.h"

#include <cassert>

using nx769j_keys::Edge;
using nx769j_keys::SideKeyDebounce;

int main()
{
	SideKeyDebounce power, volume;
	assert(!power.idle());
	for (int i = 0; i < 8; i++) assert(power.sample(true) == Edge::None);
	assert(!power.idle());
	assert(volume.sample(false) == Edge::None && !volume.idle());
	assert(volume.sample(false) == Edge::None && volume.idle());
	assert(power.sample(false) == Edge::None && !power.idle());
	assert(power.sample(false) == Edge::None && power.idle());

	// A single noisy read does not emit a press or block another key.
	assert(power.sample(true) == Edge::None && !power.idle());
	assert(volume.sample(true) == Edge::None);
	assert(power.sample(false) == Edge::None && !power.idle());
	assert(volume.sample(true) == Edge::Down);
	assert(power.sample(false) == Edge::None && power.idle());
	assert(volume.sample(true) == Edge::None);
	assert(volume.sample(false) == Edge::None);
	assert(volume.sample(true) == Edge::None);
	assert(volume.sample(false) == Edge::None);
	assert(volume.sample(false) == Edge::Up && volume.idle());

	// Failed reads cannot contribute to consecutive samples.
	assert(power.sample(true) == Edge::None);
	power.invalidate();
	assert(power.sample(true) == Edge::None);
	assert(power.sample(true) == Edge::Down);
	assert(power.sample(false) == Edge::None);
	power.invalidate();
	assert(power.sample(false) == Edge::None);
	assert(power.sample(false) == Edge::Up && power.idle());

	// A parked or recovering bus releases once, then ignores a still-held key.
	assert(power.sample(true) == Edge::None);
	assert(power.sample(true) == Edge::Down);
	assert(power.disarm() == Edge::Up);
	assert(power.disarm() == Edge::None);
	assert(power.sample(true) == Edge::None);
	assert(power.sample(true) == Edge::None);
	assert(power.sample(false) == Edge::None);
	assert(power.sample(false) == Edge::None && power.idle());
	assert(power.sample(true) == Edge::None);
	assert(power.sample(true) == Edge::Down);
}
