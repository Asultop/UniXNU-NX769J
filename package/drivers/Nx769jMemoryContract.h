// SPDX-License-Identifier: BSD-2-Clause-Patent
#ifndef NX769J_MEMORY_CONTRACT_H
#define NX769J_MEMORY_CONTRACT_H
#include <stdint.h>
#include <stddef.h>
#define NX769J_MEMORY_CONTRACT_VERSION 1u
#define NX769J_MEMORY_MAX_RANGES 128u
enum nx769j_memory_kind { NX_MEMORY_MAIN=1, NX_MEMORY_EXCLUDED=2, NX_MEMORY_OUTSIDE=3 };
struct nx769j_memory_range { uint64_t base, bytes; uint32_t kind, flags; };
struct nx769j_memory_accounting {
    uint32_t version, range_count, page_bytes, reserved;
    uint64_t main_base, main_bytes, main_excluded_bytes, outside_owned_bytes;
    uint64_t managed_bytes, usable_bytes, actual_bytes, managed_pages;
    uint64_t outside_adopted_pages, outside_refused_pages;
    struct nx769j_memory_range ranges[NX769J_MEMORY_MAX_RANGES];
};
static inline int nx769j_memory_accounting_validate(const struct nx769j_memory_accounting *a) {
    uint64_t main_end, excluded=0, outside=0; unsigned i,j;
    if (!a || a->version!=NX769J_MEMORY_CONTRACT_VERSION || a->reserved || a->page_bytes!=4096 ||
        !a->main_bytes || (a->main_base|a->main_bytes)&4095 || a->range_count>NX769J_MEMORY_MAX_RANGES) return 0;
    main_end=a->main_base+a->main_bytes;
    for (i=0;i<a->range_count;++i) {
        const struct nx769j_memory_range *r=&a->ranges[i];
        if (!r->bytes || (r->base|r->bytes)&4095 || r->base>UINT64_MAX-r->bytes) return 0;
        if (r->kind==NX_MEMORY_EXCLUDED) { if (r->base<a->main_base || r->base+r->bytes>main_end) return 0; excluded+=r->bytes; }
        else if (r->kind==NX_MEMORY_OUTSIDE) outside+=r->bytes;
        else if (r->kind!=NX_MEMORY_MAIN) return 0;
        for (j=0;j<i;++j) { const struct nx769j_memory_range *q=&a->ranges[j]; if (r->kind==NX_MEMORY_MAIN || q->kind==NX_MEMORY_MAIN) continue; if (r->base<q->base+q->bytes && q->base<r->base+r->bytes) return 0; }
    }
    if (excluded!=a->main_excluded_bytes || outside!=a->outside_owned_bytes ||
        excluded>=a->main_bytes || a->managed_bytes!=a->main_bytes-excluded ||
        a->usable_bytes!=a->managed_bytes+a->outside_owned_bytes || a->actual_bytes!=a->usable_bytes ||
        a->managed_pages!=a->managed_bytes/4096 || a->outside_adopted_pages*4096ULL!=a->outside_owned_bytes ||
        a->outside_refused_pages) return 0;
    return 1;
}
static inline int nx769j_memory_accounting_adopt(struct nx769j_memory_accounting *a,uint64_t base,uint64_t bytes) {
    unsigned i; if (!a || !bytes || (base|bytes)&4095 || a->range_count>=NX769J_MEMORY_MAX_RANGES) return 0;
    for(i=0;i<a->range_count;++i) if(base<a->ranges[i].base+a->ranges[i].bytes && a->ranges[i].base<base+bytes) return 0;
    a->ranges[a->range_count++]=(struct nx769j_memory_range){base,bytes,NX_MEMORY_OUTSIDE,1};
    a->outside_owned_bytes+=bytes;a->outside_adopted_pages+=bytes/4096;a->usable_bytes+=bytes;a->actual_bytes+=bytes;
    return nx769j_memory_accounting_validate(a);
}
#endif
