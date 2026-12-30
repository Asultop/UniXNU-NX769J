// SPDX-License-Identifier: BSD-2-Clause-Patent
// Appended to the pinned software SMMU/CP fixture in test_nx769j_gpu_mainline.
#include <type_traits>
#include "NativeAdrenoPool.h"

using Memory=NativeAdrenoMemory;
using Drain=NativeAdrenoDeferredFree;
static_assert(!std::is_copy_constructible_v<Drain> && !std::is_move_constructible_v<Drain>);
static_assert(!std::is_copy_assignable_v<Drain> && !std::is_move_assignable_v<Drain>);
static_assert(std::is_trivially_copyable_v<NativeAdrenoSystemPages>);
static_assert(std::is_trivially_destructible_v<Memory>);
constexpr size_t Unit=4096, Span=sizeof(NativeAdrenoPhysicalSpan);
static Drain *draining;
static Memory *nested;
static unsigned releases,completions;
static size_t expected;

static void reenter() {
    CHECK(draining && !draining->held() && !draining->metadataBytes());
    draining->discard();
    if(nested) {
        Memory *m=nested;
        nested=nullptr;
        CHECK(!m->releaseDeferred(*draining) && !m->backed() && !draining->held());
    }
}

static void arrays(void *,size_t bytes) {
    CHECK(bytes==expected);
    ++releases;
    reenter();
}

static void completion() {
    ++completions;
    reenter();
}

static void systemCases() {
    for(size_t cpu:{4096u,16384u}) for(bool wc:{false,true}) {
        fixture.cpu_page_bytes=cpu;
        Memory m,other;
        Drain d;
        const size_t bytes=5*Unit;
        NativeAdrenoSystemPages offer{};
        CHECK(!Memory::prepareSystem(bytes,wc,&offer));
        CHECK(!m.allocateSystem(bytes,40,bytes,wc,&offer) && !offer.held());
        const auto first=m.spans()[0];
        expected=m.backingBytes()/Unit*Span;
        CHECK(m.spanCount()<m.backingBytes()/Unit && Memory::ownsAnyPage(&first,1));
        CHECK(!m.holdForDevice() && m.releaseDeferred(d)==kIOReturnBusy);
        CHECK(!d.held() && m.backed() && Memory::ownsAnyPage(&first,1));
        CHECK(!m.retireAfterQuiescence() && !m.releaseDeferred(d));
        CHECK(!m.backed() && !m.spans() && !m.spanCount() && !Memory::ownsAnyPage(&first,1));
        CHECK(d.held() && d.pages().descriptor && d.pages().bytes==bytes && d.metadataBytes()==2*expected);
        // An occupied output forces ordinary synchronous cleanup without replacing it.
        auto *descriptor=d.pages().descriptor;
        CHECK(!m.allocateSystem(bytes,40,bytes,wc) && !m.releaseDeferred(d));
        CHECK(d.pages().descriptor==descriptor && d.metadataBytes()==2*expected);
        CHECK(fixture.live.size()==1 && fixture.metadata.size()==2);
        CHECK(!other.allocateSystem(bytes,40,bytes,wc));
        releases=completions=0;
        draining=&d;
        nested=&other;
        nxFreeHook=arrays;
        nxCompletionHook=completion;
        d.discard();
        d.discard();
        nxFreeHook=nullptr;
        nxCompletionHook=nullptr;
        draining=nullptr;
        CHECK(!nested && !other.backed() && releases==4 && completions==2);
        CHECK(!d.held() && !d.metadataBytes() && fixture.live.empty() && fixture.metadata.empty());
    }
    fixture.cpu_page_bytes=4096;
    // Failed allocations of either array and a failed span walk retain no ownership.
    for(unsigned fail:{1u,2u,0u}) {
        fixture.mode=fail?Contiguous:ZeroPhysical;
        NativeAdrenoSystemPages offer{};
        CHECK(!Memory::prepareSystem(2*Unit,true,&offer));
        Memory m;
        Drain d;
        nxFailAt=fail;
        CHECK(m.allocateSystem(2*Unit,40,2*Unit,true,&offer)!=kIOReturnSuccess);
        CHECK(!nxFailAt && !offer.held() && !m.backed() && !m.releaseDeferred(d) && !d.held());
        CHECK(fixture.metadata.empty() && fixture.live.empty());
    }
    fixture.mode=Contiguous;
    Memory m;
    NativeAdrenoSystemPages offer{};
    CHECK(!Memory::prepareSystem(Unit,true,&offer));
    auto *original=offer.descriptor;
    CHECK(!m.allocateSystem(2*Unit,40,2*Unit,true,&offer) && offer.descriptor==original);
    CHECK(!m.releaseSystemInto(&offer) && offer.descriptor==original && fixture.metadata.empty());
    Memory::discardSystem(&offer);
    CHECK(!m.allocateSystem(Unit,40,Unit,true) && !m.releaseSystemInto(nullptr));
    CHECK(!m.allocateSystem(Unit,40,Unit,true) && !m.releaseSystemInto(&offer));
    CHECK(offer.held() && fixture.metadata.empty());
    Memory::discardSystem(&offer);
    CHECK(fixture.live.empty());
}

