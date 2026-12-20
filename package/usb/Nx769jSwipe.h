/* SPDX-License-Identifier: MIT */
#pragma once
#include <stdint.h>

/* Fixed, single-contact diagnostic trajectories only. There are no arbitrary
 * coordinates, tap, repeat, key or memory access operations in this channel. */
enum nx_swipe {
    NX_SWIPE_NONE, NX_SWIPE_PING, NX_SWIPE_CANCEL,
    NX_SWIPE_LEFT, NX_SWIPE_RIGHT, NX_SWIPE_UP, NX_SWIPE_DOWN,
    NX_SWIPE_NC, NX_SWIPE_CC, NX_SWIPE_CLOSE, NX_SWIPE_HOME,
    NX_SWIPE_PREV, NX_SWIPE_NEXT, NX_SWIPE_LEFT360, NX_SWIPE_RIGHT360
};
struct nx_swipe_line {
    char text[32];
    unsigned used, drop;
};

/* One aligned write from the MMU-off observer. Time is CNTVCT in units
 * of 256 ticks, not the XNU absolute clock used for the TL records. */
static inline uint64_t nx_swipe_word(unsigned id, unsigned preset, uint64_t ticks)
{
    return ((ticks >> 8) << 34) | ((uint64_t)id << 4) | preset;
}

static inline int nx_swipe_fresh(uint64_t word, uint64_t ticks, uint64_t hz)
{
    const uint64_t age = ((ticks >> 8) - (word >> 34)) & 0x3fffffff;
    return hz && age * 256 < hz / 4;
}

static inline uint64_t nx_swipe_byte(struct nx_swipe_line *s, uint8_t byte, uint64_t ticks)
{
    if (byte != '\n') {
        if (s->used < sizeof(s->text)) s->text[s->used++] = (char)byte;
        else s->drop = 1;
        return 0;
    }
    unsigned n = s->used, drop = s->drop, id = 0;
    s->used = s->drop = 0;
    if (n && s->text[n - 1] == '\r') --n;
    const char prefix[] = "NX769J SWIPE ";
    unsigned i = sizeof(prefix) - 1;
    if (drop || n <= i || __builtin_memcmp(s->text, prefix, i) || s->text[i] == '0') return 0;
    const unsigned begin = i;
    while (i < n && s->text[i] >= '0' && s->text[i] <= '9') {
        if (i - begin >= 9) return 0;
        id = id * 10 + (unsigned)(s->text[i++] - '0');
    }
    if (!id || i == n || s->text[i++] != ' ') return 0;
#define NX_MATCH(name, tag) \
    if (n - i == sizeof(name) - 1 && !__builtin_memcmp(s->text + i, name, sizeof(name) - 1)) \
        return nx_swipe_word(id, NX_SWIPE_##tag, ticks)
    NX_MATCH("ping", PING);
    NX_MATCH("cancel", CANCEL);
    NX_MATCH("left", LEFT);
    NX_MATCH("right", RIGHT);
    NX_MATCH("left360", LEFT360);
    NX_MATCH("right360", RIGHT360);
    NX_MATCH("up", UP);
    NX_MATCH("down", DOWN);
    NX_MATCH("nc", NC);
    NX_MATCH("cc", CC);
    NX_MATCH("close", CLOSE);
    NX_MATCH("home", HOME);
    NX_MATCH("prev", PREV);
    NX_MATCH("next", NEXT);
#undef NX_MATCH
    return 0;
}
