// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J Pure-Kernel Virtual UVC 1.1 Camera Host Controller
//
// Subclasses AppleUSBHostController and AppleUSBHostPort from 24A446 IOUSBHostFamily
// to present NX769J physical SM8650 S5KGN5SP03 (rear) and OV16A1Q (front) cameras as
// standard USB 2.0 High-Speed UVC 1.1 Bulk-IN cameras (1280x720 YUY2 @ 30fps).
// Matching the virtual interfaces to an iOS capture client requires device evidence.
#include <IOKit/IOLib.h>
#include <IOKit/IOLocks.h>
#include <IOKit/IOWorkLoop.h>
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <IOKit/pwr_mgt/IOPM.h>
#include <libkern/OSKextLib.h>
#include <libkern/c++/OSData.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSNumber.h>
#include <libkern/c++/OSString.h>
#include <kern/thread.h>
#include <kern/clock.h>
#include <string.h>
#include "OriginalUsbUvcABI.h"
#include "PadCamera.h"
#include "Nx769jUvc.h"
#include "Nx769jStream.h"

extern kmod_info_t g_kernel_kmod_info;

namespace {

constexpr uint32_t kUsbSpeedHigh = 2u; // kInternalUSBHostConnectionSpeedHigh (480 Mbps)
constexpr uint32_t kUvcMaxPayload = nx769j::maxPayload;
constexpr uint32_t kUvcFrameBytes = kOpdCamOutYuy2Bytes; // 1280 * 720 * 2 = 1,843,200
constexpr uint32_t kUvcFrameInterval = 333333u;          // 30 fps (100 ns units)
constexpr uint32_t kUvcClockHz = 48000000u;

struct __attribute__((packed)) UsbSetupPacket {
    uint8_t  bmRequestType;
    uint8_t  bRequest;
    uint16_t wValue;
    uint16_t wIndex;
    uint16_t wLength;
};

struct CreatePipeArgs {
    const void *endpointDescriptor;
    const void *configurationDescriptor;
    IOService  *device;
    IOService  *interface;
};

struct __attribute__((packed)) UvcProbeCommit {
    uint16_t bmHint;
    uint8_t  bFormatIndex;
    uint8_t  bFrameIndex;
    uint32_t dwFrameInterval;
    uint16_t wKeyFrameRate;
    uint16_t wPFrameRate;
    uint16_t wCompQuality;
    uint16_t wCompWindowSize;
    uint16_t wDelay;
    uint32_t dwMaxVideoFrameSize;
    uint32_t dwMaxPayloadTransferSize;
    // UVC 1.1 optional extra 8 bytes (total 34 when host asks for 34)
    uint32_t dwClockFrequency;
    uint8_t  bmFramingInfo;
    uint8_t  bPreferedVersion;
    uint8_t  bMinVersion;
    uint8_t  bMaxVersion;
};
static_assert(sizeof(UvcProbeCommit) == 34, "UVC 1.1 Probe/Commit struct size");

// Standard USB 2.0 device descriptor. Rear PID is 0x2771, front PID is 0x2770.
static const uint8_t kDeviceDescTemplate[18] = {
    18,         // bLength
    0x01,       // bDescriptorType = DEVICE
    0x00, 0x02, // bcdUSB = 2.00
    0xEF,       // bDeviceClass = Misc (IAD)
    0x02,       // bDeviceSubClass = Common
    0x01,       // bDeviceProtocol = Interface Association Descriptor
    64,         // bMaxPacketSize0
    0xD9, 0x22, // idVendor = 0x22D9 (OnePlus)
    0x70, 0x27, // idProduct = 0x2770 (Front) / 0x2771 (Rear)
    0x00, 0x01, // bcdDevice = 1.00
    1,          // iManufacturer
    2,          // iProduct
    3,          // iSerialNumber
    1,          // bNumConfigurations
};

static const uint8_t kDeviceQualDesc[10] = {
    10, 0x06, 0x00, 0x02, 0xEF, 0x02, 0x01, 64, 1, 0
};

// Complete UVC 1.1 Bulk-IN Configuration Descriptor (182 bytes)
//   Config (9) + IAD (8)
//   + VC Ifc0 (9) + VC_HEADER (13) + VC_INPUT_TERM (18) + VC_PROC_UNIT (11) + VC_OUT_TERM (9)
//     + EP 0x82 Intr (7) + CS_EP Intr (5)
//   + VS Ifc1 alt0 (9) + VS_INPUT_HDR (14) + VS_FMT_UNCOMP YUY2 (27) + VS_FRAME 1280x720 (30)
//     + VS_COLORFORMAT (6) + EP 0x81 Bulk (7)
//   Total = 9+8 + 9+13+18+11+9+7+5 + 9+14+27+30+6+7 = 17 + 72 + 93 = 182 bytes!
//   VC CS total = 13+18+11+9 = 51 (0x33)
//   VS CS total = 14+27+30+6 = 77 (0x4D)
static const uint8_t kConfigDesc[182] = {
    // Configuration Descriptor (9)
    9, 0x02, 182, 0,
    2,          // bNumInterfaces
    1,          // bConfigurationValue
    0,          // iConfiguration
    0x80,       // bmAttributes (bus powered)
    250,        // bMaxPower (500 mA)

    // Interface Association Descriptor (8)
    8, 0x0B,
    0,          // bFirstInterface
    2,          // bInterfaceCount
    0x0E,       // bFunctionClass = CC_VIDEO
    0x03,       // bFunctionSubClass = SC_VIDEO_INTERFACE_COLLECTION
    0x00,       // bFunctionProtocol
    2,          // iFunction

    // --- Interface 0: VideoControl (VC) ---
    // Standard Interface Descriptor (9)
    9, 0x04, 0, 0, 1, 0x0E, 0x01, 0x00, 2,

    // CS_INTERFACE: VC_HEADER (13), wTotalLength = 51 (0x0033)
    13, 0x24, 0x01,
    0x10, 0x01,             // bcdUVC = 1.10
    51, 0x00,               // wTotalLength = 51
    0x00, 0x6C, 0xDC, 0x02, // dwClockFrequency = 48,000,000 Hz
    1,                      // bInCollection
    1,                      // baInterfaceNr(1) = 1

    // CS_INTERFACE: VC_INPUT_TERMINAL (Camera Terminal, 18)
    18, 0x24, 0x02,
    1,          // bTerminalID = 1
    0x01, 0x02, // wTerminalType = ITT_CAMERA (0x0201)
    0,          // bAssocTerminal
    0,          // iTerminal
    0x00, 0x00, // wObjectiveFocalLengthMin
    0x00, 0x00, // wObjectiveFocalLengthMax
    0x00, 0x00, // wOcularFocalLength
    3,          // bControlSize
    0x00, 0x00, 0x00, // bmControls

    // CS_INTERFACE: VC_PROCESSING_UNIT (11)
    11, 0x24, 0x05,
    2,          // bUnitID = 2
    1,          // bSourceID = 1
    0x00, 0x00, // wMaxMultiplier
    2,          // bControlSize
    0x00, 0x00, // bmControls
    0,          // iProcessing

    // CS_INTERFACE: VC_OUTPUT_TERMINAL (9)
    9, 0x24, 0x03,
    3,          // bTerminalID = 3
    0x01, 0x01, // wTerminalType = TT_STREAMING (0x0101)
    0,          // bAssocTerminal
    2,          // bSourceID = 2
    0,          // iTerminal

    // Standard Interrupt-IN Endpoint Descriptor EP 0x82 (7)
    7, 0x05, 0x82, 0x03, 16, 0x00, 8,

    // CS_ENDPOINT: EP_INTERRUPT (5)
    5, 0x25, 0x03, 16, 0x00,

    // --- Interface 1: VideoStreaming (VS) Bulk-IN ---
    // Standard Interface Descriptor (9)
    9, 0x04, 1, 0, 1, 0x0E, 0x02, 0x00, 0,

    // CS_INTERFACE: VS_INPUT_HEADER (14), wTotalLength = 77 (0x004D)
    14, 0x24, 0x01,
    1,          // bNumFormats = 1
    77, 0x00,   // wTotalLength = 77
    0x81,       // bEndpointAddress = 0x81 (Bulk-IN)
    0x00,       // bmInfo
    3,          // bTerminalLink = 3
    0x00,       // bStillCaptureMethod
    0x00,       // bTriggerSupport
    0x00,       // bTriggerUsage
    1,          // bControlSize
    0x00,       // bmaControls(1)

    // CS_INTERFACE: VS_FORMAT_UNCOMPRESSED YUY2 (27)
    27, 0x24, 0x04,
    1,          // bFormatIndex = 1
    1,          // bNumFrameDescriptors = 1
    // GUID YUY2: 32595559-0000-0010-8000-00AA00389B71
    0x59, 0x55, 0x59, 0x32, 0x00, 0x00, 0x10, 0x00,
    0x80, 0x00, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71,
    16,         // bBitsPerPixel = 16
    1,          // bDefaultFrameIndex = 1
    16, 9,      // bAspectRatioX, bAspectRatioY
    0x00,       // bmInterlaceFlags
    0x00,       // bCopyProtect

    // CS_INTERFACE: VS_FRAME_UNCOMPRESSED 1280x720 @ 30fps (30)
    30, 0x24, 0x05,
    1,                      // bFrameIndex = 1
    0x00,                   // bmCapabilities
    0x00, 0x05,             // wWidth = 1280 (0x0500)
    0xD0, 0x02,             // wHeight = 720 (0x02D0)
    0x00, 0x00, 0x5E, 0x1A, // dwMinBitRate = 442,368,000 bps
    0x00, 0x00, 0x5E, 0x1A, // dwMaxBitRate = 442,368,000 bps
    0x00, 0x20, 0x1C, 0x00, // dwMaxVideoFrameBufferSize = 1,843,200 (0x001C2000)
    0x15, 0x16, 0x05, 0x00, // dwDefaultFrameInterval = 333,333 (0x00051615)
    1,                      // bFrameIntervalType = 1 discrete interval
    0x15, 0x16, 0x05, 0x00, // dwFrameInterval(1) = 333,333

    // CS_INTERFACE: VS_COLORFORMAT (6)
    6, 0x24, 0x0D,
    1,          // bColorPrimaries = BT.709 / sRGB
    1,          // bTransferCharacteristics = BT.709
    4,          // bMatrixCoefficients = SMPTE 170M / BT.601

    // Standard Bulk-IN Endpoint Descriptor EP 0x81 (7)
    7, 0x05, 0x81, 0x02, 0x00, 0x02, 0x00, // wMaxPacketSize = 512, Bulk
};

static uint32_t buildStringDesc(uint8_t idx, uint32_t camIdx, uint8_t *out, uint32_t cap)
{
    if (idx == 0) {
        if (cap < 4) return 0;
        out[0] = 4; out[1] = 0x03; out[2] = 0x09; out[3] = 0x04; // en-US
        return 4;
    }
    const char *s = nullptr;
    if (idx == 1)      s = "OnePlus";
    else if (idx == 2) s = (camIdx == kOpdCamRear) ? "ZTE NX769J Rear Camera"
                                                   : "ZTE NX769J Front Camera";
    else if (idx == 3) s = (camIdx == kOpdCamRear) ? "NX769J-S5KGN5SP03-REAR"
                                                   : "NX769J-OV16A1Q-FRONT";
    else return 0;

    size_t len = strlen(s);
    uint32_t total = uint32_t(2 + len * 2);
    if (total > 254) total = 254;
    if (total > cap) total = cap;
    out[0] = uint8_t(2 + len * 2);
    out[1] = 0x03;
    for (size_t i = 0; i < len && (2 + i * 2 + 1) < total; ++i) {
        out[2 + i * 2]     = uint8_t(s[i]);
        out[2 + i * 2 + 1] = 0;
    }
    return total;
}

static UvcProbeCommit defaultProbeCommit()
{
    UvcProbeCommit p{};
    p.bmHint = 1u;
    p.bFormatIndex = 1u;
    p.bFrameIndex = 1u;
    p.dwFrameInterval = kUvcFrameInterval;
    p.wDelay = 33u;
    p.dwMaxVideoFrameSize = kUvcFrameBytes;
    p.dwMaxPayloadTransferSize = kUvcMaxPayload;
    p.dwClockFrequency = kUvcClockHz;
    p.bmFramingInfo = 0x03u; // FID + EOF
    p.bPreferedVersion = 1u;
    p.bMinVersion = 1u;
    p.bMaxVersion = 1u;
    return p;
}

static uint64_t nowMicroframes()
{
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    return ns / 125000ULL;
}

struct QueuedReq {
    void     *req = nullptr;
    void     *pipe = nullptr;
    uint32_t  epoch = 0;
    uint8_t   camIdx = 0;
    bool      isBulk = false;
};

constexpr size_t kMaxQueue = 64;

struct UvcStats {
    uint32_t stage = 0;
    int32_t loadStatus = 0;
    uint32_t portsCreated = 0;
    uint32_t devicesCreated = 0;
    uint32_t pipesCreated = 0;
    uint32_t ctrlReqs = 0;
    uint32_t ctrlDone = 0;
    uint32_t uvcProbeReqs = 0;
    uint32_t uvcCommitReqs = 0;
    uint32_t bulkReqs = 0;
    uint32_t bulkFramesSent = 0;
    uint32_t bulkAborts = 0;
    uint32_t streamOpens = 0;
    uint32_t streamCloses = 0;
    IOReturn hcPwrRc = 0;
    IOReturn p0PwrRc = 0;
    IOReturn p0ResetRc = 0;
    IOReturn p1ResetRc = 0;
    IOReturn d0PwrRc = 0;
    IOReturn d1PwrRc = 0;
    uint64_t lastSetup[4]{};
    uint32_t lastIoLen[4]{};
    uint32_t lastXfer[4]{};
    IOReturn lastSt[4]{};
};

static UvcStats gUvcStats;
static uint32_t gUvcStarted;

} // namespace

