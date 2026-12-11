/* Freestanding libfdt read-only dependencies. SPDX-License-Identifier: BSD-2-Clause-Patent */
#include <stddef.h>
void *memchr(const void *p, int value, size_t n) {
    const unsigned char *s = p;
    while (n--) { if (*s == (unsigned char)value) return (void *)s; ++s; }
    return NULL;
}
int memcmp(const void *a, const void *b, size_t n) {
    const unsigned char *x = a, *y = b;
    while (n--) { if (*x != *y) return *x - *y; ++x; ++y; }
    return 0;
}
size_t strlen(const char *s) { const char *p = s; while (*p) ++p; return p - s; }
size_t strnlen(const char *s, size_t n) { const char *p = memchr(s, 0, n); return p ? (size_t)(p - s) : n; }
char *strrchr(const char *s, int c) {
    const char *hit = NULL;
    do { if (*s == (char)c) hit = s; } while (*s++);
    return (char *)hit;
}