static void importCases() {
    Memory m;
    NativeAdrenoPreparedImport offer{};
    auto prepare=[&] {return Memory::prepareImport(current_task(),0x12340000,8*Unit,40,8*Unit,&offer);};
    auto adopt=[&] {return m.importTask(current_task(),0x12340000,8*Unit,40,8*Unit,&offer);};
    nxFailAt=1;
    CHECK(prepare()==kIOReturnNoMemory && !offer.held() && adopt()==kIOReturnNoMemory);
    CHECK(!fixture.imports_live && fixture.metadata.empty());
    CHECK(!prepare() && offer.held() && !adopt() && !offer.held());
    {
        Drain d;
        CHECK(!m.releaseDeferred(d) && d.pages().imported && d.metadataBytes()==8*Span);
        CHECK(!m.backed() && !m.imported() && fixture.imports_live==1 && fixture.metadata.size()==1);
        // No explicit discard on this return path. Exercise the destructor.
    }
    CHECK(!fixture.imports_live && fixture.metadata.empty());
    Drain d;
    CHECK(!prepare() && !adopt() && !m.promoteImportedWriteCombined());
    CHECK(!m.releaseDeferred(d) && !d.held() && !fixture.imports_live && fixture.metadata.empty());
    CHECK(!prepare() && !adopt() && !m.releaseDeferred(d));
    fixture.complete_fail=true;
    d.discard();
    fixture.complete_fail=false;
    CHECK(!d.held() && !fixture.imports_live && fixture.metadata.empty());
    // Board scanout leases have neither a system nor an imported descriptor.
    for(unsigned n=0;n!=2;++n) {
        CHECK(!Memory::prepareImport(current_task(),VA,Bytes,40,Bytes,&offer));
        CHECK(!m.importTask(current_task(),VA,Bytes,40,Bytes,&offer) && m.leasedPa()==Pa);
        CHECK(!m.releaseDeferred(d) && !d.held() && !m.leasedPa() && fixture.metadata.empty());
    }
    alignas(4096) static char page[Unit];
    CHECK(!m.borrow(page,0x40000000,Unit) && !m.releaseDeferred(d) && !d.held());
    CHECK(!m.allocate(Unit,40,true,Unit) && !m.releaseDeferred(d) && !d.held());
    CHECK(fixture.metadata.empty() && fixture.live.empty());
}

static void clientCases() {
    Path p;
    CHECK(!exposed(p));
    NativeAdrenoAbiBoAlloc alloc{8192,12,0};
    NativeAdrenoAbiBoAllocReply bo{};
    NativeAdrenoAbiBoMapReply mapped{};
    CHECK(!p.client.allocBo(&alloc,&bo));
    NativeAdrenoAbiBoMap map{bo.handle,0x800000,3,0,2,0};
    const auto handle=p.vm.nextHandle();
    CHECK(!p.client.mapBo(&map,&mapped));
    NativeAdrenoAbiBoFree drop{bo.handle};
    auto free=[&] {return p.client.dispatch(4,&drop,sizeof(drop),nullptr,0,&ringclock);};
    NativeAdrenoAbiBoCpuMap cpu{bo.handle};
    NativeAdrenoAbiBoCpuMapReply view{};
    CHECK(!p.client.cpuMap(&cpu,&view));
    Drain d;
    p.client.collectDeferredFree(d);
    CHECK(free()==kIOReturnBusy && !d.held() && !d.phases.table && !d.phases.owner);
    NativeAdrenoAbiBoCpuUnmap end{bo.handle,view.token,0};
    CHECK(!p.client.cpuUnmap(&end));
    CHECK(!p.vm.holdJob(handle) && free()==kIOReturnBusy && !d.held());
    // Model withdrawal over a retire sleep. Another call cannot use our drain.
    p.client.collectFreedPages(nullptr);
    NativeAdrenoAbiBoAllocReply b{};
    CHECK(!p.client.allocBo(&alloc,&b));
    NativeAdrenoAbiBoFree other{b.handle};
    CHECK(!p.client.freeBo(&other) && !d.held());
    CHECK(!p.vm.retireJobAfterCompletion(handle));
    p.client.collectDeferredFree(d);
    const size_t before=fixture.physical_bytes;
    CHECK(!free() && d.held() && d.metadataBytes()==4*Span && !p.client.memoryOf(bo.handle));
    CHECK(fixture.physical_bytes==before+8192 && last_physical_op==NativeAdrenoInvalidate);
    CHECK(d.phases.spans==1 && d.phases.cache && d.phases.table && d.phases.owner);
    CHECK(free()==kIOReturnBadArgument && d.metadataBytes()==4*Span);
    p.client.collectFreedPages(nullptr);
    // Reuse the same entry before the original invocation frees its private arrays.
    CHECK(!p.client.allocBo(&alloc,&b));
    auto *next=p.client.memoryOf(b.handle);
    CHECK(next && Memory::ownsAnyPage(next->spans(),1));
    d.discard();
    CHECK(!d.phases.spans && !d.phases.cache && !d.phases.table && !d.phases.owner);
    CHECK(next->backed() && Memory::ownsAnyPage(next->spans(),1));
    CHECK(!p.client.releaseAll(&ringclock,1000) && !d.held());
}

