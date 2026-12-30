// SPDX-License-Identifier: BSD-2-Clause-Patent
// Appended to the temporary software table and MMIO fixture.
#include <time.h>
#include <inttypes.h>
#define MAX_PAGES (128*256)
static ArmSmmu4KRange current[MAX_PAGES],duplicate[MAX_PAGES],remain[MAX_PAGES];
static uint64_t nano(void) {
    struct timespec t;
    CHECK(!clock_gettime(CLOCK_MONOTONIC,&t));
    return (uint64_t)t.tv_sec*1000000000+t.tv_nsec;
}
static void prepare(size_t pages,size_t run,unsigned skew) {
    bench_pages=pages+16;
    setup(48,0,40,0,0x200000+skew*4096);
    CHECK(pages<=MAX_PAGES && pages%run==0);
    for(size_t i=0;i<pages/run;++i) {
        current[i]=(ArmSmmu4KRange){arena.iova+4096*i*run,0x30000000+8192*i*run,4096*run,3,0,2};
        duplicate[i]=current[i];
    }
}
static uint64_t digest(const void *bytes,size_t size) {
    const unsigned char *p=bytes;
    uint64_t h=0x100;
    for(size_t i=0;i<size;++i)h=(h<<5)^(h>>2)^p[i];
    return h;
}
static void log_case(const char *mode,size_t pages,size_t run,unsigned skew,unsigned sample,
                     ArmSmmu4KStatus st,uint64_t ns) {
    printf("%s,%zu,%zu,%u,%u,%u,%zu,%zu,%zu,%zu,%zu,%zu,%zu,%zu,%u,%u,%u,%u,%zu,%zu,%zu,%zu,%016" PRIx64 ",%016" PRIx64 ",%" PRIu64 "\n",
        mode,pages,run,skew,sample,(unsigned)st,result.descriptor_reads,result.descriptor_writes,
        result.published_pages,f.calls,f.page_tlbi_calls,f.tlbi_calls,f.sync_calls,f.barriers,
        result.complete,result.translation_removed,result.must_retain_resources,state.poisoned,
        state.tables.leaf_pages,result.l2_blocks_unmapped,result.l2_blocks_split,result.l3_contiguous_runs,
        digest(tables,main_pages.used*4096),digest(f.registers,sizeof(f.registers)),ns);
}
static void sweep(size_t pages,size_t run,unsigned skew,unsigned repetitions) {
    const size_t n=pages/run;
    prepare(pages,run,skew);
    for(unsigned i=0;i<=repetitions;++i) {
        reset_counters();
        CHECK(!batch(0,0,current,n,1));
        complete(0,pages);
        reset_counters();
        uint64_t t=nano();
        ArmSmmu4KStatus st=batch(current,n,current,n,0);
        t=nano()-t;
        CHECK(!st);
        complete(1,0);
        log_case("same",pages,run,skew,i,st,t);
        ArmSmmu4KLiveResult audit;
        CHECK(!ArmSmmu4KLiveAudit(&arena,&state,0,0,&audit));
        CHECK(audit.complete);
    }
    reset_counters();
    CHECK(!batch(0,0,current,n,1));
    reset_counters();
    ArmSmmu4KStatus st=batch(current,n,duplicate,n,0);
    CHECK(!st);
    complete(1,0);
    log_case("copy",pages,run,skew,0,st,0);
}
static void edge(size_t pages,size_t run,unsigned mode) {
    prepare(pages,run,0);
    const size_t n=pages/run;
    CHECK(!batch(0,0,current,n,1));
    reset_counters();
    ArmSmmu4KStatus st;
    if(mode<3) {
        CHECK(run==1);
        size_t first=mode?1:0, len=n-2;
        if(mode==2)len=1;
        st=batch(current,n,current+first,len,0);
        CHECK(!st);
        complete(1,pages-len);
        for(size_t j=0;j<pages-len;++j)remain[j]=current[j<first?j:j+len];
        ArmSmmu4KLiveResult audit;
        CHECK(!ArmSmmu4KLiveAudit(&arena,&state,remain,pages-len,&audit));
        CHECK(audit.complete);
    } else {
        if(mode==3)f.timeout=1;
        if(mode==4)f.fail_publication=1;
        if(mode==5){f.fail_call=1;f.after_write=1;}
        if(mode==6){CHECK(run==1);current[n/2].physical+=4096;}
        if(mode==7){CHECK(run==1);current[n/2].iova-=4096;}
        if(mode==8){CHECK(run==1);current[n/2].physical+=1;}
        st=batch(current,n,current,n,0);
        CHECK(st!=ArmSmmu4KSuccess && result.must_retain_resources && !result.complete);
        if(mode<7)CHECK(state.poisoned);
    }
    log_case("edge",pages,run,0,mode,st,0);
}
static unsigned corrupt_slot;
static int corrupt_publish(void *cookie,volatile uint64_t *page,size_t bytes) {
    const int rc=publish(cookie,page,bytes);
    if(!rc)page[corrupt_slot]^=4096;
    return rc;
}
static void corrupt(unsigned mode) {
    prepare(16,1,0);
    CHECK(!batch(0,0,current,16,1));
    reset_counters();
    visibility.publish_table_page=corrupt_publish;
    // Keep verifying a changed leaf, a surviving sibling at the same
    // base pointer and a surviving sibling in a disjoint range array.
    corrupt_slot=mode==0?0:15;
    ArmSmmu4KStatus st=batch(current,16,mode==2?duplicate:current,mode==0?16:15,0);
    CHECK(st==ArmSmmu4KStateMismatch && result.must_retain_resources && !result.complete && state.poisoned);
    log_case("corrupt",16,1,0,mode,st,0);
}
static ArmSmmu4KStatus apply(const ArmSmmu4KRange *before,size_t n,const ArmSmmu4KRange *changes,size_t m,unsigned map,unsigned upper) {
    ArmSmmu4KLiveRegion region={&arena,&state,before,n};
    return ArmSmmu4KLiveUpdateContextBatch(&io,0,&context,upper?NULL:&region,upper?&region:NULL,upper,&visibility,changes,m,map,4,&result);
}
static void varying(unsigned bits,unsigned upper,unsigned skew,uint32_t seed,size_t pages) {
    bench_pages=pages;
    uint64_t low=(skew==0)?0x800000:(skew==1)?0x3fff9000:(skew==2)?(UINT64_C(1)<<bits)-pages*4096:
                 bits==48?(UINT64_C(1)<<39)-7*4096:0x1000;
    setup(bits,upper,40,0,low);
    size_t n=0;
    for(size_t pos=0;pos<pages;) {
        seed=1664525*seed+1013904223;
        unsigned opts[]={1,1,2,3,4,7,8,13,16,17,32,37,63,64,127,256};
        size_t run=opts[(seed>>10)&15];
        if(run>pages-pos)run=pages-pos;
        uint64_t physical=0x40000000+8192*pos+4096*((seed>>8)&1);
        current[n++]=(ArmSmmu4KRange){arena.iova+4096*pos,physical,run*4096,3,0,2};
        pos+=run;
    }
    CHECK(!apply(NULL,0,current,n,1,upper));
    complete(0,pages);
    reset_counters();
    ArmSmmu4KStatus rc=apply(current,n,current,n,0,upper);
    CHECK(rc==ArmSmmu4KSuccess);
    complete(1,0);
    ArmSmmu4KLiveResult audit;
    CHECK(!ArmSmmu4KLiveAudit(&arena,&state,0,0,&audit) && audit.complete);
    log_case("mixed",pages,n,skew,upper*100+bits,rc,0);
}
static void mismatch(unsigned mode) {
    prepare(32,1,0);
    CHECK(!batch(0,0,current,32,1));
    reset_counters();
    memcpy(snapshot,tables,sizeof(tables));
    unsigned n=32;
    if(mode==0)duplicate[19].physical+=4096;
    if(mode==1)duplicate[9].shareability=3;
    if(mode==2)duplicate[15].permissions=1;
    if(mode==3)duplicate[10].writeback=1;
    if(mode==4)duplicate[31].iova+=4096;
    if(mode==5)duplicate[0].bytes+=4096;
    if(mode==6)n=31;
    if(mode==7)duplicate[0].physical=0x10000000;
    ArmSmmu4KStatus rc=batch(current,n,mode==6?current:duplicate,32,0);
    CHECK(rc!=ArmSmmu4KSuccess && result.must_retain_resources && !result.complete);
    CHECK(!memcmp(snapshot,tables,sizeof(tables)) && !f.calls);
    log_case("mismatch",32,1,0,mode,rc,0);
}
// The entire list must pass validation before any table store or TLBI.
// Exercise every adjacent pair and the final pair of the observed 82 MiB BO.
static void invalid_order(size_t n,size_t at,unsigned mode) {
    CHECK(at && at<n);
    prepare(n,1,0);
    CHECK(!batch(0,0,current,n,1));
    reset_counters();
    memcpy(snapshot,tables,sizeof(tables));
    switch(mode) {
    case 0: current[at-1].bytes+=4096;break;
    case 1: current[at].iova=current[at-1].iova;break;
    case 2: {
        const ArmSmmu4KRange old=current[at-1];
        current[at-1]=current[at];
        current[at]=old;
        break;
    }
    case 3: current[at].iova=UINT64_MAX-4095;break;
    }
    ArmSmmu4KStatus rc=batch(current,n,current,n,0);
    CHECK(rc==(mode==3?ArmSmmu4KBadRange:ArmSmmu4KOverlap));
    CHECK(!state.poisoned && !result.complete && result.must_retain_resources);
    CHECK(!f.calls && !f.publication_calls && !result.descriptor_reads && !result.descriptor_writes);
    CHECK(!memcmp(snapshot,tables,sizeof(tables)));
    log_case("invalid",n,1,(unsigned)at,mode,rc,0);
}
// Exercise the same exclusive map and full-list unmap as the GPU VM.
static ArmSmmu4KStatus map_exclusive(size_t count) {
    ArmSmmu4KLiveRegion lo={&arena,&state,0,0};
    return ArmSmmu4KLiveMapContextBatchExclusive(&io,0,&context,&lo,0,0,&visibility,current,count,4,&result);
}
static unsigned lookups;
static volatile uint64_t *count_find(void *cookie,uint64_t physical) {
    ++lookups;
    return page_find(cookie,physical);
}
static void walk_counts(unsigned skew) {
    const size_t n=20992;
    prepare(n,1,skew);
    ArmSmmu4KTablePages counted=main_provider;
    counted.find=count_find;
    arena.pages=&counted;
    for(unsigned pass=0;pass<2;++pass) {
        reset_counters();
        lookups=0;
        CHECK(!map_exclusive(n));
        complete(0,n);
        log_case(pass?"remap":"map",n,1,skew,lookups,ArmSmmu4KSuccess,0);
        ArmSmmu4KLiveResult audit;
        CHECK(!ArmSmmu4KLiveAudit(&arena,&state,current,n,&audit) && audit.complete);
        reset_counters();
        lookups=0;
        CHECK(!batch(current,n,current,n,0));
        complete(1,0);
        log_case(pass?"reunmap":"unmap",n,1,skew,lookups,ArmSmmu4KSuccess,0);
        CHECK(!ArmSmmu4KLiveAudit(&arena,&state,0,0,&audit) && audit.complete);
    }
    arena.pages=&main_provider;
}
static void walk_retry(unsigned limit) {
    // 1 + 512 + 512 + 1 pages. Stop at each of two upper and four leaf tables.
    const size_t n=1026;
    prepare(n,1,511);
    main_pages.refuse_after=limit;
    ArmSmmu4KStatus rc=map_exclusive(n);
    CHECK(rc==ArmSmmu4KCapacity && !state.poisoned && !result.complete && result.must_retain_resources);
    CHECK(!state.generation && !state.tables.leaf_pages && main_pages.used==1+limit);
    ArmSmmu4KLiveResult audit;
    CHECK(!ArmSmmu4KLiveAudit(&arena,&state,0,0,&audit) && audit.complete);
    log_case("capacity",n,1,511,limit,rc,0);
    reset_counters();
    main_pages.refuse_after=SIZE_MAX;
    CHECK(!map_exclusive(n));
    complete(0,n);
    CHECK(!ArmSmmu4KLiveAudit(&arena,&state,current,n,&audit) && audit.complete);
    log_case("retry",n,1,511,limit,ArmSmmu4KSuccess,0);
}
static unsigned mutate_level,mutate_call;
static int mutate_parent(void *cookie,volatile uint64_t *page,size_t bytes) {
    const int rc=publish(cookie,page,bytes);
    if(!rc && f.publication_calls==mutate_call) {
        // The first path starts at 0x200000 in the fixture's 48-bit lower region.
        uint64_t *entry=&tables[512*mutate_level+(mutate_level==2)];
        CHECK((*entry&3u)==3u);
        *entry^=4u;
    }
    return rc;
}
static void walk_fault(unsigned level,unsigned unmap) {
    const size_t n=516;
    prepare(n,1,0);
    if(unmap)CHECK(!map_exclusive(n));
    reset_counters();
    mutate_level=level;
    // Flip a parent after linking the first L3, or while publishing the first
    // cleared L3 after entering the second. The next path must see the change.
    mutate_call=unmap?1:6;
    visibility.publish_table_page=mutate_parent;
    ArmSmmu4KStatus rc=unmap?batch(current,n,current,n,0):map_exclusive(n);
    CHECK(rc==ArmSmmu4KStateMismatch && state.poisoned && !result.complete && result.must_retain_resources);
    CHECK(f.publication_calls==mutate_call && !f.tlbi_calls && !f.sync_calls);
    log_case("parent",n,1,unmap,level,rc,0);
}
static void walk_publication(unsigned fail) {
    prepare(513,1,0);
    f.fail_publication=fail;
    ArmSmmu4KStatus rc=map_exclusive(513);
    CHECK(rc==ArmSmmu4KIoError && state.poisoned && !result.complete && result.must_retain_resources);
    CHECK(f.publication_calls==fail && !f.tlbi_calls && !f.sync_calls);
    log_case("publication",513,1,0,fail,rc,0);
}
static void extra(void) {
    for(unsigned skew=0;skew<=1;++skew)walk_counts(skew);
    for(unsigned i=0;i<6;++i)walk_retry(i);
    for(unsigned i=0;i<3;++i)walk_fault(i,0);
    for(unsigned i=0;i<2;++i)walk_fault(i,1);
    for(unsigned i=1;i<=8;++i)walk_publication(i);
    for(unsigned bits=32;bits<=48;++bits)for(unsigned upper=0;upper<2;++upper)
      for(unsigned skew=0;skew<4;++skew)
         varying(bits,upper,skew,bits+upper*512+skew*16384,113+bits*11);
    for(unsigned m=0;m<8;++m)mismatch(m);
    for(unsigned mode=0;mode!=4;++mode) {
        for(size_t at=1;at<32;++at)invalid_order(32,at,mode);
        invalid_order(20992,20991,mode);
    }
}
int main(int argc,char **argv) {
    unsigned rep=argc>1?atoi(argv[1]):1;
    puts("mode,pages,run,skew,sample,status,reads,writes,published,io,page_tlbi,asid_tlbi,sync,barriers,complete,removed,retain,poisoned,remaining,l2_removed,l2_split,l3_runs,tables,mmio,ns");
    const size_t sizes[]={1,15,16,17,255,511,512,513,1024,2703,4096,8192,16384,20992,24576};
    for(size_t i=0;i<sizeof(sizes)/sizeof(sizes[0]);++i)sweep(sizes[i],1,0,rep);
    for(size_t run=2;run<=512;run*=2) {
        sweep(20992,run,0,rep);
        sweep(20992,run,1,rep);
    }
    for(unsigned i=0;i<9;++i)edge(32,1,i);
    for(unsigned i=0;i<3;++i)corrupt(i);
    extra();
    return 0;
}
