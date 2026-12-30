// SPDX-License-Identifier: BSD-2-Clause-Patent
// The same physical (base, bytes) pairs published by the accepted DarwinBoot.
#ifndef NX769J_PAYLOAD_MAP_H
#define NX769J_PAYLOAD_MAP_H
#include "Nx769jMemoryPlan.h"
static inline int nx_payload_map_full(uint8_t *tree, size_t bytes,
    struct nx_boot_span owned, const struct nx_boot_span *spans, unsigned count, int adsp) {
    struct nx_adt_view view;
    struct nx_adt_property properties[5];
    unsigned i,j;
    if (!tree || !spans || count<3 || count>4 || !nx_adt_inspect(tree,bytes,&view) ||
        !nx_adt_nx769j(&view) || view.memory_map_count != 1) return 0;
    properties[0]=view.trust_cache; properties[1]=view.packed_ramdisk;
    properties[2]=view.gpu_addon; properties[3]=view.driver_pack;
    if (!!view.adsp.value != !!adsp) return 0;
    if (adsp) {
        properties[count] = view.adsp;
        if ((spans[count].base & 4095u) || spans[count].bytes <= 20480 ||
            spans[count].bytes > (22u << 20)) return 0;
        ++count;
    }
    for (i=0;i<count;++i) {
        if (properties[i].bytes!=16 || !nx_boot_inside(owned,spans[i])) return 0;
        for (j=0;j<16;++j) if (properties[i].value[j]) return 0;
        for (j=0;j<i;++j) if (nx_boot_intersect(spans[i],spans[j])) return 0;
    }
    for (i=0;i<count;++i) {
        uint8_t *p=tree+(properties[i].value-tree);
        nx_memory_u64(p,spans[i].base);nx_memory_u64(p+8,spans[i].bytes);
    }
    return 1;
}
static inline int nx_payload_map(uint8_t *tree, size_t bytes,
    struct nx_boot_span owned, const struct nx_boot_span spans[4], unsigned count) {
    return nx_payload_map_full(tree,bytes,owned,spans,count,0);
}
#endif
