// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../touch/GoodixContacts.h"

extern "C" int touch_valid(const uint8_t *data, unsigned length) {
    return nx769j_touch::sum_ok(data, length);
}
