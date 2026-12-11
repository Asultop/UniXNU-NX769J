/* Synthetic panel for the host receiver. Alpha and padding must not reach it. */
#include <stdio.h>
#include <stdint.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif
#include "Nx769jShotWire.h"
int main(void)
{
    static uint8_t rgb[NX_SHOT_BYTES], record[NX_SHOT_RECORD_MAX];
    static uint32_t row[NX_SHOT_WIDTH + 3];
#ifdef _WIN32
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    for (unsigned y = 0; y < NX_SHOT_HEIGHT; ++y) {
        for (unsigned x = 0; x < NX_SHOT_WIDTH; ++x)
            row[x] = 0xfe000023u | ((x & 255u) << 16) | ((y & 255u) << 8);
        nx_shot_rgb_row(rgb + y * NX_SHOT_WIDTH * 3, row, NX_SHOT_WIDTH);
    }
    for (unsigned off = 0; off < NX_SHOT_BYTES;) {
        unsigned len = NX_SHOT_BYTES - off;
        if (len > NX_SHOT_CHUNK) len = NX_SHOT_CHUNK;
        unsigned n = nx_shot_encode(record, "0123abcd", off, rgb + off, len);
        if (fwrite(record, 1, n, stdout) != n) return 1;
        off += len;
    }
    return fflush(stdout) != 0;
}
