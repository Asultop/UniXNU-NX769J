/* SPDX-License-Identifier: MIT */
#ifndef NX769J_SCREENSHOT_H
#define NX769J_SCREENSHOT_H
#include <stdint.h>

/* V1 transmits only visible RGB pixels, in panel row order, never GOP padding. */
#define NX_SHOT_WIDTH 1116u
#define NX_SHOT_HEIGHT 2480u
#define NX_SHOT_BYTES (NX_SHOT_WIDTH * NX_SHOT_HEIGHT * 3u)
#define NX_SHOT_CHUNK 3072u
/* BGRA little endian; read exactly the visible width in aligned pixel units. */
static inline void nx_shot_rgb_row(uint8_t *out, const volatile uint32_t *row, unsigned width)
{
    for (unsigned x = 0; x < width; ++x) {
        uint32_t bgra = row[x];
        *out++ = (uint8_t)(bgra >> 16);
        *out++ = (uint8_t)(bgra >> 8);
        *out++ = (uint8_t)bgra;
    }
}
#ifdef __cplusplus
extern "C" {
#endif
/* USB owner only; none of these operations allocate, wait or access MMIO. */
int nx769j_shot_request(void);
const uint8_t *nx769j_shot_result(void);
void nx769j_shot_release(void);
/* Diagnostics only: the capture state and the retired frame count. */
unsigned nx769j_shot_state(void);
unsigned long long nx769j_shot_frames(void);
#ifdef __cplusplus
}
#endif
#endif
