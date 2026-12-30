"""Exercise the checked Adreno740 mainline overlay using the upstream software SMMU and CP."""
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
PINS = json.loads((ROOT / 'scripts/data/nx769j-adreno-inputs.json').read_bytes())
ENV = dict(UNIXNU_DEVICE=str(ROOT), XNU_RESIDENT_IO='1', XNU_RESIDENT_DRIVERS='1',
           UNIXNU_IPSW_BUILD='24A446', NX769J_METAL_PROFILE='mainline', NX769J_GOP_CLIENT_CLOSE='1',
           NX769J_RESIDENT_DIRECT='1', NX769J_ORDERLY_EDL='1', NX769J_GPU_CACHE_RANGES='0',
           NX769J_GPU_POLL_BACKOFF='0', NX769J_GPU_CLOCK_AUDIT='0', NX769J_GPU_PREPARED_RUNS='0',
           NX769J_GPU_BO_PREFIX='0', NX769J_DISPLAY_TICKET_AUDIT='0',
           NX769J_GPU_PRIVATE_BO='0', NX769J_GPU_LINES8='0', NX769J_GPU_IMPORT_ALIAS='0',
           NX769J_CA_NOTE='0', NX769J_GPU_PRIVATE_RETIRE='0', NX769J_GPU_CP_RATE='0',
           NX769J_GPU_FREE_SPANS='0', NX769J_GPU_FREE_TRACE='0', NX769J_GPU_FREE_PHASES='0',
           NX769J_GPU_SMMU_SAME_LIST='0', NX769J_GPU_SYSTEM_SPANS='0', NX769J_GPU_RUNNABLE='0',
           NX769J_GPU_CLEAN_GROUPS='0', NX769J_GPU_CLEAN_TRACE='0', NX769J_GPU_CIVAC_GROUPS='0',
           NX769J_GPU_JOB_PHASES='0', NX769J_GPU_ALIAS_PROOF='0', NX769J_CA_MESSAGES='0', NX769J_GPU_IRQ='0',
           NX769J_CA_CLOCK='0', NX769J_GPU_WRITER='0', NX769J_GPU_CIVAC32='0', NX769J_TB_UBWC='0')


def builder():
    target = SimpleNamespace(IOS_VERSION='27.0', TRIPLE='arm64e-apple-ios27.0', check_object=None)
    with patch.dict(os.environ, ENV), patch.object(sys, 'path', sys.path[:]), \
            patch.dict(sys.modules, kernel_target=target):
        return runpy.run_path(str(ROOT / 'scripts/build-nx769j-gpu.py'))


HOOKS = r'''
#include "GpuJobOwners.h"
#ifdef NX769J_GPU_CP_RATE
#include "Nx769jGpuClock.h"
namespace nx769j_clock { Meter meter{}; }
#endif
namespace nx769j_gpu { GpuJobOwners gJobOwners; }
static bool is_owner=true, closed=false, stopping=false;
static constexpr uint64_t Pa=0xe43d0000, VA=0x20000000, Bytes=11071488;
static uint64_t active=Pa;
static unsigned check_count=0, fail_check=0;
extern "C" bool nx769j_is_current_presenter() {return is_owner;}
extern "C" bool nx769j_producer_closed() {return closed;}
extern "C" bool nx769j_gpu_admission_closed() {return stopping;}
static constexpr uint64_t PairPa=0x1a0000000ull,PairVA=0x29000000;
static constexpr uint32_t PairBytes=0xafa000,PairPages=PairBytes/4096;
static uint64_t pairPages[PairPages],pairFirst,pairMid,pairLast,pairLen;
static unsigned pairNotices,pairFence,pairRing;
static bool pairEnabled=false;
extern "C" int nx769j_tb710_slot(uint64_t p) {return pairEnabled && p==PairPa ? 0 : -1;}
extern "C" const uint64_t *nx769j_tb710_pages(uint64_t p) {return nx769j_tb710_slot(p)==0 ? pairPages : nullptr;}
extern "C" bool nx769j_tb710_read(uint64_t p) {return pairEnabled && p==Pa;}
extern "C" bool nx769j_tb710_metadata(uint64_t p,const uint32_t *m) {
 return p==PairPa && pairEnabled && m[0]==81920 && m[1]==4608 && m[2]==128 && m[3]==PairBytes;
}
extern "C" void tb710fu_dpu_ubwc_note_gpu_write(uint64_t p,uint32_t fence,uint32_t ring,
                                               uint64_t mid,uint64_t last,uint64_t len) {
 if(!pairEnabled)__builtin_trap();
 ++pairNotices;pairFirst=p;pairFence=fence;pairRing=ring;pairMid=mid;pairLast=last;pairLen=len;
}
extern "C" bool nx769j_gc_pa_active(uint64_t p) {return (p==active || nx769j_tb710_slot(p)==0) && ++check_count!=fail_check;}
extern "C" bool nx769j_gc_lease_pa(void *task,uint64_t address,uint64_t bytes,uint64_t *out) {
 if(task==current_task() && pairEnabled && address==PairVA && bytes==PairBytes){*out=PairPa;return true;}
 if(task!=current_task() || address!=VA || bytes!=Bytes)return false;
 *out=Pa;return active==Pa;
}
extern "C" int nx769j_presenter_pid() {return 1;}
extern "C" void proc_selfname(char *buf,int n) {std::strncpy(buf,"backboardd",n);}
static unsigned producers=0;
extern "C" void nx769j_cp_record(uint32_t,uint32_t,uint32_t,uint32_t,uint64_t,uint64_t) {}
extern "C" void nx769j_producer_record(uint32_t,uint32_t,uint32_t,uint64_t,uint64_t) {++producers;}
'''