// ============================================================================
// PadVirtualUvcPort : AppleUSBHostPort
// ============================================================================
class PadVirtualUvcPort : public AppleUSBHostPort {
    OSDeclareDefaultStructors(PadVirtualUvcPort)
public:
    uint32_t   camIdx = 0;
    bool       powered = true;

    IOReturn PORT_POWER_OFF() override {
        powered = false;
        return kIOReturnSuccess;
    }
    IOReturn PORT_POWER_ON() override {
        powered = true;
        return kIOReturnSuccess;
    }
    IOReturn PORT_SUSPEND() override {
        return kIOReturnSuccess;
    }
    IOReturn PORT_RESUME() override {
        return kIOReturnSuccess;
    }
    IOService *PORT_RESET_AND_CREATE_DEVICE(uint32_t options) override {
        return this->PORT_CREATE_DEVICE(options);
    }
    IOReturn PORT_GET_STATUS_GATED(uint32_t &status) override {
        status |= this->PORT_GET_PORT_TYPE();
        if (powered) {
            status |= 0x0300u | 0x1000u; // Connected High-Speed + Enabled
        }
        return kIOReturnSuccess;
    }
    uint32_t PORT_GET_SPEED() override {
        return powered ? kUsbSpeedHigh : 8u /* None */;
    }
};

