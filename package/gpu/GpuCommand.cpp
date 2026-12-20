// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J Adreno 750 command processor start (nx769j-gpu=9) and zap shader (nx769j-gpu=10), after GpuPower.cpp left the GMU
// running and GX on. Ported from UniXNU-sheng package/GpuPowerProbe.cpp gpuStart / gpuHwInit / zapAndSecure (2d4b58b7,
// SM8550 / A740), with the A750 branches of Linux v6.16 a6xx_gpu.c hw_init:
//   - no hwcg table: a6xx_set_hwcg takes the global clock-gating path (RBBM_CLOCK_CNTL_GLOBAL, CGC_GLOBAL_LOAD_CMD,
//     CGC_P2S_TRIG_CMD, wait CGC_P2S_STATUS.TXDONE, CLOCK_CNTL_GLOBAL 0) after the GMU CGC mode/delay/hysteresis writes
//   - RB_CMP_DBG_ECO_CNTL bit 19 (bit 11 is the a7xx default) and TPL1_DBG_ECO_CNTL1 0xc0700
// UBWC (a6xx_calc_ubwc_config, a740 family), CP protect (a730_protect), APRIV and the A7XX interrupt mask equal A740's.
//
// Steps, each reported as a line: GPU context (bank 0, ASID 2, SMR 0/1 for streams 0/1), SQE copy without its first dword,
// hw_init, ring 0 and the power-up list, CP_INIT with a fence, then CP_MEM_WRITE of a known word into the scratch page with a
// second fence. Interrupts are not attached: completion is polled.
#include <IOKit/IOLib.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <IOKit/IODeviceMemory.h>
#include <pexpert/pexpert.h>
#include <libkern/c++/OSSharedPtr.h>
#include <stdarg.h>

extern "C" {
#include "AdrenoPM4.h"
extern const uint8_t native_adreno_sqe_firmware_image[];
extern const uint64_t native_adreno_sqe_firmware_image_size;
extern const uint8_t native_adreno_zap_image[];
extern const uint64_t native_adreno_zap_image_size;
}
#include "NativeAdrenoGmuContext.h"
#include "NativeAdrenoGpuContext.h"
#include "NativeAdrenoRing.h"
#include "NativeAdrenoCpInit.h"
#include "NativeAdrenoPwrup.h"
#include "NativeAdrenoPwrupRegs.h"
#include "NativeAdrenoMemory.h"
#include "NativeAdrenoA740HwInit.h"
#include "GpuBridge.h"
#include "Nx769jGpuRecovery.h"

#if defined(NX769J_HOT_RECOVERY)
extern "C" void native_adreno_set_restart(IOReturn (*)(void *,NativeAdrenoRing *,uint32_t), void *);
#endif

