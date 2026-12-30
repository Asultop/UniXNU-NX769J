// SPDX-License-Identifier: BSD-2-Clause-Patent
// Freestanding QEMU fixture support. EFI builds use their memory library.
#include <stddef.h>
void *memcpy(void *destination, const void *source, size_t bytes) {
    volatile unsigned char *out = destination;
    const volatile unsigned char *in = source;
    size_t i;
    for (i = 0; i < bytes; ++i) out[i] = in[i];
    return destination;
}