OSDefineMetaClassAndStructors(PadVirtualUvcPort, AppleUSBHostPort)

// ============================================================================
// PadVirtualUvcController : AppleUSBHostController
// ============================================================================
class PadVirtualUvcController : public AppleUSBHostController {
    OSDeclareDefaultStructors(PadVirtualUvcController)
    using super = AppleUSBHostController;
public:
    IOLock          *qLock = nullptr;
    QueuedReq        queue[kMaxQueue]{};
    size_t           qCount = 0;
    void            *ctrlDoneQ[kMaxQueue]{};
    size_t           ctrlDoneCnt = 0;
    bool             ctrlThreadRunning = false;
    bool             ctrlThreadStop = false;
    UvcProbeCommit   probeState[kOpdCamCount]{};
    UvcProbeCommit   commitState[kOpdCamCount]{};
    uint8_t          cfgVal[kOpdCamCount]{};
    nx769j::UvcDevices<IOService> devices;
    PadVirtualUvcPort *ports[kOpdCamCount]{};
    nx769j::UvcPorts routes{};
    bool             portsCreatedFlag = false;
    bool             streamerRunning = false;
    bool             streamerStop = false;
    uint8_t         *yuy2Buf = nullptr;

    bool init(OSDictionary *dict = nullptr) override {
        if (!super::init(dict)) return false;
        qLock = IOLockAlloc();
        for (uint32_t i = 0; i < kOpdCamCount; ++i) {
            probeState[i] = defaultProbeCommit();
            commitState[i] = defaultProbeCommit();
        }
        return qLock != nullptr;
    }

    bool start(IOService *provider) override {
        if (!super::start(provider)) return false;
        if (this->HC_CREATE_PORTS() != kIOReturnSuccess) return false;
        if (!ctrlThreadRunning) {
            ctrlThreadRunning = true;
            ctrlThreadStop = false;
            thread_t thr = nullptr;
            if (kernel_thread_start(ctrlCompleterEntry, this, &thr) == KERN_SUCCESS) {
                thread_deallocate(thr);
            } else {
                ctrlThreadRunning = false;
                return false;
            }
        }
        return true;
    }

    void free() override {
        streamerStop = true;
        ctrlThreadStop = true;
        if (yuy2Buf) { IOFreeData(yuy2Buf, kUvcFrameBytes * kOpdCamCount); yuy2Buf = nullptr; }
        if (qLock) { IOLockFree(qLock); qLock = nullptr; }
        super::free();
    }

    static IOReturn completeReqAction(OSObject *, void *arg0, void *, void *, void *) {
        if (arg0) uvc_req_complete(arg0);
        return kIOReturnSuccess;
    }

    void completeReqOnWorkLoop(void *req) {
        if (!req) return;
        IOService *dev = uvc_req_get_device(req);
        IOWorkLoop *wl = dev ? dev->getWorkLoop() : this->getWorkLoop();
        if (wl) {
            (void)wl->runAction(completeReqAction, this, req);
        } else {
            uvc_req_complete(req);
        }
    }

    static void ctrlCompleterEntry(void *arg, wait_result_t) {
        static_cast<PadVirtualUvcController *>(arg)->ctrlCompleterLoop();
        thread_terminate(current_thread());
    }

    void ctrlCompleterLoop() {
        while (!ctrlThreadStop) {
            void *req = nullptr;
            IOLockLock(qLock);
            if (ctrlDoneCnt > 0) {
                req = ctrlDoneQ[0];
                for (size_t i = 1; i < ctrlDoneCnt; ++i) ctrlDoneQ[i - 1] = ctrlDoneQ[i];
                --ctrlDoneCnt;
            }
            IOLockUnlock(qLock);
            if (req) {
                completeReqOnWorkLoop(req);
                gUvcStats.ctrlDone++;
            } else {
                IOSleep(1);
            }
        }
    }