COMPANION = r'''
int main() {
 Path p;
 CHECK(exposed(p)==kIOReturnSuccess);
 pairEnabled=true;
 for(unsigned i=0;i<PairPages;++i)pairPages[i]=PairPa+4096ull*i+(i>=1000 ? 0x10000 : 0);
 NativeAdrenoPreparedImport prep{};
 auto prepare=[&] {return NativeAdrenoMemory::prepareImport(current_task(),PairVA,PairBytes,40,PairBytes,&prep);};
 NativeAdrenoAbiBoAllocReply target{},companion{},ib{};
 NativeAdrenoAbiBoImport compressed{PairVA,PairBytes};
 CHECK(!prepare() && prep.nx_slot_pa==PairPa && !prep.held());
 const uint64_t saved=pairPages[42];
 for(uint64_t invalid:{uint64_t(0),saved+1,uint64_t(1)<<40,Pa}) {
  pairPages[42]=invalid;
  CHECK(p.client.importBo(&compressed,current_task(),&companion,&prep)==kIOReturnNotPermitted);
  CHECK(!prepare());
 }
 pairPages[42]=saved;
 CHECK(!p.client.importBo(&compressed,current_task(),&companion,&prep));
 auto *m=p.client.memoryOf(companion.handle);
 CHECK(m && m->leasedPa()==PairPa && m->ownerUncached() && m->spanCount()==2);
 CHECK(m->spans()[0].bytes==4096u*1000 && m->spans()[1].physical==pairPages[1000]);
 CHECK(m->spans()[1].offset==4096u*1000 && m->spans()[1].bytes==PairBytes-4096u*1000);
 NativeAdrenoMemory duplicate;
 CHECK(!prepare() && duplicate.importTask(current_task(),PairVA,PairBytes,40,PairBytes,&prep)==kIOReturnBusy);
 NativeAdrenoMemory::discardImport(&prep);
 NativeAdrenoAbiBoImport linear{VA,Bytes};
 CHECK(!NativeAdrenoMemory::prepareImport(current_task(),VA,Bytes,40,Bytes,&prep));
 CHECK(!p.client.importBo(&linear,current_task(),&target,&prep));
 NativeAdrenoAbiBoAlloc alloc{4096,12,0};
 CHECK(!p.client.allocBo(&alloc,&ib));
 NativeAdrenoAbiBoMap map{ib.handle,0x800000,3,0,2,0};
 NativeAdrenoAbiBoMapReply mapped{};
 CHECK(!p.client.mapBo(&map,&mapped));
 map.handle=target.handle;map.iova=0x900000;
 CHECK(!p.client.mapBo(&map,&mapped));
 map.handle=companion.handle;map.iova=0x1400000;
 CHECK(!p.client.mapBo(&map,&mapped));
 NativeAdrenoAbiMetadata meta{companion.handle,20,0,{}};
 memcpy(meta.text,"UBW4",4);
 uint32_t layout[4]={81920,4608,128,PairBytes};
 auto stamp=[&] {
  memcpy(meta.text+4,layout,sizeof(layout));
  return p.client.dispatch(NativeAdrenoMethodSetMetadata,&meta,sizeof(meta),nullptr,0,&ringclock);
 };
 for(unsigned k=0;k<4;++k){++layout[k];CHECK(stamp()==kIOReturnNotPermitted);--layout[k];}
 NativeAdrenoAbiSubmitManifest req{};
 req.base.buffer_count=1;
 req.base.buffers[0]={ib.handle,0x800000,128};
 req.manifest_flags=7;
 req.access_count=2;
 req.accesses[0]={target.handle,0,NativeAdrenoAccessFlagRead|2703,0};
 req.accesses[1]={companion.handle,0,NativeAdrenoAccessFlagWrite|PairPages,0};
 NativeAdrenoAbiSubmitReply result{};
 auto send=[&]{return p.client.dispatch(19,&req,sizeof(req),&result,sizeof(result),&ringclock);};
 auto reject=[&]{
  const unsigned before=cp.publish;
  CHECK(send()==kIOReturnNotPermitted && cp.publish==before && !p.execbuf.outstanding() && !pairNotices);
 };
 reject();
 CHECK(!stamp());
 req.access_count=1;reject();req.access_count=2;
 req.accesses[0].pages_and_flags=NativeAdrenoAccessFlagWrite|2703;reject();
 req.accesses[0].pages_and_flags=NativeAdrenoAccessFlagRead|2703;
 req.accesses[1].pages_and_flags=NativeAdrenoAccessFlagRead|PairPages;reject();
 req.accesses[1].pages_and_flags=NativeAdrenoAccessFlagWrite|PairPages;
 is_owner=false;reject();is_owner=true;
 closed=true;reject();closed=false;
 CHECK(!send() && result.fence && p.execbuf.outstanding()==1);
 CHECK(pairNotices==1 && pairFence==result.fence && pairRing==0 && pairLen==PairBytes);
 CHECK(pairFirst==PairPa && pairLast==pairPages[PairPages-1] && pairMid==pairPages[PairPages/2]);
 fencemem[1]=result.fence;
 CHECK(!p.execbuf.retireCompleted() && !p.execbuf.outstanding());
 CHECK(!p.client.releaseAll(&ringclock,1000));
 CHECK(!prepare() && !duplicate.importTask(current_task(),PairVA,PairBytes,40,PairBytes,&prep) && !duplicate.release());
 puts("PASS TB710 paired imports, frozen spans, UBW4 metadata, writer notice and re-lease");
}
'''

