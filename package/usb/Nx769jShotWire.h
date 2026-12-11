/* SPDX-License-Identifier: MIT */
#ifndef NX769J_SHOT_WIRE_H
#define NX769J_SHOT_WIRE_H
#include "Nx769jScreenshot.h"
/* snprintf comes from IOLib in XNU and stdio in the host fixture. */
#define NX_SHOT_RECORD_MAX (128u + NX_SHOT_CHUNK)
static inline uint32_t shot_crc32(const uint8_t *p, unsigned n)
{
    uint32_t crc = ~0u;
    while (n--) {
        crc ^= *p++;
        for (unsigned bit = 0; bit < 8; ++bit) crc = (crc >> 1) ^ (0xedb88320u & (0u - (crc & 1u)));
    }
    return ~crc;
}

static inline unsigned nx_shot_encode(uint8_t record[NX_SHOT_RECORD_MAX], const char token[9],
                                      unsigned offset, const uint8_t *src, unsigned len)
{
    if (len > NX_SHOT_CHUNK) return 0;
    int h = snprintf((char *)record, NX_SHOT_RECORD_MAX, "\r\nNXSHOT1 %s %08x %08x\r\n",
                     token, offset, shot_crc32(src, len));
    if (h <= 0 || (unsigned)h > NX_SHOT_RECORD_MAX - len) return 0;
    __builtin_memcpy(record + h, src, len);
    return (unsigned)h + len;
}
#endif