    IOReturn HC_CREATE_PORTS() override {
        if (portsCreatedFlag) return gUvcStats.portsCreated ? kIOReturnSuccess : kIOReturnNoDevice;
        portsCreatedFlag = true;
        IOReturn rc = super::HC_CREATE_PORTS();
        if (rc != kIOReturnSuccess) return rc;

        // The rear port comes first when both sensors are present.
        // A single detected sensor always occupies port one.
        for (uint32_t i = 0; i < routes.count; ++i) {
            const uint32_t portNum = i + 1u;
            const uint32_t camIdx = routes.camera[portNum];

            OSDictionary *pdict = OSDictionary::withCapacity(6);
            if (!pdict) continue;
            OSData *pnData = OSData::withBytes(&portNum, sizeof(portNum));
            OSData *pData  = OSData::withBytes(&portNum, sizeof(portNum));
            OSNumber *conn = OSNumber::withNumber(255ULL, 32); // Internal built-in connector
            uint32_t locId = nx769j::UvcPorts::location(portNum);
            OSNumber *loc  = OSNumber::withNumber(locId, 32);
            if (pnData) { pdict->setObject("usb-port-number", pnData); pnData->release(); }
            if (pData)  { pdict->setObject("port", pData); pData->release(); }
            if (conn)   { pdict->setObject("UsbConnector", conn); conn->release(); }
            if (loc)    { pdict->setObject("locationID", loc); loc->release(); }

            auto *port = new PadVirtualUvcPort;
            if (port && port->init(pdict)) {
                port->camIdx = camIdx;
                port->powered = true;
                if (port->attach(this)) {
                    if (port->start(this)) {
                        ports[i] = port;
                        port->registerService();
                        // Do NOT call PORT_SIGNAL_INTERRUPT(0) here while port is still in power state 0:
                        // with active IOInterruptEventSource on IOWorkLoop, that sets deferredInterrupt=true,
                        // which makes powerStateDidChangeTo(3) re-signal interruptOccurred() with _device==NULL
                        // and immediately idle the port before uvc_port_reset() runs.
                        gUvcStats.portsCreated++;
                    } else {
                        port->detach(this);
                        port->release();
                    }
                } else {
                    port->release();
                }
            } else if (port) {
                port->release();
            }
            pdict->release();
        }
        return gUvcStats.portsCreated ? kIOReturnSuccess : kIOReturnNoDevice;
    }

    IOService *HC_CREATE_DEVICE(uint32_t speed, uint32_t routeOrPort, uint32_t options) override {
        const uint32_t camIdx = routes.resolve(routeOrPort);
        if (camIdx >= kOpdCamCount) return nullptr;
        IOLockLock(qLock);
        const uint16_t addr = devices.reserve(camIdx);
        IOLockUnlock(qLock);
        if (!addr) return nullptr;
        IOService *dev = this->HC_CREATE_IOUSB_DEVICE(speed ? speed : kUsbSpeedHigh, addr, options);
        IOLockLock(qLock);
        const bool bound = devices.bind(camIdx, addr, dev);
        if (bound) {
            // Negotiated controls belong to this attachment, not the USB address.
            cfgVal[camIdx] = 0;
            probeState[camIdx] = commitState[camIdx] = defaultProbeCommit();
            gUvcStats.devicesCreated++;
        }
        IOLockUnlock(qLock);
        if (!bound) {
            if (dev) dev->release();
            return nullptr;
        }
        return dev;
    }

    IOReturn HC_DESTROY_DEVICE(IOService *dev) override {
        IOLockLock(qLock);
        const uint32_t camIdx = devices.detach(dev);
        IOLockUnlock(qLock);
        if (camIdx >= kOpdCamCount) return kIOReturnNoDevice;
        // The closing slot cannot be rebound until both bulk and interrupt
        // requests have left the queue. Other cameras keep their requests.
        abortPipeReqs(nullptr, kIOReturnAborted, camIdx);
        opd2404_camera_stream_close(camIdx);
        IOLockLock(qLock);
        devices.finishClose(camIdx);
        IOLockUnlock(qLock);
        return kIOReturnSuccess;
    }

    IOReturn HC_CREATE_PIPE_GATED(void *argsRaw, void **outPipe) override {
        if (!argsRaw || !outPipe) return kIOReturnBadArgument;
        *outPipe = nullptr;
        const auto *a = static_cast<const CreatePipeArgs *>(argsRaw);
        const uint16_t addr = a->device ? uvc_dev_get_address(a->device) : 0u;
        uint32_t epoch;
        if (camForDevice(a->device, addr, epoch) >= kOpdCamCount) return kIOReturnNoDevice;
        void *pipe = uvc_pipe_create(a->endpointDescriptor, a->configurationDescriptor,
                                     this, a->device, a->interface, uint8_t(kUsbSpeedHigh), addr);
        *outPipe = pipe;
        if (!pipe) return kIOReturnNoMemory;
        gUvcStats.pipesCreated++;
        return kIOReturnSuccess;
    }

    uint32_t camForDevice(IOService *dev, uint16_t addr, uint32_t &epoch) const {
        IOLockLock(qLock);
        const uint32_t camIdx = devices.identify(dev, addr, epoch);
        IOLockUnlock(qLock);
        return camIdx;
    }

    IOService *copyCameraDevice(uint32_t camIdx) const {
        IOLockLock(qLock);
        IOService *dev = devices.device(camIdx);
        if (dev) dev->retain();
        IOLockUnlock(qLock);
        return dev;
    }

    bool current(const QueuedReq &req) const {
        IOLockLock(qLock);
        const bool valid = devices.current(req.camIdx, req.epoch);
        IOLockUnlock(qLock);
        return valid;
    }

