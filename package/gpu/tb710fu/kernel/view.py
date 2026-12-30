# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Checked compile views. All ranges refer to the pinned, unmodified input blobs."""
import hashlib
from pathlib import Path
HERE=Path(__file__).resolve().parent
NX={'GpuCommand.cpp':'a236df179882a8e92f4c1cffc6f226a8a8a61eb472b659f6dde95174642233a2',
    'GpuPower.cpp':'71d2ed9e1b826fc0a1031ffa40eee44e7a9d419a1610b81d2256cc347ee7a9a0',
    'GpuPublish.cpp':'09b4a3f4fba3879efa1db97df14842bfe5138369678fd5b216019281667943b8'}
FW={'firmware':('gmu_gen70900.bin',78588,'9685f62c42543befcaee68d25355e16bf55cdb0d573bddcc9f6633f59eec3f72'),
    'sqe_firmware':('gen70900_sqe.fw',85364,'f756bafe5f69a87161c7c53385386374a791861a574c244e845baba677993842'),
    'zap':('gen70900_zap.mbn',12088,'088dedb56cb8d2f00cb0dc7de82aa8dd8d876d340ecc2e014427ca0a2045b046')}

def rep(s,src,dst,n=1):
    if s.count(src)!=n:raise ValueError(f'Expected {n} copies of {src!r}, found {s.count(src)}')
    return s.replace(src,dst)
def section(s,a,b):
    return ''.join(s.splitlines(True)[a-1:b])
def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def firmware(pins):
    body=['extern "C" {']
    calls=[]
    for kind,(name,sz,sha) in FW.items():
        entry=pins['firmware']['files'][name]
        if (entry['bytes'],entry['sha256'])!=(sz,sha):raise ValueError('NX firmware changed: '+name)
        sym='native_adreno_'+kind+'_image'
        body.extend([f'extern const uint8_t {sym}[];',f'extern const uint64_t {sym}_size;'])
        calls.append(f'check({sym},{sym}_size,{sz}u,{{'+','.join('0x'+sha[i:i+2] for i in range(0,64,2))+'})')
    body.append('}')
    body.append('''static bool check(const uint8_t *bytes,uint64_t size,uint64_t expected,
                  const uint8_t (&reference)[32]) {
    if (size!=expected) return false;
    uint8_t digest[32]{};
    NativeAdrenoSha256::hash(bytes,size,digest);
    return memcmp(digest,reference,sizeof(digest))==0;
}
static bool verifyNxImages() {
    return '''+' &&\n           '.join(calls)+';\n}\n')
    return '\n'.join(body)

def power(s):
    s=section(s,1,829)+section(s,879,944)+'''// Resident exclusively owns start. The legacy worker must not re-enter it.
void nx769j_gpu_start(void) {}
'''+section(s,981,None)
    for name in ['probe','power','smmu','firmware']:
        s=rep(s,'nx769j_resident_gpu_'+name+'(void)','nx_tb_'+name+'(void)')
    s=rep(s,'gmuPrerequisites(parse,build) && gmuColdStart() && gpuOn();',
        'gmuPrerequisites(parse,build) && gmuColdStart();')
    start=s.index('extern "C" int nx769j_resident_gpu_command(void)')
    end=s.index('extern "C" void nx769j_resident_gpu_vote_start(')
    return s[:start]+'''extern "C" int nx_tb_gx(void) { return gpuOn(); }
extern "C" int nx_tb_verified(void) { return gVerified!=0; }
extern "C" void nx_tb_live(void) { stage(0xfc); }
'''+s[end:]

