// SPDX-License-Identifier: BSD-2-Clause-Patent
// Timing and portrait GOP updates before CPU1 starts the CDC observer.
#pragma once
#include <stddef.h>
#include <stdint.h>
#include "../Platforms/ZTE/nx769jPkg/Include/Nx769jBootLayout.h"

struct nx_loader_progress {
    uint64_t first, paint_ticks, work[16];
    unsigned draws, rows;
    uint64_t dxe_ticks, dxe_hz;
    struct nx_entry_time entry;
};

// The old entry leaves this page blank. Require the tag in the loaded
// code too, so a stale record cannot make an old shim look instrumented.
static inline void nx_loader_entry_time(struct nx_loader_progress *p,
    const volatile struct nx_entry_time *wire, uint64_t code_tag, uint64_t packed) {
    p->entry = (struct nx_entry_time){0};
    if (!wire || code_tag != NX_ENTRY_TIME_TAG || wire->tag != code_tag) return;
    const struct nx_entry_time t = *wire;
    if (t.tag != code_tag || wire->tag != t.tag || t.hz != p->dxe_hz || !t.hz ||
        t.start > t.validated || t.validated > t.handoff || t.handoff > p->dxe_ticks ||
        (t.shift && t.shift != NX_ABL_GZIP_OFFSET) || t.packed != packed ||
        packed != NX_FAT + NX_FAT_LEGACY ||
        t.check != (t.tag ^ t.start ^ t.validated ^ t.handoff ^ t.hz ^ t.shift ^ t.packed)) return;
    p->entry = t;
}

// All visible text and colors still come from nx_boot_row. Only skip rows
// that cannot change while the loader owns this one fixed framebuffer.
static inline int nx_loader_dirty_row(unsigned y, unsigned drawn, unsigned serial,
                                      unsigned stage, unsigned fault) {
    if (!drawn || serial < drawn || serial > NX_LOG_ROWS || fault || stage >= 16)
        return 1;
    if ((y >= 2304 && y < 2336) || (y >= 2360 && y < 2404)) return 1;
    // The previous last line changes from white to gray when a line arrives.
    return serial > drawn && y >= NX_LOG_Y + (drawn - 1) * 32u &&
           y < NX_LOG_Y + serial * 32u;
}

static inline uint64_t nx_loader_us(uint64_t ticks, uint64_t hz) {
    return (ticks / hz) * 1000000 + (ticks % hz) * 1000000 / hz;
}

static inline void nx_loader_field(char **at, char *end, const char *key, uint64_t value) {
    char digits[20];
    unsigned n = 0;
    while (*key && *at < end) *(*at)++ = *key++;
    do { digits[n++] = '0' + value % 10; value /= 10; } while (value);
    while (n && *at < end) *(*at)++ = digits[--n];
}

// The first and last values use the architectural counter epoch. Work
// intervals exclude the full GOP paint time shown on the first line.
static inline void nx_loader_report(char *out, size_t size, const struct nx_loader_progress *p,
                                    uint64_t now, uint64_t hz) {
    if (!out || !size || !p || !hz || hz > UINT32_MAX || now < p->first ||
        now / hz > (UINT64_MAX - 999999) / 1000000 || p->paint_ticks > now - p->first)
        return;
    for (unsigned i = 1; i < 16; ++i)
        if (p->work[i] < p->work[i-1] || p->work[i] > now - p->first - p->paint_ticks)
            return;
    char *at = out, *end = out + size - 1;
    while (at < end && *at) ++at;
    if (end - at < 1024) return;
    nx_loader_field(&at,end,"NX769J EFI PERF start_us=",nx_loader_us(p->first,hz));
    nx_loader_field(&at,end," pre_cpu1_us=",nx_loader_us(now,hz));
    nx_loader_field(&at,end," total_us=",nx_loader_us(now-p->first,hz));
    nx_loader_field(&at,end," gop_us=",nx_loader_us(p->paint_ticks,hz));
    nx_loader_field(&at,end," draws=",p->draws);
    nx_loader_field(&at,end," rows=",p->rows);
    const uint64_t *s = p->work;
    nx_loader_field(&at,end,"\r\nNX769J EFI WORK crc_us=",nx_loader_us(s[4]-s[3],hz));
    nx_loader_field(&at,end," snapshot_us=",nx_loader_us(s[5]-s[4],hz));
    nx_loader_field(&at,end," parse_us=",nx_loader_us(s[6]-s[5],hz));
    nx_loader_field(&at,end," members_us=",nx_loader_us(s[7]-s[6],hz));
    nx_loader_field(&at,end," alloc_us=",nx_loader_us(s[8]-s[7],hz));
    nx_loader_field(&at,end," identity_us=",nx_loader_us(s[9]-s[8],hz));
    nx_loader_field(&at,end," stage_us=",nx_loader_us(s[10]-s[9],hz));
    nx_loader_field(&at,end," map_us=",nx_loader_us(s[11]-s[10],hz));
    nx_loader_field(&at,end," service_us=",nx_loader_us(s[15]-s[11],hz));
    if (p->dxe_hz == hz && p->dxe_ticks <= p->first) {
        nx_loader_field(&at,end,"\r\nNX769J EFI PRE dxe_ticks=",p->dxe_ticks);
        nx_loader_field(&at,end," fv_ticks=",p->first);
        nx_loader_field(&at,end," hz=",hz);
        nx_loader_field(&at,end," dxe_us=",nx_loader_us(p->dxe_ticks,hz));
        nx_loader_field(&at,end," dxe_to_fv_us=",nx_loader_us(p->first-p->dxe_ticks,hz));
        if (p->entry.tag == NX_ENTRY_TIME_TAG) {
            nx_loader_field(&at,end,"\r\nNX769J EFI ENTRY entry_ticks=",p->entry.start);
            nx_loader_field(&at,end," validated_ticks=",p->entry.validated);
            nx_loader_field(&at,end," handoff_ticks=",p->entry.handoff);
            nx_loader_field(&at,end," shift=",p->entry.shift);
            nx_loader_field(&at,end," packed=",p->entry.packed);
        }
    }
    if (end - at >= 2) { *at++ = '\r'; *at++ = '\n'; }
    *at = 0;
}