    IOReturn handleControl(void *req, uint32_t camIdx, uint32_t epoch, const UsbSetupPacket *s) {
        gUvcStats.ctrlReqs++;
        IOMemoryDescriptor *buf = uvc_req_get_buffer(req);
        const uint32_t available = uvc_req_get_io_length(req);
        const uint32_t ioLen = available < s->wLength ? available : s->wLength;
        const bool isIn = (s->bmRequestType & 0x80u) != 0;
        const uint8_t reqType = (s->bmRequestType >> 5) & 0x03u; // 0=Std, 1=Class
        const uint8_t recip   = s->bmRequestType & 0x1fu;

        // A descriptor callback can outlive this attachment. Snapshot its
        // controls under qLock and never hold the lock while copying data.
        IOLockLock(qLock);
        if (!devices.current(camIdx, epoch)) {
            IOLockUnlock(qLock);
            return kIOReturnNoDevice;
        }
        uint8_t config = cfgVal[camIdx];
        UvcProbeCommit probe = probeState[camIdx], commit = commitState[camIdx];
        IOLockUnlock(qLock);
        bool setConfig = false, setProbe = false, setCommit = false;

        uint8_t resp[256]{};
        uint32_t respLen = 0;
        IOReturn status = kIOReturnSuccess;

        if (!isIn && available < s->wLength) {
            status = kIOReturnBadArgument;
        } else if (reqType == 0) {
            // Standard USB 2.0 requests
            switch (s->bRequest) {
            case 0x06: { // GET_DESCRIPTOR
                const uint8_t dType = uint8_t(s->wValue >> 8);
                const uint8_t dIdx  = uint8_t(s->wValue & 0xffu);
                if (dType == 0x01) {
                    memcpy(resp, kDeviceDescTemplate, sizeof(kDeviceDescTemplate));
                    resp[10] = (camIdx == kOpdCamFront) ? 0x70u : 0x71u;
                    respLen = sizeof(kDeviceDescTemplate);
                } else if (dType == 0x02) {
                    memcpy(resp, kConfigDesc, sizeof(kConfigDesc));
                    respLen = sizeof(kConfigDesc);
                } else if (dType == 0x06) {
                    memcpy(resp, kDeviceQualDesc, sizeof(kDeviceQualDesc));
                    respLen = sizeof(kDeviceQualDesc);
                } else if (dType == 0x03) {
                    respLen = buildStringDesc(dIdx, camIdx, resp, sizeof(resp));
                    if (!respLen) status = kIOReturnNotResponding;
                } else {
                    status = kIOReturnUnsupported;
                }
                break;
            }
            case 0x05: // SET_ADDRESS
                break;
            case 0x09: // SET_CONFIGURATION
                if (s->bmRequestType || s->wIndex || s->wLength || s->wValue > 1) {
                    status = kIOReturnBadArgument;
                    break;
                }
                config = uint8_t(s->wValue);
                setConfig = true;
                break;
            case 0x08: // GET_CONFIGURATION
                resp[0] = config;
                respLen = 1;
                break;
            case 0x0B: // SET_INTERFACE
                if (s->bmRequestType != 0x01 || s->wIndex > 1 || s->wLength || s->wValue)
                    status = kIOReturnBadArgument;
                break;
            case 0x0A: // GET_INTERFACE
                resp[0] = 0;
                respLen = 1;
                break;
            case 0x00: // GET_STATUS
                resp[0] = 0; resp[1] = 0;
                respLen = 2;
                break;
            case 0x01: // CLEAR_FEATURE
            case 0x03: // SET_FEATURE
                break;
            default:
                status = kIOReturnUnsupported;
                break;
            }
        } else if (reqType == 1 && recip == 1) {
            // UVC 1.1 Class Interface requests
            const uint8_t iface = uint8_t(s->wIndex & 0xffu);
            const uint8_t cs    = uint8_t(s->wValue >> 8);
            const uint8_t bReq  = s->bRequest;

            if (s->wIndex == 1 && !(s->wValue & 0xffu) && (cs == 0x01 || cs == 0x02)) {
                // VS_PROBE_CONTROL (0x01) or VS_COMMIT_CONTROL (0x02)
                UvcProbeCommit &st = (cs == 0x01) ? probe : commit;
                if (cs == 0x01) gUvcStats.uvcProbeReqs++;
                else            gUvcStats.uvcCommitReqs++;

                if (bReq == 0x01 && !isIn) {
                    // SET_CUR
                    UvcProbeCommit incoming = defaultProbeCommit();
                    if (!buf || (ioLen != 26 && ioLen != sizeof(incoming)) ||
                        buf->readBytes(0, &incoming, ioLen) != ioLen) {
                        uvc_req_set_status(req, kIOReturnBadArgument);
                        return kIOReturnBadArgument;
                    }
                    // Clamp to our single supported format (1280x720 YUY2 @ 30fps, 64 KiB Bulk payload)
                    st = defaultProbeCommit();
                    st.bmHint = incoming.bmHint;
                    setProbe = true;
                    if (cs == 0x02) {
                        probe = st;
                        setCommit = true;
                    }
                    respLen = ioLen;
                } else if (isIn && (bReq == 0x81 || bReq == 0x82 || bReq == 0x83 || bReq == 0x87)) {
                    // GET_CUR (0x81), GET_MIN (0x82), GET_MAX (0x83), GET_DEF (0x87)
                    UvcProbeCommit out = (bReq == 0x81) ? st : defaultProbeCommit();
                    const uint32_t n = (ioLen >= 34) ? 34u : ((ioLen >= 26) ? 26u : ioLen);
                    memcpy(resp, &out, n);
                    respLen = n;
                } else if (isIn && bReq == 0x85) { // GET_LEN (UVC 1.1 = 34 bytes)
                    resp[0] = 34; resp[1] = 0; respLen = 2;
                } else if (isIn && bReq == 0x86) { // GET_INFO
                    resp[0] = 0x03; respLen = 1; // Supports GET + SET
                } else {
                    status = kIOReturnUnsupported;
                }
            } else if (iface == 0) {
                // VideoControl requests (e.g., VC_REQUEST_ERROR_CODE_CONTROL = 0x02)
                if (isIn && bReq == 0x81) {
                    resp[0] = 0; respLen = (ioLen > 0 && ioLen <= 4) ? ioLen : 1u;
                } else if (isIn && bReq == 0x86) {
                    resp[0] = 0x01; respLen = 1;
                } else if (!isIn && bReq == 0x01) {
                    respLen = ioLen;
                } else {
                    status = kIOReturnUnsupported;
                }
            } else {
                status = kIOReturnUnsupported;
            }
        } else {
            status = kIOReturnUnsupported;
        }

        uint32_t xfer = 0;
        if (status == kIOReturnSuccess) {
            if (isIn) {
                xfer = respLen < ioLen ? respLen : ioLen;
                if (xfer && (!buf || buf->writeBytes(0, resp, xfer) != xfer)) {
                    status = kIOReturnUnderrun;
                    xfer = 0;
                }
            } else {
                xfer = ioLen;
            }
        }
        IOLockLock(qLock);
        if (!devices.current(camIdx, epoch)) {
            IOLockUnlock(qLock);
            return kIOReturnNoDevice;
        }
        if (setConfig) cfgVal[camIdx] = config;
        if (setProbe) probeState[camIdx] = probe;
        if (setCommit) commitState[camIdx] = commit;
        IOLockUnlock(qLock);

        const uint32_t slot = (gUvcStats.ctrlReqs - 1u) & 3u;
        uint64_t rawSetup = 0;
        memcpy(&rawSetup, s, sizeof(rawSetup));
        gUvcStats.lastSetup[slot] = rawSetup;
        gUvcStats.lastIoLen[slot] = ioLen;
        gUvcStats.lastXfer[slot]  = xfer;
        gUvcStats.lastSt[slot]    = status;

        uvc_req_set_status(req, status);
        uvc_req_set_bytes_transferred(req, xfer);
        uvc_req_set_timestamp(req, mach_absolute_time());

        // Complete asynchronously on our workloop thread AFTER HC_IO_GATED returns kIOReturnSuccess
        // so synchronous IOUSBHostPipe::controlRequest() callers never race or recurse on the gate!
        IOLockLock(qLock);
        if (ctrlDoneCnt < kMaxQueue) {
            ctrlDoneQ[ctrlDoneCnt++] = req;
            IOLockUnlock(qLock);
        } else {
            IOLockUnlock(qLock);
            uvc_req_complete(req);
            gUvcStats.ctrlDone++;
        }
        return kIOReturnSuccess;
    }

