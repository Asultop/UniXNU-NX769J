// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included after the upstream software SMMU, user client and CP fixture.
#include "Nx769jImportAlias.h"

static void pairedCache(unsigned pages, unsigned op, bool unlocked)
{
    Path p;
    CHECK(exposed(p)==0);
    native_adreno_maint_all=0;
    native_adreno_maint_scoped=1;
    native_adreno_impw_seed_skip=2;
    const uint64_t bytes=uint64_t(pages)*4096;
    NativeAdrenoAbiBoAlloc ib{4096,12,0};
    NativeAdrenoAbiBoAllocReply command{};
    NativeAdrenoAbiBoMapReply reply{};
    CHECK(!p.client.allocBo(&ib,&command));
    NativeAdrenoAbiBoMap code{command.handle,0x800000,3,0,2,0};
    CHECK(!p.client.mapBo(&code,&reply));
    uint64_t handles[2]={},vm[2]={};
    const uint64_t pa=fixture.next_physical;
    for (unsigned i=0;i<2;++i) {
        // Only the imported VM pages are shared. Keep the software
        // SMMU table allocator above all earlier live allocations.
        const uint64_t high=fixture.next_physical;
        fixture.next_physical=pa;
        NativeAdrenoAbiBoImport view{0x41000000u+i*0x4000000u,bytes};
        NativeAdrenoAbiBoAllocReply result{};
        CHECK(!p.client.importBo(&view,current_task(),&result));
        fixture.next_physical=std::max(high,fixture.next_physical);
        handles[i]=result.handle;
        vm[i]=p.vm.nextHandle();
        NativeAdrenoAbiBoMap map{handles[i],0x900000u+i*0x1800000u,3,0,2,0};
        auto before=fixture.physical_bytes;
        CHECK(!p.client.mapBo(&map,&reply));
        CHECK(fixture.physical_bytes==before+bytes); // Always maintain at map.
    }
    auto *x=p.client.memoryOf(handles[0]), *y=p.client.memoryOf(handles[1]);
    CHECK(nx769j_alias::same(x,y));
    nx769j_alias::Pass pass;
    pass.remember(x,0,bytes,false);
    CHECK(pass.prior(y,0,bytes,false));
    CHECK(!pass.prior(y,0,bytes,true));
    CHECK(!pass.prior(y,4096,bytes-4096,false));
    CHECK(!pass.prior(y,0,bytes-4096,false));
    CHECK(!pass.prior(x,0,bytes,false));
    // A mismatching interior page must defeat equality even when the
    // first, middle and last pages still match the ordinary surface proof.
    auto *spans=const_cast<NativeAdrenoPhysicalSpan *>(y->spans());
    CHECK(y->spanCount()==pages && pages>=8);
    std::swap(spans[1].physical,spans[2].physical);
    CHECK(!pass.prior(y,0,bytes,false));
    std::swap(spans[1].physical,spans[2].physical);

    NativeAdrenoSubmitManifest partial{},resolved{};
    partial.has_manifest=partial.complete=true;
    partial.count=1;
    partial.entries[0]={vm[0],1,pages-2,1,0};
    p.vm.obs3AuditSubmit(&partial,&resolved,1,true);
    CHECK(resolved.complete && resolved.count==2);
    CHECK(resolved.entries[1].vm_handle==vm[1] && resolved.entries[1].offset_pages==1 &&
          resolved.entries[1].page_count==pages-2);
    auto before=fixture.physical_bytes;
    CHECK(!p.vm.publishMappedScoped(&resolved,true));
    CHECK(fixture.physical_bytes==before+bytes-8192+4096);
    partial.complete=false;
    before=fixture.physical_bytes;
    CHECK(!p.vm.publishMappedScoped(&partial,true));
    CHECK(fixture.physical_bytes==before+bytes*2+4096);
    CHECK(!p.vm.acquireImported());

    // A seed hit on the first view cannot suppress maintenance on the second.
    partial.complete=partial.has_cpu_tags=true;
    partial.entries[0]={vm[0],0,pages,1,0x41};
    p.vm.obs3AuditSubmit(&partial,&resolved,1,true);
    CHECK(resolved.complete && resolved.count==2 && resolved.entries[1].cpu_tag==0);
    for (unsigned i=0;i<2;++i) {
        before=fixture.physical_bytes;
        CHECK(!p.vm.publishMappedScoped(&resolved,true));
        CHECK(fixture.physical_bytes==before+bytes+4096);
    }

    struct Request {
        NativeAdrenoAbiSubmitManifestFlexHdr header;
        NativeAdrenoAbiSubmitBuffer ib;
        NativeAdrenoAbiSubmitAccess accesses[2];
    };
    Request req{{1,2,7,0,0,0,0,1},{command.handle,code.iova,128},
                {{handles[0],0,pages|(op<<30),0},{handles[1],0,pages|(op<<30),0}}};
    NativeAdrenoAbiSubmitReply answer{};
    before=fixture.physical_bytes;
    CHECK(!p.client.dispatch(21,&req,sizeof(req),&answer,sizeof(answer),&ringclock));
    CHECK(fixture.physical_bytes==before+bytes+4096);
    CHECK(answer.fence && p.execbuf.outstanding()==1);
    CHECK(p.vm.unmap(vm[0])==kIOReturnBusy && p.vm.unmap(vm[1])==kIOReturnBusy);
    fencemem[1]=answer.fence;
    before=fixture.physical_bytes;
    if (unlocked) {
        NativeAdrenoSubmit::RetireBatch batch{};
        CHECK(!p.execbuf.beginRetireCompleted(&batch));
        CHECK(batch.job_count==1 && batch.acquire_count==2);
        CHECK(!batch.nx_prior[0] && batch.nx_prior[1]==1);
        CHECK(p.vm.unmap(vm[0])==kIOReturnBusy && p.vm.unmap(vm[1])==kIOReturnBusy);
        batch.nxRunAcquires();
        CHECK(!p.execbuf.finishRetireCompleted(batch));
    } else {
        CHECK(!p.execbuf.retireCompleted());
    }
    CHECK(!p.execbuf.outstanding());
    CHECK(fixture.physical_bytes==before+4096+((op&2u)?bytes:0));
    CHECK(p.execbuf.stats().references_held==p.execbuf.stats().references_retired);
    before=fixture.physical_bytes;
    CHECK(!p.client.releaseAll(&ringclock,1000));
    CHECK(fixture.physical_bytes==before+4096); // Both write counters retired.
}

int main()
{
    for (unsigned n:{8u,67u,5425u}) {
        pairedCache(n,1,false);
        pairedCache(n,3,false);
        pairedCache(n,3,true);
    }
    puts("PASS identical imports, partial ranges, CPU tags and pinned completions");
}