def publish(s,tb):
    # The NX class owns registration on D94AP. Publish the single ring on the
    # native service as in the NX path, with the OAS read from ID2 by the driver.
    s=rep(s,'namespace nx769j_gpu {\nGpuJobOwners','namespace nx769j_gpu {\nunsigned tbOutputBits();\nGpuJobOwners')
    s=rep(s,'GpuPageBytes, 40, true','GpuPageBytes, tbOutputBits(), true')
    s=rep(s,'ring, ias, 40);','ring, ias, tbOutputBits());')
    i=s.index('const IOReturn published = attached')
    j=s.index('\n\tsay("publish: submit',i)
    call=section(tb,2005,2007).strip()
    call=rep(call,'kr = native_adreno_publish(vm, &gSubmit, &gCpRing, &kRingClock,',
        'const IOReturn published = attached ? attached : native_adreno_publish(vm, gSubmit, ring, &gClock,')
    call=rep(call,'timerKr ==','timer ==')
    call=rep(call,'&gDeviceInfo, 39u, 36u','&gInfo, ias, tbOutputBits()')
    s=s[:i]+call+s[j:]
    i=s.index('AGXAccelerator *accelerator = new AGXAccelerator;')
    j=s.index('\n\tIOService *attach_parent',i)
    bind=section(tb,1963,1970).replace('native_adreno_accelerator_allocate()', 'new AGXAccelerator')
    bind=rep(bind,'return kIOReturnNoResources;', 'return false;')
    bind=rep(bind,'!accel->setProperty("IOGLBundleName"', '''!accel->setProperty("NativeSandboxGrantProcess", "*") ||
        !accel->setProperty("IOGLBundleName"''')
    s=s[:i]+bind.replace('accel','accelerator')+s[j:]
    return s

