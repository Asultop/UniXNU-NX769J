// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../KeyReport.h"

#include <cassert>

using namespace nx769j_keys;

int main()
{
	static_assert(kConsumerReportId == 2);
	assert(consumerReportMask(0) == 0x00);
	assert(consumerReportMask(1u << 0) == 0x02);
	assert(consumerReportMask(1u << 1) == 0x04);
	assert(consumerReportMask(1u << 2) == 0x08);
	assert(consumerReportMask(0x7) == 0x0e);
	assert(consumerReportMask(0x8) == 0);

	ConsumerReportQueue reports;
	uint32_t down = 0;
	assert(!reports.front(down));
	assert(reports.push(0));
	assert(reports.push(1));
	assert(reports.push(0));
	assert(reports.front(down) && down == 0);
	assert(reports.pop());
	assert(reports.front(down) && down == 1);
	assert(reports.pop());
	assert(reports.front(down) && down == 0);
	assert(reports.pop() && !reports.pop());

	// If delivery stalls beyond the fixed capacity, preserve queued order and
	// replace the newest snapshot so the eventual report still releases keys.
	for (unsigned i = 0; i < kReportQueueCapacity; ++i) assert(reports.push(i & 1));
	assert(reports.size() == kReportQueueCapacity);
	assert(reports.push(0));
	assert(reports.coalesced() == 1 && reports.size() == kReportQueueCapacity);
	for (unsigned i = 0; i + 1 < kReportQueueCapacity; ++i) {
		assert(reports.front(down) && down == (i & 1));
		assert(reports.pop());
	}
	assert(reports.front(down) && down == 0);
	assert(reports.pop() && reports.size() == 0);
}
