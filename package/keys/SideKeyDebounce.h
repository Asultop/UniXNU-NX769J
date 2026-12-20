// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once

namespace nx769j_keys {

constexpr unsigned kIdleMs = 25;
constexpr unsigned kConfirmMs = 8;
constexpr unsigned kGpioConfirmMs = 15; // PM8550 GPIO6 debounce-interval in both factory overlays.

enum class Edge { None, Down, Up };

// Confirm each transition on two consecutive reads. A key held during boot
// or bus recovery becomes eligible only after a stable release.
class SideKeyDebounce {
public:
	Edge sample(bool pressed)
	{
		if (!valid_ || pressed != candidate_) {
			candidate_ = pressed;
			valid_ = true;
			confirmed_ = false;
			return Edge::None;
		}
		confirmed_ = true;
		if (!armed_) {
			armed_ = !pressed;
			return Edge::None;
		}
		if (down_ == pressed) return Edge::None;
		down_ = pressed;
		return down_ ? Edge::Down : Edge::Up;
	}

	void invalidate() { valid_ = false; }
	bool pending() const { return valid_ && !confirmed_; }
	bool idle() const { return armed_ && valid_ && confirmed_ && !candidate_ && !down_; }

	Edge disarm()
	{
		const bool wasDown = down_;
		*this = SideKeyDebounce{};
		return wasDown ? Edge::Up : Edge::None;
	}

private:
	bool valid_ = false;
	bool confirmed_ = false;
	bool candidate_ = false;
	bool armed_ = false;
	bool down_ = false;
};

inline unsigned pollMs(const SideKeyDebounce &power, const SideKeyDebounce &down,
                       const SideKeyDebounce &up)
{
	// A concurrent PON edge must not shorten GPIO6's debounce interval.
	if (up.pending()) return kGpioConfirmMs;
	return power.pending() || down.pending() ? kConfirmMs : kIdleMs;
}

} // namespace nx769j_keys