LEASE = r'''
int main() {
 Path p;
 CHECK(exposed(p)==kIOReturnSuccess);
 NativeAdrenoAbiParams q{};
 CHECK(p.client.query(&q)==0);
 CHECK(q.flags&NativeAdrenoParamsSubmitManifestFlex);
 CHECK(!(q.flags&NativeAdrenoParamsOwnedCoherent));
 CHECK(!(q.flags&NativeAdrenoParamsImportRwCoherent));
 NativeAdrenoPreparedImport prep{};
 auto prepare=[&] {return NativeAdrenoMemory::prepareImport(current_task(),VA,Bytes,40,Bytes,&prep);};
 CHECK(!prepare() && prep.nx_slot_pa==Pa && !prep.held());
 NativeAdrenoAbiBoAllocReply target{},ib{};
 NativeAdrenoAbiBoImport imp{VA,Bytes};
 active=0;
 CHECK(p.client.importBo(&imp,current_task(),&target,&prep)==kIOReturnNotPermitted);
 active=Pa;
 CHECK(!prepare() && p.client.importBo(&imp,current_task(),&target,&prep)==0);
 CHECK(!fixture.imported);
 NativeAdrenoMemory duplicate;
 CHECK(!prepare());
 CHECK(duplicate.importTask(current_task(),VA,Bytes,40,Bytes,&prep)==kIOReturnBusy);
 NativeAdrenoMemory::discardImport(&prep);
 auto *m=p.client.memoryOf(target.handle);
 CHECK(m && m->leasedPa()==Pa && m->ownerUncached() && m->imported() && m->backed());
 CHECK(!m->holdsCpuLines(true) && !m->needsAcquireDeviceWrites());
 NativeAdrenoAbiBoAlloc alloc{4096,12,0};
 CHECK(!p.client.allocBo(&alloc,&ib));
 NativeAdrenoAbiBoMap map{ib.handle,0x800000,3,0,2,0};
 NativeAdrenoAbiBoMapReply mapped{};
 CHECK(!p.client.mapBo(&map,&mapped));
 map.handle=target.handle;
 map.iova=0x900000;
 active=0;
 CHECK(p.client.mapBo(&map,&mapped)==kIOReturnNotPermitted);
 active=Pa;
 CHECK(!p.client.mapBo(&map,&mapped));
 NativeAdrenoAbiSubmitManifest req{};
 req.base.buffer_count=1;
 req.base.buffers[0]={ib.handle,0x800000,128};
 req.manifest_flags=7;
 req.access_count=1;
 req.accesses[0]={target.handle,0,NativeAdrenoAccessFlagWrite|2703,0};
 NativeAdrenoAbiSubmitReply result{};
 auto send=[&]{return p.client.dispatch(19,&req,sizeof(req),&result,sizeof(result),&ringclock);};
 auto reject=[&](int rc){
  const unsigned before=cp.publish;
  CHECK(send()==rc && !p.execbuf.outstanding() && before==cp.publish);
 };
 req.manifest_flags=3|(1u<<24);reject(kIOReturnBadArgument);
 req.manifest_flags=3|(1u<<25);reject(kIOReturnBadArgument);
 req.manifest_flags=7;
 active=0;reject(kIOReturnNotPermitted);active=Pa;
 closed=true;reject(kIOReturnNotPermitted);closed=false;
 is_owner=false;reject(kIOReturnNotPermitted);is_owner=true;
 req.accesses[0].pages_and_flags=NativeAdrenoAccessFlagRead|2703;reject(kIOReturnNotPermitted);
 req.accesses[0].pages_and_flags=NativeAdrenoAccessFlagWrite|2704;reject(kIOReturnNotPermitted);
 req.accesses[0].pages_and_flags=NativeAdrenoAccessFlagWrite|2703;
 req.base.buffers[0].handle=target.handle;reject(kIOReturnNotPermitted);req.base.buffers[0].handle=ib.handle;
 req.manifest_flags=5;reject(kIOReturnNotPermitted);req.manifest_flags=7;
 stopping=true;reject(kIOReturnNotReady);stopping=false;
 fail_check=check_count+2;reject(kIOReturnNotPermitted);
 NativeAdrenoAbiBoFree drop{target.handle};
#ifdef NX769J_GPU_CP_RATE
 nx769j_clock::Report rate{};
 p.ring.setTimeline(true);
 cp.regs[nx769j_clock::Control]=1;
 CHECK(!nx769j_clock::meter.tick(358009,11,rate));
#endif
 for(unsigned i=0;i<3;i++) {
  if(i<2){req.manifest_flags=i?3:7;CHECK(!send());}
  else {
   struct Msg {NativeAdrenoAbiSubmitManifestFlexHdr hdr;NativeAdrenoAbiSubmitBuffer ib; NativeAdrenoAbiSubmitAccess access;};
   Msg flex{{1,1,7,0,0,0,0,11},req.base.buffers[0],req.accesses[0]};
   auto submit21=[&] {return p.client.dispatch(21,&flex,sizeof(flex),&result,sizeof(result),&ringclock);};
   active=0;CHECK(submit21()==kIOReturnNotPermitted);active=Pa;
   CHECK(!submit21());
  }
  CHECK(result.fence==i+1 && p.execbuf.outstanding()==1);
  CHECK(p.client.freeBo(&drop)==kIOReturnBusy);
  uint32_t issued=0,retired=0,rings[2]={};
  CHECK(p.execbuf.softwareFenceStatus(&issued,&retired,rings) && issued==i+1 && retired==i);
  fencemem[1]=i+1;
  CHECK(!p.execbuf.retireCompleted() && !p.execbuf.outstanding());
  CHECK(p.execbuf.softwareFenceStatus(&issued,&retired,rings) && retired==i+1);
 }
#ifdef NX769J_GPU_CP_RATE
 CHECK(nx769j_clock::meter.tick(0,0,rate));
 CHECK(rate.attempts==0 && rate.armed==0);
 p.ring.setTimeline(false);
#endif
 CHECK(producers==0 && !p.client.freeBo(&drop));
 CHECK(!prepare() && !duplicate.importTask(current_task(),VA,Bytes,40,Bytes,&prep) && !duplicate.release());
 // Exercise both maximum wire layouts with distinct imports, without growing IB slots.
 NativeAdrenoAbiSubmitManifest max19{};
 max19.base.buffer_count=128;
 max19.manifest_flags=3;
 max19.access_count=60;
 struct FullFlex {NativeAdrenoAbiSubmitManifestFlexHdr hdr;NativeAdrenoAbiSubmitBuffer ib[8];NativeAdrenoAbiSubmitAccess accesses[160];};
 FullFlex max21{};
 static_assert(sizeof(max21)==4080);
 max21.hdr.buffer_count=8;
 max21.hdr.access_count=160;
 max21.hdr.manifest_flags=7;
 for(unsigned i=0;i<128;i++) {
  NativeAdrenoAbiBoAllocReply b{};
  CHECK(!p.client.allocBo(&alloc,&b));
  NativeAdrenoAbiBoMap cmdMap{b.handle,0x900000+i*4096u,3,0,2,0};
  CHECK(!p.client.mapBo(&cmdMap,&mapped));
  max19.base.buffers[i]={b.handle,cmdMap.iova,128};
  if(i<8)max21.ib[i]=max19.base.buffers[i];
 }
 for(unsigned i=0;i<160;i++) {
  NativeAdrenoAbiBoImport view{0x30000000u+i*4096u,4096};
  NativeAdrenoAbiBoAllocReply b{};
  CHECK(!p.client.importBo(&view,current_task(),&b));
  NativeAdrenoAbiBoMap vMap{b.handle,0xb00000+i*4096u,3,0,2,0};
  CHECK(!p.client.mapBo(&vMap,&mapped));
  max21.accesses[i]={b.handle,0,NativeAdrenoAccessFlagWrite|1,0};
  if(i<60) {
   NativeAdrenoAbiSubmitAccessLegacy row{b.handle,0,NativeAdrenoAccessFlagWrite|1};
   std::memcpy(reinterpret_cast<unsigned char *>(max19.accesses)+i*sizeof(row),&row,sizeof(row));
  }
 }
 for(unsigned method:{19u,21u}) {
  const size_t holds=method==19?188:168;
  const auto before=p.execbuf.stats();
  const void *packet=method==19?(const void *)&max19:(const void *)&max21;
  CHECK(!p.client.dispatch(method,packet,4080,&result,sizeof(result),&ringclock));
  CHECK(p.execbuf.stats().references_held==before.references_held+holds);
  NativeAdrenoAbiBoFree last{max21.accesses[method==19?59:159].handle};
  CHECK(p.client.freeBo(&last)==kIOReturnBusy);
  fencemem[1]=result.fence;
  CHECK(!p.execbuf.retireCompleted() && !p.execbuf.outstanding());
  CHECK(p.execbuf.stats().references_retired==before.references_retired+holds);
 }
 CHECK(producers==2);
#ifdef NX769J_GPU_CP_RATE
 // Valid retired time, changed epoch, closed presenter and a non-presenter.
 p.ring.setTimeline(true);
 req.access_count=0;req.manifest_flags=7;
 for(unsigned mode=0;mode<4;mode++) {
  CHECK(!nx769j_clock::meter.tick(359008+mode,11,rate));
  is_owner=mode!=3;
  CHECK(!send() && result.fence && p.execbuf.outstanding()==1);
  const unsigned off=(result.fence&63)*4;
  fencemem[512/4+off]=1000;fencemem[512/4+off+2]=20200;
  fencemem[1536/4+off]=2000;fencemem[1536/4+off+2]=836000;
  fencemem[1]=result.fence;
  if(mode==1)nx769j_clock::meter.invalidate();
  if(mode==2)closed=true;
  CHECK(!p.execbuf.retireCompleted() && !p.execbuf.outstanding());
  closed=false;is_owner=true;
  CHECK(nx769j_clock::meter.tick(0,0,rate));
  CHECK(rate.attempts==unsigned(mode!=3) && rate.armed==unsigned(mode!=3));
  CHECK(rate.levels[2].count==unsigned(!mode));
  if(!mode)CHECK(rate.levels[2].cycles==834000 && rate.levels[2].ticks==19200);
 }
 puts("PASS CP rate producer, conversion exclusion, changed epoch and presenter lifetime");
#endif
 CHECK(!p.client.releaseAll(&ringclock,1000));
 puts("PASS mainline direct lease, retirement and manifest routes");
}
'''

