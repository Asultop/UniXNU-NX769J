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
uint8_t *nx769j_copy_panel_rgb(void); /* caller frees NX_SHOT_BYTES with IOFreeData */
#ifdef __cplusplus
}
#endif
#endif
