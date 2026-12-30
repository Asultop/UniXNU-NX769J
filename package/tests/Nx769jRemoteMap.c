// SPDX-License-Identifier: BSD-2-Clause-Patent
#define NX_REMOTE_TEST 1
#include "Nx769jRemoteMap.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

struct descriptor {
    uint32_t type, pad;
    uint64_t start, alias, pages, attributes, extra;
};
static struct descriptor map[17];
static struct nx_remote_record record;
static int inspect(unsigned n)
{
    return nx_remote_scan((const uint8_t *)map,n*sizeof(map[0]),sizeof(map[0]),
        0x880000000ULL,14ULL<<30,0xb8000000,64ULL<<20,&record);
}
int main(void)
{
    _Static_assert(sizeof(struct nx_remote_record)==64,"wire record");
    for (unsigned i=0;i<NX_REMOTE_COUNT;++i) {
        struct descriptor *d=&map[i];
        d->start=nx_remote_ranges[i].base;
        d->pages=nx_remote_ranges[i].bytes/4096;
        d->attributes=i&1 ? 1 : 0x4001;
    }
    assert(inspect(16) && nx_remote_valid(&record));
    for (unsigned i=0;i<16;++i) {
        struct descriptor saved=map[i];
        map[i].type=7;
        assert(inspect(16) && !nx_remote_valid(&record) && !(record.reserved&(1u<<i)));
        map[i]=saved;
        map[i].attributes|=1ULL<<63;
        assert(inspect(16) && !nx_remote_valid(&record) && !(record.uncached&(1u<<i)));
        map[i]=saved;
        --map[i].pages;
        assert(inspect(16) && !nx_remote_valid(&record) && !(record.complete&(1u<<i)));
        map[16]=saved;
        map[16].pages=1;
        assert(inspect(17) && (record.conflict&(1u<<i)) && !nx_remote_valid(&record));
        map[16].start+=4096*map[i].pages;
        assert(inspect(17) && nx_remote_valid(&record));
        map[i]=saved;
    }
    map[16]=map[0]; map[16].pages=UINT64_MAX;
    assert(!inspect(17));
    map[16]=map[0]; map[16].alias=0x1000;
    assert(!inspect(17));
    map[16]=map[0]; ++map[16].start;
    assert(!inspect(17));
    assert(!nx_remote_scan((const uint8_t *)map,sizeof(map),39,1,1,1,1,&record));
    assert(nx_remote_scan((const uint8_t *)map,16*sizeof(map[0]),sizeof(map[0]),
         map[1].start,4096,map[5].start,4096,&record));
    assert(record.overlap==0x22 && !nx_remote_valid(&record));
    // One contiguous reservation covering the entire low range.
    map[0].start=0x80000000;map[0].pages=0x30000;
    assert(inspect(1) && nx_remote_valid(&record));
    puts("PASS 16 low firmware ranges, split, merge, duplicate, type, UC, alias and overlap");
}