PRIVATE = r'''
extern "C" volatile uint32_t native_adreno_io_coherent;
int main() {
 Path p;
 CHECK(exposed(p)==kIOReturnSuccess);
 native_adreno_maint_all=0;
 native_adreno_maint_scoped=1;
 native_adreno_io_coherent=1;
 NativeAdrenoAbiBoAlloc alloc{8192,12,0};
 NativeAdrenoAbiBoAllocReply bo{};
 NativeAdrenoAbiBoMapReply mapped{};
 NativeAdrenoSubmitManifest manifest{};
 manifest.complete=true;
 const uint64_t *none=nullptr;
 auto cost=[&](size_t expected) {
  size_t before=fixture.physical_bytes;
  CHECK(!p.vm.publishMappedScoped(&manifest,false));
  CHECK(fixture.physical_bytes==before+expected);
  CHECK(!p.vm.publishMappedScoped(none,0));
  CHECK(fixture.physical_bytes==before+2*expected);
  return 0;
 };
 for(unsigned trial=0;trial<3;++trial) {
  CHECK(!p.client.allocBo(&alloc,&bo));
  NativeAdrenoAbiBoCpuMap cpu{bo.handle};
  NativeAdrenoAbiBoCpuMapReply view{};
  if(trial==1)CHECK(!p.client.cpuMap(&cpu,&view));
  NativeAdrenoAbiBoMap map{bo.handle,0x800000,3,0,2,0};
  const uint64_t vm_handle=p.vm.nextHandle();
  size_t before=fixture.physical_bytes;
  CHECK(!p.client.mapBo(&map,&mapped));
  CHECK(fixture.physical_bytes==before+8192);
  auto *memory=p.client.memoryOf(bo.handle);
  CHECK(memory && memory->nxPrivateSystem()==(trial!=1));
  CHECK(!cost(trial==1?8192:0));
  before=fixture.physical_bytes;
  manifest.complete=false;
  CHECK(!p.vm.publishMappedScoped(&manifest,false));
  CHECK(fixture.physical_bytes==before+8192);
  manifest.complete=true;
  native_adreno_maint_all=1;
  CHECK(!cost(8192));native_adreno_maint_all=0;
  native_adreno_io_coherent=0;
  CHECK(!cost(8192));native_adreno_io_coherent=1;
  CHECK(!p.vm.holdJob(vm_handle));CHECK(!cost(8192));
  CHECK(!p.vm.retireJobAfterCompletion(vm_handle));
  NativeAdrenoAbiSubmitManifest req{};
  req.base.buffer_count=1;req.base.buffers[0]={bo.handle,map.iova,128};
  req.manifest_flags=3;
  NativeAdrenoAbiSubmitReply result{};
  before=fixture.physical_bytes;
  CHECK(!p.client.dispatch(19,&req,sizeof(req),&result,sizeof(result),&ringclock));
  CHECK(result.fence && p.execbuf.outstanding()==1 && fixture.physical_bytes==before+8192);
  if(trial==0)CHECK(!p.client.cpuMap(&cpu,&view));
  fencemem[1]=result.fence;
  CHECK(!p.execbuf.retireCompleted() && !p.execbuf.outstanding());
  CHECK(fixture.physical_bytes==before+16384);
  if(trial==2) {
   CHECK(!cost(0));
   CHECK(!p.client.cpuMap(&cpu,&view));
  }
  CHECK(view.token && !memory->nxPrivateSystem());
  CHECK(!cost(8192));
  NativeAdrenoAbiBoCpuUnmap unmap{bo.handle,view.token,0};
  CHECK(!p.client.cpuUnmap(&unmap));
  CHECK(!memory->nxPrivateSystem());
  CHECK(!cost(8192)); // Cached views can outlive the token lease.
  before=fixture.physical_bytes;
  NativeAdrenoAbiBoFree drop{bo.handle};
  CHECK(!p.client.freeBo(&drop) && fixture.physical_bytes==before+8192);
 }
 CHECK(!p.client.releaseAll(&ringclock,1000));
 puts("PASS private allocation, sticky view, CP completion and slot reuse");
}
'''


