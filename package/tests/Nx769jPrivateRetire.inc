// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included by the mainline SMMU and CP test before closing the client.
 // A read-only command BO is eligible for the existing hardware coherence path.
 NativeAdrenoAbiBoAllocReply ib{};
 CHECK(!p.client.allocBo(&alloc,&ib));
 NativeAdrenoAbiBoMap cmd{ib.handle,0x900000,1,0,2,0};
 CHECK(!p.client.mapBo(&cmd,&mapped));
 NativeAdrenoAbiBoCpuMap map_ib{ib.handle};
 NativeAdrenoAbiBoCpuMapReply ib_view{};
 CHECK(!p.client.cpuMap(&map_ib,&ib_view));
 size_t deferred_bytes=0;
 unsigned count=0;
 for(unsigned method:{5u,19u,21u}) {
  for(unsigned mode=0;mode!=12;++mode) {
   native_adreno_maint_scoped=1;native_adreno_maint_all=0;
   native_adreno_io_coherent=1;
   CHECK(!p.client.allocBo(&alloc,&bo));
   NativeAdrenoAbiBoMap rw{bo.handle,0x800000,3,0,2,0};
   const size_t map_start=fixture.physical_bytes;
   CHECK(!p.client.mapBo(&rw,&mapped) && fixture.physical_bytes==map_start+8192);
   auto *memory=p.client.memoryOf(bo.handle);
   CHECK(memory && memory->nxPrivateSystem());
   NativeAdrenoAbiBoCpuMap cpu{bo.handle};
   NativeAdrenoAbiBoCpuMapReply view{};
   NativeAdrenoAbiBoFree drop{bo.handle};
   NativeAdrenoAbiSubmitManifest req{};
   req.base.buffer_count=1;req.base.buffers[0]={ib.handle,cmd.iova,128};
   req.manifest_flags=mode==4 ? 1 : 3;
   struct Msg {NativeAdrenoAbiSubmitManifestFlexHdr hdr;NativeAdrenoAbiSubmitBuffer ib;};
   Msg flex{{1,0,req.manifest_flags|4u,0,0,0,0,11},req.base.buffers[0]};
   if(method==5 && mode!=4) req.base.reserved=NativeAdrenoSubmitScopedImports;
   const void *data=method==5?(const void*)&req.base:method==19?(const void*)&req:(const void*)&flex;
   const size_t wire=method==5?sizeof(req.base):method==19?sizeof(req):sizeof(flex);
   NativeAdrenoAbiSubmitReply result{};
   auto send=[&] {
    const auto held=p.execbuf.stats().references_held;
    CHECK(!p.client.dispatch(method,data,wire,&result,sizeof(result),&ringclock));
    CHECK(result.fence && p.execbuf.outstanding()==1);
    CHECK(p.execbuf.stats().references_held==held+1);
   };
   auto retire=[&] {
    const auto held=p.execbuf.stats().references_held;
    CHECK(p.execbuf.stats().references_retired==held-1);
    fencemem[1]=result.fence;
    if(mode==10) {
      NativeAdrenoSubmit::RetireBatch batch{};
      CHECK(!p.execbuf.beginRetireCompleted(&batch));
      CHECK(!p.execbuf.finishRetireCompleted(batch));
    } else CHECK(!p.execbuf.retireCompleted());
    CHECK(!p.execbuf.outstanding());
    CHECK(p.execbuf.stats().references_retired==held);
   };
   if(mode==2) CHECK(!p.client.cpuMap(&cpu,&view));
   if(mode==5) native_adreno_maint_all=1;
   if(mode==6) native_adreno_maint_scoped=0;
   size_t before=fixture.physical_bytes;
   send();
   const bool fallback=mode==2 || mode==4 || mode==5 || mode==6;
   CHECK(fixture.physical_bytes==before+(fallback?8192:0));
   if(mode==3)CHECK(!p.client.cpuMap(&cpu,&view));
   if(mode==7)native_adreno_cached_read32=[](uint64_t,uint32_t*){return 0;};
   if(mode==8)native_adreno_line_audit=[](uint64_t,size_t,uint32_t*,uint32_t*){return 0;};
   if(mode==9)fixture.cpu_page_bytes=16384;
   before=fixture.physical_bytes;
   retire();
   fixture.cpu_page_bytes=4096;
   native_adreno_cached_read32=nullptr;
   native_adreno_line_audit=nullptr;
   native_adreno_maint_all=0;native_adreno_maint_scoped=1;
   const bool deferred=mode==0 || mode==1 || mode==10 || mode==11;
   CHECK(fixture.physical_bytes==before+(deferred?0:8192));
   if(deferred)deferred_bytes+=8192;
   if(mode==0 || mode==1 || mode==11) {
    before=fixture.physical_bytes;
    send();
    if(mode==1) {
     // An acquire failure must not expose a lease or consume the pending acquire.
     fail_next_physical=true;
     CHECK(p.client.cpuMap(&cpu,&view)==kIOReturnIOError);
     CHECK(!view.token && !view.bytes && memory->nxPrivateSystem());
     CHECK(!p.client.cpuMap(&cpu,&view) && view.token && !memory->nxPrivateSystem());
     CHECK(last_physical_op==NativeAdrenoCleanInvalidate && fixture.physical_bytes==before+8192);
     CHECK(p.client.freeBo(&drop)==kIOReturnBusy);
    }
    retire();
    CHECK(fixture.physical_bytes==before+(mode==1?16384:0));
    if(mode!=1)deferred_bytes+=8192;
   }
   if(mode!=11 && !view.token) {
    before=fixture.physical_bytes;
    CHECK(!p.client.cpuMap(&cpu,&view));
    CHECK(view.token && !memory->nxPrivateSystem());
    CHECK(fixture.physical_bytes==before+(deferred?8192:0));
    if(deferred)CHECK(last_physical_op==NativeAdrenoCleanInvalidate);
   }
   if(mode!=11) {
    NativeAdrenoAbiBoCpuUnmap unmap{bo.handle,view.token,0};
    CHECK(!p.client.cpuUnmap(&unmap));
    CHECK(!memory->nxPrivateSystem());
    before=fixture.physical_bytes;
    CHECK(!p.client.cpuMap(&cpu,&view));
    CHECK(fixture.physical_bytes==before && !p.client.cpuUnmap(&unmap));
    CHECK(!cost(8192)); // Cached user mappings outlive the last lease.
    before=fixture.physical_bytes;
    CHECK(!p.vm.nxAcquireCachedSystem(true));
    CHECK(fixture.physical_bytes==before+8192);
   }
   before=fixture.physical_bytes;
   CHECK(!p.client.freeBo(&drop));
   CHECK(fixture.physical_bytes==before+8192 && last_physical_op==NativeAdrenoInvalidate);
   ++count;
  }
 }
 NativeAdrenoAbiBoCpuUnmap end_ib{ib.handle,ib_view.token,0};
 CHECK(!p.client.cpuUnmap(&end_ib));
 NativeAdrenoAbiBoFree drop_ib{ib.handle};
 CHECK(!p.client.freeBo(&drop_ib));
 std::printf("PASS %u method/mode combinations, %zu deferred bytes among test retirements\n",count,deferred_bytes);
