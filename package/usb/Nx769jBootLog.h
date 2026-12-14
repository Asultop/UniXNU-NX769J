/* SPDX-License-Identifier: MIT */
#ifndef NX769J_BOOT_LOG_H
#define NX769J_BOOT_LOG_H
#include <stdint.h>

/* Keep all writes inside the upper part of the measured portrait GOP. */
#define NX_LOG_COLUMNS 64u
#define NX_LOG_ROWS 10u
#define NX_LOG_X 46u
#define NX_LOG_Y 96u
#define NX_LOG_WIDTH (NX_LOG_COLUMNS * 16u)
#define NX_LOG_HEIGHT ((NX_LOG_ROWS + 1u) * 32u)
struct nx_boot_log {
    char lines[NX_LOG_ROWS][NX_LOG_COLUMNS + 1];
    char pending[NX_LOG_COLUMNS + 1];
    unsigned next, length, serial, skip;
};

/* Lines can cross producer chunks and the end of the physical mailbox.
 * Keep the start of long diagnostics. Drop transport rows and duplicate
 * messages emitted on both XNU console paths. */
static inline void nx_log_byte(struct nx_boot_log *log, uint8_t ch)
{
    if (ch != '\n') {
        if (ch == '\t') ch = ' ';
        if (ch >= 32 && ch < 127 && log->length < NX_LOG_COLUMNS)
            log->pending[log->length++] = (char)ch;
        return;
    }
    unsigned n = log->length;
    log->length = 0;
    if (log->skip) { log->skip = 0; return; }
    if (!n || (n >= 10 && !__builtin_memcmp(log->pending, "NX769J FB ", 10))) return;
    log->pending[n] = 0;
    const char *prev = log->lines[(log->next + NX_LOG_ROWS - 1) % NX_LOG_ROWS];
    if (!__builtin_memcmp(prev, log->pending, n + 1)) return;
    __builtin_memcpy(log->lines[log->next], log->pending, n + 1);
    log->next = (log->next + 1) % NX_LOG_ROWS;
    log->serial++;
}

/* XNU's ISO font is 8x16, least significant bit on the left. */
static inline void nx_log_scanline(volatile uint32_t *dst, const unsigned char *font,
                                   const char *line, unsigned y, uint32_t ink)
{
    for (unsigned i = 0; i < NX_LOG_COLUMNS; i++) {
        unsigned glyph = (unsigned char)*line;
        if (glyph) line++;
        unsigned bits = glyph ? font[glyph * 16 + y / 2] : 0;
        for (unsigned b = 0; b < 8; b++, bits >>= 1) {
            uint32_t color = (bits & 1) ? ink : 0xff05090eu;
            *dst++ = color;
            *dst++ = color;
        }
    }
}
#endif