    IOReturn HC_IO_GATED(void *req) override {
        if (!req) return kIOReturnBadArgument;
        IOService *dev = uvc_req_get_device(req);
        uint32_t epoch;
        const uint32_t camIdx = camForDevice(dev, dev ? uvc_dev_get_address(dev) : 0u, epoch);
        if (camIdx >= kOpdCamCount) return kIOReturnNoDevice;
        void *pipe = uvc_req_get_pipe(req);
        const auto *ep = pipe ? static_cast<const uint8_t *>(uvc_pipe_get_ep_desc(pipe, 0)) : nullptr;
        const uint8_t epAddr = ep ? ep[2] : 0u;
        const uint8_t epAttr = ep ? (ep[3] & 0x03u) : 0u;

        // Control endpoint (EP0 or transfer type Control = 0): AppleUSBIORequest::getRequest() points inline at req+528
        if (!ep || (epAddr & 0x0fu) == 0u || epAttr == 0u) {
            if (ep && ((epAddr & 0x0fu) || epAttr)) return kIOReturnBadArgument;
            const auto *setup = static_cast<const UsbSetupPacket *>(uvc_req_get_setup(req));
            if (!setup) return kIOReturnBadArgument;
            return handleControl(req, camIdx, epoch, setup);
        }

        const bool isBulk = epAddr == 0x81u && epAttr == 2u;
        // The status endpoint waits for an event or an explicit abort.
        if (!isBulk && !(epAddr == 0x82u && epAttr == 3u)) return kIOReturnUnsupported;

        IOLockLock(qLock);
        if (qCount >= kMaxQueue) {
            IOLockUnlock(qLock);
            uvc_req_set_status(req, kIOReturnNoResources);
            uvc_req_set_bytes_transferred(req, 0);
            uvc_req_complete(req);
            return kIOReturnSuccess;
        }
        if (!devices.current(camIdx, epoch)) {
            IOLockUnlock(qLock);
            return kIOReturnNoDevice;
        }
        queue[qCount++] = QueuedReq{req, pipe, epoch, uint8_t(camIdx), isBulk};
        if (isBulk) gUvcStats.bulkReqs++;
        bool needStartThread = isBulk && !streamerRunning;
        if (needStartThread) {
            streamerRunning = true;
            streamerStop = false;
            thread_t thr = nullptr;
            if (kernel_thread_start(bulkStreamerEntry, this, &thr) == KERN_SUCCESS) {
                thread_deallocate(thr);
            } else {
                --qCount;
                streamerRunning = false;
                IOLockUnlock(qLock);
                return kIOReturnNoResources;
            }
        }
        IOLockUnlock(qLock);
        return kIOReturnSuccess;
    }

    void abortPipeReqs(void *pipe, IOReturn status, uint32_t camera = kOpdCamCount) {
        void *toAbort[kMaxQueue];
        size_t nAbort = 0;

        IOLockLock(qLock);
        size_t dst = 0;
        for (size_t i = 0; i < qCount; ++i) {
            if ((!pipe || queue[i].pipe == pipe) &&
                (camera == kOpdCamCount || queue[i].camIdx == camera)) {
                toAbort[nAbort++] = queue[i].req;
            } else {
                queue[dst++] = queue[i];
            }
        }
        qCount = dst;
        IOLockUnlock(qLock);

        for (size_t i = 0; i < nAbort; ++i) {
            gUvcStats.bulkAborts++;
            uvc_req_set_status(toAbort[i], status);
            uvc_req_set_bytes_transferred(toAbort[i], 0);
            IOService *dev = uvc_req_get_device(toAbort[i]);
            IOWorkLoop *wl = dev ? dev->getWorkLoop() : nullptr;
            if (wl && !wl->inGate()) {
                IOLockLock(qLock);
                if (ctrlDoneCnt < kMaxQueue) {
                    ctrlDoneQ[ctrlDoneCnt++] = toAbort[i];
                    IOLockUnlock(qLock);
                    continue;
                }
                IOLockUnlock(qLock);
            }
            uvc_req_complete(toAbort[i]);
        }
    }

    IOReturn HC_ABORT_PIPE_GATED(void *pipe, IOReturn status, IOService *) override {
        abortPipeReqs(pipe, status ? status : kIOReturnAborted);
        return kIOReturnSuccess;
    }
    IOReturn HC_CLEAR_PIPE_STALL_GATED(void *) override { return kIOReturnSuccess; }
    IOReturn HC_SUSPEND_PIPES_GATED(void *) override { return kIOReturnSuccess; }
    IOReturn HC_RESUME_PIPES_GATED(void *) override { return kIOReturnSuccess; }
    IOReturn HC_ADJUST_PIPE_GATED(void *, void *) override { return kIOReturnSuccess; }
    IOReturn HC_CLOSE_PIPE_GATED(void *pipe) override {
        abortPipeReqs(pipe, kIOReturnAborted);
        return kIOReturnSuccess;
    }
    IOReturn HC_ENABLE_STREAMS_GATED(void *) override { return kIOReturnUnsupported; }
    IOReturn HC_DISABLE_STREAMS_GATED(void *) override { return kIOReturnUnsupported; }
    IOReturn HC_CREATE_STREAM_GATED(void *, void *, uint32_t, void **) override { return kIOReturnUnsupported; }
    IOReturn HC_ABORT_STREAM_GATED(void *, IOReturn) override { return kIOReturnUnsupported; }
    IOReturn HC_CLOSE_STREAM_GATED(void *) override { return kIOReturnUnsupported; }
    void *HC_GET_DMA_COMMAND(uint32_t, uint32_t) override { return nullptr; }
    bool HC_FILTER_OCCURRED(void *) override { return false; }
    void HC_INTERRUPT_OCCURRED(void *, int) override {}
    uint64_t HC_GET_RAW_MICROFRAME() override { return nowMicroframes(); }
    uint64_t HC_MAKE_MICROFRAME(uint64_t frame, uint64_t) const override { return frame; }
    IOReturn HC_GEN_REF_MICROFRAME(uint64_t &out) override {
        out = nowMicroframes();
        return kIOReturnSuccess;
    }