def cp(s,tb):
    # The NX owner supplies the register window, AHBFENCE handoff, QSB sides,
    # LPAC privilege, KGSL-compatible pwrup list and A750 global clock trigger.
    base=section(s,1,1)+section(tb,4,5)+'''// NX769J Resident adaptation of Tb710fuA750Driver.cpp at bf1f2570.
#include "Tb710fuA750.h"
#include "Tb710fuA750CpSource.h"
#include "TbResident.h"
#include "NativeAdrenoSha256.h"
#include <kern/clock.h>
#include <kern/thread.h>
#include <string.h>
'''+section(s,13,71)+section(s,72,75)+section(s,77,96)
    # Select by exact anchors to keep the board's FSR layout and the full
    # barriers, but never create a second cache alias or program ACTLR twice.
    base=base[:base.index('NativeAdrenoGmuContextReport gContext;')]
    base+=s[s.index('NativeAdrenoGmuContextReport gContext;'):s.index('// MMU-500 ACTLR')]
    base=rep(base,'OSSharedPtr<IOMemoryMap> gMaps[GpuBufferCount];','')
    base=rep(base,'NativeAdrenoCpInit gCpInit;','')
    base+=s[s.index('void wr64('):s.index('bool hwInit()')]
    base+=s[s.index('int ringBarrier('):s.index('#if defined(NX769J_HOT_RECOVERY)',s.index('bool zapAndSecure('))]
    base+='''
#include "NxImages.inc"
constexpr size_t kGpuPage = 4096;
constexpr size_t kSqePayloadBytes = 85364u - sizeof(uint32_t);
constexpr size_t kSqeMapBytes = (kSqePayloadBytes + kGpuPage - 1u) & ~(kGpuPage - 1u);
static_assert(kSqeMapBytes == 0x15000 && GpuSqeBytes == kSqeMapBytes);
constexpr uint32_t kStockActlr = 0x301;
struct GmuExtent { uint32_t iova, bytes; bool executable; };
'''+section(tb,162,168)+'''
void *gGpuKernelCpu[5] = {};
static bool smmuFault() {
    if (!smmu() || !bank0()) return true;
    const uint32_t global=*reinterpret_cast<volatile uint32_t *>(smmu()+0x48);
    return global!=0 || (fsr() & ~0x600u)!=0;
}

static bool hfiHealthy() {
    uint32_t reset=0, ready=0, ao=0, cm3=0;
    return !gmuRead(0x1f800,&reset) && !reset &&
           !gmuRead(0x1f980,&ready) && ready!=UINT32_MAX && (ready&1u) &&
           !gmuRead(0x23b05,&ao) && !(ao&0x29u) &&
           !gmuRead(0x1f992,&cm3) && !(cm3&((1u<<15)|(1u<<23)));
}

static IOReturn stageGpuDma()
{
    progress(0x90);
    if (!smmu() || !hfiHealthy()) return kIOReturnNotReady;
    auto &rep = gContext;
    IOReturn kr = NativeAdrenoGpuContextBringup(smmu(), smmuBytes(), 0, 2, 0, 0, 1, 1, contextProgress, &rep);
    if (kr || !bank0()) return kr ? kr : kIOReturnNotReady;
    const uint32_t actlr = *reinterpret_cast<volatile uint32_t *>(smmu()+bank0()+4u);
    if (NativeAdrenoGpuContextBuffers(gBuffers)) return kIOReturnIOError;
'''
    dma=section(tb,1083,1095)
    dma=rep(dma,'rep.output_bits != 36u','(rep.output_bits != 36u && rep.output_bits != 40u)')
    dma=rep(dma,'snprintf(gRepGpuDma, sizeof(gRepGpuDma),','say(')
    dma=rep(dma,'gGpuKernelCpu[i] = b.mapping();','''if (gBuffers[i].iova!=kGpuKernelExtents[i].iova || b.writeCombined()!=(i!=0))
            return kIOReturnUnsupported;
        gCpu[i] = static_cast<volatile uint8_t *>(b.mapping());
        gGpuKernelCpu[i] = b.mapping();''')
    dma=rep(dma,'gFwSqe.data','native_adreno_sqe_firmware_image')
    base+=dma+'''
    __builtin_arm_dsb(0xf);
    if (kr || smmuFault() || memcmp(gGpuKernelCpu[0], native_adreno_sqe_firmware_image+4, kSqePayloadBytes))
        return kIOReturnIOError;
    say("TB710 GPU DMA in=%u out=%u ACTLR=%x spans=%u",ctx->inputBits(),rep.output_bits,actlr,rep.spans);
    return kIOReturnSuccess;
}
'''
    part=section(tb,1283,1284)+'''
    if (!restarting) progress(0xb3);
    auto wr = [](uint32_t r, uint32_t v) { return gpuWrite32(nullptr, r, v); };
    auto rd = [](uint32_t r, uint32_t &v) { return gpuRead32(nullptr, r, &v); };
'''+section(tb,1288,1288)+'''
    if (!hfiHealthy() || smmuFault()) return kIOReturnNotReady;
    if (wr(TB_CP_RBBM_INT_0_MASK,0u) || wr(TB_CP_GBIF_HALT,0u) || wr(TB_CP_RBBM_GBIF_HALT,0u) ||
        wr(A740_RBBM_SECVID_TSB_CNTL,0) || wr64(A740_RBBM_SECVID_TSB_TRUSTED_BASE,0) ||
        wr(A740_RBBM_SECVID_TSB_TRUSTED_SIZE,0)) return kIOReturnIOError;
    for (uint32_t side=0; side<4; ++side)
        if (wr(kGbifQsbSide0+side,kGbifQsbSideValue)) return kIOReturnIOError;
'''+section(tb,1307,1335)+section(tb,1337,1346)+'''
    uint32_t polls=0;
    unsigned nocgc=0;
    PE_parse_boot_argn("nx769j-gpu-nocgc",&nocgc,sizeof(nocgc));
    if (!nocgc && !setHwcg(&polls)) return kIOReturnTimeout;
    if (wr(A740_CP_LPAC_APRIV_CNTL,0x0f)) return kIOReturnIOError;
    if (!restarting) progress(0xb4);
    IOReturn kr = buildPwrupA750(reinterpret_cast<volatile uint32_t *>(gCpu[3]),gBuffers[3].bytes);
    if (kr) return kr;
'''+section(tb,1360,1363)+'''
    const NativeAdrenoRingIo ringIo{nullptr,gpuWrite32,gpuRead32,ringBarrier,nullptr,nubFenceStatus};
    const NativeAdrenoRingCache ringCache{nullptr,ringPublish,ringAcquire};
'''+section(tb,1374,1404)+'''
            // The guarded NX interrupt owner admits only the exact A750 mask.
            uint32_t mask=0;
            if (wr(TB_CP_RBBM_INT_0_MASK,TB_CP_A750_GPU_IRQ_MASK) || ringBarrier(nullptr) ||
                rd(TB_CP_RBBM_INT_0_MASK,mask) || mask!=TB_CP_A750_GPU_IRQ_MASK)
                return kIOReturnIOError;
            if (!restarting) say("TB710 CP rp=%u wp=%u rbbm=%08x st3=%08x",rp,wp,rbbm,st3);
            return kIOReturnSuccess;
        }
        IODelay(100);
    }
    if (!restarting) say("TB710 CP timeout rp=%u wp=%u rbbm=%08x fault=%08x prot=%08x",rp,wp,rbbm,fault,prot);
    return kIOReturnTimeout;
}
'''
    part=rep(part,'if (wr(TB_CP_RBBM_INT_0_MASK, 0u) || wr(TB_CP_GBIF_HALT, 0u) || wr(TB_CP_RBBM_GBIF_HALT, 0u) ||\n        wr(TB_CP_RBBM_GBIF_CLIENT_QOS_CNTL,','if (wr(TB_CP_RBBM_GBIF_CLIENT_QOS_CNTL,')
    part=part.replace('gCpRing','gRing').replace('io.barrier(io.cookie)','ringBarrier(nullptr)')
    part=rep(part,'__atomic_load_n(&gSmmuGpuFault, __ATOMIC_ACQUIRE) || __atomic_load_n(&gSmmuGlobalFault, __ATOMIC_ACQUIRE)','smmuFault()')
    return base+part

