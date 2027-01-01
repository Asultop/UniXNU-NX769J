/* SPDX-License-Identifier: MIT */
#ifndef NX769J_BOOT_LOG_H
#define NX769J_BOOT_LOG_H
#include <stdint.h>

/* Keep all writes inside the upper part of the measured portrait GOP. */
#define NX_LOG_COLUMNS 64u
#if defined(NX_RESIDENT_FULLSCREEN) || defined(NX_FILESET_FULLSCREEN)
#define NX_LOG_ROWS 68u
#else
#define NX_LOG_ROWS 10u
#endif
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

#if defined(NX_RESIDENT_FULLSCREEN) || defined(NX_FILESET_FULLSCREEN)
/* Portrait GOP only. The legacy panel keeps its small logo-safe region. */
#define NX_BOOT_WIDTH 1116u
#define NX_BOOT_HEIGHT 2480u
#define NX_BOOT_BG 0xff05090eu
static inline void nx_boot_line(struct nx_boot_log *log, const char *text)
{
    if (log->length) nx_log_byte(log, '\n');
    while (*text) nx_log_byte(log, (uint8_t)*text++);
    nx_log_byte(log, '\n');
}

static inline void nx_boot_row(volatile uint32_t *dst, const unsigned char *font,
                               const struct nx_boot_log *log, unsigned y,
                               const char *title, unsigned stage, unsigned fault)
{
    const unsigned used = log->serial < NX_LOG_ROWS ? log->serial : NX_LOG_ROWS;
    const unsigned margin = ((y >= NX_LOG_Y && y < NX_LOG_Y + used * 32u) ||
        (y >= 32 && y < 64) || (y >= 2304 && y < 2336) || (y >= 2420 && y < 2452))
        ? NX_LOG_X : NX_BOOT_WIDTH;
    for (unsigned x = 0; x < margin; ++x) dst[x] = NX_BOOT_BG;
    if (margin == NX_LOG_X)
        for (unsigned x = NX_LOG_X + NX_LOG_WIDTH; x < NX_BOOT_WIDTH; ++x) dst[x] = NX_BOOT_BG;
    if (y >= 32 && y < 64) {
        nx_log_scanline(dst + NX_LOG_X, font, "NX769J  /  iOS 27.0.1    24A446                      BOOT LOG",
                        y - 32, 0xff69d9f5u);
    } else if (y >= NX_LOG_Y && y < NX_LOG_Y + NX_LOG_ROWS * 32u) {
        unsigned row = (y - NX_LOG_Y) / 32u;
        unsigned count = log->serial < NX_LOG_ROWS ? log->serial : NX_LOG_ROWS;
        if (row < count) {
            unsigned i = (log->next + NX_LOG_ROWS - count + row) % NX_LOG_ROWS;
            nx_log_scanline(dst + NX_LOG_X, font, log->lines[i], (y - NX_LOG_Y) % 32u,
                            row + 1 == count ? 0xffffffffu : 0xffb7c9d8u);
        }
    } else if (y >= 2304 && y < 2336) {
        nx_log_scanline(dst + NX_LOG_X, font, title, y - 2304, fault ? 0xffff6458u : 0xffedf6ffu);
    } else if (y >= 2360 && y < 2404) {
        for (unsigned i = 0; i < 20; ++i) {
            unsigned color = i < stage ? (i < 5 ? 0xff439bfau : i < 10 ? 0xff8477fdu :
                                          i < 15 ? 0xff20c0c8u : 0xff45d89eu) : 0xff243344u;
            if (i + 1 == stage) color = fault ? 0xffff514du : 0xffffbd45u;
            for (unsigned j = 0; j < 45; ++j) dst[51 + 51 * i + j] = color;
        }
    } else if (y >= 2420 && y < 2452) {
#ifdef NX_FILESET_FULLSCREEN
        nx_log_scanline(dst + NX_LOG_X, font, "EFI / FILESET   MEMORY          DRIVERS         XNU / UI",
#else
        nx_log_scanline(dst + NX_LOG_X, font, "EFI / XNUP      MEMORY          DRIVERS         XNU / UI",
#endif
                        y - 2420, 0xff91a8bcu);
    }
}
#endif
#endif
