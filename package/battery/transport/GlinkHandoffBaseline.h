/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Optional pre-launch capture. The owner pins the mapping and takes TCSR
 * mutex 3 around this call. Use ordered 32-bit reads, including on ARM. */
#ifndef NX769J_GLINK_HANDOFF_BASELINE_H
#define NX769J_GLINK_HANDOFF_BASELINE_H

#include "../adsp/HoujiSmemSurvey.h"
#include "../../../firmware/charger/Nx769jChargerProof.h"

static inline int nx769j_capture_glink_low(HoujiSmemReader *r, NX769J_CHARGER_BASELINE *out)
{
    HoujiSmemPart p;
    uint32_t at, size, word;
    NX769J_CHARGER_BASELINE sample = {0, {0}};
    if (!out) return 0;
    *out = sample;
    if (!r || r->size != 0x200000 || houji_smem_partition_ro(r, 0, 2, &p) ||
        houji_smem_item_ro(r, &p, 443, &at, &size) || size != sizeof(sample.Words) ||
        (at & 7) || at + size > p.offset + p.uncached) return 0;
    for (unsigned pass = 0; pass < 2; ++pass) {
        for (unsigned i = 0; i < 85; ++i) {
            if (!houji_smem_read(r, at + 4 * i, &word) ||
                (pass && sample.Words[i] != word)) return 0;
            sample.Words[i] = word;
        }
    }
    const unsigned int *w = sample.Words;
    const unsigned used = w[3] >> 16;
    if (w[0] != 0x504d5324 || (w[1] != 1 && w[1] != 0x101) || w[2] != 2 ||
        (w[3] & 0xffff) != 16 || used > 16 || w[4]) return 0;
    for (unsigned i = 0; i < used; ++i) {
        const unsigned int *e = w + 5 + 5 * i;
        /* "slave-kernel" followed by NUL, in little endian words. */
        if (e[0] != 0x76616c73 || e[1] != 0x656b2d65 || e[2] != 0x6c656e72 ||
            (e[3] & 255)) continue;
        if (sample.Offset || (e[4] & 15)) return 0;
        sample.Offset = at;
    }
    if (!sample.Offset || houji_smem_same_header(r, &p)) return 0;
    *out = sample;
    return 1;
}
#endif