namespace nx769j_gpu {
namespace {
// a6xx.xml (Linux v6.16), A7XX-only registers the A750 path uses beyond NativeAdrenoA740HwInit.h.
constexpr uint32_t kRbbmClockCntlGlobal = 0x000ad, kRbbmCgcGlobalLoadCmd = 0x0011e, kRbbmCgcP2sTrigCmd = 0x0011f;
constexpr uint32_t kRbbmCgcP2sStatus = 0x00122, kTpl1DbgEcoCntl1 = 0x0b602;
/* The component counts the write-pointer writes its fence loop had to repeat. The ring gets
 * nubFenceStatus below, so those counts mean what the component says they mean; the poll
 * counter beside them proves the hook was reached rather than assumed. */
extern "C" volatile uint32_t native_adreno_wptr_fence[4];

constexpr uint32_t kGmuCgcMode = 0x00020202;   // a6xx_catalog.c A750 gmu_cgc_mode
// GBIF_QSB_SIDE0..3, offsets 0x3c03..0x3c06 of the pinned a6xx.xml. The a7xx
// hw_init writes all four to 0x00071620 before the GBIF client QOS value; the port
// set the QOS alone, which leaves the four QSB sides unstarted.
// Registers: A740_GBIF_QSB_SIDE0, A740_GBIF_QSB_SIDE1, A740_GBIF_QSB_SIDE2,
// A740_GBIF_QSB_SIDE3 (consecutive, so one base plus an index).
constexpr uint32_t kGbifQsbSide0 = 0x03c03, kGbifQsbSideValue = 0x00071620;

void say(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
void say(const char *fmt, ...)
{
	char text[168];
	va_list ap;
	va_start(ap, fmt);
	vsnprintf(text, sizeof(text), fmt, ap);
	va_end(ap);
	report(text);
}

NativeAdrenoGmuContextReport gContext;
NativeAdrenoGpuBuffer gBuffers[GpuBufferCount];
OSSharedPtr<IOMemoryMap> gMaps[GpuBufferCount];
volatile uint8_t *gCpu[GpuBufferCount];
NativeAdrenoRing gRing;
NativeAdrenoCpInit gCpInit;

void contextProgress(uint32_t s) { progress(0x90 + s); }

// Context bank 0 base in the SMMU window: banks follow 2^(NUMPAGENDXB+1) global pages.
size_t bank0()
{
	const uint32_t id1 = gContext.id1;
	if (!id1) {
		return 0;
	}
	const size_t page = (id1 >> 31) ? 0x10000 : 0x1000;
	const size_t base = page << (((id1 >> 28) & 7) + 1);
	return base + 0x800 <= smmuBytes() ? base : 0;
}

uint32_t fsr()
{
	const size_t b = bank0();
	return b ? *reinterpret_cast<volatile uint32_t *>(smmu() + b + 0x58) : 0xdead;
}

// MMU-500 ACTLR of the GPU bank: CMTLB | PREFETCH_DEEP with CPRE off (Linux arm_mmu500_reset clears CPRE in every bank), then a
// full TLB invalidate (TLBIALL +0x618, TLBSYNC +0x7f0, TLBSTATUS +0x7f4).
void setActlr()
{
	const size_t b = bank0();
	if (!b) {
		return;
	}
	volatile uint32_t *base = reinterpret_cast<volatile uint32_t *>(smmu());
	base[(b + 0x4) / 4] = 0x301;
	__builtin_arm_dsb(0xf);
	base[(b + 0x618) / 4] = 0;
	base[(b + 0x7f0) / 4] = 0;
	for (unsigned i = 0; i < 1000 && (base[(b + 0x7f4) / 4] & 1); ++i) {
		IODelay(1);
	}
}

void wr64(uint32_t reg, uint64_t value)
{
	gpuWrite(reg, uint32_t(value));
	gpuWrite(reg + 1, uint32_t(value >> 32));
}

// a6xx_set_hwcg(gpu, true) for a GPU without a hwcg table (A750).
bool setHwcg(uint32_t *polls)
{
	gmuWrite(A740_GPU_GMU_AO_GMU_CGC_MODE_CNTL, kGmuCgcMode);
	gmuWrite(A740_GPU_GMU_AO_GMU_CGC_DELAY_CNTL, 0x10111);
	gmuWrite(A740_GPU_GMU_AO_GMU_CGC_HYST_CNTL, 0x5555);
	gpuWrite(kRbbmClockCntlGlobal, 1);
	gpuWrite(kRbbmCgcGlobalLoadCmd, 1);
	gpuWrite(kRbbmCgcP2sTrigCmd, 1);
	bool done = false;
	for (*polls = 1; *polls <= 10 && !done; ++*polls) {
		done = gpuRead(kRbbmCgcP2sStatus) & 1;   // TXDONE
		if (!done) {
			IODelay(1);
		}
	}
	gpuWrite(kRbbmClockCntlGlobal, 0);
	return done;
}

// hw_init (a6xx_gpu.c v6.16), A750 branches, up to CP_SQE_INSTR_BASE; OOB GPU_SET is held by GpuPower.cpp.
// The pinned a7xx_pwrup_reglist_regs[] carries seventeen registers; the component
// derives sixteen because it keeps only A6XX-prefixed entries and so drops
// REG_A7XX_GRAS_NC_MODE_CNTL. The CP restores this list across a context switch,
// which leaves the rasteriser NC mode unset on A750, so the seventeenth entry is
// appended here and the count follows the array. scripts/nx769j-pwrup-list.py
// compares the two lists and prints the difference.
/* GMU_AHB_FENCE_STATUS (0x23b13) and its clear (0x23b14) in the window gmuRead reaches:
 * bit 0 says the GMU dropped a write to a fenced GPU register because the GPU domain was not
 * ready. The ring retries the write-pointer on that bit, up to two hundred times, and keeps
 * the count - which is why the hook has to exist for the count to mean anything. */
static uint32_t gFencePolls;

static int
nubFenceStatus(void *, int clear, uint32_t *status)
{
	if (!clear) {
		gFencePolls++;
	}
	if (clear) {
		gmuWrite(0x23b14, 7);
		return 0;
	}
	return gmuRead(0x23b13, status) ? 1 : 0;
}

IOReturn buildPwrupA750(volatile uint32_t *destination, size_t capacity)
{
	constexpr size_t base = NATIVE_ADRENO_A740_PWRUP_COUNT;
	static uint32_t regs[base + 1];
	static uint32_t values[base + 1];
	for (size_t i = 0; i < base; i++) {
		regs[i] = NativeAdrenoA740PwrupRegs[i];
	}
	regs[base] = A740_GRAS_NC_MODE_CNTL;
	for (size_t i = 0; i <= base; i++) {
		if (gpuRead32(nullptr, regs[i], &values[i])) {
			return kIOReturnIOError;
		}
	}
	const NativeAdrenoPwrupCounts counts{0, (uint32_t)(base + 1), 0};
	// Four header words followed by one register/value pair per preemption register.
	// The packer may use DC ZVA to clear normal RAM. The GPU mapping needs scalar stores.
	uint32_t words[4 + 2 * (base + 1)];
	if (capacity < sizeof(words)) {
		return kIOReturnNoResources;
	}
	size_t written = 0;
	const IOReturn packed = NativeAdrenoPwrupList::pack(counts, nullptr, nullptr, regs, values,
	    nullptr, reinterpret_cast<uint8_t *>(words), sizeof(words), &written);
	if (packed != kIOReturnSuccess) {
		return packed;
	}
	if (written != sizeof(words)) {
		return kIOReturnBadArgument;
	}
	for (size_t i = 0; i < sizeof(words) / sizeof(words[0]); ++i) {
		destination[i] = words[i];
	}
	__builtin_arm_dsb(0xf);
	say("pwrup list: %u registers, %u bytes published", (uint32_t)(base + 1), (uint32_t)written);
	return kIOReturnSuccess;
}
bool hwInit()
{
	gpuWrite(A740_GBIF_HALT, 0);
	(void)gpuRead(A740_GBIF_HALT);
	gpuWrite(A740_RBBM_GBIF_HALT, 0);
	(void)gpuRead(A740_RBBM_GBIF_HALT);
	gpuWrite(A740_RBBM_SECVID_TSB_CNTL, 0);
	wr64(A740_RBBM_SECVID_TSB_TRUSTED_BASE, 0);
	gpuWrite(A740_RBBM_SECVID_TSB_TRUSTED_SIZE, 0);
	uint32_t polls = 0;
	// nx769j-gpu-nocgc=1 leaves clock gating at the reset default (every unit clocked): a bring-up A/B test for whether the
	// A750 global clock-gating config is starving a unit (graphics hangs at the CCU cache-flush event while compute is fine).
	unsigned nocgc = 0;
	PE_parse_boot_argn("nx769j-gpu-nocgc", &nocgc, sizeof(nocgc));
	const bool cgc = nocgc ? true : setHwcg(&polls);
	for (uint32_t side = 0; side < 4; side++) {
		gpuWrite(kGbifQsbSide0 + side, kGbifQsbSideValue);
	}
	gpuWrite(A740_RBBM_GBIF_CLIENT_QOS_CNTL, 0x2120212);
	gpuWrite(A740_UCHE_GBIF_GX_CONFIG, 0x10240e0);
	gpuWrite(A740_RBBM_PERFCTR_GPU_BUSY_MASKED, 0xffffffff);
	wr64(A740_UCHE_TRAP_BASE, 0x1fffffffff000ull);
	wr64(A740_UCHE_WRITE_THRU_BASE, 0x1fffffffff000ull);
	wr64(A740_UCHE_GMEM_RANGE_MIN, 0x1000000);                    // a740 family: SZ_16M
	wr64(A740_UCHE_GMEM_RANGE_MAX, 0x1000000 + 3 * 0x100000 - 1);  // A750 gmem 3 MiB
	gpuWrite(A740_UCHE_CACHE_WAYS, 1u << 23);
	gpuWrite(A740_CP_AHB_CNTL, 0x1);
	gpuWrite(A740_RBBM_PERFCTR_CNTL, 0x1);
	gpuWrite(A740_RBBM_INTERFACE_HANG_INT_CNTL, (1u << 30) | 0xcfffff);
	gpuWrite(A740_UCHE_CLIENT_PF, (1u << 7) | 0x1);
	gpuWrite(A740_CP_PROTECT_CNTL, (1u << 0) | (1u << 1) | (1u << 3));
	// Linux a6xx_set_cp_protect writes the final span separately at count_max - 1.
	// The generated table already places it at slot 47 and omits holes 45 and 46.
	for (unsigned i = 0; i < NATIVE_ADRENO_A740_PROTECT_COUNT; ++i) {
		gpuWrite(A740_CP_PROTECT + NativeAdrenoA740Protect[i][0], NativeAdrenoA740Protect[i][1]);
	}
	gpuWrite(A740_UCHE_CMDQ_CONFIG, (6u << 16) | (6u << 12) | (9u << 8) | (1u << 3) | (1u << 2) | 2u);
	gpuWrite(A740_CP_APRIV_CNTL, 0x6f);
	gpuWrite(A740_CP_BV_APRIV_CNTL, 0x0f);
	gpuWrite(A740_CP_LPAC_APRIV_CNTL, 0x0f);
	// A750: disable UBWC merged UFC requests, TP flag hint and performance settings.
	gpuWrite(A740_RB_CMP_DBG_ECO_CNTL, gpuRead(A740_RB_CMP_DBG_ECO_CNTL) | (1u << 19));
	gpuWrite(kTpl1DbgEcoCntl1, 0xc0700);
	// a6xx_set_ubwc_config, a740 family: UBWC 4.0, hbb 16, AMSBC, rgb565 predicator, uavflagprd_inv 2, macrotile.
	gpuWrite(A740_RB_NC_MODE_CNTL, (1u << 11) | (1u << 4) | (3u << 1));
	gpuWrite(A740_TPL1_NC_MODE_CNTL, 3u << 1);
	gpuWrite(A740_SP_NC_MODE_CNTL, (2u << 4) | (3u << 1));
	for (uint32_t pipe = 1; pipe <= 2; ++pipe) {   // PIPE_BR, PIPE_BV
		gpuWrite(A740_CP_APERTURE_CNTL_HOST, pipe << 12);
		gpuWrite(A740_GRAS_NC_MODE_CNTL, 3u << 5);
	}
	gpuWrite(A740_CP_APERTURE_CNTL_HOST, 0);
	gpuWrite(A740_UCHE_MODE_CNTL, 3u << 21);
	gpuWrite(A740_RBBM_NC_MODE_CNTL, 1);
	gpuWrite(A740_RBBM_INT_0_MASK, 0x33d283c2);   // A7XX_INT_MASK; polled, not attached
	wr64(A740_CP_SQE_INSTR_BASE, gBuffers[0].iova);
	say("hw init: cgc %s (%u polls) clock-cntl %08x eco %08x status %08x", cgc ? "txdone" : "TIMEOUT", polls,
	    gpuRead(A740_RBBM_CLOCK_CNTL), gpuRead(A740_RB_CMP_DBG_ECO_CNTL), gpuRead(A740_RBBM_STATUS));
	return cgc;
}

int ringBarrier(void *)
{
	__builtin_arm_dsb(0xf);
	return 0;
}
// Ring, memptrs and lists are Normal non-cacheable on both sides (GPU MAIR 0, CPU write-combine): ordering only.
int ringPublish(void *, const volatile uint32_t *, size_t)
{
	__builtin_arm_dsb(0xf);
	return 0;
}
int ringAcquire(void *, volatile uint32_t *, size_t)
{
	__builtin_arm_dsb(0xf);
	return 0;
}
uint64_t ringNow(void *) { return nowUs(); }
int ringIdle(void *)
{
	IODelay(20);
	return 0;
}

void cpLine(const char *what, uint32_t step)
{
	const volatile uint32_t *mem = reinterpret_cast<const volatile uint32_t *>(gCpu[2]);
	say("cp %u %s: RBBM_STATUS %08x INT %08x HW_FAULT %x rptr/wptr %x/%x shadow %x fence %x smmu-fsr %x", step, what,
	    gpuRead(A740_RBBM_STATUS), gpuRead(A740_RBBM_INT_0_STATUS), gpuRead(A740_CP_HW_FAULT), gpuRead(A740_CP_RB_RPTR),
	    gpuRead(A740_CP_RB_WPTR), mem ? mem[0] : 0, mem ? mem[1] : 0, fsr());
}

// ---- zap shader (mode 10): qcom_mdt_load + qcom_scm PAS calls, then CP_SET_SECURE_MODE 0 ----
struct ScmRes {
	int64_t a0;
	uint64_t a1;
};
// SIP SMC (qcom_scm-smc.c): x0 function, x1 arginfo, x2.. arguments. INTERRUPTED (1) resumes with x0 = 1 and the returned x6;
// V2_EBUSY (-12) retries after 30 ms, at most 20 times.
ScmRes scmCall(uint64_t fn, uint64_t arginfo, uint64_t p0, uint64_t p1, uint64_t p2)
{
	uint64_t first = fn, a6 = 0;
	for (unsigned resume = 0, busy = 0; resume < 10000;) {
		register uint64_t x0 asm("x0") = first, x1 asm("x1") = arginfo, x2 asm("x2") = p0, x3 asm("x3") = p1;
		register uint64_t x4 asm("x4") = p2, x5 asm("x5") = 0, x6 asm("x6") = a6, x7 asm("x7") = 0;
		asm volatile("smc #0" : "+r"(x0), "+r"(x1), "+r"(x2), "+r"(x3), "+r"(x4), "+r"(x5), "+r"(x6), "+r"(x7)
		             :: "x8", "x9", "x10", "x11", "x12", "x13", "x14", "x15", "x16", "x17", "memory");
		if (x0 == 1) {
			first = 1;
			a6 = x6;
			++resume;
			continue;
		}
		if (int64_t(x0) == -12 && busy++ < 20) {
			first = fn;
			a6 = 0;
			IOSleep(30);
			continue;
		}
		return {int64_t(x0), x1};
	}
	return {-1000, 0};
}
constexpr uint64_t kScmPil(uint32_t cmd) { return 0x42000000u | (0x02u << 8) | cmd; }
constexpr uint32_t kGpuPasId = 13;                                // a6xx_gpu.h GPU_PAS_ID
constexpr uint64_t kZapPhys = 0x9b09a000, kZapBytes = 0x2000;     // vendor gpu_microcode_region@9b09a000
NativeAdrenoMemory gZapMetadata;
uint32_t rd32le(const uint8_t *p) { return uint32_t(p[0]) | uint32_t(p[1]) << 8 | uint32_t(p[2]) << 16 | uint32_t(p[3]) << 24; }
uint16_t rd16le(const uint8_t *p) { return uint16_t(p[0] | p[1] << 8); }

bool zapAndSecure()
{
	const uint8_t *fw = native_adreno_zap_image;
	const uint64_t size = native_adreno_zap_image_size;
	if (size < 52 || fw[0] != 0x7f || fw[1] != 'E' || fw[2] != 'L' || fw[3] != 'F' || fw[4] != 1) {
		say("zap: not an ELF32 image");
		return false;
	}
	const uint32_t phoff = rd32le(fw + 28);
	const unsigned phent = rd16le(fw + 42), phnum = rd16le(fw + 44);
	if (phent != 32 || phnum < 2 || phnum > 16 || phoff + uint64_t(phnum) * 32 > size) {
		say("zap: bad program headers");
		return false;
	}
	auto ph = [&](unsigned i, unsigned field) { return rd32le(fw + phoff + i * 32 + field * 4); };   // type off va pa filesz memsz flags
	unsigned hash = 0;
	for (unsigned i = 1; i < phnum && !hash; ++i) {
		if (((ph(i, 6) >> 24) & 7) == 2) {
			hash = i;
		}
	}
	uint64_t lo = ~0ull, hi = 0;
	bool relocate = false;
	for (unsigned i = 0; i < phnum; ++i) {
		if (ph(i, 0) != 1 || ((ph(i, 6) >> 24) & 7) == 2 || !ph(i, 5)) {
			continue;
		}
		relocate |= (ph(i, 6) & (1u << 27)) != 0;
		lo = lo < ph(i, 3) ? lo : ph(i, 3);
		const uint64_t end = (uint64_t(ph(i, 3)) + ph(i, 5) + 0xfff) & ~0xfffull;
		hi = hi > end ? hi : end;
	}
	const uint64_t ehdr = ph(0, 4), hashBytes = hash ? ph(hash, 4) : 0, hashOff = hash ? ph(hash, 1) : 0;
	if (ph(0, 0) == 1 || !hash || lo >= hi || hi - lo > kZapBytes || ehdr > size || hashOff + hashBytes > size ||
	    ehdr + hashBytes > 0x4000) {
		say("zap: layout refused (hash %u lo %llx hi %llx)", hash, (unsigned long long)lo, (unsigned long long)hi);
		return false;
	}
	const size_t metaBytes = size_t((ehdr + hashBytes + 0xfff) & ~0xfffull);
	if (gZapMetadata.allocate(metaBytes, 40, true, metaBytes) || gZapMetadata.spanCount() != 1) {
		say("zap: metadata allocation failed");
		return false;
	}
	uint8_t *meta = static_cast<uint8_t *>(gZapMetadata.mapping());
	for (uint64_t i = 0; i < ehdr; ++i) {
		meta[i] = fw[i];
	}
	for (uint64_t i = 0; i < hashBytes; ++i) {
		meta[ehdr + i] = fw[hashOff + i];
	}
	if (gZapMetadata.publishForDevice(0, metaBytes, true)) {
		say("zap: metadata publish failed");
		return false;
	}
	progress(0xa1);
	ScmRes init = scmCall(kScmPil(0x01), 2 | (2u << 6), kGpuPasId, gZapMetadata.spans()[0].physical, 0);
	ScmRes setup = {0, 0}, auth = {0, 0};
	if (!init.a0 && !init.a1 && relocate) {
		progress(0xa2);
		setup = scmCall(kScmPil(0x02), 3, kGpuPasId, kZapPhys, hi - lo);
	}
	if (!init.a0 && !init.a1 && !setup.a0 && !setup.a1) {
		IODeviceMemory *m = IODeviceMemory::withRange(kZapPhys, kZapBytes);
		OSSharedPtr<IOMemoryMap> map;
		if (m) {
			map = OSSharedPtr<IOMemoryMap>(m->map(kIOMapAnywhere | kIOMapInhibitCache), OSNoRetain);
			m->release();
		}
		if (!map) {
			say("zap: region not mapped");
			return false;
		}
		volatile uint8_t *region = reinterpret_cast<volatile uint8_t *>(map->getVirtualAddress());
		const uint64_t base = relocate ? lo : kZapPhys;
		for (unsigned i = 0; i < phnum; ++i) {
			if (ph(i, 0) != 1 || ((ph(i, 6) >> 24) & 7) == 2 || !ph(i, 5)) {
				continue;
			}
			const uint64_t at = uint64_t(ph(i, 3)) - base, file = ph(i, 4), mem = ph(i, 5), off = ph(i, 1);
			if (ph(i, 3) < base || at + mem > kZapBytes || file > mem || off + file > size) {
				say("zap: segment %u outside the region", i);
				return false;
			}
			for (uint64_t b = 0; b < file; ++b) {
				region[at + b] = fw[off + b];
			}
			for (uint64_t b = file; b < mem; ++b) {
				region[at + b] = 0;
			}
		}
		__builtin_arm_dsb(0xf);
		progress(0xa3);
		auth = scmCall(kScmPil(0x05), 1, kGpuPasId, 0, 0);
	}
	const bool loaded = !init.a0 && !init.a1 && !setup.a0 && !setup.a1 && !auth.a0 && !auth.a1;
	uint32_t secure = 99;
	if (loaded) {
		progress(0xa4);
		uint32_t words[2] = {}, fence = 0, seen = 0;
		if (AdrenoPM4Type7(0x66, 1, &words[0]) == AdrenoPM4Success && !gRing.submit(words, 2, &fence)) {   // CP_SET_SECURE_MODE 0
			// The header the builder produced, printed once: it calibrates the ring decoder, so the
			// hit positions in a stop-point capture are read from the device instead of from a
			// remembered packet layout (scripts/nx769j-capture-report.py).
			say("pm4 header %08x word %08x", words[0], words[1]);
			const NativeAdrenoRingClock clock{nullptr, ringNow, ringIdle};
			secure = gRing.wait(fence, &clock, 200000, &seen);
		}
	}
	say("zap: init %lld/%llx mem-setup %lld/%llx (relocate %u, %llx bytes) auth %lld/%llx secure-mode-off %u",
	    (long long)init.a0, (unsigned long long)init.a1, (long long)setup.a0, (unsigned long long)setup.a1, relocate,
	    (unsigned long long)(hi - lo), (long long)auth.a0, (unsigned long long)auth.a1, secure);
	return loaded && secure == 0;
}
#if defined(NX769J_HOT_RECOVERY)
// Same non-fenced restart sequence as Sheng, with our A750 clock setup,
// power-up list and existing authenticated firmware. No new PAS request.
struct RestartIo {
	uint32_t completed;
	int read(uint32_t reg, uint32_t *value) { return gmuRead(reg, value); }
	void delay() { IODelay(1); }
	bool halt() {
		return !gpuWrite32(nullptr, A740_CP_SQE_CNTL, 3) && !gRing.busHalt(true, 1000000);
	}
	bool reset() {
		if (gpuWrite32(nullptr, A740_RBBM_SW_RESET_CMD, 1)) return false;
		(void)gpuRead(A740_RBBM_SW_RESET_CMD);
		IODelay(101);
		if (gpuWrite32(nullptr, A740_RBBM_SW_RESET_CMD, 0)) return false;
		(void)gpuRead(A740_RBBM_SW_RESET_CMD);
		IODelay(1);
		return true;
	}
	bool configure() { return hwInit(); }
	bool restartRing() {
		if (gRing.restart(completed)) return false;
		wr64(A740_CP_BV_RB_RPTR_ADDR, gBuffers[2].iova + 8);
		return !gpuWrite32(nullptr, A740_CP_SQE_CNTL, 1);
	}
	bool idle() {
		const NativeAdrenoRingClock clock{nullptr, ringNow, ringIdle};
		return !gRing.idle(&clock, 200000);
	}
	bool startCp() {
		const NativeAdrenoRingIo rio{nullptr, gpuWrite32, gpuRead32, ringBarrier, nullptr, nubFenceStatus};
		const NativeAdrenoCpInitConfig config{gBuffers[0].iova, gBuffers[3].iova, 1};
		NativeAdrenoCpInit init;
		uint32_t fence = 0;
		return !init.run(&rio, &gRing, &config, &fence, false) && idle();
	}
	bool restoreMode() {
		uint32_t words[2] = {};
		return AdrenoPM4Type7(0x66, 1, &words[0]) == AdrenoPM4Success &&
		       !gRing.submitUnfenced(words, 2) && idle();
	}
};

IOReturn restartGpu(void *, NativeAdrenoRing *ring, uint32_t completed)
{
	if (ring != &gRing || !completed || !beginRecovery()) {
		printf("NX769J GPU recovery refused fence=%u\n", completed);
		return kIOReturnNotReady;
	}
	RestartIo io{completed};
	const unsigned failed = restartSteps(io);
	endRecovery();
	printf("NX769J GPU recovery fence=%u failed_step=%u\n", completed, failed);
	return failed ? kIOReturnIOError : kIOReturnSuccess;
}
#endif
} // namespace

// Live GPU execution state, printed by the heartbeat once clients can submit (mode 11). The ring, CP read/write pointers and
// memptrs are the shared ring the published service submits on; fsr() is the GPU SMMU context-bank 0 fault status.
void execReport()
{
	const volatile uint32_t *mem = reinterpret_cast<const volatile uint32_t *>(gCpu[2]);
	// CP_INTERRUPT_STATUS 0x823: bit 0 opcode error, 1 ucode error, 2 hw fault, 4 register protection (0x824 holds the
	// register). On an opcode error CP_SQE_STAT_ADDR=1 then CP_SQE_STAT_DATA reads the offending opcode (a6xx_gpu.c).
	// The selector is written and then read back: CP_SQE_STAT_DATA only holds the offending opcode while
	// CP_SQE_STAT_ADDR is 1, and a capture that does not show the selector cannot tell the two apart.
	gpuWrite(A740_CP_SQE_STAT_ADDR, 1);
	const uint32_t statAddr = gpuRead(A740_CP_SQE_STAT_ADDR);
	const uint32_t opcode = gpuRead(A740_CP_SQE_STAT_DATA);
	const uint32_t rptr = gpuRead(A740_CP_RB_RPTR), wptr = gpuRead(A740_CP_RB_WPTR);
	const volatile uint32_t *ring = reinterpret_cast<const volatile uint32_t *>(gCpu[1]);
	const size_t rwords = gBuffers[1].bytes / 4;
	// The mask pair turns an interrupt word into an attribution: an asserted bit that the mask does not carry was
	// never enabled, and the interface hang control names the block whose stop the hardware itself detected
	// (a6xx.xml: RBBM_INT_0_MASK 0x00038, RBBM_INTERFACE_HANG_INT_CNTL 0x0001f). Recorded here so the decoder
	// needs no second boot (scripts/nx769j-gpu-regs.py).
	printf("NX769J GPU exec: RBBM_STATUS %08x INT %08x cp-int %05x protect %08x stat %x opcode %08x rptr/wptr %x/%x "
	    "shadow %x fence %x rptraddr %llx sqe %llx smmu-fsr %x intmask %08x ifh %08x wptr %u/%u/%u/%u fencepolls %u\n",
	    gpuRead(A740_RBBM_STATUS), gpuRead(A740_RBBM_INT_0_STATUS), gpuRead(A740_CP_INTERRUPT_STATUS), gpuRead(0x824),
	    statAddr, opcode, rptr, wptr, mem ? mem[0] : 0, mem ? mem[1] : 0,
	    ((unsigned long long) gpuRead(0x805) << 32) | gpuRead(0x804),
	    ((unsigned long long) gpuRead(0x831) << 32) | gpuRead(0x830), fsr(),
	    gpuRead(0x00038), gpuRead(0x0001f),
	    native_adreno_wptr_fence[0], native_adreno_wptr_fence[1],
	    native_adreno_wptr_fence[2], native_adreno_wptr_fence[3], gFencePolls);
	// The microcode the CP is pointed at, read back from the buffer the port fills:
	// a base without content, or content at a zero base, are different failures.
	if (gCpu[0]) {
		const uint32_t first = (uint32_t) gCpu[0][0] | ((uint32_t) gCpu[0][1] << 8) |
		    ((uint32_t) gCpu[0][2] << 16) | ((uint32_t) gCpu[0][3] << 24);
		printf("NX769J GPU sqe: base %llx first %08x\n", (unsigned long long) gBuffers[0].iova, first);
	}
	// Thirty-two words from four before the read pointer: an opcode error stops the CP at the packet it could not
	// decode, so the four words ahead of it show what preceded the stop and the twenty-seven after it carry the
	// refused packet and its payload. The base is printed because a decoder that has to assume an offset gets the
	// alignment wrong, and the window is a power of two below the ring size so the mask works for either pointer.
	if (ring && rwords) {
		const uint32_t base = (rptr - 4u) & (uint32_t)(rwords - 1);
		printf("NX769J GPU ring base %x words 32:", base);
		for (uint32_t i = 0; i < 32; ++i) {
			printf(" %08x", ring[(base + i) & (uint32_t)(rwords - 1)]);
		}
		printf("\n");
	}
}

NativeAdrenoRing *commandRing() { return &gRing; }
NativeAdrenoRingClock commandClock() { return NativeAdrenoRingClock{nullptr, ringNow, ringIdle}; }

bool
commandStart(bool zap)
{
	// 1. The GPU's own context bank (arm-smmu-qcom gives the GPU bank 0; iommus streams 0 and 1).
	progress(0x90);
	if (!smmu()) {
		say("gpu context: no SMMU window");
		return false;
	}
	const IOReturn ctx = NativeAdrenoGpuContextBringup(smmu(), smmuBytes(), 0, 2, 0, 0, 1, 1, contextProgress, &gContext);
	say("gpu context: step %u status %x program %u/%u phase %u enabled %u route %u verified %u spans %u", gContext.step,
	    unsigned(ctx), gContext.program_status, gContext.route_status, gContext.program_phase, gContext.program_enabled,
	    gContext.route_phase, gContext.routes_verified, gContext.spans);
	if (ctx) {
		return false;
	}
	setActlr();
	if (NativeAdrenoGpuContextBuffers(gBuffers)) {
		say("gpu context: buffers refused");
		return false;
	}
	for (unsigned i = 0; i < GpuBufferCount; ++i) {
		IODeviceMemory *m = IODeviceMemory::withRange(gBuffers[i].physical, gBuffers[i].bytes);
		if (m) {
			gMaps[i] = OSSharedPtr<IOMemoryMap>(m->map(kIOMapAnywhere | kIOMapInhibitCache), OSNoRetain);
			m->release();
		}
		if (!gMaps[i]) {
			say("gpu context: buffer %u not mapped", i);
			return false;
		}
		gCpu[i] = reinterpret_cast<volatile uint8_t *>(gMaps[i]->getVirtualAddress());
	}
	// 2. SQE: adreno_fw_create_bo copies the firmware without its first dword.
	progress(0xb2);
	const uint64_t sqe = native_adreno_sqe_firmware_image_size;
	if (sqe < 8 || sqe - 4 > gBuffers[0].bytes) {
		say("sqe: %llu bytes do not fit the %llu-byte buffer", (unsigned long long)sqe, (unsigned long long)gBuffers[0].bytes);
		return false;
	}
	for (uint64_t i = 4; i < sqe; ++i) {
		gCpu[0][i - 4] = native_adreno_sqe_firmware_image[i];
	}
	__builtin_arm_dsb(0xf);
	for (uint64_t i = 4; i < sqe; ++i) {
		if (gCpu[0][i - 4] != native_adreno_sqe_firmware_image[i]) {
			say("sqe: readback differs at %llx", (unsigned long long)i);
			return false;
		}
	}
	// 3. hw_init.
	progress(0xb3);
	hwInit();
	// 4. Ring 0 (32 KiB), memptrs, BV rptr shadow, SQE start.
	progress(0xb4);
	const NativeAdrenoRingIo rio{nullptr, gpuWrite32, gpuRead32, ringBarrier, nullptr, nubFenceStatus};
	const NativeAdrenoRingCache cache{nullptr, ringPublish, ringAcquire};
	const IOReturn attached = gRing.attach(&rio, &cache, const_cast<uint8_t *>(gCpu[1]), gBuffers[1].bytes, gBuffers[1].iova,
	    const_cast<uint8_t *>(gCpu[2]), gBuffers[2].bytes, gBuffers[2].iova);
	if (attached) {
		say("ring: attach %x", unsigned(attached));
		return false;
	}
	wr64(A740_CP_BV_RB_RPTR_ADDR, gBuffers[2].iova + 8);
	gpuWrite(A740_CP_SQE_CNTL, 1);
	// Diagnostic only: CP_RB_BASE/CP_RB_CNTL (a6xx.xml offsets 0x0800 and 0x0802)
	// are written by the ring attach, so reading them back is the only way to see
	// whether the ring the component parked is the ring the CP is policing. A base
	// of zero means the commands go to a ring the CP never attached.
	constexpr uint32_t kCpRbBase = 0x0800, kCpRbCntl = 0x0802;
	say("cp ring: base %08x cntl %08x", gpuRead(kCpRbBase), gpuRead(kCpRbCntl));
	// The Metal frontend reconstructs IOGPU at 736 bytes and binds slots 168..214.
	// That size is its own declaration, not a measurement of the class the kernel
	// runs. OSMetaClass keeps classSize in a member with no accessor (OSMetaClass.h
	// line 1057 in the pinned XNU), so reading it needs an added accessor; see
	// docs/GPU-NATIVE-METAL.md for why the patch is not in the series yet.
	// 5. Power-up list (preemption registers; IFPC off) and CP_INIT.
	progress(0xb5);
	const IOReturn list = buildPwrupA750(reinterpret_cast<volatile uint32_t *>(gCpu[3]), gBuffers[3].bytes);
	if (list) {
		say("pwrup list: %x", unsigned(list));
		return false;
	}
	const NativeAdrenoCpInitConfig config{gBuffers[0].iova, gBuffers[3].iova, 1};
	uint32_t fence = 0, seen = 0;
	const IOReturn init = gCpInit.run(&rio, &gRing, &config, &fence);
	if (init) {
		say("cp init: refused %x", unsigned(init));
		return false;
	}
	const NativeAdrenoRingClock clock{nullptr, ringNow, ringIdle};
	progress(0xb6);
	const uint32_t cpWait = gRing.wait(fence, &clock, 200000, &seen);
	cpLine(cpWait ? "CP_INIT fence timeout" : "CP_INIT done", 6);
	if (cpWait) {
		return false;
	}
	// 6. CP_MEM_WRITE (opcode 0x3d: address lo/hi, data) into the scratch page, then its fence.
	progress(0xb7);
	volatile uint32_t *scratch = reinterpret_cast<volatile uint32_t *>(gCpu[4]);
	scratch[0] = 0;
	__builtin_arm_dsb(0xf);
	uint32_t words[4] = {};
	if (AdrenoPM4Type7(0x3d, 3, &words[0]) != AdrenoPM4Success) {
		say("pm4: encode failed");
		return false;
	}
	words[1] = uint32_t(gBuffers[4].iova);
	words[2] = uint32_t(gBuffers[4].iova >> 32);
	words[3] = 0x5e9a750;
	if (gRing.submit(words, 4, &fence)) {
		say("mem write: submit refused");
		return false;
	}
	const uint32_t writeWait = gRing.wait(fence, &clock, 200000, &seen);
	const uint32_t word = scratch[0];
	const bool ok = !writeWait && word == 0x5e9a750;
	cpLine(ok ? "GPU WROTE MEMORY" : writeWait ? "mem write fence timeout" : "mem write missing", 7);
	say("mem write: scratch %08x (want 05e9a750) fence %u seen %u", word, fence, seen);
	if (ok) {
		markVerified();
	}
	if (!ok || !zap) {
		return ok;
	}
	progress(0xa0);
	const bool okZap = zapAndSecure();
#if defined(NX769J_HOT_RECOVERY)
	if (okZap) {
		native_adreno_set_restart(restartGpu, nullptr);
		say("GPU recovery armed for A750");
	}
#endif
	return okZap;
}
} // namespace nx769j_gpu
