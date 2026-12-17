/* 3rds/UniXNU-sheng@639d6a008625ea9c47c5f1f59cc43bbc1641c5fb:package/BluetoothFirmware.h */
/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#ifndef SHENG_BLUETOOTH_FIRMWARE_H
#define SHENG_BLUETOOTH_FIRMWARE_H
#include <stddef.h>
#include <stdint.h>
/* stage-bluetooth-firmware.py consumes this exact addon-relative prefix. */
#define SHENG_BT_FIRMWARE_PREFIX "firmware/qca"
#define SHENG_BT_FIRMWARE_ROOT "/private/var/ngpu/" SHENG_BT_FIRMWARE_PREFIX
#ifdef __cplusplus
extern "C" {
#endif
int sheng_bt_firmware_read(const char *name, uint8_t **data, size_t *size);
void sheng_bt_firmware_release(uint8_t *data, size_t size);
/* NX769J: the pinned QcaBluetooth struct qbt_platform firmware_get/firmware_put
 * callbacks (drivers/QcaBluetooth/include/qbt.h) over the read above. */
struct NxBtFirmware {
    const char *request;
    const uint8_t *data;
    size_t size;
};
struct NxBtCatalog {
    const struct NxBtFirmware *files;
    size_t count;
};
int nx_bt_firmware_get(void *context, const char *name, const uint8_t **data, size_t *size);
void nx_bt_firmware_put(void *context, const uint8_t *data, size_t size);
/* Exact opt-in policy shared by the kernel reader and host tests. */
int nx_bt_firmware_enabled_from_args(unsigned nx_bt, unsigned nx_bt_ro, unsigned bluetooth);
#ifdef __cplusplus
}
#endif
#endif
