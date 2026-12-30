// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J (SM8650 tiro) Camera Subsystem Driver:
//   - Front camera (cam-sensor1): OmniVision OV16A1Q (CCI1 M0, 7-bit 0x36, CSIPHY3, MCLK4 gpio104, RST gpio7)
//   - Rear camera (cam-sensor0): Samsung S5KGN5SP03 (CCI0 M1, 7-bit 0x2d, CSIPHY2, MCLK2 gpio102, RST gpio3)
//   - Capture path: CSIPHY3 4-lane D-PHY / CSIPHY2 3-lane C-PHY -> CSID-lite0 (0xaccb000) -> VFE-lite0 RDI0 WM0 (0xaccc400)
//   - Apps SMMU (0x15000000): Stage-1 bypass for msm_cam_smmu_ife (SID 0x800, 0x820) + 36-bit expanded memory DMA
//   - On-demand power management: sensors, MCLK, and LDOs stay OFF whenever not actively capturing.
#include <IOKit/IOLib.h>
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOLocks.h>
#include <libkern/c++/OSSharedPtr.h>
#include <kern/thread.h>
#include <kern/clock.h>
#include <pexpert/pexpert.h>
#include <sys/errno.h>
#include <string.h>
#include "QcomRpmh.h"
#include "PadPlatformLock.h"
#include "Nx769jCameraOwner.h"
#include "PadCamera.h"
#include "PadCameraTables.h"
#include "Nx769jSensor.h"
#include "Nx769jStream.h"

extern "C" uint32_t nx769j_spmi_window(uint32_t, uint32_t, uint8_t *, uint32_t);

static_assert(sizeof(kSc1320csMode1920x1080) == 772 * sizeof(CamRegWrite), "rear mode");
static_assert(sizeof(kSc820csMode1632x1224) == 650 * sizeof(CamRegWrite), "front mode");