def recovery(s,tb):
    # TB reset, table restoration and CP re-init inside NX HFI exclusion.
    restart=section(tb,1675,1676)+'''
    if (ring!=&gRing || !completed || !hfiHealthy() || !beginRecovery()) return kIOReturnNotReady;
    struct Release { ~Release(){ endRecovery(); } } owner;
    struct Power {
        int read(uint32_t r, uint32_t *v) { return gmuRead(r,v); }
        void delay() { IODelay(1); }
    } power;
    if (!gxAccessible(power)) return kIOReturnNotReady;
    auto *ctx=NativeAdrenoGpuContextObject();
    if (!ctx || !ctx->vm()) return kIOReturnNotReady;
    uint32_t rb=0;
'''+section(tb,1682,1691)+'''
    uint64_t active=0;
    if (ctx->readTtbr0(&active) || active!=ctx->vm()->ttbr0() || !gxAccessible(power))
        return kIOReturnNotReady;
'''+section(tb,1693,1695)+'''
        ring->idle(&kRingClock,200000u) || smmuFault()) return kIOReturnIOError;
    return kIOReturnSuccess;
}
'''
    restart=restart.replace('cpWrite32(&io,','gpuWrite32(nullptr,').replace('cpRead32(&io,','gpuRead32(nullptr,')
    restart=restart.replace('io.barrier(io.cookie)','ringBarrier(nullptr)')
    restart=rep(restart,'if (gpuWrite32(nullptr, TB_CP_RBBM_SW_RESET_CMD, 1u)',
                'if (!gxAccessible(power) || gpuWrite32(nullptr, TB_CP_RBBM_SW_RESET_CMD, 1u)')
    restart=rep(restart,'if (ctx->writeTtbr0(ctx->vm()->ttbr0()))',
                 'if (!gxAccessible(power) || ctx->writeTtbr0(ctx->vm()->ttbr0()))')
    restart=rep(restart,'uint32_t mode[2] = {};','const auto kRingClock=commandClock();\n    uint32_t mode[2] = {};')
    restart+=section(s,504,557)+'''
unsigned tbOutputBits() { return gContext.output_bits; }
namespace {
static bool stageZap() {
    const auto clock=commandClock();
    uint32_t fence=0,seen=0;
'''+section(s,655,679)+'''
    if (!ok || !fence || seen!=fence || smmuFault()) return false;
'''+section(s,683,692)
    restart=rep(restart,'native_adreno_set_restart(restartGpu,','native_adreno_set_restart(gpuRestartHandler,')
    return restart