class Mainline(unittest.TestCase):
    @unittest.skipUnless(os.getenv('NX769J_MAINLINE_GPU_OUT'), 'set NX769J_MAINLINE_GPU_OUT for arm64e receipts')
    def test_archive_callbacks(self):
        gpu = Path(os.environ['NX769J_MAINLINE_GPU_OUT'])
        receipt = json.loads((gpu/'gpu-build.json').read_bytes())
        for k in ('adreno740_revision', 'adreno740_abi_sha256'):
            self.assertEqual(receipt[k], PINS[k])
        free_patch = receipt.get('free_spans') or receipt.get('free_trace')
        self.assertEqual(receipt['adreno740_patches'], [p for p in PINS['adreno740_patches']
                         if (receipt.get('cp_rate') or p['file'] != '0010-cp-rate.patch')
                         and (free_patch or p['file'] != '0012-free-spans.patch')
                         and (receipt.get('free_phases') or p['file'] != '0013-free-phases.patch')
                         and (receipt.get('system_spans') or p['file'] != '0014-system-spans.patch')
                         and (receipt.get('clean_groups') or receipt.get('clean_trace') or
                              p['file'] != '0015-clean-groups.patch')
                         and (receipt.get('civac_groups') or
                              (receipt.get('job_phases') and receipt.get('clean_trace')) or
                              p['file'] != '0016-import-write-groups.patch')
                         and (receipt.get('alias_proof') or p['file'] != '0017-submit-pair.patch')
                         and (receipt.get('cp_irq') or p['file'] != '0018-cp-irq.patch')
                         and (receipt.get('civac32') or p['file'] != '0019-civac32.patch')
                         and (receipt.get('tb_ubwc') or p['file'] != '0020-tb710-companion.patch')])
        self.assertEqual(receipt['metal_profile'], 'mainline')
        self.assertEqual(receipt['target'], 'arm64e-apple-ios27.0')
        self.assertTrue(receipt['presenter_task'] and receipt['orderly_edl'])
        self.assertFalse(any(receipt[k] for k in ('bo_prefix', 'cache_ranges', 'cache_unroll', 'wc_walk_gate',
                                                  'poll_backoff', 'prepared_runs', 'clock_audit')))
        self.assertIn('NativeAdrenoPool.o', receipt['objects'])
        self.assertEqual(sha256((gpu/'adreno740/NativeAdrenoABI.h').read_bytes()).hexdigest(),
                         PINS['adreno740_abi_sha256'])
        archive = gpu / 'libNX769JGpu.a'
        obj = gpu / 'NX769JGpu.combined.o'
        self.assertEqual(subprocess.check_output(['llvm-ar', 't', archive], text=True).splitlines(), [obj.name])
        member = subprocess.check_output(['llvm-ar', 'p', archive, obj.name])
        raw = obj.read_bytes()
        # Darwin ar includes alignment newlines at the end of each member.
        self.assertIn(len(member), (len(raw), (len(raw) + 7) & ~7))
        self.assertEqual(member[len(raw):], b'\n' * (len(member)-len(raw)))
        self.assertEqual(sha256(member[:len(raw)]).digest(), sha256(raw).digest())
        exported = set(subprocess.check_output(['llvm-nm', '-jgU', obj], text=True).splitlines())
        imported = set(subprocess.check_output(['llvm-nm', '-ju', obj], text=True).splitlines())
        required = {'_nx769j_display_idle', '_nx769j_resident_gpu_drain', '_nx769j_gpu_admission_closed',
                    '_nx769j_swap_edge', '_nx769j_swap_probe', '_nx769j_gpu_methods_tick',
                    '_native_adreno_fences_detail', '_native_adreno_scanout_writer',
                    '_native_adreno_surface_fences', '_native_adreno_new_user_client'}
        self.assertFalse(required - exported)
        self.assertFalse({'_sheng_sched_note_gpu_client_thread', '_nx769j_bo_prepare_prefix_path'} & imported)
        for name, callbacks in {
                'Memory': ['gc_lease_pa', 'gc_pa_active'],
                'UserClient': ['gc_pa_active', 'gpu_admission_closed', 'is_current_presenter', 'producer_closed'],
                'Submit': ['cp_record', 'producer_record', 'is_current_presenter', 'gc_pa_active',
                           'gpu_admission_closed', 'presenter_pid', 'producer_closed'],
                'Publish': ['display_progress', 'gop_client_call', 'gop_client_closed', 'driver_resetting'],
        }.items():
            source = gpu / ('NativeAdreno' + name + '.o')
            branches = subprocess.check_output(['llvm-objdump', '-dr', '--no-show-raw-insn', source],
                                               text=True).splitlines()
            targets = [line.split()[-1] for line in branches if 'ARM64_RELOC_BRANCH26' in line]
            for callback in callbacks:
                self.assertIn('_nx769j_' + callback, targets)
            if name == 'Publish':
                self.assertEqual(targets.count('_nx769j_gop_client_closed'), 2)
        self.assertIn(b'NX769J M21 id=', raw)
        self.assertEqual(bool(receipt.get('runnable')), b'NX769J GREADY id=' in raw)
        self.assertEqual(bool(receipt.get('runnable') and receipt.get('job_phases')),
                         b'NX769J GEND id=' in raw)
        self.assertEqual(bool(receipt.get('job_phases')), b'NX769J GJOB id=' in raw)
        self.assertEqual(bool(receipt.get('job_phases')), '_nx769j_gpu_job_phase' in exported)
        submit = subprocess.check_output(['llvm-nm', '-ju', gpu/'NativeAdrenoSubmit.o'], text=True)
        self.assertEqual(bool(receipt.get('job_phases')), '_nx769j_gpu_job_phase' in submit.splitlines())
        self.assertEqual(bool(receipt.get('runnable')), '_nx769j_gpu_runtime_self' in exported)
        self.assertNotIn('_nx769j_writer_fences', exported)
        timer = {'_nx769j_clock_open', '_nx769j_clock_close', '_nx769j_clock_stop'}
        self.assertEqual(timer & imported, timer if receipt.get('ca_clock') else set())
        hooks = {'_nx769j_ca_open', '_nx769j_ca_close'}
        self.assertEqual(hooks & imported, hooks if receipt.get('ca_messages') else set())
        if receipt.get('ca_messages'):
            self.assertTrue(receipt['runnable'])
        self.assertEqual(bool(receipt.get('system_spans')), b'NX769J M2 id=' in raw)
        self.assertEqual(bool(receipt.get('system_spans')), any('NativeAdrenoSpanOffer' in x for x in exported))
        self.assertEqual(bool(receipt.get('free_trace')), b'NX769J M4 id=' in raw)
        self.assertEqual(bool(receipt.get('free_phases')), b'NX769J M4P id=' in raw)
        self.assertEqual(bool(receipt.get('free_phases')), any('unmapTimed' in x for x in exported))
        if receipt.get('free_phases'):
            self.assertTrue(receipt['free_spans'] and receipt['free_trace'])
        same = receipt.get('smmu_same_list')
        if same is not None:
            self.assertEqual({k: same[k] for k in PINS['smmu_same_list']}, PINS['smmu_same_list'])
            self.assertEqual(same['path'], 'gpu-smmu/ArmSmmu4KLive.c')
            self.assertEqual(sha256((gpu/same['path']).read_bytes()).hexdigest(), same['output_sha256'])
            self.assertEqual(sha256((gpu/'ArmSmmu4KLive.c.o').read_bytes()).hexdigest(), same['object_sha256'])
            self.assertEqual(receipt['objects'].count('ArmSmmu4KLive.c.o'), 1)
        self.assertEqual(bool(receipt.get('free_spans')), any('releaseDeferred' in x for x in exported))
        for unit, symbol in [('UserClient', 'releaseDeferred'), ('Publish', 'NativeAdrenoDeferredFree7discard')]:
            imports = subprocess.check_output(['llvm-nm', '-ju', gpu / ('NativeAdreno' + unit + '.o')], text=True)
            self.assertEqual(bool(receipt.get('free_spans')), symbol in imports)
        self.assertEqual(bool(receipt.get('cp_rate')), b'NX769J GCLK id=' in raw)
        if receipt.get('cp_rate'):
            for name in ('submitClock', 'clockDelta'):
                self.assertTrue(any(name in sym for sym in exported))
        self.assertEqual(bool(receipt.get('alias_proof')), any('resolveAndPublish' in x for x in exported))
        if receipt['import_alias']:
            self.assertIn(b'NX769J GPU alias publish hits=', raw)
        if receipt['ca_note']:
            self.assertIn(b'NX769J CA v=1 pid=', raw)
        if receipt.get('private_retire'):
            self.assertTrue(receipt['private_bo'])
            self.assertIn(b'NX769J GPU deferred acquire skips=', raw)
        if receipt['private_bo']:
            self.assertIn(b'NX769J GPU private submit skips=', raw)
        self.assertEqual(bool(receipt.get('clean_trace')), b'NX769J GCLEAN id=' in raw)
        detailed = bool(receipt.get('clean_trace') and (receipt.get('civac_groups') or receipt.get('job_phases')))
        self.assertIs(receipt.get('civac_trace', detailed), detailed)
        self.assertEqual(detailed, b'NX769J GCIVAC id=' in raw)
        if receipt.get('civac_groups'):
            self.assertTrue(receipt.get('clean_groups'))
        if receipt.get('cp_irq'):
            for key, name in (('cp_irq_source_sha256', 'Nx769jCpIrq.inc'),
                              ('tb_irq_source_sha256', 'Nx769jTb710Irq.inc')):
                self.assertEqual(receipt[key], sha256((ROOT/'package/gpu'/name).read_bytes()).hexdigest())
            self.assertIn(b'NX769J TBIRQ irq=', raw)
            for symbol in ('_assert_wait_timeout', '_clear_wait', '_thread_block', '_thread_wakeup_prim'):
                self.assertIn(symbol, imported)
        companion = bool(receipt.get('tb_ubwc'))
        if companion:
            self.assertTrue(receipt['cp_irq'] and receipt['writer_report'])
        self.assertEqual('_nx769j_tb710_seal' in exported, companion)
        for symbol in ('_nx769j_tb710_read', '_nx769j_tb710_slot', '_nx769j_tb710_pages',
                       '_nx769j_tb710_metadata', '_tb710fu_dpu_ubwc_note_gpu_write', '_nx769j_tb710_commit_locked'):
            self.assertEqual(symbol in imported, companion, symbol)
        if receipt.get('civac32'):
            self.assertTrue(receipt['mainline_lines8'])
        if receipt['mainline_lines8']:
            asm = subprocess.check_output(['llvm-objdump', '-d', '-C', '--no-show-raw-insn',
                                           gpu/'NativeAdrenoCpu.o'], text=True)
            lines = asm.splitlines()
            start = next(i for i, line in enumerate(lines) if 'maintainPhysicalBatch(' in line and line.endswith('>:'))
            batch = lines[start+1:]
            for i, line in enumerate(batch):
                if line.endswith('>:'):
                    batch = batch[:i]
                    break
            for op in ('cvac', 'civac', 'ivac'):
                width = 32 if op == 'civac' and receipt.get('civac32') else 8
                self.assertEqual(sum(line.split()[1:3] == ['dc', op+','] for line in batch), width+1)
            self.assertEqual(sum(line.split()[1:3] == ['dsb', 'sy'] for line in batch), 2)
        print('PASS arm64e board calls and archive', sha256(archive.read_bytes()).hexdigest())

    def test_read_trace_does_not_enable_imported_writer_path(self):
        selected = builder()['imported_writer_overlay']
        with patch.dict(os.environ, ENV):
            for groups in ('0', '1'):
                for jobs in ('0', '1'):
                    for trace in ('0', '1'):
                        with patch.dict(os.environ, NX769J_GPU_CLEAN_GROUPS='1',
                                        NX769J_GPU_CLEAN_TRACE=trace, NX769J_GPU_JOB_PHASES=jobs,
                                        NX769J_GPU_CIVAC_GROUPS=groups):
                            self.assertEqual(selected(), groups == '1' or jobs == trace == '1')

    def test_tb710_and_civac32_selection(self):
        options = builder()['companion_options']
        with patch.dict(os.environ, ENV):
            for bits in range(32):
                names = ('NX769J_GPU_CIVAC32', 'NX769J_GPU_LINES8', 'NX769J_TB_UBWC',
                         'NX769J_GPU_IRQ', 'NX769J_GPU_WRITER')
                args = {name: str((bits >> i) & 1) for i, name in enumerate(names)}
                with self.subTest(bits=bits), patch.dict(os.environ, args):
                    if (bits & 1 and not bits & 2) or (bits & 4 and bits & 24 != 24):
                        with self.assertRaises(ValueError):
                            options('mainline')
                    else:
                        self.assertEqual(options('mainline'), (bool(bits & 1), bool(bits & 4)))
                    if bits & 5:
                        with self.assertRaises(ValueError):
                            options('r272')

    def test_selection_and_digest_rejections(self):
        build = builder()
        choose = build['driver_inputs']
        with patch.dict(os.environ, ENV):
            old = choose(PINS, ROOT, 'r272')
            with patch.dict(os.environ, NX769J_CA_CLOCK='1'), self.assertRaisesRegex(ValueError, 'requires CA'):
                choose(PINS, ROOT, 'mainline')
            with patch.dict(os.environ, NX769J_CA_MESSAGES='1'), self.assertRaisesRegex(ValueError, 'runnable sampler'):
                choose(PINS, ROOT, 'mainline')
            with patch.dict(os.environ, NX769J_GPU_ALIAS_PROOF='1'), self.assertRaisesRegex(ValueError, 'import aliases'):
                choose(PINS, ROOT, 'mainline')
            with patch.dict(os.environ, NX769J_GPU_CIVAC_GROUPS='1'), self.assertRaisesRegex(ValueError, 'worker pool'):
                choose(PINS, ROOT, 'mainline')
            with patch.dict(os.environ, NX769J_GPU_PRIVATE_RETIRE='1'), self.assertRaisesRegex(ValueError, 'lifetime'):
                choose(PINS, ROOT, 'mainline')
            for spans, trace in [('0', '0'), ('1', '0'), ('0', '1')]:
                with patch.dict(os.environ, NX769J_GPU_FREE_PHASES='1', NX769J_GPU_FREE_SPANS=spans,
                                NX769J_GPU_FREE_TRACE=trace), self.assertRaisesRegex(ValueError, 'phases'):
                    choose(PINS, ROOT, 'mainline')
            for key in ('NX769J_GPU_PRIVATE_BO', 'NX769J_GPU_LINES8', 'NX769J_GPU_IMPORT_ALIAS',
                        'NX769J_CA_NOTE', 'NX769J_GPU_PRIVATE_RETIRE', 'NX769J_GPU_CP_RATE',
                        'NX769J_GPU_FREE_SPANS', 'NX769J_GPU_FREE_TRACE', 'NX769J_GPU_FREE_PHASES',
                        'NX769J_GPU_SMMU_SAME_LIST', 'NX769J_GPU_SYSTEM_SPANS', 'NX769J_GPU_CLEAN_GROUPS', 'NX769J_GPU_CLEAN_TRACE', 'NX769J_GPU_RUNNABLE',
                        'NX769J_GPU_CIVAC_GROUPS', 'NX769J_GPU_JOB_PHASES', 'NX769J_GPU_ALIAS_PROOF', 'NX769J_GPU_IRQ',
                        'NX769J_CA_CLOCK', 'NX769J_GPU_WRITER', 'NX769J_GPU_CIVAC32', 'NX769J_TB_UBWC'):
                for value in ('1', 'true', '-1'):
                    with patch.dict(os.environ, {key: value}), self.assertRaises(ValueError):
                        choose(PINS, ROOT, 'r272')
            self.assertNotEqual(old['adreno740_revision'], PINS['adreno740_revision'])
            self.assertNotIn('NativeAdrenoPool.cpp', old['adreno740_sources'])
            self.assertIn('NativeAdrenoPool.cpp', PINS['adreno740_sources'])
            for key in ('XNU_RESIDENT_IO', 'XNU_RESIDENT_DRIVERS', 'NX769J_RESIDENT_DIRECT',
                        'NX769J_ORDERLY_EDL', 'NX769J_GOP_CLIENT_CLOSE', 'NX769J_GPU_CACHE_RANGES',
                        'NX769J_GPU_BO_PREFIX', 'NX769J_GPU_CLOCK_AUDIT', 'NX769J_GPU_POLL_BACKOFF',
                        'NX769J_DISPLAY_TICKET_AUDIT', 'NX769J_GPU_PREPARED_RUNS'):
                with self.subTest(key=key), patch.dict(os.environ, {key: str(1-int(ENV[key]))}), self.assertRaises(ValueError):
                    choose(PINS, ROOT, 'mainline')
            with self.assertRaises(ValueError):
                choose(PINS, ROOT, 'other')
            with patch.object(subprocess, 'check_output', return_value='0'*40), self.assertRaisesRegex(ValueError, 'gitlink'):
                choose(PINS, ROOT, 'mainline')
            patches = PINS['adreno740_patches']
            for rows in ([], patches[::-1], patches[:-1], [dict(patches[0], sha256='0'*64), *patches[1:]]):
                with self.assertRaises(ValueError), patch.object(subprocess, 'run', side_effect=AssertionError):
                    build['patch_adreno'](ROOT, dict(PINS, adreno740_patches=rows))

    @unittest.skipUnless(os.getenv('NX769J_GPU_TREE'), 'set NX769J_GPU_TREE to the resolved UniXNU tree')
    def test_real_mainline(self):
        tree = Path(os.environ['NX769J_GPU_TREE'])
        catalog = (tree / 'components.toml').resolve().parent
        build = builder()
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, ENV):
            work = Path(folder)
            src = work / 'adreno740'
            driver = build['driver_inputs'](PINS, catalog, 'mainline')
            raw = subprocess.check_output(['git', '-C', catalog / 'drivers/Adreno740', 'archive',
                                           '--format=tar', driver['adreno740_revision']])
            with tarfile.open(fileobj=io.BytesIO(raw)) as files:
                files.extractall(src, filter='data')
            pristine = {f.name: f.read_bytes() for f in src.iterdir() if f.is_file()}
            with patch.dict(os.environ, NX769J_GPU_CP_RATE='1', NX769J_GPU_FREE_SPANS='1', NX769J_GPU_FREE_TRACE='1',
                            NX769J_GPU_FREE_PHASES='1', NX769J_GPU_SYSTEM_SPANS='1',
                            NX769J_GPU_IMPORT_ALIAS='1', NX769J_GPU_ALIAS_PROOF='1', NX769J_GPU_IRQ='1', NX769J_GPU_WRITER='1',
                            NX769J_GPU_LINES8='1', NX769J_GPU_CIVAC32='1', NX769J_TB_UBWC='1',
                            NX769J_GPU_CLEAN_GROUPS='1', NX769J_GPU_CLEAN_TRACE='1', NX769J_GPU_CIVAC_GROUPS='1'):
                self.assertEqual(build['patch_adreno'](src, driver), PINS['adreno740_patches'])
            self.assertEqual((src/'NativeAdrenoABI.h').read_bytes(), pristine['NativeAdrenoABI.h'])
            self.assertEqual((src/'NativeAdrenoScanoutSync.h').read_bytes(), pristine['NativeAdrenoScanoutSync.h'])
            self.assertEqual(sha256(pristine['NativeAdrenoABI.h']).hexdigest(), driver['adreno740_abi_sha256'])
            pub = (src/'NativeAdrenoPublish.cpp').read_text()
            close = pub[pub.index('IOReturn AGXDeviceUserClient::clientClose()'):pub.index('void AGXDeviceUserClient::free()')]
            self.assertLess(close.index('IOLockUnlock(g.lock)'), close.index('if(!status && handoffCalls_.close())'))
            self.assertLess(pub.index('if(!handoffCalls_.enter())'), pub.index('reply=nx769j_gop_client_call'))
            self.assertLess(pub.index('reply=nx769j_gop_client_call'), pub.index('if(handoffCalls_.leave())'))
            self.assertIn('dispatchWithRetireRetry(', pub)
            self.assertIn('LockRetire,LockClockWords', pub)
            self.assertIn('lockWait[LockRetire]+=mach_absolute_time()-before;', pub)
            dispatch = pub[pub.index('NativeAdrenoDeferredFree deferred;'):pub.index('if(alloc && request.bytes>=')]
            self.assertLess(dispatch.index('collectFreedPages(nullptr);'), dispatch.index('waitRetireIdleLocked();'))
            self.assertLess(dispatch.index('waitRetireIdleLocked();'), dispatch.index('if(freeing && connection->live_)collect();'))
            self.assertLess(dispatch.rindex('collectFreedPages(nullptr);'), dispatch.index('unlockTimed(lockWait);'))
            self.assertLess(dispatch.index('unlockTimed(lockWait);'), dispatch.index('deferred.discard();'))
            self.assertLess(dispatch.index('retried=true;'), dispatch.index('waitRetireIdleLocked();'))
            self.assertIn('if(!retried && !status && freed.descriptor && lockWait[LockFreeMeta])', dispatch)
            self.assertIn('!g.retire_in_flight && !g.submit->outstanding()', pub)
            self.assertIn('if(!status)terminate();', close)
            self.assertNotIn('nx769j_access::', (src/'NativeAdrenoUserClient.cpp').read_text())
            if shutil.which('g++'):
                cpu = (src/'NativeAdrenoCpu.cpp').read_text()
                first = cpu.index('struct ReadCleanJob {')
                last = cpu.index("/* A user BO's pages become", first)
                work = cpu[first:last].replace('__asm__ volatile("dsb sy":::"memory");',
                                               '__atomic_thread_fence(__ATOMIC_SEQ_CST);')
                self.assertNotIn('__asm__', work)
                preamble = r'''
#include <cassert>
#include <cstdint>
#include <cstddef>
#include "Nx769jGpuMethods.h"
using IOReturn=int;
enum {kIOReturnSuccess, kIOReturnBadArgument, kIOReturnNotReady};
enum NativeAdrenoCacheOperation { NativeAdrenoClean, NativeAdrenoCleanInvalidate, NativeAdrenoInvalidate };
struct NativeAdrenoPhysicalSpan {};
using thread_call_param_t=void*;
enum {THREAD_CALL_PRIORITY_HIGH, THREAD_CALL_PRIORITY_KERNEL, THREAD_CALL_PRIORITY_USER};
using Callback=void (*)(void*,void*);
struct Task { Callback fn; void *arg; unsigned priority; };
using thread_call_t=Task*;
static Task tasks[5];
static unsigned allocations, started, joined, cancelBits, covered, pageMask, want, failAt;
static bool interrupts=true;
static auto mach_absolute_time() {static uint64_t n=123;return ++n;}
static bool ml_get_interrupts_enabled() {return interrupts;}
static bool ml_at_interrupt_context() {return false;}
static int get_preemption_level() {return 0;}
static void noteMaintenance(uint64_t,size_t) {}
static Task *thread_call_allocate_with_priority(Callback f,void*,unsigned p) {
    if(allocations==failAt)return nullptr;
    assert(allocations<5);
    auto *t=&tasks[allocations++]; *t={f,nullptr,p};return t;
}
static void thread_call_free(Task*) {assert(false);}
static void thread_call_enter1(Task *t,void *arg) {
    assert(!t->arg && t->priority==(want?started:0)); t->arg=arg; ++started;
}
static bool thread_call_cancel_wait(Task *t) {
    assert(t->arg);bool canceled=cancelBits&(1u<<joined++);
    if(!canceled)t->fn(nullptr,t->arg);
    t->arg=nullptr;
    return canceled;
}
static nx769j_methods::Meter meter{};
extern "C" void nx769j_gpu_clean_sample(uint64_t a,uint64_t b,uint64_t n,unsigned op,
    unsigned workers,unsigned canceled,bool failed) {meter.clean(a,b,n,op,workers,canceled,failed);}
namespace {
static IOReturn walkPhysicalSpans(const NativeAdrenoPhysicalSpan *,size_t,size_t off,size_t n,
                                 NativeAdrenoCacheOperation) {
    assert(off==covered && n && !((off|n)&4095));
    covered+=n; ++pageMask;
    return 0;
}
'''
                checks = r'''
int main(){
    constexpr size_t source=8960u*2480u;
    NativeAdrenoPhysicalSpan span{};
    nx769j_methods::Summary report{};
    assert(!meter.poll(1,true,77,false,report));
    for(unsigned op=0;op<5;++op)for(unsigned workers=0;workers<=3;++workers)
    for(unsigned mask=0;mask<8;++mask) {
        for(auto &t:gReadCleanWorkers)t=nullptr;
        allocations=started=joined=covered=pageMask=0; cancelBits=mask; failAt=workers;
        want=(NX769J_GPU_CLEAN_GROUPS && op==0) || (NX769J_GPU_CIVAC_GROUPS && op>=3);
        if(op>=3)assert(!nx769j_gpu_import_write(&span,1,0,source,op==3));
        else assert(!NativeAdrenoMaintainPhysicalSpans(&span,1,0,source,NativeAdrenoCacheOperation(op)));
        assert(covered==source && started==workers && joined==workers && pageMask==workers+1);
        assert(!gReadCleanWorkerBusy);
    }
    assert(meter.poll(2000,false,0,false,report));
    const auto &v=report.clean;
    assert(v.reads==32 && v.sourceReads==32 && v.sourceWrites==96 && v.sourceInvalidates==32);
    for(const auto &a:v.writes) {
        assert(a.calls==32 && a.source==32 && a.bytes==source*32 && a.peak==1 && a.ticks==32);
        assert(a.sourceTicks==32 && a.canceled[0]==12 && a.canceled[1]==8 && a.canceled[2]==4);
        for(auto n:a.workers)assert(n==8);
    }
    assert(v.readBytes==source*32 && v.readTicks==32 && v.sourceTicks==32 && v.maxTicks==1);
    for(auto n:v.workers)assert(n==8);
    assert(v.canceled[0]==12 && v.canceled[1]==8 && v.canceled[2]==4 && !v.failed);
}
'''
                (src/'clean.cpp').write_text(preamble + work + checks)
                for groups,civac in ((0, 0), (1, 0), (1, 1)):
                    subprocess.run(['g++', '-std=c++17', '-Wall', '-Werror', '-O1', '-I'+str(ROOT/'package/gpu'),
                                    '-DNX769J_GPU_CLEAN_TRACE=1', '-DNX769J_GPU_JOB_PHASES=1',
                                    f'-DNX769J_GPU_CLEAN_GROUPS={groups}',
                                    f'-DNX769J_GPU_CIVAC_GROUPS={civac}', 'clean.cpp', '-o', 'clean'], cwd=src, check=True, timeout=60)
                    subprocess.run([src/'clean'], cwd=src, check=True, timeout=30)
                print('PASS 480 cache scheduling, fallback, cancellation and telemetry cases')

            self.host_replay(src, catalog/'kits')

    def host_replay(self, src, kits):
        # Compile the real mainline parser, VM, job engine and ring. Host-only adaptations
        # replace Arm barriers, Mach-O section names and GCC's aggregate assignment syntax.
        if not shutil.which('g++') or not shutil.which('gcc'):
            self.skipTest('GNU host compilers required')
        for header in ('IOKit/IOTypes.h', 'IOKit/IOLib.h', 'IOKit/IOBufferMemoryDescriptor.h',
                       'kern/task.h', 'sys/resource_private.h'):
            path = src / header
            path.parent.mkdir(exist_ok=True)
            path.touch()
        units = ['NativeAdreno'+n+'.cpp' for n in ('SmmuMemory','UserClient','Vm','Memory','Ring','Pool',
                                                    'Timer','Submit','Preempt')]
        for unit in units:
            path = src / unit
            data = path.read_text().replace('__attribute__((section("__DATA_CONST,__const")))', '')
            data = data.replace('*batch={};', '*batch=RetireBatch{};')
            for kind in ('sy', 'st'):
                data = data.replace('__asm__ volatile("dsb '+kind+'":::"memory");',
                                    '__atomic_thread_fence(__ATOMIC_SEQ_CST);')
            if unit == 'NativeAdrenoMemory.cpp':
                # The host fixture stubs the point where ARM executes the cache walk.
                data += r"""
unsigned nxWrites[2];
extern "C" IOReturn nx769j_gpu_import_write(const NativeAdrenoPhysicalSpan *s,size_t n,
    size_t off,size_t bytes,bool submit) {
    ++nxWrites[submit ? 0 : 1];
    return NativeAdrenoMaintainPhysicalSpans(s,n,off,bytes,NativeAdrenoCleanInvalidate);
}
"""
            path.write_text(data)
        setup = (src / 'tests/test_userclient.cpp').read_text()
        controls = setup[:setup.index('int main()')] + setup[setup.index('/* Physical-page maintenance ('):]
        controls = controls.replace('0x800000,65536,0,16', '0x800000,0x2000000,0,8192')
        (src/'lease.cpp').write_text(HOOKS + controls + LEASE)
        (src/'companion.cpp').write_text(HOOKS + controls + COMPANION)
        inject = controls.replace('IOReturn NativeAdrenoMaintainPhysicalPages(uint64_t physical,',
                                  'static bool fail_next_physical=false;\n'
                                  'static NativeAdrenoCacheOperation last_physical_op;\n'
                                  'IOReturn NativeAdrenoMaintainPhysicalPages(uint64_t physical,')
        inject = inject.replace('++fixture.physical_calls;',
                                'if(fail_next_physical){fail_next_physical=false;return kIOReturnIOError;}\n'
                                '    last_physical_op=op;++fixture.physical_calls;')
        close = ' CHECK(!p.client.releaseAll'
        self.assertEqual(PRIVATE.count(close), 1)
        cases = (ROOT/'package/tests/Nx769jPrivateRetire.inc').read_text()
        (src/'private.cpp').write_text(HOOKS + inject + PRIVATE.replace(close, cases + close))
        capacity = controls.replace('0x800000,0x2000000,0,8192', '0x800000,0x4000000,0,16384')
        alias = (ROOT/'package/tests/Nx769jImportAlias.cpp').read_text()
        self.assertEqual(alias.count('    NativeAdrenoAbiSubmitReply answer{};'), 1)
        alias = alias.replace('    NativeAdrenoAbiSubmitReply answer{};', """
    extern unsigned nxWrites[2];
    nxWrites[0]=nxWrites[1]=0;
    NativeAdrenoAbiSubmitReply answer{};""")
        self.assertEqual(alias.count('    CHECK(!p.execbuf.outstanding());'), 1)
        alias = alias.replace('    CHECK(!p.execbuf.outstanding());', """
    CHECK(!p.execbuf.outstanding());
    CHECK(nxWrites[0]==unsigned(bool(op&2u)) && nxWrites[1]==nxWrites[0]);""")
        (src/'alias.cpp').write_text(HOOKS + capacity + alias)
        (src/'hybrid.cpp').write_text(HOOKS + '#include "tests/test_hybrid_16k_4k.cpp"\n')
        # Make partial array allocation, reentrant destruction and a wrong
        # IODeleteData capacity observable in the temporary upstream fixture.
        fixture = src/'tests/XnuMemoryFixture.h'
        data = fixture.read_text().replace('inline MemoryFixture fixture;', '''
inline MemoryFixture fixture;
inline unsigned nxFailAt=0;
inline void (*nxFreeHook)(void *,size_t)=nullptr;
inline void (*nxCompletionHook)()=nullptr;''')
        data = data.replace('if(fixture.metadata_fail)return nullptr;',
                            'if(fixture.metadata_fail || (nxFailAt && !--nxFailAt))return nullptr;')
        data = data.replace('do {fixtureMetadataFree(ptr);',
                            'do {if(nxFreeHook)nxFreeHook(ptr,sizeof(type)*(count));fixtureMetadataFree(ptr);')
        data = data.replace('++fixture.completed;', 'if(nxCompletionHook)nxCompletionHook();++fixture.completed;')
        fixture.write_text(data)
        (src/'deferred.cpp').write_text(HOOKS + inject + (ROOT/'package/tests/Nx769jDeferredFree.cpp').read_text())
        (src/'prepared.cpp').write_text(HOOKS + inject + (ROOT/'package/tests/Nx769jPreparedSpans.cpp').read_text())
        inc = ['-I.', '-Itests', '-I'+str(ROOT/'package/gpu'), '-I'+str(kits/'AdrenoPM4'),
               '-I'+str(kits/'ArmSmmu4K')]
        flags = ['-O1', '-ffunction-sections', '-fdata-sections', '-DNX769J_GPU_PRIVATE_BO=1',
                 '-DNX769J_GPU_IMPORT_ALIAS=1', '-DNX769J_GPU_ALIAS_PROOF=1', '-DNX769J_GPU_PRIVATE_RETIRE=1', '-DNX769J_GPU_CP_RATE=1',
                 '-DNX769J_GPU_FREE_SPANS=1', '-DNX769J_GPU_FREE_TRACE=1', '-DNX769J_GPU_FREE_PHASES=1',
                 '-DNX769J_GPU_SYSTEM_SPANS=1']
        if os.getenv('NX769J_DRIVER_SANITIZERS') == '1':
            flags += ['-fsanitize=address,undefined', '-fno-sanitize-recover=all', '-fno-omit-frame-pointer']
        build = builder()
        with patch.dict(os.environ, NX769J_GPU_SMMU_SAME_LIST='1'):
            selected, receipt = build['smmu_sources'](kits.parent, src, PINS)
        self.assertEqual(receipt['output_sha256'], PINS['smmu_same_list']['output_sha256'])
        cfiles = [p for p in selected if p.name != 'ArmSmmu4KMmio.c']
        cfiles.append(kits/'AdrenoPM4/AdrenoPM4.c')
        cpp = ['g++', '-std=c++17', '-include', 'tests/XnuMemoryFixture.h', '-DIOLog(...)=((void)0)']
        subprocess.run(['gcc', '-std=c11', *inc, *flags, '-c', *cfiles], cwd=src, check=True, timeout=90)
        subprocess.run([*cpp, *inc, *flags, '-Wno-attributes', '-c', *units, 'tests/HostKernelHooks.cpp'],
                       cwd=src, check=True, timeout=150)
        objects = sorted(src.glob('*.o'))
        for source, marker in [('alias.cpp', 'PASS identical imports'), ('private.cpp', 'PASS private allocation'),
                               ('deferred.cpp', 'PASS deferred free'), ('prepared.cpp', 'PASS prepared spans'),
                               ('companion.cpp', 'PASS TB710 paired imports'),
                               ('lease.cpp', 'PASS mainline direct lease'), ('hybrid.cpp', 'UBW0 anchor unpair'),
                               ('tests/test_scanout_wait.cpp', 'test_scanout_wait: PASS')]:
            exe = src / Path(source).stem
            cmd = [*cpp, *inc, *flags, '-Wl,--gc-sections', '-no-pie', source, *objects]
            if source.startswith('tests/'):
                cmd = ['g++', '-std=c++17', *flags, '-no-pie', source]
            subprocess.run([*cmd, '-o', exe], cwd=src, check=True, timeout=90)
            if source == 'deferred.cpp':
                # Run the reclaimable paths separately from quarantine and the permanent pools.
                output = subprocess.check_output([exe, '--transient'], cwd=src, text=True, timeout=45,
                                                 env=dict(os.environ, ASAN_OPTIONS='detect_leaks=1'))
                self.assertIn('PASS transient descriptor and span cleanup', output)
                print(output.strip())
            # The upstream software kernel retains permanent pools until exit.
            env = dict(os.environ, ASAN_OPTIONS='detect_leaks=0')
            output = subprocess.check_output([exe], cwd=src, env=env, text=True, timeout=45)
            self.assertIn(marker, output)
            if source == 'private.cpp':
                self.assertIn('PASS 36 method/mode combinations', output)
            print(output.strip())


if __name__ == '__main__':
    unittest.main()