    bool popBulkReq(QueuedReq &out, bool retire) {
        IOLockLock(qLock);
        for (size_t i = 0; i < qCount; ++i) {
            if (queue[i].isBulk) {
                out = queue[i];
                for (size_t j = i + 1; j < qCount; ++j) queue[j - 1] = queue[j];
                --qCount;
                IOLockUnlock(qLock);
                return true;
            }
        }
        if (retire) streamerRunning = false;
        IOLockUnlock(qLock);
        return false;
    }

    static void bulkStreamerEntry(void *arg, wait_result_t) {
        static_cast<PadVirtualUvcController *>(arg)->bulkStreamerLoop();
        thread_terminate(current_thread());
    }

    void bulkStreamerLoop() {
        if (!yuy2Buf) yuy2Buf = static_cast<uint8_t *>(IOMallocData(kUvcFrameBytes * kOpdCamCount));
        if (!yuy2Buf) {
            IOLockLock(qLock);
            streamerRunning = false;
            IOLockUnlock(qLock);
            abortPipeReqs(nullptr, kIOReturnNoMemory);
            return;
        }

        uint32_t openCam = UINT32_MAX;
        uint32_t lastSeq = 0;
        nx769j::UvcDeviceFrame<nx769j::UvcFrame> frames[kOpdCamCount]{};
        uint32_t idleTicks = 0;

        while (!streamerStop) {
            QueuedReq qr{};
            const bool retire = idleTicks >= 250;
            if (retire && openCam < kOpdCamCount) {
                opd2404_camera_stream_close(openCam);
                gUvcStats.streamCloses++;
                openCam = UINT32_MAX;
            }
            if (!popBulkReq(qr, retire)) {
                if (retire) return;
                ++idleTicks;
                IOSleep(2);
                continue;
            }
            idleTicks = 0;

            IOMemoryDescriptor *buf = uvc_req_get_buffer(qr.req);
            const uint32_t reqLen = uvc_req_get_io_length(qr.req);
            auto &frame = frames[qr.camIdx].frame;
            auto *pixels = yuy2Buf + qr.camIdx * kUvcFrameBytes;
            IOReturn status = buf && reqLen > 12 ? kIOReturnSuccess : kIOReturnBadArgument;
            if (!current(qr)) status = kIOReturnAborted;
            // A new device must never drain a previous attachment's frame.
            if (status == kIOReturnSuccess && frames[qr.camIdx].changed(qr.epoch) &&
                openCam == qr.camIdx) openCam = UINT32_MAX;
            // The shared IFE only switches at capture boundaries. Each port
            // drains its previously captured frame independently.
            if (status == kIOReturnSuccess && frame.empty()) {
                if (openCam != qr.camIdx) {
                    if (openCam < kOpdCamCount) {
                        opd2404_camera_stream_close(openCam);
                        gUvcStats.streamCloses++;
                    }
                    openCam = UINT32_MAX;
                    lastSeq = 0;
                    if (!opd2404_camera_stream_open(qr.camIdx)) {
                        openCam = qr.camIdx;
                        gUvcStats.streamOpens++;
                    }
                }
                if (openCam != qr.camIdx ||
                    opd2404_camera_stream_grab_yuy2(openCam, pixels, &lastSeq)) {
                    status = kIOReturnNotResponding;
                } else {
                    uint64_t ns = 0;
                    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
                    frame.begin(uint32_t((ns / 1000ULL) * 48ULL));
                }
            }
            uint32_t xfer = 0;
            if (status == kIOReturnSuccess && !current(qr)) status = kIOReturnAborted;
            if (status == kIOReturnSuccess) {
                xfer = frame.send(buf, reqLen, pixels, uint16_t((nowMicroframes() >> 3) & 0x7ffu));
                if (!xfer) status = kIOReturnUnderrun;
                else if (frame.empty()) gUvcStats.bulkFramesSent++;
            }

            uvc_req_set_status(qr.req, status);
            uvc_req_set_bytes_transferred(qr.req, xfer);
            uvc_req_set_timestamp(qr.req, mach_absolute_time());
            completeReqOnWorkLoop(qr.req);
        }

        if (openCam < kOpdCamCount) {
            opd2404_camera_stream_close(openCam);
            gUvcStats.streamCloses++;
        }

        IOLockLock(qLock);
        streamerRunning = false;
        IOLockUnlock(qLock);
    }
};

OSDefineMetaClassAndStructors(PadVirtualUvcController, AppleUSBHostController)

extern "C" void pad_virtual_uvc_static_init(void) __asm__("__GLOBAL__sub_I_PadVirtualUvc.cpp");

static PadVirtualUvcController *gUvcController;

