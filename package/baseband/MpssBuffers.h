// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
// Packet storage contains no pointers. Only the serialized MPSS thread
// allocates on connection and releases after the last transport callback.
#ifdef KERNEL
#include <kern/kalloc.h>
static inline void *mpss_alloc(size_t bytes) {
    return kalloc_data(bytes, Z_WAITOK | Z_ZERO);
}
static inline void mpss_free(void *p, size_t bytes) {
    if (p) kfree_data(p, bytes);
}
#else
#include <stdlib.h>
static inline void *mpss_alloc(size_t bytes) { return calloc(1, bytes); }
static inline void mpss_free(void *p, size_t bytes) {
    (void)bytes;
    free(p);
}
#endif
