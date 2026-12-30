// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jMemoryPlan.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
int main(int argc, char **argv) {
    struct nx_memory_plan plan, before;
    unsigned mask, bit, cases = 0;
    for (mask = 1; mask < 256; ++mask) {
        struct nx_boot_span owned[8]; size_t count = 0;
        for (bit = 0; bit < 8; ++bit) if (mask & (1u << bit))
            owned[count++] = (struct nx_boot_span){0x100000 + bit * 4096,4096};
        assert(nx_memory_plan_build((struct nx_boot_span){0x100000,32768},owned,count,&plan));
        unsigned n=0;
        for (bit=0;bit<8;++bit) {
            unsigned covered=0,i;
            if(mask & (1u<<bit)) ++n;
            for(i=0;i<plan.count;++i)
                if(0x100000+bit*4096>=plan.excluded[i].base &&
                   0x100000+bit*4096<plan.excluded[i].base+plan.excluded[i].bytes) ++covered;
            assert(covered==((mask & (1u<<bit)) ? 0u:1u));
        }
        assert(plan.usable==n*4096);++cases;
    }
    struct nx_boot_span owned[]={{0xa00000000ULL,0x200000000ULL},{0x880000000ULL,0x2f700000},
        {0x8c0000000ULL,0x140000000ULL},{0x8b0000000ULL,0x8f00000}};
    struct nx_boot_span window={0x880000000ULL,0x380000000ULL};
    assert(nx_memory_plan_build(window,owned,4,&plan));
    assert(plan.count==2);
    assert(plan.excluded[0].base==0x8af700000ULL && plan.excluded[0].bytes==0x900000);
    assert(plan.excluded[1].base==0x8b8f00000ULL && plan.excluded[1].bytes==0x7100000);
    before=plan;
    struct nx_boot_span overlap[]={{0x100000,8192},{0x101000,4096}};
    assert(!nx_memory_plan_build((struct nx_boot_span){0x100000,32768},overlap,2,&plan));
    assert(!memcmp(&before,&plan,sizeof(plan)));
    assert(!nx_memory_plan_build((struct nx_boot_span){UINT64_MAX-4095,8192},owned,4,&plan));
    assert(!memcmp(&before,&plan,sizeof(plan)));
    assert(!nx_memory_plan_build(window,owned,65,&plan));
    if(argc==2) {
        FILE *f=fopen(argv[1],"rb");assert(f);assert(!fseek(f,0,SEEK_END));long bytes=ftell(f);
        assert(bytes>0 && bytes<1048576);rewind(f);
        unsigned char *tree=malloc((size_t)bytes),*copy=malloc((size_t)bytes);assert(tree && copy);
        assert(fread(tree,1,(size_t)bytes,f)==(size_t)bytes);fclose(f);memcpy(copy,tree,(size_t)bytes);
        assert(!nx_memory_apply(tree,(size_t)bytes,(struct nx_boot_span){1,8192},owned,4,&plan));
        assert(!memcmp(tree,copy,(size_t)bytes));
        assert(nx_memory_apply(tree,(size_t)bytes,window,owned,4,&plan));
        struct nx_adt_view view;assert(nx_adt_inspect(tree,(size_t)bytes,&view));
        assert(nx_memory_read64(view.excluded.value)==0x8af700000ULL);
        assert(nx_memory_read64(view.excluded.value+16)==0x8b8f00000ULL);
        for(bit=32;bit<1024;++bit) assert(view.excluded.value[bit]==0);
        for(bit=0;bit<1024;++bit) assert(view.outside.value[bit]==0);
        // Only these two property payloads may differ.
        for(size_t i=0;i<(size_t)bytes;++i) {
            const uint8_t *p=tree+i;
            if(p>=view.excluded.value && p<view.excluded.value+1024) continue;
            if(p>=view.outside.value && p<view.outside.value+1024) continue;
            assert(tree[i]==copy[i]);
        }
        free(tree);free(copy);
    }
    printf("memory plan: %u exhaustive ownership patterns, NX769J holes and ADT readback passed\n",cases);
    return 0;
}
