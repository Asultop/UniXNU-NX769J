/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Read-only AW88261 identity probe for NX769J's two speaker amplifiers.
 *
 * The factory device tree places the bottom/left amplifier at I2C 0x35 and
 * the top/right amplifier at 0x34 on the GENI I2C engine at 0x98c000. This
 * component only reads register 0x00 (the chip ID). It never performs the
 * 0x55aa soft reset, writes an ACF profile, or changes amplifier power.
 */
#ifndef NX769J_AW88261_H
#define NX769J_AW88261_H
#include <stdint.h>
#include "../usb/GeniI2c.h"
#ifdef __cplusplus
extern "C" {
#endif

#define NX769J_AW88261_BOTTOM_LEFT 0x35u
#define NX769J_AW88261_TOP_RIGHT 0x34u
#define NX769J_AW88261_REG_ID 0x00u
#define NX769J_AW88261_PID_2013 0x2013u
#define NX769J_AW88261_PID_2113 0x2113u

enum {
    Nx769jAw88261Failed = -1,
    Nx769jAw88261Pending = 0,
    Nx769jAw88261Supported = 1,
    Nx769jAw88261Unsupported = 2
};

typedef struct {
    GeniI2c bus;
    uint16_t pid;
    uint8_t address;
    int state;
} Nx769jAw88261Probe;

/* Zero-initialize the probe before first use and serialize it on the bus
 * owner. Starts a two-byte read of chip-ID register 0x00 on 0x34 or 0x35.
 * Beginning again while busy returns Failed and keeps the original request
 * active. Continue feeding that request until it leaves Pending. */
int nx769j_aw88261_probe_begin(Nx769jAw88261Probe *probe, const GeniIo *io,
                               uint8_t address, uint32_t *config);
/* Advance with a M_IRQ status word supplied by the bus owner. */
int nx769j_aw88261_probe_event(Nx769jAw88261Probe *probe, uint32_t status);
/* Read and clear the GENI status through GeniI2c's existing polling path. */
int nx769j_aw88261_probe_poll(Nx769jAw88261Probe *probe);
/* Cancel a transfer whose owner deadline expired. */
int nx769j_aw88261_probe_timeout(Nx769jAw88261Probe *probe);

int nx769j_aw88261_address_valid(uint8_t address);
int nx769j_aw88261_supported_pid(uint16_t pid);
uint16_t nx769j_aw88261_decode_pid(uint32_t fifo_word);

#ifdef __cplusplus
}
#endif
#endif