namespace {

constexpr uint64_t kGccBase      = 0x00100000ULL;
constexpr uint64_t kTlmmBase     = 0x0f100000ULL;
constexpr uint64_t kSmmuBase     = 0x15000000ULL;
constexpr uint32_t kSmmuSize     = 0x00100000u;
constexpr uint64_t kRscBase      = 0x17a20000ULL;
constexpr uint64_t kCmdDbBase    = 0x81c60000ULL;
constexpr uint32_t kCmdDbSize    = 0x00020000u;
constexpr uint16_t kLevelNominal = 256;

constexpr uint64_t kCamCcBase    = 0x0ade0000ULL;
constexpr uint32_t kCamCcSize    = 0x00020000u;
constexpr uint64_t kCamCpasBase  = 0x0ac13000ULL;
constexpr uint64_t kCamCci0Base  = 0x0ac15000ULL;
constexpr uint64_t kCamCci1Base  = 0x0ac16000ULL;
constexpr uint64_t kCsiphy1Base  = 0x0ace8000ULL; // rear main CSIPHY2
constexpr uint64_t kCsiphy4Base  = 0x0acea000ULL; // front CSIPHY3
constexpr uint64_t kIfeLite0Base = 0x0accb000ULL; // CSID-lite0 +0x0000, VFE-lite0 +0x1000

// GCC camera CBCRs (gcc-pineapple.c)
constexpr uint32_t kGccCamAhb    = 0x26004u;
constexpr uint32_t kGccCamQmipN  = 0x26008u;
constexpr uint32_t kGccCamQmipR  = 0x2600cu;
constexpr uint32_t kGccCamHfAxi  = 0x26010u;
constexpr uint32_t kGccCamSfAxi  = 0x2601cu;
constexpr uint32_t kGccCamXo     = 0x26028u;

// CAM_CC offsets (camcc-pineapple.c)
constexpr uint32_t kCamPll0           = 0x0000u; // Lucid OLE (1200 main / 600 even / 400 odd)
constexpr uint32_t kCamPll2           = 0x2000u; // Rivian OLE (960 even -> MCLK 24 MHz)
constexpr uint32_t kCamFastAhbRcg     = 0x10018u;
constexpr uint32_t kCamSlowAhbRcg     = 0x10034u;
constexpr uint32_t kCamCphyRxRcg      = 0x1104cu;
constexpr uint32_t kCamIfeLiteRcg     = 0x13000u;
constexpr uint32_t kCamIfeLiteCbcr    = 0x13018u;
constexpr uint32_t kCamCpasIfeLiteCb  = 0x13024u;
constexpr uint32_t kCamIfeLiteCsidRcg = 0x13028u;
constexpr uint32_t kCamIfeLiteCsidCb  = 0x13040u;
constexpr uint32_t kCamIfeLiteCphyCb  = 0x1304cu;
constexpr uint32_t kCamIfeLiteAhbCb   = 0x13050u;
constexpr uint32_t kCamIcpRcg         = 0x131a4u;
constexpr uint32_t kCamIcpCbcr        = 0x131bcu;
constexpr uint32_t kCamIcpAhbCbcr     = 0x131c8u;
constexpr uint32_t kCamCci0Rcg        = 0x131ccu;
constexpr uint32_t kCamCci0Cbcr       = 0x131e4u;
constexpr uint32_t kCamCci1Rcg        = 0x131e8u;
constexpr uint32_t kCamCci1Cbcr       = 0x13200u;
constexpr uint32_t kCamCpasAhbCbcr    = 0x13220u;
constexpr uint32_t kCamCpasFastAhbCb  = 0x1322cu;
constexpr uint32_t kCamCsidRcg        = 0x13238u;
constexpr uint32_t kCamCsidCbcr       = 0x13250u;
constexpr uint32_t kCamNocAxiRtRcg    = 0x1325cu;
constexpr uint32_t kCamNocAxiRtCbcr   = 0x13274u;
constexpr uint32_t kCamNocAxiNrtCbcr  = 0x13284u;
constexpr uint32_t kCamNocDcdXoCbcr   = 0x13290u;
constexpr uint32_t kCamNocXoCbcr      = 0x13294u;
constexpr uint32_t kCamQdssDebugXoCb  = 0x132b8u;
constexpr uint32_t kCamTitanTopGdscr  = 0x132bcu; // 0xadf32bc
constexpr uint32_t kCamCoreAhbCbcr    = 0x132d0u;
constexpr uint32_t kCamXoRcg          = 0x132d4u;
constexpr uint32_t kCamGdscClkCbcr    = 0x132ecu;
constexpr uint32_t kCamTitanShiftCb   = 0x1330cu;
constexpr uint32_t kCamDrvXoCb        = 0x13314u;
constexpr uint32_t kCamDrvAhbCb       = 0x13318u;
constexpr uint32_t kCamMclk2Rcg       = 0x15038u;
constexpr uint32_t kCamMclk2Cbcr      = 0x15050u;
constexpr uint32_t kCamMclk4Rcg       = 0x15070u;
constexpr uint32_t kCamMclk4Cbcr      = 0x15088u;
constexpr uint32_t kCamCsi2TimerRcg   = 0x15124u;
constexpr uint32_t kCamCsi2TimerCbcr  = 0x1513cu;
constexpr uint32_t kCamCsiphy2Cbcr    = 0x15140u;
constexpr uint32_t kCamCsi3TimerRcg   = 0x15144u;
constexpr uint32_t kCamCsi3TimerCbcr  = 0x1515cu;
constexpr uint32_t kCamCsiphy3Cbcr    = 0x15160u;

// CCI0 register offsets (cam_cci_hwreg.h)
constexpr uint32_t kCciHwVersion      = 0x0000u;
constexpr uint32_t kCciResetCmd       = 0x0004u;
constexpr uint32_t kCciQueueStart     = 0x0008u;
constexpr uint32_t kCciHaltReq        = 0x0034u;
constexpr uint32_t kCciM0SclCtl       = 0x0100u;
constexpr uint32_t kCciM0SdaCtl0      = 0x0104u;
constexpr uint32_t kCciM0SdaCtl1      = 0x0108u;
constexpr uint32_t kCciM0SdaCtl2      = 0x010cu;
constexpr uint32_t kCciM0MiscCtl      = 0x0110u;
constexpr uint32_t kCciM0ReadData     = 0x0118u;
constexpr uint32_t kCciM0ReadBufLvl   = 0x011cu;
constexpr uint32_t kCciQ0LoadData     = 0x0310u;
constexpr uint32_t kCciQ0ExecCnt      = 0x0300u;
constexpr uint32_t kCciQ0CurCnt       = 0x0304u;
constexpr uint32_t kCciIrqGlobalClr   = 0x0c00u;
constexpr uint32_t kCciIrqMask0       = 0x0c04u;
constexpr uint32_t kCciIrqClear0      = 0x0c08u;
constexpr uint32_t kCciIrqStatus0     = 0x0c0cu;
constexpr uint32_t kCciIrqMask1       = 0x0c10u;
constexpr uint32_t kCciIrqStatus1     = 0x0c18u;

// CCI command opcodes (cam_cci_dev.h)
constexpr uint32_t kCciCmdSetParam      = 1u;
constexpr uint32_t kCciCmdLock          = 6u;
constexpr uint32_t kCciCmdUnlock        = 7u;
constexpr uint32_t kCciCmdReport        = 8u;
constexpr uint32_t kCciCmdRead          = 10u;
constexpr uint32_t kCciCmdWriteDisableP = 11u;

// CSIPHY v2.2.0 4-lane D-PHY table (cam_csiphy_2_2_0_hwreg.h)
enum CsiphyParamType : uint8_t {
    kCsiphyDefault = 0,
    kCsiphySettleLo = 1,
    kCsiphySkewCal = 2,
    kCsiphySettleHi = 3,
};
struct CsiphyReg { uint16_t addr; uint8_t data; uint8_t delayUs; uint8_t type; };

static const CsiphyReg kCsiphy2phV220[] = {
    {0x0E94, 0x00, 0, kCsiphyDefault}, {0x0EA0, 0x00, 0, kCsiphyDefault},
    {0x0E90, 0x0f, 0, kCsiphyDefault}, {0x0E98, 0x08, 0, kCsiphyDefault},
    {0x0E94, 0x07, 0xD1, kCsiphyDefault},
    {0x0094, 0x00, 0, kCsiphyDefault}, {0x00A0, 0x00, 0, kCsiphyDefault},
    {0x0090, 0x0f, 0, kCsiphyDefault}, {0x0098, 0x08, 0, kCsiphyDefault},
    {0x0094, 0x07, 0xD1, kCsiphyDefault},
    {0x0494, 0x00, 0, kCsiphyDefault}, {0x04A0, 0x00, 0, kCsiphyDefault},
    {0x0490, 0x0f, 0, kCsiphyDefault}, {0x0498, 0x08, 0, kCsiphyDefault},
    {0x0494, 0x07, 0xD1, kCsiphyDefault},
    {0x0894, 0x00, 0, kCsiphyDefault}, {0x08A0, 0x00, 0, kCsiphyDefault},
    {0x0890, 0x0f, 0, kCsiphyDefault}, {0x0898, 0x08, 0, kCsiphyDefault},
    {0x0894, 0x07, 0xD1, kCsiphyDefault},
    {0x0C94, 0x00, 0, kCsiphyDefault}, {0x0CA0, 0x00, 0, kCsiphyDefault},
    {0x0C90, 0x0f, 0, kCsiphyDefault}, {0x0C98, 0x08, 0, kCsiphyDefault},
    {0x0C94, 0x07, 0xD1, kCsiphyDefault},
    // Clock lane (0x0E00)
    {0x0E30, 0x00, 0, kCsiphyDefault}, {0x0E28, 0x04, 0, kCsiphyDefault},
    {0x0E00, 0x80, 0, kCsiphyDefault}, {0x0E0C, 0xFF, 0, kCsiphyDefault},
    {0x0E38, 0x1F, 0, kCsiphyDefault}, {0x0E2C, 0x01, 0, kCsiphyDefault},
    {0x0E34, 0x0F, 0, kCsiphyDefault}, {0x0E1C, 0x0A, 0, kCsiphyDefault},
    {0x0E14, 0x60, 0, kCsiphyDefault}, {0x0E3C, 0xB8, 0, kCsiphyDefault},
    {0x0E04, 0x0C, 0, kCsiphyDefault}, {0x0E20, 0x00, 0, kCsiphyDefault},
    {0x0E08, 0x19, 0, kCsiphySettleLo}, {0x0E10, 0x52, 0, kCsiphyDefault},
    // Data lane 0 (0x0000)
    {0x0030, 0x00, 0, kCsiphyDefault}, {0x0000, 0x8E, 0, kCsiphyDefault},
    {0x0038, 0xFE, 0, kCsiphyDefault}, {0x002C, 0x01, 0, kCsiphyDefault},
    {0x0034, 0x0F, 0, kCsiphyDefault}, {0x001C, 0x0A, 0, kCsiphyDefault},
    {0x0014, 0x60, 0, kCsiphyDefault}, {0x003C, 0xB8, 0, kCsiphyDefault},
    {0x0004, 0x0C, 0, kCsiphyDefault}, {0x0020, 0x00, 0, kCsiphyDefault},
    {0x0008, 0x19, 0, kCsiphySettleLo}, {0x0010, 0x52, 0, kCsiphyDefault},
    // Data lane 1 (0x0400)
    {0x0430, 0x00, 0, kCsiphyDefault}, {0x0400, 0x8E, 0, kCsiphyDefault},
    {0x0438, 0xFE, 0, kCsiphyDefault}, {0x042C, 0x01, 0, kCsiphyDefault},
    {0x0434, 0x0F, 0, kCsiphyDefault}, {0x041C, 0x0A, 0, kCsiphyDefault},
    {0x0414, 0x60, 0, kCsiphyDefault}, {0x043C, 0xB8, 0, kCsiphyDefault},
    {0x0404, 0x0C, 0, kCsiphyDefault}, {0x0420, 0x00, 0, kCsiphyDefault},
    {0x0408, 0x19, 0, kCsiphySettleLo}, {0x0410, 0x52, 0, kCsiphyDefault},
    // Data lane 2 (0x0800)
    {0x0830, 0x00, 0, kCsiphyDefault}, {0x0800, 0x8E, 0, kCsiphyDefault},
    {0x0838, 0xFE, 0, kCsiphyDefault}, {0x082C, 0x01, 0, kCsiphyDefault},
    {0x0834, 0x0F, 0, kCsiphyDefault}, {0x081C, 0x0A, 0, kCsiphyDefault},
    {0x0814, 0x60, 0, kCsiphyDefault}, {0x083C, 0xB8, 0, kCsiphyDefault},
    {0x0804, 0x0C, 0, kCsiphyDefault}, {0x0820, 0x00, 0, kCsiphyDefault},
    {0x0808, 0x19, 0, kCsiphySettleLo}, {0x0810, 0x52, 0, kCsiphyDefault},
    // Data lane 3 (0x0C00)
    {0x0C30, 0x00, 0, kCsiphyDefault}, {0x0C00, 0x8E, 0, kCsiphyDefault},
    {0x0C38, 0xFE, 0, kCsiphyDefault}, {0x0C2C, 0x01, 0, kCsiphyDefault},
    {0x0C34, 0x0F, 0, kCsiphyDefault}, {0x0C1C, 0x0A, 0, kCsiphyDefault},
    {0x0C14, 0x60, 0, kCsiphyDefault}, {0x0C3C, 0xB8, 0, kCsiphyDefault},
    {0x0C04, 0x0C, 0, kCsiphyDefault}, {0x0C20, 0x00, 0, kCsiphyDefault},
    {0x0C08, 0x19, 0, kCsiphySettleLo}, {0x0C10, 0x52, 0, kCsiphyDefault},
    // Skew cal disable (written as 0x00)
    {0x0094, 0xD7, 0, kCsiphySkewCal}, {0x005C, 0x04, 0, kCsiphySkewCal},
    {0x0060, 0xBD, 0, kCsiphySkewCal}, {0x0064, 0x7F, 0, kCsiphySkewCal},
    {0x0494, 0xD7, 0, kCsiphySkewCal}, {0x045C, 0x04, 0, kCsiphySkewCal},
    {0x0460, 0xBD, 0, kCsiphySkewCal}, {0x0464, 0x7F, 0, kCsiphySkewCal},
    {0x0894, 0xD7, 0, kCsiphySkewCal}, {0x085C, 0x04, 0, kCsiphySkewCal},
    {0x0860, 0xBD, 0, kCsiphySkewCal}, {0x0864, 0x7F, 0, kCsiphySkewCal},
    {0x0C94, 0xD7, 0, kCsiphySkewCal}, {0x0C5C, 0x04, 0, kCsiphySkewCal},
    {0x0C60, 0xBD, 0, kCsiphySkewCal}, {0x0C64, 0x7F, 0, kCsiphySkewCal},
};

struct Window {
    IOMemoryMap *map = nullptr;
    volatile uint32_t *va = nullptr;
    uint32_t size = 0;
};

static inline void barrier() { __asm__ volatile("dsb sy" ::: "memory"); }

static bool mapWindow(Window &w, uint64_t phys, uint32_t size)
{
    if (w.va) return true;
    IODeviceMemory *mem = IODeviceMemory::withRange(phys, size);
    if (!mem) return false;
    IOMemoryMap *m = mem->map(kIOMapAnywhere | kIOMapInhibitCache);
    mem->release();
    if (!m) return false;
    w.map = m;
    w.va = reinterpret_cast<volatile uint32_t *>(m->getVirtualAddress());
    w.size = size;
    return w.va != nullptr;
}

static void unmapWindow(Window &w)
{
    if (w.map) { w.map->release(); w.map = nullptr; }
    w.va = nullptr;
    w.size = 0;
}

static inline uint32_t rd(const Window &w, uint32_t off) { return w.va[off / 4]; }
static inline void wr(const Window &w, uint32_t off, uint32_t v) { w.va[off / 4] = v; barrier(); }
static inline void upd(const Window &w, uint32_t off, uint32_t mask, uint32_t val)
{
    wr(w, off, (rd(w, off) & ~mask) | (val & mask));
}

static void cacheInvalidate(void *p, size_t len)
{
    uint64_t ctr = 0;
    __asm__ volatile("mrs %0, ctr_el0" : "=r"(ctr));
    const size_t line = 4u << ((ctr >> 16) & 15u);
    for (uintptr_t a = reinterpret_cast<uintptr_t>(p) & ~(line - 1), end = reinterpret_cast<uintptr_t>(p) + len;
         a < end; a += line) {
        __asm__ volatile("dc civac, %0" :: "r"(a) : "memory");
    }
    __asm__ volatile("dsb sy" ::: "memory");
}

struct CaptureStats {
    int32_t  rc = -1;
    uint32_t sensor = 0;         // 1=front OV16A1Q, 2=rear S5KGN5SP03
    uint32_t width = 0;
    uint32_t height = 0;
    uint32_t stride = 0;
    uint32_t writeFails = 0;
    uint32_t sofCnt = 0;
    uint32_t eofCnt = 0;
    uint32_t bufDoneCnt = 0;
    uint32_t pktsRcvd = 0;
    uint32_t rxIrqSeen = 0;
    uint32_t rdiIrqSeen = 0;
    uint32_t busIrqSeen = 0;
    uint32_t meas0 = 0;
    uint32_t meas1 = 0;
    uint32_t vfeAddrStatus = 0;
    uint32_t vfeOverflow = 0;
    uint32_t vfeViolation = 0;
    uint32_t phySt0 = 0;
    uint32_t phySt1 = 0;
    uint32_t phySt2 = 0;
    uint32_t changedBytes = 0;
    uint32_t pixMin = 0;
    uint32_t pixMax = 0;
    uint32_t pixAvg = 0;
    uint32_t checksum = 0;
    uint64_t dmaPa = 0;
    uint32_t smmuGfsr = 0;
    uint32_t smmuGfsynr1 = 0;
    uint32_t smmuCbFsr = 0;
    uint32_t vfeDbg0 = 0;
    uint32_t vfeDbg1 = 0;
    uint32_t busDbg = 0;
    uint32_t wmAddrRb = 0;
    uint32_t wmCfgRb = 0;
    uint32_t vfeTopIrq = 0;
    uint32_t sensRb = 0;
    uint32_t phyClkRb = 0;
    uint32_t nocErrVld = 0;
    uint32_t nocSbm = 0;
    uint32_t nocErrLog0 = 0;
};

struct CameraState {
    IOLock  *lock = nullptr;
    uint32_t stage = 0;
    int32_t  err = 0;
    uint32_t rpmhMask = 0;
    uint32_t smmuStatus = 0;
    uint32_t gdscVal = 0;
    uint32_t pll0Mode = 0;
    uint32_t pll2Mode = 0;
    uint32_t qchBefore = 0;
    uint32_t qchAfter = 0;
    uint32_t qchCtrl = 0;
    uint32_t gccHfAxi = 0;
    uint32_t gccSfAxi = 0;
    uint32_t nocRcgCmd = 0;
    uint32_t nocRcgCfg = 0;
    uint32_t nocRtCbcr = 0;
    uint32_t nocNrtCbcr = 0;
    uint32_t icpCbcr = 0;
    uint32_t aonSel0 = 0;
    uint32_t aonSel1 = 0;
    uint32_t cciVer = 0;
    uint32_t cpasVer = 0;
    uint32_t csidLite0Ver = 0;
    uint32_t vfeLite0Ver = 0;
    uint32_t frontId = 0;     // OV16A1Q chip ID
    int32_t  frontRc = -1;
    uint32_t frontIrq = 0;
    uint32_t frontSid = 0;
    uint32_t m0ScanHits = 0;  // packed up to 4 responding 7-bit I2C addrs on M0
    uint32_t gpio7Diag = 0;
    uint32_t rearId = 0;      // S5KGN5SP03 chip ID
    int32_t  rearRc = -1;
    uint32_t rearIrq = 0;
    bool     railsLoaded = false;
    bool     subsysMapped = false;
    bool     clocksInit = false;
    bool     captureClocks = false;
    bool     fault = false;
    unsigned held = 0;
    uint32_t drvId = 0;
    nx769j::CameraGrant grant{};
    nx769j::CameraOwner owner{};
    bool     frontPresent = false;
    bool     rearPresent = false;
    // Active streaming state (single hardware IFE-lite0 shared on-demand between Rear/Front)
    bool     streamActive = false;
    bool     streamStopReq = false;
    bool     streamThreadExited = true;
    uint32_t streamCamIdx = 0;       // 0=Rear, 1=Front
    uint32_t streamW = 0;
    uint32_t streamH = 0;
    uint32_t streamStride = 0;
    uint32_t streamFrameBytes = 0;
    uint32_t streamReadySlot = 0;    // 0 or 1 in ping-pong DMA buffer
    uint32_t streamSeq = 0;
    uint32_t streamFramesOk = 0;
    uint32_t streamFramesDrop = 0;
    uint32_t ispGain = 256;          // 8.8 fixed-point post-debayer digital boost (256=1.0x..768=3.0x)
    uint32_t awbRGain = 320;         // 8.8 fixed point (1.25x initial R)
    uint32_t awbBGain = 360;         // 8.8 fixed point (1.41x initial B)
    uint32_t streamMeanR = 0;
    uint32_t streamMeanG = 0;
    uint32_t streamMeanB = 0;
    uint32_t streamYMin = 0;
    uint32_t streamYMax = 0;
    uint32_t arcAddr[5]{};    // mxc, mmcx, mx, MM1, MM0
    uint32_t arcNom[5]{};
    uint32_t ldoAddr[3]{};    // ldom5 VIO, ldom1 rear VDIG, ldoi2 CSI
    Window   gcc, camcc, cpas, camnoc, cci0, cci1, csiphy1, csiphy4, ifeLite0, rsc, smmu;
    Window   gpio[12]; // CCI0/CCI1 pins plus front/rear sensor power pins
    OSSharedPtr<IOBufferMemoryDescriptor> dmaDesc[2];
    uint8_t *dmaVa[2]{};
    uint64_t dmaPa[2]{};
    uint32_t dmaSlotSize = 0;
    uint8_t *snapYuy2 = nullptr;
    size_t   snapBytes = 0;
    CaptureStats lastCap{};
};

static CameraState gCam;
// 0 available, 1 starting, 2 probe complete, 3 installing grant, 4 stopped.
static uint32_t gStarted;

struct CameraRsc {
    uint32_t read(unsigned offset) const { return rd(gCam.rsc, offset); }
    void write(unsigned offset, uint32_t value) const { wr(gCam.rsc, offset, value); }
    void delay() const { IODelay(10); }
};

static bool preflightDrv2()
{
    if (!mapWindow(gCam.rsc, kRscBase, 0x10000u)) return false;
    PadPlatformGuard guard(PadPlatformResource::Rpmh);
    if (!guard) return false;
    CameraRsc bus;
    nx769j::CameraVotes<CameraRsc> votes{bus};
    gCam.drvId = bus.read(0);
    return votes.available();
}

static bool loadCmdDb()
{
    if (gCam.railsLoaded) return true;
    Window dbw;
    uint8_t *db = static_cast<uint8_t *>(IOMallocData(kCmdDbSize));
    bool ok = db && mapWindow(dbw, kCmdDbBase, kCmdDbSize);
    if (ok) {
        for (uint32_t i = 0; i < kCmdDbSize; i += 4) {
            const uint32_t w = rd(dbw, i);
            memcpy(db + i, &w, 4);
        }
        const auto *words = reinterpret_cast<const uint32_t *>(db);
        static constexpr char kArcNames[5][9] = {"mxc.lvl", "mmcx.lvl", "mx.lvl", "MM1", "MM0"};
        for (unsigned i = 0; i < 5; ++i) {
            QcomRpmhResource res = {};
            if (qcom_cmd_db_find(db, kCmdDbSize, kArcNames[i], &res) ||
                !nx769j::cameraResource(words, kArcNames[i], i, res.address)) { ok = false; break; }
            gCam.arcAddr[i] = res.address;
            if (i < 3) {
                if (qcom_rpmh_level_index(&res, kLevelNominal, &gCam.arcNom[i]) ||
                    res.levels[gCam.arcNom[i]] < kLevelNominal) { ok = false; break; }
            } else {
                gCam.arcNom[i] = i == 3 ? nx769j::cameraMm1 : nx769j::cameraMm0;
            }
            gCam.rpmhMask |= 1u << (i == 4 ? 9 : i);
        }
        static constexpr char kLdoNames[3][9] = {"ldom5", "ldom1", "ldoi2"};
        for (unsigned i = 0; i < 3 && ok; ++i) {
            QcomRpmhResource res = {};
            if (qcom_cmd_db_find(db, kCmdDbSize, kLdoNames[i], &res)) { ok = false; break; }
            if (!nx769j::cameraResource(words, kLdoNames[i], i + 5, res.address)) { ok = false; break; }
            for (unsigned j = 0; j < i; ++j) {
                const unsigned prior = gCam.ldoAddr[j];
                if ((prior < res.address ? res.address - prior : prior - res.address) < 12) ok = false;
            }
            if (!ok) break;
            gCam.ldoAddr[i] = res.address;
            gCam.rpmhMask |= (1u << (4u + i));
        }
    }
    unmapWindow(dbw);
    if (db) IOFreeData(db, kCmdDbSize);
    gCam.railsLoaded = ok;
    return ok;
}

static bool authorizeCameraResets(bool capture)
{
    // Houji contributes the SM8650 CCI0/1, CSIPHY and VFE-lite0 topology,
    // but no runtime owner or FigCapture backend. Keep the NX789J lifecycle
    // here and use Houji only to validate the board resource map.
    constexpr unsigned resetPins = nx769j::CameraOwner::kResetPins;
    gCam.owner.resetAuthorized = 0;
    const unsigned rails = capture ? 15u : 3u;
    const bool cold = !gCam.owner.gccBusy && !gCam.owner.pinsBusy &&
        !gCam.owner.resetHeld && (gCam.owner.supplyMask & rails) == rails &&
        (gCam.owner.resetClaimable & resetPins) == resetPins;
    // A disabled PMIC setpoint says nothing about the previous AP vote.
    // Only nx769j_camera_grant can register the external platform owner.
    if (!cold || !gCam.grant.ready(gCam.arcAddr, gCam.arcNom, gCam.ldoAddr, capture)) {
        printf("NX769J camera: board grant rejected gcc=0x%x pins=0x%x supplies=0x%x resets=0x%x\n",
               gCam.owner.gccBusy, gCam.owner.pinsBusy, gCam.owner.supplyMask,
               gCam.owner.resetClaimable);
        return false;
    }
    return gCam.owner.authorizeResets(resetPins);
}

static bool cameraOwned(bool capture)
{
    return gCam.owner.ready(capture) &&
           gCam.grant.ready(gCam.arcAddr, gCam.arcNom, gCam.ldoAddr, capture);
}

static bool supplyMatches(unsigned index, bool on, unsigned phyTarget = 0)
{
    nx769j::CameraSupply rail{};
    return rail.stable(nx769j_spmi_window, index) && rail.matches(index, on, phyTarget);
}

static bool setVrmLdo(unsigned index, bool enable)
{
    if (index >= 3) return false;
    const unsigned bit = 1u << index;
    // The sensor program also unwinds the step that failed. Never disable
    // a rail on which no enable transaction completed.
    if (!enable && !(gCam.held & bit)) return true;
    if ((enable && (gCam.held & bit)) || !cameraOwned(index == 2 || (gCam.held & 4u)))
        return false;
    const uint32_t a = gCam.ldoAddr[index];
    const unsigned off = gCam.grant.exclusiveFixed && index < 2 ?
        (index ? 1104u : 1800u) : gCam.grant.prior[index].mv;
    unsigned target = 0;
    if (enable) {
        nx769j::CameraSupply rail{};
        if (!rail.stable(nx769j_spmi_window, index) || !rail.matches(index, false)) return false;
        // Tiro's six CSIPHYs permit 880..912 mV. Do not lower a higher
        // disabled AP request or the programmed PMIC setpoint on take.
        // Only the independent grant supplies the request to restore.
        target = rail.mv > off ? rail.mv : off;
    }
    // The independent grant can be revoked during the PMIC reads.
    if (!cameraOwned(index == 2 || (gCam.held & 4u))) return false;
    CameraRsc bus;
    nx769j::CameraVotes<CameraRsc> votes{bus};
    const bool ok = enable ? votes.issue({a, a + 4}, {target, 1})
                           : votes.issue({a + 4, a}, {0, off});
    if (ok) {
        gCam.held ^= bit;
        for (unsigned i = 0; i < 20; ++i) {
            if (supplyMatches(index, enable, target)) return true;
            IODelay(100);
        }
        // An acknowledged enable belongs to us even when VREG_OK never
        // arrives. Unwind it, including the separately powered PHY.
        gCam.fault = true;
        if (enable) (void)setVrmLdo(index, false);
    } else if (!enable || nx769j_power::appsDrv2.owned(nx769j_power::Drv2::Camera))
        gCam.fault = true;
    return false;
}

static bool inspectIfeRoutes()
{
    gCam.smmuStatus = 0x20000u;
    if (!mapWindow(gCam.smmu, kSmmuBase, kSmmuSize)) return false;
    PadPlatformGuard guard(PadPlatformResource::AppsSmmu);
    if (!guard) return false;

    const uint32_t idr0 = rd(gCam.smmu, 0x20u);
    const uint32_t idr1 = rd(gCam.smmu, 0x24u);
    const uint32_t idr2 = rd(gCam.smmu, 0x28u);
    const unsigned count = idr0 & 255u;
    const unsigned banks = idr1 & 255u;
    const unsigned pages = 1u << (((idr1 >> 28) & 7u) + 1u);
    if (!(idr0 & (1u << 30)) || !(idr2 & (1u << 12)) || (idr1 >> 31) ||
        !count || banks < 2 || banks > 128 || (pages + banks) * 4096u > kSmmuSize) {
        gCam.smmuStatus = 0x10000u;
        return false;
    }

    // Exact bypass coverage is observable independently of ownership.
    gCam.smmuStatus = nx769j::ifeRoutes(count, [](unsigned at) { return rd(gCam.smmu, at); });
    return gCam.smmuStatus == 3u;
}

static bool setupCamSmmu()
{
    return cameraOwned(true) && inspectIfeRoutes();
}

static bool allocDmaBuffer()
{
    if (gCam.dmaVa[0] && gCam.dmaVa[1]) return true;
    constexpr uint32_t kSlotSize = nx769j::ifeSlotBytes;
    for (unsigned s = 0; s < 2; ++s) {
        if (gCam.dmaVa[s]) continue;
        IOBufferMemoryDescriptor *desc = IOBufferMemoryDescriptor::inTaskWithPhysicalMask(
            kernel_task,
            IOOptionBits(kIODirectionInOut) | IOOptionBits(kIOMemoryPhysicallyContiguous) |
                IOOptionBits(kIOMemoryMapperNone),
            kSlotSize,
            0x0000000FFFFFC000ULL);
        if (!desc) return false;
        if (desc->prepare(kIODirectionInOut) != kIOReturnSuccess) {
            desc->release();
            return false;
        }
        IOByteCount segLen = 0;
        const addr64_t pa = desc->getPhysicalSegment(0, &segLen, kIOMemoryMapperNone);
        auto *va = static_cast<uint8_t *>(desc->getBytesNoCopy());
        if (!va || !nx769j::ifeSlot(pa, segLen, gCam.dmaPa[s ^ 1u])) {
            desc->complete();
            desc->release();
            return false;
        }
        gCam.dmaDesc[s] = OSSharedPtr<IOBufferMemoryDescriptor>(desc, OSNoRetain);
        gCam.dmaVa[s] = va;
        gCam.dmaPa[s] = static_cast<uint64_t>(pa);
    }
    gCam.dmaSlotSize = kSlotSize;
    return gCam.dmaVa[0] != nullptr && gCam.dmaVa[1] != nullptr;
}

static bool cbcrEnable(const Window &w, uint32_t off, bool on)
{
    upd(w, off, 1u, on ? 1u : 0u);
    for (unsigned i = 0; i < 1000; ++i) {
        if ((rd(w, off) & 0x80000001u) == (on ? 1u : 0x80000000u)) return true;
        IODelay(10);
    }
    return false;
}

static bool rcgSet(uint32_t rcg, uint32_t srcSel, uint32_t hidDiv, uint32_t m = 0, uint32_t n = 0)
{
    const uint32_t cmd = rd(gCam.camcc, rcg);
    if (cmd & 1u) return false;
    uint32_t cfg = ((srcSel & 7u) << 8) | (hidDiv & 0x1fu);
    if (n) cfg |= 2u << 12;
    // Front MCLK4 depends on the fractional 1/4 divider. CFG alone
    // cannot distinguish the intended 24 MHz from a stale M/N/D row.
    auto matches = [&] {
        if ((rd(gCam.camcc, rcg + 4) & 0x10371fu) != cfg) return false;
        return !n || ((rd(gCam.camcc, rcg + 8) & 0xffu) == m &&
                      (rd(gCam.camcc, rcg + 12) & 0xffu) == (~(n - m) & 0xffu) &&
                      (rd(gCam.camcc, rcg + 16) & 0xffu) == (~n & 0xffu));
    };
    // Leave an inherited forced root enabled at its existing rate.
    if (cmd & 2u) return !(cmd & 0x80000000u) && matches();
    upd(gCam.camcc, rcg, 2u, 2u);
    for (unsigned i = 0; i < 500; ++i) {
        if (!(rd(gCam.camcc, rcg) & 0x80000000u)) break;
        if (i == 499) { upd(gCam.camcc, rcg, 2u, 0u); return false; }
        IODelay(2);
    }
    if (n) {
        wr(gCam.camcc, rcg + 0x08u, m & 0xffu);
        wr(gCam.camcc, rcg + 0x0cu, (~(n - m)) & 0xffu);
        wr(gCam.camcc, rcg + 0x10u, (~n) & 0xffu);
    }
    upd(gCam.camcc, rcg + 0x04u, 0x10371fu, cfg);
    upd(gCam.camcc, rcg, 1u, 1u);
    bool ok = false;
    for (unsigned i = 0; i < 500; ++i) {
        if (!(rd(gCam.camcc, rcg) & 1u)) { ok = true; break; }
        IODelay(2);
    }
    upd(gCam.camcc, rcg, 2u, 0u);
    return ok && !(rd(gCam.camcc, rcg) & 3u) && matches();
}

static bool camPll0Rates()
{
    // camcc-pineapple.c divides 1200 MHz by 2 for CCI and by 3 for
    // ICP. An inherited lock and L/alpha alone do not establish those rates.
    const uint32_t p = kCamPll0;
    return (rd(gCam.camcc, p + 0x10) & 0xffffu) == 0x3eu &&
           (rd(gCam.camcc, p + 0x14) & 0xffffu) == 0x8000u &&
           (rd(gCam.camcc, p + 0x18) & (0xffu << 10)) == 0x8400u;
}

static bool enableCamPll0()
{
    const uint32_t p = kCamPll0;
    if ((rd(gCam.camcc, p + 0x04u) & 1u) && (rd(gCam.camcc, p + 0x00u) & 0x80000001u) == 0x80000001u) {
        gCam.pll0Mode = rd(gCam.camcc, p);
        return gCam.pll0Mode != UINT32_MAX && camPll0Rates();
    }
    if (rd(gCam.camcc, p) & 1u) return false;
    upd(gCam.camcc, p + 0x00u, 5u, 0u);
    wr(gCam.camcc, p + 0x04u, 0u);
    wr(gCam.camcc, p + 0x10u, 0x3eu | (0x44u << 16) | (0x44u << 24));
    wr(gCam.camcc, p + 0x14u, 0x8000u);
    wr(gCam.camcc, p + 0x20u, 0x20485699u);
    wr(gCam.camcc, p + 0x24u, 0x00182261u);
    wr(gCam.camcc, p + 0x28u, 0x82aa299cu);
    wr(gCam.camcc, p + 0x2cu, 0x00000000u);
    wr(gCam.camcc, p + 0x30u, 0x00000003u);
    wr(gCam.camcc, p + 0x34u, 0x00009000u);
    wr(gCam.camcc, p + 0x38u, 0x00000034u);
    wr(gCam.camcc, p + 0x18u, 0x00008400u);
    wr(gCam.camcc, p + 0x1cu, 0x00000005u);
    upd(gCam.camcc, p + 0x00u, 4u, 4u);
    wr(gCam.camcc, p + 0x04u, 1u);
    for (unsigned i = 0; i < 2000; ++i) {
        if (rd(gCam.camcc, p + 0x00u) & 0x80000000u) break;
        IODelay(2);
    }
    if (!(rd(gCam.camcc, p) & 0x80000000u)) return false;
    upd(gCam.camcc, p + 0x18u, 7u, 7u);
    upd(gCam.camcc, p + 0x00u, 1u, 1u);
    gCam.pll0Mode = rd(gCam.camcc, p);
    return gCam.pll0Mode != UINT32_MAX && (gCam.pll0Mode & 0x80000001u) == 0x80000001u &&
           camPll0Rates();
}

static bool enableCamPll2()
{
    // Rivian OLE cam_cc_pll2: L=0x32 -> 960MHz (front MCLK4 @ 24.0 MHz); requires RESET_N | BYPASSNL (0x6)
    const uint32_t p = kCamPll2;
    if ((rd(gCam.camcc, p + 0x04u) & 1u) && (rd(gCam.camcc, p + 0x00u) & 0x80000001u) == 0x80000001u) {
        gCam.pll2Mode = rd(gCam.camcc, p);
        return gCam.pll2Mode != UINT32_MAX && (rd(gCam.camcc, p + 0x10) & 0xffffu) == 0x32u;
    }
    if (rd(gCam.camcc, p) & 1u) return false;
    upd(gCam.camcc, p + 0x00u, 7u, 0u);     // OUTCTRL=0, BYPASSNL=0, RESET_N=0
    wr(gCam.camcc, p + 0x04u, 0u);          // STANDBY
    wr(gCam.camcc, p + 0x1cu, 0x10000030u); // CONFIG_CTL
    wr(gCam.camcc, p + 0x20u, 0x80890263u); // CONFIG_CTL_U
    wr(gCam.camcc, p + 0x24u, 0x00000217u); // CONFIG_CTL_U1
    wr(gCam.camcc, p + 0x10u, 0x32u);       // L_VAL = 0x32 (50 * 19.2 = 960 MHz)
    wr(gCam.camcc, p + 0x14u, 0x00000001u); // USER_CTL
    wr(gCam.camcc, p + 0x18u, 0x00000000u); // USER_CTL_U
    upd(gCam.camcc, p + 0x00u, 6u, 6u);     // RESET_N=1 | BYPASSNL=1
    IODelay(5);
    wr(gCam.camcc, p + 0x04u, 1u);          // RUN
    for (unsigned i = 0; i < 4000; ++i) {
        if (rd(gCam.camcc, p + 0x00u) & 0x80000000u) break;
        IODelay(2);
    }
    if (!(rd(gCam.camcc, p) & 0x80000000u)) return false;
    upd(gCam.camcc, p + 0x14u, 3u, 3u);     // OUT_MAIN | OUT_EVEN
    upd(gCam.camcc, p + 0x00u, 1u, 1u);     // OUTCTRL=1
    gCam.pll2Mode = rd(gCam.camcc, p);
    return gCam.pll2Mode != UINT32_MAX && (gCam.pll2Mode & 0x80000001u) == 0x80000001u &&
           (rd(gCam.camcc, p + 0x10) & 0xffffu) == 0x32u;
}

static bool mapCameraGpios()
{
    static const uint32_t kPins[12] = {115, 116, 117, 118, 102, 3, 110, 111, 104, 7, 97, 99};
    for (unsigned i = 0; i < 12; ++i) {
        if (!mapWindow(gCam.gpio[i], kTlmmBase + uint64_t(kPins[i]) * 0x1000ULL, 0x1000u))
            return false;
    }
    return true;
}

static bool setPinMux(unsigned idx, uint32_t func, uint32_t pull, uint32_t drv, bool oe)
{
    // NX789J permits APPS eGPIO ownership only for the two saved reset pins.
    // Every other eGPIO-backed clock or bus pin remains fail-closed.
    const uint32_t before = rd(gCam.gpio[idx], 0);
    const bool egpio = before & (1u << 11);
    const bool apps = before & (1u << 12);
    // Only acquireReset may change eGPIO ownership. A lost claim cannot
    // be reacquired as a side effect of mux programming.
    if (before == UINT32_MAX || (egpio && !apps)) return false;
    const uint32_t i2c = idx < 4 ? (1u << 13) : 0u;
    const uint32_t mask = 0x3ffu | i2c;
    const uint32_t v = pull | (func << 2) | (drv << 6) | (oe ? (1u << 9) : 0u) | i2c;
    upd(gCam.gpio[idx], 0, mask, v);
    return (rd(gCam.gpio[idx], 0) & mask) == v;
}

static bool setGpioOut(unsigned idx, bool high)
{
    const bool reset = idx == nx769j::CameraOwner::kRearResetPin ||
                       idx == nx769j::CameraOwner::kFrontResetPin;
    auto readPin = [&](uint32_t off) { return uint32_t(rd(gCam.gpio[idx], off)); };
    auto writePin = [&](uint32_t off, uint32_t value) {
        wr(gCam.gpio[idx], off, value);
        return uint32_t(rd(gCam.gpio[idx], off)) == value;
    };
    if (reset && !gCam.owner.acquireReset(idx, readPin, writePin)) return false;
    const uint32_t before = rd(gCam.gpio[idx], 0);
    if (before == UINT32_MAX || ((before & (1u << 11)) && !(before & (1u << 12))))
        return false;
    upd(gCam.gpio[idx], 4, 2, high ? 2u : 0u);
    return setPinMux(idx, 0, 0, 0, true) && (rd(gCam.gpio[idx], 4) & 2u) == (high ? 2u : 0u);
}

static const Window &cciWindow(const CamSensor &sensor)
{
    return sensor.cci == 1u ? gCam.cci1 : gCam.cci0;
}

static bool cciIdle(const Window &cci, unsigned master)
{
    return !rd(cci, kCciQ0CurCnt + master * 0x200u) &&
           !rd(cci, kCciQ0CurCnt + master * 0x200u + 0x100u) &&
           !rd(cci, kCciM0ReadBufLvl + master * 0x100u);
}

static void cciAck(const Window &cci, uint32_t bits)
{
    if (!bits) return;
    wr(cci, kCciIrqClear0, bits);
    wr(cci, kCciIrqGlobalClr, 1u);
}

static bool cciWaitAck(const Window &cci, unsigned bit)
{
    for (unsigned i = 0; i < 2000; ++i) {
        const uint32_t irq = rd(cci, kCciIrqStatus0);
        if (irq == UINT32_MAX) return false;
        if (irq & bit) {
            cciAck(cci, bit);
            return !(rd(cci, kCciIrqStatus0) & bit);
        }
        IODelay(10);
    }
    return false;
}

// Both NX769J CCI controllers use the 37.5 MHz fast-mode timing row.
// Restore the selected master after recovery resets as well as initial
// reset. Do not issue a sensor command if any timing write was lost.
static bool cciConfigureTiming(const CamSensor &sensor)
{
    const auto &cci = cciWindow(sensor);
    const unsigned off = sensor.master * 0x100u;
    constexpr uint32_t timing[][2] = {
        {kCciM0SclCtl, (38u << 16) | 56u}, {kCciM0SdaCtl0, (40u << 16) | 40u},
        {kCciM0SdaCtl1, (22u << 16) | 35u}, {kCciM0SdaCtl2, 62u},
        {kCciM0MiscCtl, (6u << 4) | 3u}
    };
    for (const auto &pair : timing) wr(cci, pair[0] + off, pair[1]);
    for (const auto &pair : timing)
        if (rd(cci, pair[0] + off) != pair[1]) return false;
    return true;
}

static bool cciResetOne(const CamSensor &sensor, bool recover)
{
    const auto &cci = cciWindow(sensor);
    const unsigned master = sensor.master;
    constexpr unsigned reset = 1u << 24;
    const unsigned halt = 1u << (25 + master);
    const unsigned mask = master ? 0x60ef7000u : 0x18000ef7u;
    if (recover) {
        if (rd(cci, kCciIrqStatus0) & (halt | reset)) return false;
        wr(cci, kCciHaltReq, 1u << master);
        if (!cciWaitAck(cci, halt)) return false;
    } else {
        if (!cciIdle(cci, master) || rd(cci, kCciIrqStatus0) || rd(cci, kCciIrqStatus1)) return false;
        // Short ID reads fit in a single word. Do not request threshold interrupts.
        if (rd(cci, kCciIrqMask1) & (master ? 0x100000u : 0x10000u)) return false;
        upd(cci, kCciIrqMask0, mask | halt | reset, mask | halt | reset);
        if ((rd(cci, kCciIrqMask0) & (mask | halt | reset)) != (mask | halt | reset)) return false;
    }
    if (rd(cci, kCciIrqStatus0) & reset) return false;
    wr(cci, kCciResetCmd, master ? 0x3f001u : 0x3f1u);
    return cciWaitAck(cci, reset) && cciIdle(cci, master) && cciConfigureTiming(sensor);
}

static int cciExecute(const CamSensor &sensor, unsigned queue, unsigned words, uint32_t *outIrq)
{
    const auto &cci = cciWindow(sensor);
    const unsigned master = sensor.master;
    const unsigned qoff = master * 0x200u + queue * 0x100u;
    const unsigned done = (queue ? 1u : 0x10u) << (master * 12u);
    const unsigned errors = master ? 0x60ee6000u : 0x18000ee6u;
    if (rd(cci, kCciQ0CurCnt + qoff) != words || rd(cci, kCciIrqStatus0)) {
        gCam.fault = true;
        return -EBUSY;
    }
    wr(cci, kCciQ0ExecCnt + qoff, words);
    wr(cci, kCciQueueStart, 1u << (master * 2u + queue));
    uint32_t irq = 0;
    for (unsigned i = 0; i < 5000; ++i) {
        irq = rd(cci, kCciIrqStatus0);
        if (irq & (done | errors)) break;
        IODelay(10);
    }
    if (outIrq) *outIrq = irq;
    if (irq == UINT32_MAX) { gCam.fault = true; return -EIO; }
    cciAck(cci, irq & (done | errors));
    if ((irq & errors) || !(irq & done)) {
        if (!cciResetOne(sensor, true)) gCam.fault = true;
        return irq & errors ? -EIO : -ETIMEDOUT;
    }
    return 0;
}

static int32_t cciRead16(const CamSensor &sensor, uint16_t regAddr, uint8_t *outBuf, uint32_t nbytes, uint32_t *outIrq)
{
    if (sensor.master > 1 || !outBuf || nbytes == 0 || nbytes > 3) return -EINVAL;
    const Window &cci = cciWindow(sensor);
    const unsigned master = sensor.master;
    const uint32_t q = 1u;
    const uint32_t qoff = master * 0x200u + q * 0x100u;
    if (gCam.fault || !cciIdle(cci, master) || rd(cci, kCciIrqStatus0) ||
        rd(cci, kCciIrqStatus1)) return -EBUSY;
    wr(cci, kCciQ0LoadData + qoff, kCciCmdLock);
    wr(cci, kCciQ0LoadData + qoff, kCciCmdSetParam | (uint32_t(sensor.sid7) << 4) | (3u << 16));
    const uint32_t addrCmd = (kCciCmdWriteDisableP | (2u << 4)) |
                             (uint32_t((regAddr >> 8) & 0xffu) << 8) |
                             (uint32_t(regAddr & 0xffu) << 16);
    wr(cci, kCciQ0LoadData + qoff, addrCmd);
    wr(cci, kCciQ0LoadData + qoff, kCciCmdRead | (nbytes << 4));
    wr(cci, kCciQ0LoadData + qoff, kCciCmdUnlock);
    const int rc = cciExecute(sensor, q, 5, outIrq);
    if (rc) return rc;
    const uint32_t lvl = rd(cci, kCciM0ReadBufLvl + master * 0x100u);
    if (lvl != 1) { gCam.fault = true; return -ENODATA; }
    const uint32_t word = rd(cci, kCciM0ReadData + master * 0x100u);
    for (uint32_t i = 0; i < nbytes; ++i)
        outBuf[i] = uint8_t((word >> ((i + 1u) * 8u)) & 0xffu);
    return 0;
}

static int32_t cciWrite16(const CamSensor &sensor, const CamRegWrite &entry)
{
    uint32_t payload[2] = {};
    const unsigned words = nx769j::packWrite(entry, payload);
    if (!words || sensor.master > 1) return -EINVAL;
    const Window &cci = cciWindow(sensor);
    const unsigned master = sensor.master;
    const uint32_t q = 0u;
    const uint32_t qoff = master * 0x200u + q * 0x100u;
    if (gCam.fault || !cciIdle(cci, master) || rd(cci, kCciIrqStatus0) ||
        rd(cci, kCciIrqStatus1)) return -EBUSY;
    wr(cci, kCciQ0LoadData + qoff, kCciCmdLock);
    wr(cci, kCciQ0LoadData + qoff, kCciCmdSetParam | (uint32_t(sensor.sid7) << 4) | (3u << 16));
    for (unsigned i = 0; i < words; ++i)
        wr(cci, kCciQ0LoadData + qoff, payload[i]);
    wr(cci, kCciQ0LoadData + qoff, kCciCmdReport | (1u << 8) | (1u << 9));
    wr(cci, kCciQ0LoadData + qoff, kCciCmdUnlock);
    const int rc = cciExecute(sensor, q, 4 + words, nullptr);
    if (rc) return rc;
    if (entry.delayUs) IODelay(entry.delayUs);
    if (entry.addr == 0x0103u && entry.val == 1u && entry.dataBytes == 1u)
        IOSleep(6); // OV16A1Q reset settle
    return 0;
}

static void recordProbe(bool rear, const nx769j::Probe &p)
{
    if (rear) {
        gCam.rearRc = p.rc;
        gCam.rearIrq = p.irq;
        gCam.rearId = p.id;
        gCam.rearPresent = p.rc == 0;
    } else {
        gCam.frontSid = kFrontSensor.sid7;
        gCam.frontRc = p.rc;
        gCam.frontIrq = p.irq;
        gCam.frontId = p.id;
        gCam.frontPresent = p.rc == 0;
    }
}

static int startSensor(bool rear)
{
    nx769j::Probe p = {};
    const int rc = nx769j::start(rear, p, cciRead16, cciWrite16);
    if (rear) { gCam.rearId = p.id; gCam.rearRc = p.rc; gCam.rearIrq = p.irq; }
    else { gCam.frontId = p.id; gCam.frontRc = p.rc; gCam.frontIrq = p.irq; }
    gCam.err = rc;
    return rc;
}

static bool inspectColdCamera()
{
    if (!mapWindow(gCam.gcc, kGccBase, 0x30000u) || !mapCameraGpios()) return false;
    // Read the always-on controls before touching a powered camera island.
    // A missing IFE route does not prevent CCI identification.
    (void)inspectIfeRoutes();
    gCam.owner.cold([](unsigned i) {
        constexpr unsigned offsets[] = {kGccCamAhb, kGccCamXo, kGccCamQmipN,
                                        kGccCamQmipR, kGccCamHfAxi, kGccCamSfAxi};
        return rd(gCam.gcc, offsets[i]);
    }, [](unsigned i, unsigned at) { return rd(gCam.gpio[i], at); });
    return true;
}

static bool cciQuiescent()
{
    const Window *controllers[] = {&gCam.cci0, &gCam.cci1};
    for (const Window *cci : controllers) {
        if (!cciIdle(*cci, 0) || !cciIdle(*cci, 1) ||
            rd(*cci, kCciIrqStatus0) || rd(*cci, kCciIrqStatus1)) return false;
    }
    return !((rd(gCam.cpas, 0x01e0u) | rd(gCam.cpas, 0x01e4u)) & 0x101u);
}

static bool captureQuiescent()
{
    return gCam.csidLite0Ver && gCam.csidLite0Ver != UINT32_MAX &&
           gCam.vfeLite0Ver && gCam.vfeLite0Ver != UINT32_MAX &&
           !rd(gCam.ifeLite0, 0x0200u) && !rd(gCam.ifeLite0, 0x0500u) &&
           !(rd(gCam.ifeLite0, 0x1400u) & 1u);
}

static bool ensureSubsysReady(bool capture = true)
{
    if (!loadCmdDb()) { gCam.err = -1; return false; }

    if (gCam.fault || gCam.held) { gCam.err = -2; return false; }
    gCam.owner.supplies(nx769j_spmi_window);
    if (!gCam.clocksInit && !inspectColdCamera()) { gCam.err = -3; return false; }
    if (!preflightDrv2()) { gCam.err = -2; return false; }
    if (!capture) gCam.stage = 2;
    if (!authorizeCameraResets(capture) || !cameraOwned(capture)) { gCam.err = -13; return false; }

    // 2. Map MMIO windows once
    if (!gCam.subsysMapped) {
        if (!mapWindow(gCam.camcc, kCamCcBase, kCamCcSize) ||
            !mapWindow(gCam.cpas, kCamCpasBase, 0x1000u) ||
            !mapWindow(gCam.cci0, kCamCci0Base, 0x1000u) ||
            !mapWindow(gCam.cci1, kCamCci1Base, 0x1000u) ||
            !mapWindow(gCam.csiphy1, kCsiphy1Base, 0x2000u) ||
            !mapWindow(gCam.csiphy4, kCsiphy4Base, 0x2000u) ||
            !mapWindow(gCam.ifeLite0, kIfeLite0Base, 0x2800u)) {
            gCam.err = -3;
            return false;
        }
        gCam.subsysMapped = true;
    }

    if (!gCam.clocksInit) {
        // 3. GCC camera clocks: clear HWCG HW_CTL (BIT(1)) and force SW enable (BIT(0)) on hf/sf AXI & QMIP
        if (!inspectColdCamera() || !authorizeCameraResets(capture) || !cameraOwned(capture)) {
            gCam.err = -13;
            return false;
        }
        if (!cbcrEnable(gCam.gcc, kGccCamAhb, true) || !cbcrEnable(gCam.gcc, kGccCamXo, true)) {
            gCam.err = -8;
            return false;
        }
        upd(gCam.gcc, kGccCamQmipN, 3u, 1u);
        upd(gCam.gcc, kGccCamQmipR, 3u, 1u);
        upd(gCam.gcc, kGccCamHfAxi, 3u, 1u);
        upd(gCam.gcc, kGccCamSfAxi, 3u, 1u);
        IODelay(100);
        gCam.gccHfAxi = rd(gCam.gcc, kGccCamHfAxi);
        gCam.gccSfAxi = rd(gCam.gcc, kGccCamSfAxi);
        const unsigned gccBranches[] = {kGccCamQmipN, kGccCamQmipR, kGccCamHfAxi, kGccCamSfAxi};
        for (unsigned at : gccBranches)
            if ((rd(gCam.gcc, at) & 0x80000003u) != 1) { gCam.err = -8; return false; }

        // A running clock on any of the three CCI controllers, eight MCLKs
        // or eight PHYs can belong to a different client of the shared PLLs.
        const unsigned cold[] = {kCamCci0Cbcr, kCamCci1Cbcr, 0x1321c,
            0x15018, 0x15034, kCamMclk2Cbcr, 0x1506c, kCamMclk4Cbcr, 0x150a4, 0x150c0, 0x150dc,
            0x150fc, 0x15120, kCamCsiphy2Cbcr, kCamCsiphy3Cbcr, 0x15180, 0x151a0, 0x151c0, 0x151e0,
            kCamIfeLiteCbcr, kCamIfeLiteCsidCb, kCamCsidCbcr, kCamIcpCbcr};
        for (unsigned at : cold)
            if ((rd(gCam.camcc, at) & 0x80000001u) != 0x80000000u) { gCam.err = -11; return false; }

        // 4. CAM_CC GDSC clock + XO + titan_top GDSC
        upd(gCam.camcc, kCamGdscClkCbcr, 1u, 1u);
        if (!rcgSet(kCamXoRcg, 0, 1)) { gCam.err = -7; return false; }
        upd(gCam.camcc, kCamTitanShiftCb, 1u, 1u);
        upd(gCam.camcc, kCamDrvXoCb, 1u, 1u);
        upd(gCam.camcc, kCamDrvAhbCb, 1u, 1u);
        if (!cbcrEnable(gCam.camcc, kCamQdssDebugXoCb, true)) { gCam.err = -8; return false; }
        upd(gCam.camcc, kCamTitanTopGdscr, 1u | (1u << 11), (1u << 11));
        bool gdscOk = false;
        for (unsigned i = 0; i < 2000; ++i) {
            gCam.gdscVal = rd(gCam.camcc, kCamTitanTopGdscr);
            if (gCam.gdscVal != UINT32_MAX && (gCam.gdscVal & 0x80000000u)) { gdscOk = true; break; }
            IODelay(10);
        }
        if (!gdscOk) { gCam.err = -5; return false; }

        // 5. PLL0 & PLL2
        if (!enableCamPll0()) { gCam.err = -6; return false; }
        if (!enableCamPll2()) { gCam.err = -12; return false; }

        // 37.5 MHz CCI, 19.2 MHz MCLK2 and 24 MHz MCLK4. Never retune a
        // running sensor clock or switch an AON-owned camera to APPS.
        if ((rd(gCam.camcc, kCamMclk2Cbcr) | rd(gCam.camcc, kCamMclk4Cbcr)) & 1u) {
            gCam.err = -11;
            return false;
        }
        if (!rcgSet(kCamSlowAhbRcg, 2, 14) || !rcgSet(kCamFastAhbRcg, 2, 3) ||
            !rcgSet(kCamCci0Rcg, 2, 31) || !rcgSet(kCamCci1Rcg, 2, 31) ||
            !rcgSet(kCamMclk2Rcg, 0, 1) || !rcgSet(kCamMclk4Rcg, 3, 19, 1, 4)) {
            gCam.err = -7;
            return false;
        }
        const uint32_t branches[] = {kCamCpasAhbCbcr, kCamCoreAhbCbcr, kCamCpasFastAhbCb,
                                     kCamCci0Cbcr, kCamCci1Cbcr};
        for (auto branch : branches)
            if (!cbcrEnable(gCam.camcc, branch, true)) { gCam.err = -8; return false; }
        gCam.aonSel0 = rd(gCam.cpas, 0x01e0u);
        gCam.aonSel1 = rd(gCam.cpas, 0x01e4u);
        if ((gCam.aonSel0 | gCam.aonSel1) & 0x101u) { gCam.err = -14; return false; }
        gCam.cpasVer = rd(gCam.cpas, 0);
        gCam.cciVer = rd(gCam.cci0, kCciHwVersion);
        if (!gCam.cpasVer || gCam.cpasVer == UINT32_MAX || !cciQuiescent() ||
            !gCam.cciVer || gCam.cciVer == UINT32_MAX ||
            rd(gCam.cci1, kCciHwVersion) != gCam.cciVer) { gCam.err = -9; return false; }
        // CCI0 M1 (GPIO115/116), CCI1 M0 (GPIO117/118).
        for (unsigned i = 0; i < 4; ++i)
            if (!setPinMux(i, 1, 3, 0, false)) { gCam.err = -14; return false; }
        if (!cciResetOne(kFrontSensor, false) || !cciResetOne(kRearSensor, false)) {
            gCam.err = -9;
            return false;
        }
        gCam.clocksInit = true;
    }
    if (capture && !gCam.captureClocks) {
        const unsigned branchesOff[] = {kCamNocAxiRtCbcr, kCamNocAxiNrtCbcr, kCamCsidCbcr,
            kCamIcpCbcr, kCamCsi2TimerCbcr, kCamCsi3TimerCbcr, kCamCsiphy2Cbcr, kCamCsiphy3Cbcr,
            kCamIfeLiteCbcr, kCamIfeLiteCsidCb};
        for (unsigned at : branchesOff)
            if ((rd(gCam.camcc, at) & 0x80000001u) != 0x80000000u) { gCam.err = -11; return false; }
        if (!rcgSet(kCamNocAxiRtRcg, 2, 3) || !rcgSet(kCamCsidRcg, 1, 5) ||
            !rcgSet(kCamIcpRcg, 3, 1) || !rcgSet(kCamCphyRxRcg, 1, 5) ||
            !rcgSet(kCamCsi2TimerRcg, 1, 5) || !rcgSet(kCamCsi3TimerRcg, 1, 5) ||
            !rcgSet(kCamIfeLiteRcg, 1, 5) || !rcgSet(kCamIfeLiteCsidRcg, 1, 5)) {
            gCam.err = -7;
            return false;
        }
        const uint32_t branches[] = {kCamNocXoCbcr, kCamNocDcdXoCbcr, kCamNocAxiRtCbcr,
            kCamNocAxiNrtCbcr, kCamCsidCbcr, kCamIcpAhbCbcr, kCamIcpCbcr, kCamCsi2TimerCbcr,
            kCamCsiphy2Cbcr, kCamCsi3TimerCbcr, kCamCsiphy3Cbcr, kCamIfeLiteAhbCb,
            kCamCpasIfeLiteCb, kCamIfeLiteCsidCb, kCamIfeLiteCphyCb, kCamIfeLiteCbcr};
        for (auto branch : branches)
            if (!cbcrEnable(gCam.camcc, branch, true)) { gCam.err = -8; return false; }

        gCam.nocRcgCmd  = rd(gCam.camcc, kCamNocAxiRtRcg);
        gCam.nocRcgCfg  = rd(gCam.camcc, kCamNocAxiRtRcg + 4u);
        gCam.nocRtCbcr  = rd(gCam.camcc, kCamNocAxiRtCbcr);
        gCam.nocNrtCbcr = rd(gCam.camcc, kCamNocAxiNrtCbcr);
        gCam.icpCbcr    = rd(gCam.camcc, kCamIcpCbcr);

        // 6b. CPAS / CAMNOC Q-channel handshake (cam_cpastop_hw.c:1148 & cpastop_v880_100.h:1273-1340)
        // With cam_cc_icp_clk enabled, force Q-channel ON (0x5C=1) and wait for QACCEPTN (0x60 BIT(0)=1)
        gCam.qchBefore = rd(gCam.cpas, 0x0060u);
        wr(gCam.cpas, 0x005cu, 0x1u);
        gCam.qchCtrl = rd(gCam.cpas, 0x005cu);
        for (unsigned i = 0; i < 5000; ++i) {
            gCam.qchAfter = rd(gCam.cpas, 0x0060u);
            if (gCam.qchAfter & 0x1u) break;
            IODelay(10);
        }

        if (!(gCam.qchAfter & 1u) || gCam.qchAfter == UINT32_MAX) { gCam.err = -15; return false; }
        gCam.csidLite0Ver = rd(gCam.ifeLite0, 0x0000u);
        gCam.vfeLite0Ver  = rd(gCam.ifeLite0, 0x1000u);
        gCam.captureClocks = true;
    }
    if (capture && (!captureQuiescent() || !setupCamSmmu())) { gCam.err = -16; return false; }
    return true;
}

static bool restoreSensorReset(unsigned reset, bool capture)
{
    if (!gCam.owner.resetClaimed(reset)) return true;
    auto readPin = [&](uint32_t off) { return uint32_t(rd(gCam.gpio[reset], off)); };
    auto writePin = [&](uint32_t off, uint32_t value) {
        if (!cameraOwned(capture)) return false;
        wr(gCam.gpio[reset], off, value);
        return true; // releaseReset verifies the writable bits after each store.
    };
    // Keep reset asserted and retain the saved state when a rail is
    // still held, a TCS is quarantined or the external grant disappeared.
    if (gCam.held || nx769j_power::appsDrv2.owned(nx769j_power::Drv2::Camera) ||
        !cameraOwned(capture) || !gCam.owner.releaseReset(reset, readPin, writePin)) {
        gCam.fault = true;
        return false;
    }
    return true;
}

static bool powerSensor(bool rear, bool on, bool capture)
{
    if (on && !rear && (gCam.pll2Mode & 0x80000001u) != 0x80000001u)
        return false; // OV16A1Q needs 24 MHz. No oscillator fallback.
    // ldoi3 is a proxy supply shared with UFS, DSI, PCIe and USB. Leave it
    // under platform ownership. Only ldoi2 is local to the CSI PHY group.
    if (!cameraOwned(capture)) { gCam.fault = true; return false; }
    if (on && (gCam.fault || gCam.held)) return false;
    if (on && (!cciQuiescent() || (capture && !supplyMatches(3, true)))) {
        gCam.fault = true;
        return false;
    }
    const unsigned pin = rear ? 4u : 8u; // MCLK, reset, custom1, standby
    // The CCI and shared proxy observations can outlive an earlier grant.
    if (on && (!cameraOwned(capture) || !setGpioOut(pin + 1, false))) {
        gCam.fault = true;
        (void)restoreSensorReset(pin + 1, capture);
        return false;
    }
    if (capture && on) {
        if (!setVrmLdo(2, true)) {
            (void)restoreSensorReset(pin + 1, capture);
            return false;
        }
        IOSleep(1);
        if (!cameraOwned(true) || !supplyMatches(3, true) ||
            rd(gCam.csiphy1, 0x1014u) || rd(gCam.csiphy4, 0x1014u)) {
            gCam.fault = true;
            (void)setVrmLdo(2, false);
            (void)restoreSensorReset(pin + 1, capture);
            return false;
        }
    }
    bool ok = nx769j::power(rear, on, [&](const nx769j::PowerStep &step) {
        if (!cameraOwned(capture)) { gCam.fault = true; return false; }
        bool enabled = step.value != 0;
        bool done = true;
        switch (step.code) {
            case nx769j::Custom1: done = setGpioOut(pin + 2, enabled); break;
            case nx769j::Standby: done = setGpioOut(pin + 3, enabled); break;
            case nx769j::Reset: done = setGpioOut(pin + 1, enabled); break;
            case nx769j::Digital:
                done = rear && setVrmLdo(1, enabled);
                break;
            case nx769j::Io:
                done = setVrmLdo(0, enabled);
                break;
            case nx769j::Mclk:
                done = (!enabled || setPinMux(pin, 1, 0, 0, false)) &&
                       cbcrEnable(gCam.camcc, rear ? kCamMclk2Cbcr : kCamMclk4Cbcr, enabled);
                if (!enabled && done) done = setPinMux(pin, 1, 1, 0, false);
                break;
        }
        if (!done) gCam.fault = true;
        if (step.delayMs) IOSleep(step.delayMs);
        return done;
    });
    if (capture && (!on || !ok) && !setVrmLdo(2, false)) ok = false;
    if ((!on || !ok) && gCam.held) gCam.fault = true;
    if ((!on || !ok) && !restoreSensorReset(pin + 1, capture)) ok = false;
    return ok && !gCam.fault;
}

static void csiphyStart3LaneCphy(const Window &phy, uint8_t settleCnt)
{
    // cam_csiphy_2_2_0_hwreg.h C-PHY v2.2.0, three trios.
    wr(phy, 0x1000u, 0x01u);
    IODelay(5);
    wr(phy, 0x1014u, 0x2au); // CPHY_LANE_0/1/2
    wr(phy, 0x1084u, 0x00u);
    wr(phy, 0x108cu, 0x00u);
    IODelay(2);
    wr(phy, 0x101cu, 0x7au);
    wr(phy, 0x1018u, 0x01u);

    static const CsiphyReg kCsiphy3phV220[] = {
        {0x02f4, 0x00, 0, kCsiphyDefault}, {0x02f8, 0x00, 0, kCsiphyDefault},
        {0x020c, 0x1f, 0, kCsiphySettleLo}, {0x0208, 0x02, 0, kCsiphySettleHi},
        {0x0210, 0x00, 0, kCsiphyDefault}, {0x0214, 0x6b, 0, kCsiphyDefault},
        {0x060c, 0x1f, 0, kCsiphySettleLo}, {0x0608, 0x02, 0, kCsiphySettleHi},
        {0x0610, 0x00, 0, kCsiphyDefault}, {0x0614, 0x6b, 0, kCsiphyDefault},
        {0x0a0c, 0x1f, 0, kCsiphySettleLo}, {0x0a08, 0x02, 0, kCsiphySettleHi},
        {0x0a10, 0x00, 0, kCsiphyDefault}, {0x0a14, 0x6b, 0, kCsiphyDefault},
    };
    for (const auto &r : kCsiphy3phV220) {
        uint32_t v = r.data;
        if (r.type == kCsiphySettleLo) v = settleCnt & 0xffu;
        else if (r.type == kCsiphySettleHi) v = (settleCnt >> 8) & 0xffu;
        wr(phy, r.addr, v);
        if (r.delayUs) IODelay(r.delayUs);
    }
    wr(phy, 0x1000u, 0x0eu);
    IODelay(3048);
}

static void csiphyStart4LaneDphy(const Window &phy, uint8_t settleCnt)
{
    // Exact cam_csiphy_core.c CAM_START_DEV order (v2.2.0):
    // 1. reset_enter
    wr(phy, 0x1000u, 0x01u);
    IODelay(5);

    // 2. lane_enable: DPHY_LANE_0(b0) | DPHY_LANE_1(b2) | DPHY_LANE_2(b4) | DPHY_LANE_3(b6) | DPHY_CLK_LN(b7) = 0xD5
    wr(phy, 0x1014u, 0xd5u);

    // 3. csiphy_common_reg_2_2_0
    wr(phy, 0x1084u, 0x00u);
    wr(phy, 0x108cu, 0x00u);
    IODelay(2);
    wr(phy, 0x101cu, 0x7au);
    wr(phy, 0x1018u, 0x01u);

    // 4. csiphy_2ph_v2_2_0_reg (all clock + 4 data lanes)
    for (size_t i = 0; i < sizeof(kCsiphy2phV220) / sizeof(kCsiphy2phV220[0]); ++i) {
        const auto &r = kCsiphy2phV220[i];
        uint32_t v = r.data;
        if (r.type == kCsiphySettleLo) v = settleCnt;
        else if (r.type == kCsiphySkewCal) v = 0x00u;
        wr(phy, r.addr, v);
        if (r.delayUs) IODelay(r.delayUs);
    }

    // 5. release_from_reset_state (2PH D-PHY = 0x02) AFTER lane configuration!
    wr(phy, 0x1000u, 0x02u);
    IODelay(5);
}

static void csiphyStop(const Window &phy)
{
    wr(phy, 0x1014u, 0x00u);
    wr(phy, 0x1000u, 0x01u);
    IODelay(2);
    wr(phy, 0x1018u, 0x00u);
}

static int stopCapture(bool rear, bool streaming)
{
    const int rc = streaming ? nx769j::stop(rear, cciWrite16) : 0;
    if (streaming) IOSleep(2);
    wr(gCam.ifeLite0, 0x1400u, 0u);
    wr(gCam.ifeLite0, 0x0200u, 0u);
    wr(gCam.ifeLite0, 0x0500u, 0u);
    csiphyStop(rear ? gCam.csiphy1 : gCam.csiphy4);
    const bool off = powerSensor(rear, false, true);
    if (rc || !off) gCam.err = rc ? rc : -EIO;
    return rc ? rc : (off ? 0 : -EIO);
}

static bool waitCsidReset(const Window &ife)
{
    for (unsigned i = 0; i < 2000; ++i) {
        const uint32_t irq = rd(ife, 0x007cu);
        if (irq == UINT32_MAX) return false;
        if (irq & 1u) return true;
        IODelay(5);
    }
    return false;
}

static int32_t runCaptureTest(uint32_t sensorSel)
{
    // 1/2: front/rear line-based WM0. 3/4: front/rear frame-based WM0.
    const bool rear = (sensorSel == 2u || sensorSel == 4u);
    const bool frameBased = sensorSel >= 3u;
    CaptureStats st{};
    st.sensor = sensorSel;
    st.width  = rear ? NX769J_CAM_REAR_WIDTH : NX769J_CAM_FRONT_WIDTH;
    st.height = rear ? NX769J_CAM_REAR_HEIGHT : NX769J_CAM_FRONT_HEIGHT;
    st.stride = rear ? 2400u : 2880u; // ALIGNUP(width * 5 / 4, 16)

    IOLockLock(gCam.lock);

    if (gCam.streamActive || gCam.fault) { IOLockUnlock(gCam.lock); return -EBUSY; }
    if (!setupCamSmmu()) { st.rc = -EIO; gCam.lastCap = st; IOLockUnlock(gCam.lock); return st.rc; }
    if (!allocDmaBuffer()) { st.rc = -ENOMEM; gCam.lastCap = st; IOLockUnlock(gCam.lock); return st.rc; }
    if (!ensureSubsysReady()) { st.rc = -EIO; gCam.lastCap = st; IOLockUnlock(gCam.lock); return st.rc; }
    if (!powerSensor(rear, true, true)) { st.rc = -EIO; gCam.lastCap = st; IOLockUnlock(gCam.lock); return st.rc; }

    st.dmaPa = gCam.dmaPa[0];
    const uint32_t frameBytes = st.stride * st.height;
    const uint32_t clearBytes = gCam.dmaSlotSize;
    memset(gCam.dmaVa[0], 0x5Au, clearBytes);
    cacheInvalidate(gCam.dmaVa[0], clearBytes);

    // 1. Configure CSIPHY (CSIPHY3 front / CSIPHY2 rear)
    const Window &phy = rear ? gCam.csiphy1 : gCam.csiphy4;
    const uint32_t phyIdx = rear ? 2u : 3u;
    const uint8_t settle = rear ? 0x14u : 0x28u;
    if (rear) csiphyStart3LaneCphy(phy, settle);
    else csiphyStart4LaneDphy(phy, settle);

    // 2. Configure CSID-lite0 (0xaccb000): SW reset
    const Window &ife = gCam.ifeLite0;
    wr(ife, 0x0200u, 0u); // CSI2 RX cfg0 off
    wr(ife, 0x0204u, 0u); // CSI2 RX cfg1 off
    wr(ife, 0x000cu, (1u << 4) | 1u); // complete CSID, immediate
    wr(ife, 0x0010u, 2u);             // SW reset
    if (!waitCsidReset(ife)) {
        gCam.fault = true;
        (void)stopCapture(rear, false);
        gCam.err = -ETIMEDOUT;
        IOLockUnlock(gCam.lock);
        return -ETIMEDOUT;
    }
    wr(ife, 0x0084u, 0xffffffffu);
    wr(ife, 0x0094u, 0xffffffffu);
    wr(ife, 0x00a4u, 0xffffffffu);
    wr(ife, 0x00f4u, 0xffffffffu);
    wr(ife, 0x0014u, 1u); // global IRQ clear

    // Override VFE-lite0 clock gating so WM0 is never clock-gated
    wr(ife, 0x1014u, 0xffffffffu); // core_cgc_ovd_0
    wr(ife, 0x1018u, 0xffffffffu); // ahb_cgc_ovd
    wr(ife, 0x1208u, 0xffffffffu); // bus cgc_ovd
    wr(ife, 0x102cu, 0xffffffffu); // top irq0 clear
    wr(ife, 0x1030u, 0xffffffffu); // top irq1 clear
    wr(ife, 0x1038u, 1u);          // top global irq clear
    wr(ife, 0x1024u, 0xffffffffu); // top irq0 mask

    // 3. Configure CSID-lite0 RDI0 path (RAW10 DT=0x2B, VC=0, payload-only decode_fmt=0xF)
    const uint32_t rdi0Cfg0 = (0u << 22) | (0x2bu << 16) | (0xfu << 12) |
                              (1u << 6) | (2u << 8) | (1u << 31);
    wr(ife, 0x0500u, rdi0Cfg0);
    wr(ife, 0x0510u, (1u << 3)); // format_measure_en = 1
    wr(ife, 0x0514u, 0x9u);      // err_recovery_cfg0
    wr(ife, 0x0580u, 0x3u);      // format_measure_cfg0: pixel & line measure enable
    wr(ife, 0x0504u, 1u);        // rdi0_ctrl: RESUME_FRAME_BOUNDARY = 1

    // 4. Configure VFE-lite0 RDI0 Write Master 0 (+0x1400, 36-bit expanded memory >> 8)
    wr(ife, 0x1220u, 0xffffffffu);
    wr(ife, 0x1230u, 1u);
    wr(ife, 0x1218u, 0xffffffffu);
    wr(ife, 0x1260u, 0xffffffffu);
    wr(ife, 0x1404u, uint32_t(gCam.dmaPa[0] >> 8));    // image_addr (36-bit >> 8)
    wr(ife, 0x1470u, uint32_t(gCam.dmaPa[0] & 0xffu)); // addr_cfg (low 8 bits)
    wr(ife, 0x1408u, uint32_t(frameBytes >> 8));       // frame_incr (>> 8)
    if (frameBased) {
        wr(ife, 0x140cu, 0x0000ffffu);                 // frame-based: width=0xffff, height=0
        wr(ife, 0x1410u, 0u);
        wr(ife, 0x1414u, 0x0000ffffu);                 // frame-based: stride=0xffff
    } else {
        wr(ife, 0x140cu, (st.height << 16) | (st.stride / 16u)); // image_cfg_0: height | width_in_16B
        wr(ife, 0x1410u, 0u);                          // image_cfg_1: h_init = 0
        wr(ife, 0x1414u, st.stride);                   // image_cfg_2: stride bytes
    }
    wr(ife, 0x1418u, 0u);                              // packer_cfg: PLAIN_128 (0)
    wr(ife, 0x1460u, 0u);                              // disable mmu_prefetch in bypass
    wr(ife, 0x1488u, 11u << 8);                        // debug_status_cfg (constraint error monitor)
    wr(ife, 0x1400u, frameBased ? ((1u << 16) | 1u) : 1u); // cfg: frame-based or line-based WM enable

    // 5. Latch CSID-lite0 RUP/AUP + enable CSI2 RX
    wr(ife, 0x0080u, 0xffffffffu);
    wr(ife, 0x0090u, 0xffffffffu);
    wr(ife, 0x00a0u, 0xffffffffu);
    wr(ife, 0x00f0u, 0xffffffffu);
    wr(ife, 0x0018u, 0x00100010u); // RDI0 RUP + AUP

    const uint32_t rxCfg0 = rear
        ? (2u << 0) | (0x210u << 4) | ((phyIdx + 1u) << 20) | (1u << 24)
        : (3u << 0) | (0x3210u << 4) | ((phyIdx + 1u) << 20);
    wr(ife, 0x0200u, rxCfg0);
    wr(ife, 0x0204u, (1u << 6) | (1u << 0)); // MISR + ECC
    wr(ife, 0x0018u, 0x00100010u); // re-issue RUP + AUP after RX enable

    st.rc = startSensor(rear);
    if (st.rc) {
        st.writeFails = (rear ? gCam.rearRc : gCam.frontRc) == 0;
        (void)stopCapture(rear, false);
        gCam.lastCap = st;
        IOLockUnlock(gCam.lock);
        return st.rc;
    }

    // 7. Poll for frames up to 500 ms
    for (unsigned ms = 0; ms < 500 && st.bufDoneCnt < 6; ++ms) {
        const uint32_t rxIrq  = rd(ife, 0x009cu);
        const uint32_t rdiIrq = rd(ife, 0x00ecu);
        const uint32_t bdIrq  = rd(ife, 0x008cu);
        const uint32_t busIrq = rd(ife, 0x1228u);
        if (rxIrq)  { st.rxIrqSeen  |= rxIrq;  wr(ife, 0x00a4u, rxIrq); }
        if (rdiIrq) {
            st.rdiIrqSeen |= rdiIrq;
            if (rdiIrq & 0x10u) st.sofCnt++;
            if (rdiIrq & 0x08u) st.eofCnt++;
            wr(ife, 0x00f4u, rdiIrq);
        }
        if (bdIrq)  { st.bufDoneCnt++; wr(ife, 0x0094u, bdIrq); }
        if (busIrq) {
            st.busIrqSeen |= busIrq;
            if ((busIrq & 0x2u) && !bdIrq) st.bufDoneCnt++; // COMP_GRP_1 done (RDI0)
            wr(ife, 0x1220u, busIrq);
            wr(ife, 0x1230u, 1u);
        }
        if (rxIrq || rdiIrq || bdIrq) {
            wr(ife, 0x0014u, 1u);
            if (rdiIrq & 0x10u) {
                // Re-arm RDI0 address & RUP/AUP for next frame
                wr(ife, 0x1404u, uint32_t(gCam.dmaPa[0] >> 8));
                wr(ife, 0x0018u, 0x00100010u);
            }
        }
        IOSleep(1);
    }

    st.pktsRcvd      = rd(ife, 0x0240u);
    st.meas0         = rd(ife, 0x0588u);
    st.meas1         = rd(ife, 0x058cu);
    st.vfeAddrStatus = rd(ife, 0x1478u);
    st.vfeOverflow   = rd(ife, 0x1268u);
    st.vfeViolation  = rd(ife, 0x1264u);
    st.vfeDbg0       = rd(ife, 0x148cu);
    st.vfeDbg1       = rd(ife, 0x1490u);
    st.busDbg        = rd(ife, 0x12f4u);
    st.wmAddrRb      = rd(ife, 0x1404u);
    st.wmCfgRb       = rd(ife, 0x1400u);
    st.vfeTopIrq     = rd(ife, 0x101cu);
    st.smmuGfsr      = rd(gCam.smmu, 0x48u);
    st.smmuGfsynr1   = rd(gCam.smmu, 0x54u);
    // An inherited bypass route has no private context-bank faults.
    st.phySt0        = rd(phy, 0x00c0u);
    st.phySt1        = rd(phy, 0x00c4u);
    st.phySt2        = rd(phy, 0x1014u);
    st.phyClkRb      = (rd(gCam.camcc, rear ? kCamCsiphy2Cbcr : kCamCsiphy3Cbcr) & 0xffffu) |
                       ((rd(gCam.camcc, rear ? kCamCsi2TimerCbcr : kCamCsi3TimerCbcr) & 0xffffu) << 16);
    st.sensRb = rear ? gCam.rearId : gCam.frontId;
    if (stopCapture(rear, true)) ++st.writeFails;

    // 9. Inspect captured RAW10 DMA buffer
    cacheInvalidate(gCam.dmaVa[0], clearBytes);
    uint32_t changed = 0, pmin = 255, pmax = 0, csum = 0;
    uint64_t psum = 0;
    uint32_t samples = 0;
    const uint32_t scanH = st.height;
    const uint32_t scanW = st.width;
    for (uint32_t y = 0; y < scanH; y += 4) {
        const uint8_t *row = gCam.dmaVa[0] + size_t(y) * st.stride;
        for (uint32_t x = 0; x < (scanW * 5u) / 4u; x += 5) {
            const uint8_t b = row[x]; // MSBs of RAW10 pixel
            if (b != 0x5Au) ++changed;
            if (b < pmin) pmin = b;
            if (b > pmax) pmax = b;
            psum += b;
            csum = csum * 33u + b;
            ++samples;
        }
    }
    st.changedBytes = changed;
    st.pixMin = samples ? pmin : 0;
    st.pixMax = samples ? pmax : 0;
    st.pixAvg = samples ? uint32_t(psum / samples) : 0;
    st.checksum = csum;
    st.rc = (!st.writeFails && st.changedBytes > 1000 && (st.eofCnt > 0 || st.bufDoneCnt > 0)) ? 0 : -EIO;

    gCam.lastCap = st;
    IOLockUnlock(gCam.lock);
    return st.rc;
}

// sRGB-like gamma 2.2 LUT for natural 8-bit luma/chroma from linear RAW10 MSBs
static const uint8_t kGammaLut[256] = {
      0,  21,  28,  34,  39,  43,  46,  50,  53,  56,  59,  61,  64,  66,  68,  70,
     72,  74,  76,  78,  80,  82,  84,  85,  87,  89,  90,  92,  93,  95,  96,  98,
     99, 100, 102, 103, 104, 106, 107, 108, 109, 111, 112, 113, 114, 115, 116, 118,
    119, 120, 121, 122, 123, 124, 125, 126, 127, 128, 129, 130, 131, 132, 133, 134,
    135, 136, 137, 138, 139, 140, 141, 142, 143, 144, 145, 145, 146, 147, 148, 149,
    150, 151, 151, 152, 153, 154, 155, 156, 156, 157, 158, 159, 160, 160, 161, 162,
    163, 164, 164, 165, 166, 167, 167, 168, 169, 170, 170, 171, 172, 172, 173, 174,
    175, 175, 176, 177, 177, 178, 179, 179, 180, 181, 181, 182, 183, 183, 184, 185,
    185, 186, 187, 187, 188, 189, 189, 190, 191, 191, 192, 192, 193, 194, 194, 195,
    196, 196, 197, 197, 198, 199, 199, 200, 200, 201, 202, 202, 203, 203, 204, 205,
    205, 206, 206, 207, 207, 208, 209, 209, 210, 210, 211, 211, 212, 212, 213, 214,
    214, 215, 215, 216, 216, 217, 217, 218, 218, 219, 219, 220, 221, 221, 222, 222,
    223, 223, 224, 224, 225, 225, 226, 226, 227, 227, 228, 228, 229, 229, 230, 230,
    231, 231, 232, 232, 233, 233, 234, 234, 235, 235, 236, 236, 237, 237, 238, 238,
    239, 239, 240, 240, 241, 241, 242, 242, 243, 243, 244, 244, 245, 245, 245, 246,
    246, 247, 247, 248, 248, 249, 249, 250, 250, 251, 251, 252, 252, 253, 253, 255
};

static inline uint8_t clampU8(int32_t v)
{
    return v < 0 ? 0u : (v > 255 ? 255u : uint8_t(v));
}

static inline uint8_t raw10Msb(const uint8_t *row, uint32_t x)
{
    return row[(x >> 2) * 5u + (x & 3u)];
}

static void debayerRaw10ToYuy2(const uint8_t *raw, uint32_t srcW, uint32_t srcH, uint32_t stride,
                               bool mirrorX, uint8_t *dstYuy2)
{
    // Center-crop to 16:9 if source is 4:3 (e.g. front 2304x1728 -> crop 2304x1296)
    uint32_t cropH = (srcW * 9u) / 16u;
    if (cropH > srcH) cropH = srcH;
    cropH &= ~1u;
    const uint32_t yOff = ((srcH - cropH) / 2u) & ~1u;
    const uint32_t rGain = (gCam.awbRGain * gCam.ispGain) >> 8;
    const uint32_t gGain = gCam.ispGain;
    const uint32_t bGain = (gCam.awbBGain * gCam.ispGain) >> 8;

    uint64_t sumR = 0, sumG = 0, sumB = 0;
    uint32_t statN = 0;
    uint32_t yMin = 255u, yMax = 0u;

    for (uint32_t oy = 0; oy < kOpdCamOutHeight; ++oy) {
        const uint32_t sy = (yOff + (oy * cropH) / kOpdCamOutHeight) & ~1u;
        const uint8_t *row0 = raw + size_t(sy) * stride;
        const uint8_t *row1 = row0 + stride;
        uint8_t *out = dstYuy2 + size_t(oy) * kOpdCamOutWidth * 2u;
        const bool sampleRow = ((oy & 15u) == 0u);

        for (uint32_t ox = 0; ox < kOpdCamOutWidth; ox += 2u) {
            int32_t r2[2], g2[2], b2[2];
            for (uint32_t k = 0; k < 2u; ++k) {
                const uint32_t dx = mirrorX ? (kOpdCamOutWidth - 1u - (ox + k)) : (ox + k);
                const uint32_t sx = ((dx * srcW) / kOpdCamOutWidth) & ~1u;
                // BGGR Bayer 2x2 quad: (0,0)=B, (1,0)=Gb, (0,1)=Gr, (1,1)=R
                int32_t bVal = int32_t(raw10Msb(row0, sx)) - 16;
                int32_t gVal = (int32_t(raw10Msb(row0, sx + 1u)) + int32_t(raw10Msb(row1, sx)) - 32) >> 1;
                int32_t rVal = int32_t(raw10Msb(row1, sx + 1u)) - 16;
                if (bVal < 0) bVal = 0;
                if (gVal < 0) gVal = 0;
                if (rVal < 0) rVal = 0;

                if (sampleRow && k == 0 && ((ox & 31u) == 0u)) {
                    sumR += uint32_t(rVal);
                    sumG += uint32_t(gVal);
                    sumB += uint32_t(bVal);
                    ++statN;
                }

                r2[k] = kGammaLut[clampU8((rVal * int32_t(rGain)) >> 8)];
                g2[k] = kGammaLut[clampU8((gVal * int32_t(gGain)) >> 8)];
                b2[k] = kGammaLut[clampU8((bVal * int32_t(bGain)) >> 8)];
            }

            // BT.601 full-range RGB -> YUY2 (Y0 U Y1 V)
            const int32_t y0 = (77 * r2[0] + 150 * g2[0] + 29 * b2[0]) >> 8;
            const int32_t y1 = (77 * r2[1] + 150 * g2[1] + 29 * b2[1]) >> 8;
            const int32_t rm = (r2[0] + r2[1]) >> 1;
            const int32_t gm = (g2[0] + g2[1]) >> 1;
            const int32_t bm = (b2[0] + b2[1]) >> 1;
            const int32_t u  = ((-43 * rm - 85 * gm + 128 * bm) >> 8) + 128;
            const int32_t v  = ((128 * rm - 107 * gm - 21 * bm) >> 8) + 128;

            out[ox * 2u + 0u] = clampU8(y0);
            out[ox * 2u + 1u] = clampU8(u);
            out[ox * 2u + 2u] = clampU8(y1);
            out[ox * 2u + 3u] = clampU8(v);
            if (sampleRow && ((ox & 31u) == 0u)) {
                const uint32_t cy = clampU8(y0);
                if (cy < yMin) yMin = cy;
                if (cy > yMax) yMax = cy;
            }
        }
    }

    // Smooth Grey-World AWB + Auto-Exposure + Low-Light ISP Gain update
    if (statN > 32u) {
        const uint32_t mR = uint32_t(sumR / statN);
        const uint32_t mG = uint32_t(sumG / statN);
        const uint32_t mB = uint32_t(sumB / statN);
        gCam.streamMeanR = mR;
        gCam.streamMeanG = mG;
        gCam.streamMeanB = mB;
        gCam.streamYMin = yMin;
        gCam.streamYMax = yMax;
        if (mR > 2u && mG > 2u && mB > 2u) {
            uint32_t tgtR = (mG * 256u) / mR;
            uint32_t tgtB = (mG * 256u) / mB;
            if (tgtR < 192u) tgtR = 192u; else if (tgtR > 580u) tgtR = 580u;
            if (tgtB < 192u) tgtB = 192u; else if (tgtB > 620u) tgtB = 620u;
            gCam.awbRGain = (gCam.awbRGain * 3u + tgtR) >> 2;
            gCam.awbBGain = (gCam.awbBGain * 3u + tgtB) >> 2;
        }
        // Target post-ISP linear green ~50 (maps to ~138 mid-grey after gamma 2.2)
        const uint32_t effG = (mG * gCam.ispGain) >> 8;
        // Keep the module's exposure and analog gain. The reference sensor's
        // limits exceed the GN5 mode 4 frame length. Adjust software gain only.
        if (effG < 34u && gCam.ispGain < 768u)
            gCam.ispGain = (gCam.ispGain * 9u) / 8u + 8u;
        else if (effG > 72u && gCam.ispGain > 256u)
            gCam.ispGain = (gCam.ispGain * 7u) / 8u;
        if (gCam.ispGain < 256u) gCam.ispGain = 256u;
        if (gCam.ispGain > 768u) gCam.ispGain = 768u;
    }
}

static void streamCaptureLoop(void *, wait_result_t)
{
    uint32_t writeSlot = 0;
    const Window &ife = gCam.ifeLite0;

    while (!__atomic_load_n(&gCam.streamStopReq, __ATOMIC_ACQUIRE)) {
        const uint32_t rxIrq  = rd(ife, 0x009cu);
        const uint32_t rdiIrq = rd(ife, 0x00ecu);
        const uint32_t bdIrq  = rd(ife, 0x008cu);
        const uint32_t busIrq = rd(ife, 0x1228u);

        if (rxIrq == UINT32_MAX || rdiIrq == UINT32_MAX ||
            bdIrq == UINT32_MAX || busIrq == UINT32_MAX) break;
        if (rxIrq)  wr(ife, 0x00a4u, rxIrq);
        if (rdiIrq) wr(ife, 0x00f4u, rdiIrq);
        if (bdIrq)  wr(ife, 0x0094u, bdIrq);
        if (busIrq) {
            wr(ife, 0x1220u, busIrq);
            wr(ife, 0x1230u, 1u);
        }
        if (rxIrq || rdiIrq || bdIrq)
            wr(ife, 0x0014u, 1u);

        if (nx769j::rdi0Done(busIrq)) {
            // Frame completed into writeSlot -> publish as readySlot and flip to other slot
            __atomic_store_n(&gCam.streamReadySlot, writeSlot, __ATOMIC_RELEASE);
            __atomic_add_fetch(&gCam.streamSeq, 1u, __ATOMIC_RELEASE);
            __atomic_add_fetch(&gCam.streamFramesOk, 1u, __ATOMIC_RELAXED);
            writeSlot ^= 1u;
            const uint64_t nextPa = gCam.dmaPa[writeSlot];
            wr(ife, 0x1404u, uint32_t(nextPa >> 8));
            wr(ife, 0x1470u, uint32_t(nextPa & 0xffu));
            wr(ife, 0x0018u, 0x00100010u);

        } else if (rdiIrq & 0x10u) {
            // SOF without prior EOF: re-arm RUP/AUP for current slot
            const uint64_t curPa = gCam.dmaPa[writeSlot];
            wr(ife, 0x1404u, uint32_t(curPa >> 8));
            wr(ife, 0x1470u, uint32_t(curPa & 0xffu));
            wr(ife, 0x0018u, 0x00100010u);
        }
        IOSleep(2);
    }

    __atomic_store_n(&gCam.streamThreadExited, true, __ATOMIC_RELEASE);
    thread_terminate(current_thread());
}

static bool bringUpSubsysForProbe()
{
    IOLockLock(gCam.lock);
    gCam.stage = 1;
    if (!ensureSubsysReady(false)) { IOLockUnlock(gCam.lock); return false; }

    gCam.stage = 11;
    if (powerSensor(false, true, false)) {
        gCam.gpio7Diag = (rd(gCam.gpio[9], 0) & 0xffffu) | ((rd(gCam.gpio[9], 4) & 0xfu) << 16) |
                         ((rd(gCam.gpio[8], 0) & 0xfffu) << 20);
        recordProbe(false, nx769j::probe(kFrontSensor, cciRead16));
        if (!powerSensor(false, false, false)) { gCam.err = -10; IOLockUnlock(gCam.lock); return false; }
    } else recordProbe(false, {0, 0, -EIO});

    if (gCam.fault || gCam.held) { gCam.err = -10; IOLockUnlock(gCam.lock); return false; }
    gCam.stage = 12;
    if (powerSensor(true, true, false)) {
        recordProbe(true, nx769j::probe(kRearSensor, cciRead16));
        if (!powerSensor(true, false, false)) { gCam.err = -10; IOLockUnlock(gCam.lock); return false; }
    } else recordProbe(true, {0, 0, -EIO});

    if (gCam.fault || gCam.held) { gCam.err = -10; IOLockUnlock(gCam.lock); return false; }
    gCam.stage = 13;
    IOLockUnlock(gCam.lock);
    return true;
}

static void cameraWorker(void *, wait_result_t)
{
    IOSleep(5000);
    const bool ok = bringUpSubsysForProbe();
    const bool capture = ok && (gCam.frontPresent || gCam.rearPresent) &&
                         setupCamSmmu() && ensureSubsysReady();
    const auto &o = gCam.owner;
    printf("NX769J camera: grant=%u gccBusy=0x%x pinsBusy=0x%x supplies=0x%x mv=%u,%u,%u,%u ife=0x%x\n",
           unsigned(gCam.grant.owned != nullptr), o.gccBusy, o.pinsBusy, o.supplyMask,
           o.mv[0], o.mv[1], o.mv[2], o.mv[3], gCam.smmuStatus);
    printf("NX769J camera: probe stage=%u err=%d drv=0x%x rpmh=0x%x front=%u rear=%u capture=%u\n",
           gCam.stage, gCam.err, gCam.drvId, gCam.rpmhMask, unsigned(gCam.frontPresent),
           unsigned(gCam.rearPresent), unsigned(capture));
    __atomic_store_n(&gStarted, ok ? 2u : 4u, __ATOMIC_RELEASE);
    if (capture) opd2404_uvc_start();
    thread_terminate(current_thread());
}

} // namespace

