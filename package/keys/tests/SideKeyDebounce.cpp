// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../SideKeyDebounce.h"
#include "../GameSlider.h"

#include <cassert>

using nx769j_keys::Edge;
using nx769j_keys::SideKeyDebounce;

int main()
{
	using nx769j_keys::GameSlider;
	using Change = GameSlider::Change;
	GameSlider slider{};
	assert(!slider.event() && GameSlider::input(3) && !GameSlider::input(4));
	assert(!GameSlider::input(512) && !GameSlider::input(~0u));
	assert(slider.observe(0, 1, 0) == Change::None);
	assert(slider.observe(0, 1, 29999999) == Change::None);
	assert(slider.observe(0, 1, 30000000) == Change::Initial && slider.event() == 2);
	assert(slider.observe(1, 0, 40000000) == Change::None);
	assert(slider.observe(1, 1, 50000000) == Change::None);
	assert(slider.observe(1, 0, 80000000) == Change::None);
	assert(slider.observe(1, 0, 110000000) == Change::Toggle && slider.event() == 7);
	assert(slider.observe(1, 0, 155000000) == Change::None);
	assert(slider.observe(0, 0, 160000000) == Change::None);
	assert(slider.observe(0, 1, 180000000) == Change::None);
	assert(slider.observe(0, 1, 210000000) == Change::Toggle && slider.event() == 10);
	for (int key = 0; key < 3; ++key) {
		for (int phase = 0; phase < 25; ++phase) {
			SideKeyDebounce keys[3];
			unsigned presses = 0, releases = 0;
			for (int t = -50; t < 150; t += nx769j_keys::pollMs(keys[0], keys[1], keys[2])) {
				for (int i = 0; i < 3; ++i) {
					const Edge e = keys[i].sample(i == key && t >= phase && t < phase + 45);
					if (i != key) assert(e == Edge::None);
					presses += e == Edge::Down;
					releases += e == Edge::Up;
				}
			}
			assert(presses == 1 && releases == 1 && keys[key].idle());
		}
	}
	SideKeyDebounce pon, resin, gpio;
	assert(nx769j_keys::pollMs(pon, resin, gpio) == 25);
	pon.sample(true);
	assert(nx769j_keys::pollMs(pon, resin, gpio) == 8);
	gpio.sample(true);
	assert(nx769j_keys::pollMs(pon, resin, gpio) == 15);
	gpio.invalidate();
	pon.invalidate();
	assert(nx769j_keys::pollMs(pon, resin, gpio) == 25);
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