def vm(tb):
    # If a submission may have reached the hardware, keep all owners and the
    # active TTBR until reset unless the entire transaction is proved safe.
    code='''
NativeAdrenoMemory gProbeBo;
NativeAdrenoProcessVm *gProbeVm;
'''+section(tb,1499,1501)+'''
    const auto kRingClock=commandClock();
    if (!hfiHealthy() || smmuFault()) return kIOReturnNotReady;
'''+section(tb,1502,1508)+'''
    auto &bo = gProbeBo;
    kr=bo.allocate(kGpuPage, gContext.output_bits,true,kGpuPage);
    if (kr || !bo.mapping() || bo.writeCombined()) return kIOReturnNoResources;
    memset(bo.mapping(),0,kGpuPage);
    if (NativeAdrenoMaintainOwnedPages(bo.mapping(), kGpuPage, NativeAdrenoCleanInvalidate))
        return kIOReturnIOError;
'''+section(tb,1511,1526)+'''
    if (!kr && (!issued || completed!=issued || gRing.completedFence()!=issued || smmuFault()))
        kr = kIOReturnIOError;
    struct Probe {
        NativeAdrenoGpuContext *ctx;
        NativeAdrenoProcessVm *client;
        NativeAdrenoMemory &bo;
        const NativeAdrenoRingClock &clock;
        uint64_t original, handle, &actual;
        uint32_t &word;
        bool idle() { return !gRing.idle(&clock,20000u) && !smmuFault(); }
        bool restore() { return !ctx->writeTtbr0(original); }
        bool verify() { return !ctx->readTtbr0(&actual) && actual==original && !smmuFault(); }
        bool unmap() { return handle && !client->vm()->unmap(handle); }
        bool acquire() { return !bo.acquireDeviceWrites(0,kGpuPage); }
        bool readback() {
            __builtin_arm_dsb(0xf);
            word=*static_cast<volatile uint32_t *>(bo.mapping());
            return word==kMagic;
        }
        bool destroyVm() {
            if (ctx->destroyVm(client)) return false;
            gProbeVm=nullptr;
            return true;
        }
        bool release() { return !bo.release(); }
    } probe{ctx,client,bo,kRingClock,kTtbr0,handle,rTtbr0,word};
    if (!kr && !tbReleaseProbe(probe)) kr=kIOReturnIOError;
    say("TB710 CLIENT-VM kr=%08x word=%08x fence=%u:%u restored=%u",
        unsigned(kr),word,issued,completed,unsigned(kTtbr0 && rTtbr0==kTtbr0));
    return kr;
}
'''
    code=rep(code,'NativeAdrenoProcessVm *client = nullptr;', 'auto &client=gProbeVm;')
    code=rep(code,'if (ctx->enableSwitching() || ctx->readTtbr0(&kTtbr0))',
        'if (ctx->enableSwitching() || ctx->readTtbr0(&kTtbr0) || !ctx->vm() || !kTtbr0 || kTtbr0!=ctx->vm()->ttbr0())')
    return code

