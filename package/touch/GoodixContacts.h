// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once

#include <stddef.h>
#include <stdint.h>

namespace nx769j_touch {

constexpr unsigned kMaxContacts = 10, kContact = 8, kChecksum = 2;

inline uint16_t contact_word(const uint8_t *data)
{
	return uint16_t(data[0] | (uint16_t(data[1]) << 8));
}

inline bool sum_ok(const uint8_t *data, size_t size)
{
	if (size < kChecksum) {
		return false;
	}
	size -= kChecksum;
	uint32_t sum = 0;
	for (size_t i = 0; i < size; i++) {
		sum += data[i];
	}
	return uint16_t(sum) == contact_word(data + size);
}

struct Contact {
	unsigned id;
	uint16_t x, y;
};

struct ContactFrame {
	Contact points[kMaxContacts] = {};
	unsigned count = 0;
	uint16_t mask = 0;
};

inline bool decode_contacts(const uint8_t *data, size_t size, unsigned count, ContactFrame &frame)
{
	if (count > kMaxContacts) {
		return false;
	}
	const size_t length = count * size_t(kContact) + kChecksum;
	if (count && (size < length || !sum_ok(data, length))) {
		return false;
	}
	ContactFrame next;
	for (unsigned i = 0; i < count; i++) {
		const uint8_t *point = data + i * kContact;
		const unsigned id = point[0] >> 4, type = point[0] & 0xf;
		if (type == 1 || type == 3) { // Stylus hover / stylus are not supported.
			continue;
		}
		if (id >= kMaxContacts || (next.mask & (1u << id))) {
			return false;
		}
		next.mask |= uint16_t(1u << id);
		next.points[next.count++] = {id, contact_word(point + 2), contact_word(point + 4)};
	}
	frame = next;
	return true;
}

class ContactTracker {
	Contact last[kMaxContacts] = {};
	uint16_t active = 0;

	template <typename Emit>
	void release_missing(uint16_t remaining, const Emit &emit)
	{
		for (unsigned id = 0; id < kMaxContacts; id++) {
			if ((active & ~remaining) & (1u << id)) {
				emit(last[id], false, false);
			}
		}
		active = remaining;
	}

public:
	bool touching() const { return active != 0; }

	template <typename Emit>
	void update(const ContactFrame &frame, const Emit &emit)
	{
		for (unsigned i = 0; i < frame.count; i++) {
			const Contact &point = frame.points[i];
			last[point.id] = point;
			emit(point, true, !(active & (1u << point.id)));
		}
		release_missing(frame.mask, emit);
	}

	template <typename Emit>
	void reset(const Emit &emit)
	{
		release_missing(0, emit);
	}
};

} // namespace nx769j_touch