static void phaseExclusions() {
    Path p;
    CHECK(!exposed(p));
    NativeAdrenoAbiBoAlloc alloc{8192,12,0};
    NativeAdrenoAbiBoAllocReply bo{};
    NativeAdrenoAbiBoMapReply mapped{};
    for(unsigned mode=0;mode!=4;++mode) {
        Drain d;
        if(mode==0) {
            NativeAdrenoAbiBoImport imp{0x30000000,8192};
            CHECK(!p.client.importBo(&imp,current_task(),&bo));
        } else CHECK(!p.client.allocBo(&alloc,&bo));
        if(mode!=1) {
            NativeAdrenoAbiBoMap map{bo.handle,0x800000,mode==2?1u:3u,0,2,0};
            CHECK(!p.client.mapBo(&map,&mapped));
        }
        NativeAdrenoAbiBoFree drop{bo.handle};
        if(mode!=3)p.client.collectDeferredFree(d);
        CHECK(!p.client.freeBo(&drop));
        p.client.collectFreedPages(nullptr);
        CHECK(!d.phases.cache && !d.phases.table && !d.phases.owner && !d.phases.spans);
    }
    CHECK(!p.client.releaseAll(&ringclock,1000));
}

static void retainedFailures() {
    // The driver's quarantine contract intentionally retains both descriptor and spans.
    for(bool tlb:{false,true}) {
        Path p;
        CHECK(!exposed(p));
        NativeAdrenoAbiBoAlloc alloc{8192,12,0};
        NativeAdrenoAbiBoAllocReply bo{};
        CHECK(!p.client.allocBo(&alloc,&bo));
        NativeAdrenoAbiBoMap map{bo.handle,0x800000,3,0,2,0};
        NativeAdrenoAbiBoMapReply mapped{};
        CHECK(!p.client.mapBo(&map,&mapped));
        NativeAdrenoAbiBoFree drop{bo.handle};
        Drain d;
        auto *m=p.client.memoryOf(bo.handle);
        const auto *old=m->spans();
        const auto count=fixture.metadata.size();
        p.client.collectDeferredFree(d);
        if(tlb)mf.fail_call=mf.calls+1;
        else fail_next_physical=true;
        CHECK(p.client.freeBo(&drop)==kIOReturnIOError);
        CHECK(m->quarantined() && m->backed() && m->spans()==old && m->deviceReferences());
        CHECK(!d.phases.table && !d.phases.owner && !d.phases.spans);
        CHECK(!d.held() && m->releaseDeferred(d)==kIOReturnBusy && !d.held());
        CHECK(fixture.metadata.size()==count && Memory::ownsAnyPage(old,1));
        p.client.collectFreedPages(nullptr);
    }
}

int main(int argc,char **argv) {
    systemCases();
    importCases();
    if(argc==2 && !std::strcmp(argv[1],"--transient")) {
        CHECK(!fixture.imports_live && fixture.live.empty() && fixture.metadata.empty());
        puts("PASS transient descriptor and span cleanup");
        return 0;
    }
    clientCases();
    phaseExclusions();
    retainedFailures();
    // The pool's descriptor-free grants retain their original cleanup policy.
    CHECK(!native_adreno_pool_add(UINT64_C(0x1100000000),2*Unit));
    Memory m;
    Drain d;
    CHECK(!m.allocateSystem(Unit,40,Unit,true) && m.poolGrant());
    CHECK(!m.releaseDeferred(d) && d.pages().grant && !d.metadataBytes());
    const auto free=native_adreno_pool_state[2];
    d.discard();
    CHECK(native_adreno_pool_state[2]==free+4 && !d.held());
    puts("PASS deferred free, ownership, aliases, failures, reentry, callback order and slot reuse");
}