def lifecycle(tb):
    body='''
static IOReturn stagePublishGraphics() {
    const auto kRingClock=commandClock();
    if (!NativeAdrenoGpuContextVm() || !hfiHealthy() || smmuFault() ||
        gRing.idle(&kRingClock,20000u)) return kIOReturnNotReady;
    // NX publishes the D94AP accelerator and installs the single guarded IRQ
    // owner during native_adreno_publish. Only Resident may start DCVS.
    return publish() ? kIOReturnSuccess : kIOReturnIOError;
}
extern "C" {
int nx_tb_probe();
int nx_tb_power();
int nx_tb_smmu();
int nx_tb_firmware();
int nx_tb_gx();
int nx_tb_verified();
void nx_tb_live();
}
static TbResident resident;
static unsigned prepOnce, verified;
} // namespace
} // namespace nx769j_gpu

extern "C" __attribute__((noinline)) void tb710fu_a750_prepare_firmware(void)
{
    using namespace nx769j_gpu;
    if (__atomic_exchange_n(&prepOnce,1u,__ATOMIC_ACQ_REL)) return;
    const bool ok=verifyNxImages();
    __atomic_store_n(&verified,unsigned(ok),__ATOMIC_RELEASE);
    printf("NX769J TB710 A750 stock firmware sha256=%u\\n",unsigned(ok));
}

namespace nx769j_gpu {
namespace {
static bool runToTarget() {
    auto &gReachedStage=resident.reached;
    const auto gTargetStage=resident.target;
    switch (gTargetStage) {
    case 1:
        if (!nx_tb_probe()) return false;
        tb710fu_a750_prepare_firmware();
        if (!__atomic_load_n(&verified,__ATOMIC_ACQUIRE)) return false;
        gReachedStage=1u;
        break;
    case 4:
        if (!nx_tb_power()) return false;
        gReachedStage=4u;
        break;
    case 5:
        if (!nx_tb_smmu()) return false;
        gReachedStage=5u;
        break;
    case 7:
        if (!nx_tb_firmware()) return false;
        gReachedStage=6u;
        if (!nx_tb_gx()) return false;
        gReachedStage=7u;
        break;
    case 8:
        if (stageGpuDma()!=kIOReturnSuccess) return false;
        if (initializeCp(false,0u)!=kIOReturnSuccess) return false;
        if (!stageZap() || !nx_tb_verified()) return false;
        gReachedStage=8u;
        break;
    case 9:
        if (!nx_tb_verified() || stageClientVmCheck()!=kIOReturnSuccess) return false;
        if (stagePublishGraphics()!=kIOReturnSuccess) return false;
        gReachedStage=9u;
        nx_tb_live();
        break;
    default:
        return false;
    }
    return gReachedStage==gTargetStage;
}
}
}

extern "C" __attribute__((noinline)) void tb710fu_a750_start(void)
{
    using namespace nx769j_gpu;
    if (!resident.enter(reinterpret_cast<uintptr_t>(current_thread()))) return;
    const bool ok=runToTarget();
    printf("NX769J TB710 A750 target=%u reached=%u ok=%u\\n",
        resident.target,resident.reached,unsigned(ok));
    resident.finish(ok);
}
static int advanceTb(unsigned target) {
    auto &r=nx769j_gpu::resident;
    if (!r.reserve(reinterpret_cast<uintptr_t>(current_thread()),target)) return 0;
    tb710fu_a750_start();
    return r.release();
}
'''
    for name,stage in zip(('probe','power','smmu','firmware','command','publish'),(1,4,5,7,8,9)):
        body+=f'extern "C" int nx769j_resident_gpu_{name}(void) {{ return advanceTb({stage}); }}\n'
    return body

def stage(args,pins):
    output=args.out
    pkg=args.device/'package/gpu'
    gen=output/'nx'
    gen.mkdir()
    for f,expected in NX.items():
        if digest(pkg/f)!=expected:raise ValueError(f'NX revision mismatch {f}')
    tb=(output/'package/Tb710fuA750/Tb710fuA750Driver.cpp').read_text()
    command=(pkg/'GpuCommand.cpp').read_text()
    source=cp(command,tb)+recovery(command,tb)+vm(tb)+lifecycle(tb)
    source=source.replace('gCpRing','gRing')
    (gen/'Tb710fuA750Driver.cpp').write_text(source)
    (gen/'NxImages.inc').write_text(firmware(pins))
    (gen/'GpuPublish.cpp').write_text(publish((pkg/'GpuPublish.cpp').read_text(),tb))
    power_view=power((pkg/'GpuPower.cpp').read_text())
    if args.hooks:
        import runpy
        power_view=runpy.run_path(str(args.hooks/'apply_power.py'))['patch_power'](power_view)
    (gen/'GpuPower.cpp').write_text(power_view)
    (gen/'TbResident.h').write_bytes((HERE/'TbResident.h').read_bytes())
    gpu=output/'adreno740/NativeAdrenoGpuContext.cpp'
    gpu.write_text(rep(gpu.read_text(),'constexpr uint32_t kStockActlr = 0x32b;',
                       'constexpr uint32_t kStockActlr = 0x301; // NX CB0'))
    h=gpu.with_suffix('.h')
    s=h.read_text()
    for value in ('0x13000','0x16000'):
        if 'GpuSqeBytes='+value in s:
            s=rep(s,'GpuSqeBytes='+value,'GpuSqeBytes=0x15000')
    if 'GpuSqeBytes=0x15000' not in s:raise ValueError('unknown SQE geometry')
    h.write_text(s)
    return gen

