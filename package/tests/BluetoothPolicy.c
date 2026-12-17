/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include <assert.h>
#include "../BluetoothFirmware.h"

int main(void) {
    assert(!nx_bt_firmware_enabled_from_args(0, 0, 0));
    assert(nx_bt_firmware_enabled_from_args(1, 0, 0));
    assert(nx_bt_firmware_enabled_from_args(0, 1, 0));
    assert(nx_bt_firmware_enabled_from_args(0, 0, 1));
    assert(!nx_bt_firmware_enabled_from_args(2, 0, 0));
    assert(!nx_bt_firmware_enabled_from_args(0, 2, 0));
    assert(!nx_bt_firmware_enabled_from_args(0, 0, 2));
    return 0;
}
