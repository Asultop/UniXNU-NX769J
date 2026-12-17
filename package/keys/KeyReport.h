// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once

#include <stdint.h>

namespace nx769j_keys {

constexpr uint8_t kConsumerReportId = 2;
constexpr unsigned kReportQueueCapacity = 16;

inline uint8_t consumerReportMask(uint32_t down)
{
	return static_cast<uint8_t>((down & 0x7u) << 1);
}

class ConsumerReportQueue {
public:
	bool push(uint32_t down)
	{
		if (down & ~0x7u) return false;
		if (count_ == kReportQueueCapacity) {
			const unsigned newest = (head_ + count_ - 1) % kReportQueueCapacity;
			reports_[newest] = down;
			++coalesced_;
			return true;
		}
		reports_[(head_ + count_) % kReportQueueCapacity] = down;
		++count_;
		return true;
	}

	bool front(uint32_t &down) const
	{
		if (!count_) return false;
		down = reports_[head_];
		return true;
	}

	bool pop()
	{
		if (!count_) return false;
		head_ = (head_ + 1) % kReportQueueCapacity;
		--count_;
		return true;
	}

	unsigned size() const { return count_; }
	unsigned coalesced() const { return coalesced_; }

private:
	uint32_t reports_[kReportQueueCapacity] = {};
	unsigned head_ = 0;
	unsigned count_ = 0;
	unsigned coalesced_ = 0;
};

} // namespace nx769j_keys
