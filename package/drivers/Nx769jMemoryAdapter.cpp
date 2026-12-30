// SPDX-License-Identifier: BSD-2-Clause-Patent
// Fresh memory ownership service. It publishes only a validated loader/XNU
// accounting snapshot and never invents a DRAM cap or frees VM pages.
#include "Nx769jMemoryContract.h"
#include "Nx769jDriverManager.h"
#ifndef NX769J_MEMORY_HOST_TEST
extern "C" int printf(const char *, ...);
#endif
struct nx769j_memory_backend {
    void *context;
    int (*snapshot)(void *,struct nx769j_memory_accounting *);
    int (*adopt_outside)(void *,struct nx769j_memory_accounting *);
};
struct nx769j_memory_state {
    nx769j_memory_backend *backend;
    nx769j_memory_accounting accounting;
    unsigned probed,adopted,published,retired;
};
#ifdef NX769J_RESIDENT_IO
#include <pexpert/pexpert.h>
#include <pexpert/device_tree.h>
extern "C" uint32_t ml_outside_memory_pages, ml_outside_memory_refused;

#include <pexpert/arm64/boot.h>
#include "Nx769jResident.h"
extern "C" struct nx_resident_page nx769j_resident_page;
#include <IOKit/IOLib.h>
#include <kern/thread.h>
#include <machine/machine_routines.h>
static void memory_check(void *,wait_result_t) {
    IOSleep(180000);
    constexpr size_t chunk=16u<<20, slots=32;
    void *buffers[slots]={};
    unsigned allocated=0; uint64_t checked=0,errors=0,low=0,high=0;
    for(unsigned phase=0;phase<3;phase++) {
        for(unsigned i=0;i<slots;i++) {
            if(__atomic_load_n(&nx769j_resident_page.stop,__ATOMIC_ACQUIRE))break;
            buffers[i]=IOMallocData(chunk);
            if(!buffers[i])break;
            allocated++;
            auto *p=static_cast<volatile uint64_t *>(buffers[i]);
            for(size_t j=0;j<chunk/8;j+=512) {
                uint64_t pa=(uint64_t)ml_vtophys((vm_offset_t)(p+j));
                if(pa>=0xb8000000ULL && pa<0xd7cc0000ULL)low++;
                if(pa>=0x880000000ULL && pa<0xc00000000ULL)high++;
                if(!pa)errors++;
                p[j]=0x7690000000000000ULL^((uint64_t)phase<<48)^((uint64_t)i<<32)^j;
            }
        }
        printf("NX769J memory check phase=%u allocated_bytes=%llu\n",phase,(unsigned long long)allocated*chunk);
        IOSleep(5000);
        for(unsigned i=0;i<allocated;i++) {
            auto *p=static_cast<volatile uint64_t *>(buffers[i]);
            for(size_t j=0;j<chunk/8;j+=512) {
                if(p[j]!=(0x7690000000000000ULL^((uint64_t)phase<<48)^((uint64_t)i<<32)^j))errors++;
                checked++;
            }
            IOFreeData(buffers[i],chunk);buffers[i]=nullptr;
        }
        printf("NX769J memory check phase=%u checked_pages=%llu errors=%llu low_pages=%llu high_pages=%llu released_bytes=%llu\n",
            phase,(unsigned long long)checked,(unsigned long long)errors,(unsigned long long)low,
            (unsigned long long)high,(unsigned long long)allocated*chunk);
        bool complete=allocated==slots;
        allocated=0;
        if(!complete || errors || __atomic_load_n(&nx769j_resident_page.stop,__ATOMIC_ACQUIRE))break;
        IOSleep(5000);
    }
    thread_terminate(current_thread());
}
static void start_memory_check(void) {
    static bool started;
    unsigned requested=0;
    if(started || !PE_parse_boot_argn("nx769j-memory-check",&requested,sizeof(requested)) || requested!=1)return;
    started=true;
    thread_t thread=THREAD_NULL;
    kern_return_t kr=kernel_thread_start(memory_check,nullptr,&thread);
    if(kr==KERN_SUCCESS)thread_deallocate(thread);
    printf("NX769J memory check scheduled delay_ms=180000 peak_bytes=536870912 passes=3 kr=%d\n",kr);
}
static int snapshot(void *,nx769j_memory_accounting *a) {
    const auto *args=static_cast<const boot_args *>(PE_state.bootArgs);
    const auto &p=nx769j_resident_page;
    if (!args || !p.online || args->physBase!=p.base || args->memSize!=p.span ||
        args->memSizeActual!=p.actual || !p.actual || p.actual>p.span ||
        p.base>UINT64_MAX-p.span) return 0;
    if(p.cpu0_release_requested) {
        register uint64_t x0 __asm__("x0")=0xc4000004;
        register uint64_t x1 __asm__("x1")=0;
        register uint64_t x2 __asm__("x2")=0;
        register uint64_t x3 __asm__("x3")=0;
        __asm__ volatile("smc #0":"+r"(x0),"+r"(x1),"+r"(x2),"+r"(x3)::
            "x4","x5","x6","x7","x8","x9","x10","x11","x12","x13","x14","x15","x16","x17","memory");
        printf("NX769J CPU0 release requested=%u returned=%d affinity=%lld storage_owner=%u\n",
            p.cpu0_release_requested,p.cpu0_off_failed,(long long)x0,p.online);
    }
    *a={};
    a->version=1;a->page_bytes=4096;
    a->main_base=p.base;a->main_bytes=p.span;
    a->main_excluded_bytes=p.span-p.actual;
    a->managed_bytes=a->usable_bytes=a->actual_bytes=p.actual;
    a->managed_pages=p.actual/4096;
    a->ranges[0]={p.base,p.span,NX_MEMORY_MAIN,0};
    a->range_count=1;
    if (p.span==0x380000000ULL) {
        const uint64_t tail=p.base+p.span>0xc00000000ULL?p.base+p.span-0xc00000000ULL:0;
        if (p.base<0x880000000ULL || p.base>=0x8af700000ULL ||
            a->main_excluded_bytes!=0x900000ULL+0x7100000ULL+tail) return 0;
        a->ranges[a->range_count++]={0x8af700000ULL,0x900000ULL,NX_MEMORY_EXCLUDED,0};
        a->ranges[a->range_count++]={0x8b8f00000ULL,0x7100000ULL,NX_MEMORY_EXCLUDED,0};
        if (tail) a->ranges[a->range_count++]={0xc00000000ULL,tail,NX_MEMORY_EXCLUDED,0};
    } else if (p.actual!=p.span) return 0;
    DTEntry chosen; const void *wire=nullptr; unsigned wire_bytes=0;
    if (SecureDTLookupEntry(nullptr,"/chosen",&chosen)!=kSuccess ||
        SecureDTGetProperty(chosen,"darwinboot-memory-outside",&wire,&wire_bytes)!=kSuccess ||
        wire_bytes!=1024) return 0;
    const auto *ranges=static_cast<const uint64_t *>(wire);
    unsigned n=0;
    for(unsigned i=0;i<64;i++) {
        if(!ranges[i*2+1])continue;
        // This milestone accepts only the single allocation made by EFI.
        if(n++ || ranges[i*2]<0xb8000000ULL || ranges[i*2+1]!=(64ULL<<20) ||
            ranges[i*2]>0xd7cc0000ULL-ranges[i*2+1] ||
            ml_outside_memory_pages!=16384 || ml_outside_memory_refused ||
            !nx769j_memory_accounting_adopt(a,ranges[i*2],ranges[i*2+1])) return 0;
    }
    if(max_mem_actual!=a->actual_bytes) return 0;
    printf("NX769J memory VM hw.memsize=%llu max_mem_actual=%llu outside_adopted=%u refused=%u\n",
        (unsigned long long)max_mem,(unsigned long long)max_mem_actual,ml_outside_memory_pages,ml_outside_memory_refused);
    return nx769j_memory_accounting_validate(a);
}
static int no_outside(void *,nx769j_memory_accounting *a) {
    return nx769j_memory_accounting_validate(a);
}
#ifdef NX769J_PACK_MODULE
static nx769j_memory_backend loader;
static nx769j_memory_state resident;
static nx769j_memory_state *active;
static unsigned pack_initialized;
static void pack_initialize(void) {
    if (pack_initialized) return;
    loader.context=nullptr;
    loader.snapshot=snapshot;
    loader.adopt_outside=no_outside;
    resident.backend=&loader;
    active=&resident;
    pack_initialized=1;
}
#else
static nx769j_memory_backend loader={nullptr,snapshot,no_outside};
static nx769j_memory_state resident={&loader};
static nx769j_memory_state *active=&resident;
#endif
#else
static nx769j_memory_state *active;
#endif
static int same(const struct nx769j_memory_accounting *a,const struct nx769j_memory_accounting *b) {
    const unsigned char *x=(const unsigned char *)a,*y=(const unsigned char *)b;
    for (unsigned i=0;i<sizeof(*a);++i) if (x[i]!=y[i]) return 0;
    return 1;
}
static int advance(void *,unsigned stage,uint64_t deadline) {
    (void)deadline;
    if (!active || active->retired || !active->backend || !active->backend->snapshot) return 0;
    struct nx769j_memory_accounting current={0};
    if (stage==NX_DRIVER_PROBE) {
        if (active->probed || !active->backend->snapshot(active->backend->context,&current) ||
            !nx769j_memory_accounting_validate(&current)) return 0;
        active->accounting=current;active->probed=1;return 1;
    }
    if (!active->probed) return 0;
    if (stage==NX_DRIVER_CONTROLLER) {
        if (!active->backend->adopt_outside || !active->backend->adopt_outside(active->backend->context,&active->accounting) ||
            !nx769j_memory_accounting_validate(&active->accounting)) return 0;
        active->adopted=1;return 1;
    }
    if (stage==NX_DRIVER_PROTOCOL) {
        if (!active->backend->snapshot(active->backend->context,&current) || !nx769j_memory_accounting_validate(&current)) return 0;
        return same(&current,&active->accounting);
    }
    if (stage==NX_DRIVER_SERVICE) { active->published=1;return 1; }
    if (stage==NX_DRIVER_READY) {
        if (!active->published || !active->adopted) return 0;
        printf("NX769J MEMORY managed=%llu usable=%llu actual=%llu outside_pages=%llu excluded=%llu acceptance=UNVERIFIED\n",
            (unsigned long long)active->accounting.managed_bytes,(unsigned long long)active->accounting.usable_bytes,
            (unsigned long long)active->accounting.actual_bytes,(unsigned long long)active->accounting.outside_adopted_pages,
            (unsigned long long)active->accounting.main_excluded_bytes);
#ifdef NX769J_RESIDENT_IO
        start_memory_check();
#endif
        return 1;
    }
    return 0;
}
static int quiesce(void *,unsigned,uint64_t) {
    if (!active) return 0;
    active->published=0;active->retired=1;
    // VM retains every managed page; this only retires the observer service.
    return 1;
}
#ifdef NX769J_PACK_MODULE
extern "C" int nx769j_pack_memory_advance(void *context,unsigned stage,uint64_t deadline) {
#ifdef NX769J_RESIDENT_IO
    pack_initialize();
#endif
    return advance(context,stage,deadline);
}
extern "C" int nx769j_pack_memory_quiesce(void *context,unsigned stage,uint64_t deadline) {
    return quiesce(context,stage,deadline);
}
#else
extern "C" const struct nx_driver_ops nx769j_driver_ops_memory={advance,quiesce,0};
#endif
extern "C" int nx769j_memory_adapter_initialize(struct nx769j_memory_state *state,struct nx769j_memory_backend *backend) {
    if (!state || !backend || !backend->snapshot || !backend->adopt_outside) return 0;
    *state={};state->backend=backend;active=state;return 1;
}
extern "C" int nx769j_memory_adapter_snapshot(struct nx769j_memory_accounting *out) {
    if (!out || !active || !active->published) return 0;
    *out=active->accounting;
    return 1;
}