bool nx769j_camera_grant(const nx769j::CameraGrant &grant)
{
    uint32_t expected = 0;
    if (!grant.owned ||
        !__atomic_compare_exchange_n(&gStarted, &expected, 3u, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
        return false;
    const bool available = !gCam.grant.owned;
    if (available) gCam.grant = grant;
    __atomic_store_n(&gStarted, 0u, __ATOMIC_RELEASE);
    return available;
}

extern "C" {
void (*nx769j_camera_late)(void) = opd2404_camera_start;
}

extern "C" void opd2404_camera_start(void)
{
    uint32_t expected = 0;
    if (!__atomic_compare_exchange_n(&gStarted, &expected, 1u, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
        return;
    if (!gCam.lock) gCam.lock = IOLockAlloc();
    if (!gCam.lock) { __atomic_store_n(&gStarted, 0u, __ATOMIC_RELEASE); return; }
    thread_t thr = nullptr;
    if (kernel_thread_start(cameraWorker, nullptr, &thr) == KERN_SUCCESS)
        thread_deallocate(thr);
    else __atomic_store_n(&gStarted, 0u, __ATOMIC_RELEASE);
}

extern "C" bool opd2404_camera_is_present(uint32_t camIdx)
{
    if (__atomic_load_n(&gStarted, __ATOMIC_ACQUIRE) != 2) return false;
    if (camIdx == kOpdCamRear)  return gCam.rearPresent;
    if (camIdx == kOpdCamFront) return gCam.frontPresent;
    return false;
}

extern "C" int opd2404_camera_stream_open(uint32_t camIdx)
{
    if (camIdx >= kOpdCamCount) return EINVAL;
    if (!opd2404_camera_is_present(camIdx)) return ENODEV;
    IOLockLock(gCam.lock);
    if (gCam.streamActive) {
        IOLockUnlock(gCam.lock);
        return EBUSY;
    }

    if (gCam.fault || !setupCamSmmu() || !allocDmaBuffer() || !ensureSubsysReady()) {
        IOLockUnlock(gCam.lock);
        return EIO;
    }
    const bool rear = (camIdx == kOpdCamRear);
    if (!powerSensor(rear, true, true)) {
        IOLockUnlock(gCam.lock);
        return EIO;
    }

    gCam.streamCamIdx = camIdx;
    gCam.streamW      = rear ? NX769J_CAM_REAR_WIDTH : NX769J_CAM_FRONT_WIDTH;
    gCam.streamH      = rear ? NX769J_CAM_REAR_HEIGHT : NX769J_CAM_FRONT_HEIGHT;
    gCam.streamStride = rear ? 2400u : 2880u;
    gCam.streamFrameBytes = gCam.streamStride * gCam.streamH;
    gCam.streamReadySlot = 0;
    gCam.streamSeq = 0;
    gCam.ispGain = 256u;
    gCam.awbRGain = 320u;
    gCam.awbBGain = 360u;

    for (unsigned s = 0; s < 2; ++s) {
        memset(gCam.dmaVa[s], 0x10, gCam.streamFrameBytes);
        cacheInvalidate(gCam.dmaVa[s], gCam.streamFrameBytes);
    }

    const Window &phy = rear ? gCam.csiphy1 : gCam.csiphy4;
    const uint32_t phyIdx = rear ? 2u : 3u;
    const uint8_t settle = rear ? 0x14u : 0x28u;
    if (rear) csiphyStart3LaneCphy(phy, settle);
    else csiphyStart4LaneDphy(phy, settle);

    const Window &ife = gCam.ifeLite0;
    wr(ife, 0x0200u, 0u);
    wr(ife, 0x0204u, 0u);
    wr(ife, 0x000cu, (1u << 4) | 1u);
    wr(ife, 0x0010u, 2u);
    if (!waitCsidReset(ife)) {
        gCam.fault = true;
        (void)stopCapture(rear, false);
        gCam.err = -ETIMEDOUT;
        IOLockUnlock(gCam.lock);
        return ETIMEDOUT;
    }
    wr(ife, 0x0084u, 0xffffffffu);
    wr(ife, 0x0094u, 0xffffffffu);
    wr(ife, 0x00a4u, 0xffffffffu);
    wr(ife, 0x00f4u, 0xffffffffu);
    wr(ife, 0x0014u, 1u);

    const uint32_t rdi0Cfg0 = (0u << 22) | (0x2bu << 16) | (0xfu << 12) |
                              (1u << 6) | (2u << 8) | (1u << 31);
    wr(ife, 0x0500u, rdi0Cfg0);
    wr(ife, 0x0510u, (1u << 3));
    wr(ife, 0x0514u, 0x9u);
    wr(ife, 0x0580u, 0x3u);
    wr(ife, 0x0504u, 1u);

    wr(ife, 0x1014u, 0xffffffffu);
    wr(ife, 0x1018u, 0xffffffffu);
    wr(ife, 0x1208u, 0xffffffffu);
    wr(ife, 0x1220u, 0xffffffffu);
    wr(ife, 0x1230u, 1u);
    wr(ife, 0x1218u, 0xffffffffu);
    wr(ife, 0x1260u, 0xffffffffu);
    wr(ife, 0x1404u, uint32_t(gCam.dmaPa[0] >> 8));
    wr(ife, 0x1470u, uint32_t(gCam.dmaPa[0] & 0xffu));
    wr(ife, 0x1408u, uint32_t(gCam.streamFrameBytes >> 8));
    wr(ife, 0x140cu, (gCam.streamH << 16) | (gCam.streamStride / 16u));
    wr(ife, 0x1410u, 0u);
    wr(ife, 0x1414u, gCam.streamStride);
    wr(ife, 0x1418u, 0u);
    wr(ife, 0x1460u, 0u);
    wr(ife, 0x1400u, 1u);

    wr(ife, 0x0080u, 0xffffffffu);
    wr(ife, 0x0090u, 0xffffffffu);
    wr(ife, 0x00a0u, 0xffffffffu);
    wr(ife, 0x00f0u, 0xffffffffu);
    wr(ife, 0x0018u, 0x00100010u);

    const uint32_t rxCfg0 = rear
        ? (2u << 0) | (0x210u << 4) | ((phyIdx + 1u) << 20) | (1u << 24)
        : (3u << 0) | (0x3210u << 4) | ((phyIdx + 1u) << 20);
    wr(ife, 0x0200u, rxCfg0);
    wr(ife, 0x0204u, (1u << 6) | (1u << 0));
    wr(ife, 0x0018u, 0x00100010u);

    const int rc = startSensor(rear);
    if (rc) {
        (void)stopCapture(rear, false);
        IOLockUnlock(gCam.lock);
        return -rc;
    }

    __atomic_store_n(&gCam.streamStopReq, false, __ATOMIC_RELEASE);
    __atomic_store_n(&gCam.streamThreadExited, false, __ATOMIC_RELEASE);
    gCam.streamActive = true;
    thread_t thr = nullptr;
    if (kernel_thread_start(streamCaptureLoop, nullptr, &thr) == KERN_SUCCESS) {
        thread_deallocate(thr);
    } else {
        __atomic_store_n(&gCam.streamThreadExited, true, __ATOMIC_RELEASE);
        gCam.streamActive = false;
        (void)stopCapture(rear, true);
        IOLockUnlock(gCam.lock);
        return EIO;
    }
    IOLockUnlock(gCam.lock);
    return 0;
}

extern "C" int opd2404_camera_stream_grab_yuy2(uint32_t camIdx, uint8_t *dstYuy2, uint32_t *outSeq)
{
    if (!dstYuy2 || camIdx >= kOpdCamCount) return EINVAL;
    if (__atomic_load_n(&gStarted, __ATOMIC_ACQUIRE) != 2) return ENODEV;
    struct Guard {
        Guard() { IOLockLock(gCam.lock); }
        ~Guard() { IOLockUnlock(gCam.lock); }
    } guard;
    if (!gCam.streamActive || gCam.streamCamIdx != camIdx ||
        __atomic_load_n(&gCam.streamStopReq, __ATOMIC_ACQUIRE)) return ENODEV;

    const uint32_t wantPrev = outSeq ? *outSeq : 0u;
    uint32_t seq = __atomic_load_n(&gCam.streamSeq, __ATOMIC_ACQUIRE);
    for (unsigned wait = 0; wait < 40 && seq == wantPrev && gCam.streamActive; ++wait) {
        IOSleep(2);
        seq = __atomic_load_n(&gCam.streamSeq, __ATOMIC_ACQUIRE);
    }
    if (!gCam.dmaVa[0] || !gCam.dmaVa[1] ||
        __atomic_load_n(&gCam.streamThreadExited, __ATOMIC_ACQUIRE)) return EIO;
    if (!seq || seq == wantPrev) return ETIMEDOUT;
    const uint32_t slot = __atomic_load_n(&gCam.streamReadySlot, __ATOMIC_ACQUIRE);
    if (!nx769j::freshFrame(seq, wantPrev, slot)) return EAGAIN;
    uint8_t *raw = gCam.dmaVa[slot];
    cacheInvalidate(raw, gCam.streamFrameBytes);
    // Front selfie camera is horizontally mirrored to match FaceTime/macOS convention
    debayerRaw10ToYuy2(raw, gCam.streamW, gCam.streamH, gCam.streamStride, camIdx == kOpdCamFront, dstYuy2);
    // The next completion re-arms this slot for DMA. Discard a raced conversion.
    if (__atomic_load_n(&gCam.streamSeq, __ATOMIC_ACQUIRE) != seq) return EAGAIN;
    if (outSeq) *outSeq = seq;
    return 0;
}

extern "C" void opd2404_camera_stream_close(uint32_t camIdx)
{
    if (__atomic_load_n(&gStarted, __ATOMIC_ACQUIRE) != 2) return;
    IOLockLock(gCam.lock);
    if (!gCam.streamActive || gCam.streamCamIdx != camIdx) {
        IOLockUnlock(gCam.lock);
        return;
    }
    __atomic_store_n(&gCam.streamStopReq, true, __ATOMIC_RELEASE);
    for (unsigned i = 0; i < 200; ++i) {
        if (__atomic_load_n(&gCam.streamThreadExited, __ATOMIC_ACQUIRE)) break;
        IOSleep(2);
    }
    if (!__atomic_load_n(&gCam.streamThreadExited, __ATOMIC_ACQUIRE)) {
        // Leave the hardware and ownership intact until the worker exits.
        gCam.err = -ETIMEDOUT;
        IOLockUnlock(gCam.lock);
        return;
    }
    (void)stopCapture(gCam.streamCamIdx == kOpdCamRear, true);
    gCam.streamActive = false;
    IOLockUnlock(gCam.lock);
}

extern "C" int opd2404_camera_capture_test(int sensorSel)
{
    if (__atomic_load_n(&gStarted, __ATOMIC_ACQUIRE) != 2) return ENODEV;
    if (sensorSel == 10 || sensorSel == 11) {
        // Live end-to-end streaming snapshot via exact UVC streaming path:
        // 10 = Rear S5KGN5SP03, 11 = Front OV16A1Q
        const uint32_t camIdx = (sensorSel == 10) ? kOpdCamRear : kOpdCamFront;
        int rc = opd2404_camera_stream_open(camIdx);
        if (rc != 0) return rc;
        if (!gCam.snapYuy2) {
            gCam.snapYuy2 = static_cast<uint8_t *>(IOMallocData(kOpdCamOutYuy2Bytes));
            if (!gCam.snapYuy2) { opd2404_camera_stream_close(camIdx); return ENOMEM; }
        }
        gCam.snapBytes = 0;
        uint32_t seq = 0;
        for (int f = 0; f < 25; ++f) {
            rc = opd2404_camera_stream_grab_yuy2(camIdx, gCam.snapYuy2, &seq);
            if (rc != 0) break;
        }
        if (!rc && !seq) rc = ETIMEDOUT;
        if (rc == 0) gCam.snapBytes = kOpdCamOutYuy2Bytes;
        opd2404_camera_stream_close(camIdx);
        return rc;
    }
    if (sensorSel < 1 || sensorSel > 4) return EINVAL;
    if (!opd2404_camera_is_present((sensorSel & 1) ? kOpdCamFront : kOpdCamRear)) return ENODEV;
    return -runCaptureTest(uint32_t(sensorSel));
}

extern "C" const void *opd2404_camera_snapshot_buf(size_t *outLen)
{
    if (!outLen || !gCam.snapYuy2 || !gCam.snapBytes) return nullptr;
    *outLen = gCam.snapBytes;
    return gCam.snapYuy2;
}

extern "C" size_t opd2404_camera_report(char *dst, size_t cap)
{
    if (!dst || !cap) return 0;
    const auto state = __atomic_load_n(&gStarted, __ATOMIC_ACQUIRE);
    if (state != 2u && state != 4u) {
        const int n = snprintf(dst, cap, "NX769J camera: worker=%u\n", state);
        return n > 0 ? (size_t(n) < cap ? size_t(n) : cap - 1) : 0;
    }
    IOLockLock(gCam.lock);
    const auto &c = gCam.lastCap;
    int n = snprintf(dst, cap,
        "NX769J camera: stage=%u err=%d rpmh=0x%x drv=0x%x held=0x%x fault=%u smmu=0x%x gdsc=0x%x pll0=0x%x pll2=0x%x "
        "gcc_axi=0x%x/0x%x qch=0x%x->0x%x(c=0x%x) noc_rcg=0x%x/0x%x noc_clk=0x%x/0x%x/0x%x aon=0x%x/0x%x "
        "cpas=0x%x cci0=0x%x csid_lite0=0x%x vfe_lite0=0x%x "
        "front_ov16a1q=(rc=%d sid=0x%02x id=0x%04x irq=0x%x g7=0x%08x present=%u) "
        "rear_s5kgn5sp03=(rc=%d sid=0x%02x id=0x%04x irq=0x%x present=%u)\n"
        "stream: active=%u cam=%u seq=%u ok=%u isp_gain=0x%x awb=(%u,%u) rgb=(%u,%u,%u) y=(%u..%u)\n"
        "capture: rc=%d sens=%u %ux%u/%u pa=0x%llx wr_fail=%u sof=%u eof=%u bd=%u pkts=%u "
        "irq=(rx=0x%x rdi=0x%x bus=0x%x top=0x%x) meas=(0x%x,0x%x) "
        "vfe=(addr=0x%x rb=0x%x/0x%x ovf=0x%x vio=0x%x dbg=0x%x/0x%x/0x%x) "
        "noc=(err=0x%x sbm=0x%x log0=0x%x) smmu_flt=(gfsr=0x%x synr1=0x%x cbfsr=0x%x) phy=(0x%x,0x%x,0x%x clk=0x%x) sens_rb=0x%06x "
        "pix=(chg=%u min=%u max=%u avg=%u csum=0x%08x)\n",
        gCam.stage, gCam.err, gCam.rpmhMask, gCam.drvId, gCam.held, unsigned(gCam.fault), gCam.smmuStatus, gCam.gdscVal, gCam.pll0Mode, gCam.pll2Mode,
        gCam.gccHfAxi, gCam.gccSfAxi, gCam.qchBefore, gCam.qchAfter, gCam.qchCtrl,
        gCam.nocRcgCmd, gCam.nocRcgCfg, gCam.nocRtCbcr, gCam.nocNrtCbcr, gCam.icpCbcr,
        gCam.aonSel0, gCam.aonSel1,
        gCam.cpasVer, gCam.cciVer, gCam.csidLite0Ver, gCam.vfeLite0Ver,
        gCam.frontRc, gCam.frontSid, gCam.frontId, gCam.frontIrq, gCam.gpio7Diag, unsigned(gCam.frontPresent),
        gCam.rearRc, unsigned(kRearSensor.sid7), gCam.rearId, gCam.rearIrq, unsigned(gCam.rearPresent),
        unsigned(gCam.streamActive), gCam.streamCamIdx, __atomic_load_n(&gCam.streamSeq, __ATOMIC_ACQUIRE),
        __atomic_load_n(&gCam.streamFramesOk, __ATOMIC_ACQUIRE),
        gCam.ispGain, gCam.awbRGain, gCam.awbBGain,
        gCam.streamMeanR, gCam.streamMeanG, gCam.streamMeanB, gCam.streamYMin, gCam.streamYMax,
        c.rc, c.sensor, c.width, c.height, c.stride, (unsigned long long)c.dmaPa,
        c.writeFails, c.sofCnt, c.eofCnt, c.bufDoneCnt, c.pktsRcvd,
        c.rxIrqSeen, c.rdiIrqSeen, c.busIrqSeen, c.vfeTopIrq, c.meas0, c.meas1,
        c.vfeAddrStatus, c.wmAddrRb, c.wmCfgRb, c.vfeOverflow, c.vfeViolation, c.vfeDbg0, c.vfeDbg1, c.busDbg,
        c.nocErrVld, c.nocSbm, c.nocErrLog0,
        c.smmuGfsr, c.smmuGfsynr1, c.smmuCbFsr, c.phySt0, c.phySt1, c.phySt2, c.phyClkRb, c.sensRb,
        c.changedBytes, c.pixMin, c.pixMax, c.pixAvg, c.checksum);
    IOLockUnlock(gCam.lock);
    size_t used = n > 0 ? (size_t(n) < cap ? size_t(n) : cap - 1) : 0;
    if (used + 1 < cap)
        used += opd2404_uvc_report(dst + used, cap - used);
    return used;
}
