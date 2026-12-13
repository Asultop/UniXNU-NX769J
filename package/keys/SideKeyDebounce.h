// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once

namespace nx769j_keys {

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

} // namespace nx769j_keys