extern "C" void opd2404_uvc_start(void)
{
    uint32_t expected = 0;
    if (!__atomic_compare_exchange_n(&gUvcStarted, &expected, 1u, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
        return;

    gUvcStats.stage = 1;
    auto routes = nx769j::uvcPorts(opd2404_camera_is_present(kOpdCamRear),
                                   opd2404_camera_is_present(kOpdCamFront));
    const auto failure = nx769j::prepareUvc(routes, OSKextLoadKextWithIdentifier, gUvcStats.loadStatus);
    if (failure) { gUvcStats.stage = failure; return; }
    void *handle = OSMetaClass::preModLoad(g_kernel_kmod_info.name);
    if (!handle) { gUvcStats.stage = 91; return; }
    pad_virtual_uvc_static_init();
    if (OSMetaClass::postModLoad(handle)) { gUvcStats.stage = 92; return; }

    IOService *platform = IOService::getPlatform();
    if (!platform) { gUvcStats.stage = 2; return; }

    // Create a clean powered platform nub so AppleUSBHostController::start(provider) joins IOPower cleanly
    IOService *nub = new IOService;
    if (!nub || !nub->init()) { OSSafeReleaseNULL(nub); gUvcStats.stage = 3; return; }
    nub->setName("opd2404-virtual-uvc");
    if (!nub->attach(platform) || !nub->start(platform)) {
        nub->detach(platform);
        nub->release();
        gUvcStats.stage = 4;
        return;
    }
    static IOPMPowerState kNubStates[2] = {
        {1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0},
        {1, kIOPMDeviceUsable, kIOPMPowerOn, 0, 0, 0, 0, 0, 0, 0, 0, 0},
    };
    nub->PMinit();
    platform->joinPMtree(nub);
    if (nub->registerPowerDriver(nub, kNubStates, 2) == kIOReturnSuccess) {
        nub->makeUsable();
        nub->changePowerStateTo(1);
        nub->changePowerStateToPriv(1);
    }

    auto *hc = new PadVirtualUvcController;
    if (!hc) { gUvcStats.stage = 5; return; }

    OSDictionary *props = OSDictionary::withCapacity(6);
    if (props) {
        OSData *pc = OSData::withBytes(&routes.count, sizeof(routes.count));
        OSNumber *loc = OSNumber::withNumber(nx769j::UvcPorts::controller, 32);
        if (pc)  { props->setObject("port-count", pc); pc->release(); }
        if (loc) { props->setObject("locationID", loc); loc->release(); }
    }

    if (!hc->init(props)) {
        OSSafeReleaseNULL(props);
        hc->release();
        gUvcStats.stage = 6;
        return;
    }
    OSSafeReleaseNULL(props);
    hc->routes = routes;
    hc->setName("PadVirtualUvcController");

    if (!hc->attach(nub)) {
        hc->release();
        gUvcStats.stage = 7;
        return;
    }
    if (!hc->start(nub)) {
        hc->detach(nub);
        hc->release();
        gUvcStats.stage = 8;
        return;
    }
    hc->registerService();
    gUvcController = hc;
    gUvcStats.stage = 9;

    // On NX769J, IOPMrootDomain stays at CurrentPowerState=0, so IOPM never dispatches
    // power state transitions automatically. Run the balanced 3-step IOPM lifecycle
    // (WillChangeTo -> setPowerState -> DidChangeTo) on HC & Ports so _powerStateLockCount
    // stays balanced at 0 (no underflow!) and AppleUSBHostPort::reset(0, 0) runs cleanly!
    for (unsigned w = 0; w < 20 && hc->getPowerState() < 3; ++w) IOSleep(10);
    if (hc->getPowerState() < 3) {
        (void)hc->powerStateWillChangeTo(kIOPMPowerOn, 3, hc);
        gUvcStats.hcPwrRc = hc->setPowerState(3, hc);
        if (gUvcStats.hcPwrRc != kIOReturnSuccess && !nub->isOpen(hc)) {
            nub->open(hc);
            gUvcStats.hcPwrRc = hc->setPowerState(3, hc);
        }
        (void)hc->powerStateDidChangeTo(kIOPMPowerOn, 3, hc);
    } else {
        gUvcStats.hcPwrRc = kIOReturnSuccess;
    }
    IOSleep(40);
    // Serialize each virtual port's power-on -> reset -> device enumeration one at a time so
    // Port 2 (Front OV16A1Q) never contends with Port 1's (Rear S5KGN5SP03) async reset / addressLock
    // or idles before uvc_port_reset() runs.
    for (uint32_t i = 0; i < kOpdCamCount; ++i) {
        PadVirtualUvcPort *p = hc->ports[i];
        if (!p) continue;
        IOReturn prc = kIOReturnSuccess;
        if (p->getPowerState() < 3) {
            (void)p->powerStateWillChangeTo(kIOPMPowerOn, 3, p);
            prc = p->setPowerState(3, p);
            (void)p->powerStateDidChangeTo(kIOPMPowerOn, 3, p);
        }
        if (i == 0) gUvcStats.p0PwrRc = prc;
        IOReturn rrc = uvc_port_reset(p, 0, 0);
        IOService *dev = hc->copyCameraDevice(p->camIdx);
        for (int wait = 0; wait < 25 && !dev; ++wait) {
            if (wait == 10) {
                if (p->getPowerState() < 3) {
                    (void)p->powerStateWillChangeTo(kIOPMPowerOn, 3, p);
                    (void)p->setPowerState(3, p);
                    (void)p->powerStateDidChangeTo(kIOPMPowerOn, 3, p);
                }
                rrc = uvc_port_reset(p, 0, 0);
            }
            IOSleep(20);
            dev = hc->copyCameraDevice(p->camIdx);
        }
        if (i == 0) gUvcStats.p0ResetRc = rrc;
        else if (i == 1) gUvcStats.p1ResetRc = rrc;

        if (!dev) continue;
        IOReturn drc = kIOReturnSuccess;
        if (dev->getPowerState() < 2) {
            (void)dev->powerStateDidChangeTo(kIOPMPowerOn, 3, p);
            drc = dev->setPowerState(2, dev);
        }
        if (i == 0) gUvcStats.d0PwrRc = drc;
        else if (i == 1) gUvcStats.d1PwrRc = drc;
        dev->release();
        // Let this device's GET_DESCRIPTOR / SET_CONFIGURATION control transfers settle before next port
        IOSleep(80);
    }
    gUvcStats.stage = gUvcStats.devicesCreated ? 10 : 96;
}

extern "C" size_t opd2404_uvc_report(char *dst, size_t cap)
{
    if (!dst || !cap) return 0;
    const unsigned long hcPwr = gUvcController ? gUvcController->getPowerState() : 99ul;
    const unsigned long p0Pwr = (gUvcController && gUvcController->ports[0]) ? gUvcController->ports[0]->getPowerState() : 99ul;
    int n = snprintf(dst, cap,
        "uvc: stage=%u pwr=%lu/%lu prc=0x%x/0x%x rrc=0x%x/0x%x drc=0x%x/0x%x ports=%u devs=%u pipes=%u "
        "ctrl=%u/%u probe=%u commit=%u bulk=%u frames=%u aborts=%u open=%u close=%u "
        "c0=(0x%llx,%u->%u,0x%x) c1=(0x%llx,%u->%u,0x%x) load=0x%x\n",
        gUvcStats.stage, hcPwr, p0Pwr,
        unsigned(gUvcStats.hcPwrRc), unsigned(gUvcStats.p0PwrRc),
        unsigned(gUvcStats.p0ResetRc), unsigned(gUvcStats.p1ResetRc),
        unsigned(gUvcStats.d0PwrRc), unsigned(gUvcStats.d1PwrRc),
        gUvcStats.portsCreated, gUvcStats.devicesCreated, gUvcStats.pipesCreated,
        gUvcStats.ctrlReqs, gUvcStats.ctrlDone, gUvcStats.uvcProbeReqs, gUvcStats.uvcCommitReqs,
        gUvcStats.bulkReqs, gUvcStats.bulkFramesSent, gUvcStats.bulkAborts,
        gUvcStats.streamOpens, gUvcStats.streamCloses,
        (unsigned long long)gUvcStats.lastSetup[0], gUvcStats.lastIoLen[0], gUvcStats.lastXfer[0], unsigned(gUvcStats.lastSt[0]),
        (unsigned long long)gUvcStats.lastSetup[1], gUvcStats.lastIoLen[1], gUvcStats.lastXfer[1], unsigned(gUvcStats.lastSt[1]),
        unsigned(gUvcStats.loadStatus));
    return n > 0 ? (size_t(n) < cap ? size_t(n) : cap - 1) : 0;
}
