// SPDX-License-Identifier: BSD-2-Clause-Patent
// Run the controller admission, request and detach paths with host USB objects.
#include "../Nx769jUvc.h"
#include "../Nx769jStream.h"
#include <cassert>
#include <cstdio>
#include <cstring>
#include <initializer_list>

using IOReturn = int;
enum : IOReturn {
    kIOReturnSuccess = 0, kIOReturnNoDevice, kIOReturnBadArgument,
    kIOReturnUnsupported, kIOReturnUnderrun, kIOReturnNotResponding,
    kIOReturnNoResources, kIOReturnAborted
};
struct IOLock { bool held = false; };
static IOLock lock;
static void IOLockLock(IOLock *l) { assert(l == &lock && !l->held); l->held = true; }
static void IOLockUnlock(IOLock *l) { assert(l == &lock && l->held); l->held = false; }
struct IOWorkLoop { bool inGate() const { return true; } };
struct IOService {
    uint16_t addr = 0;
    void retain() {}
    void release() {}
    IOWorkLoop *getWorkLoop() { assert(!lock.held); return nullptr; }
};
struct PadVirtualUvcPort {};
struct IOMemoryDescriptor {
    uint8_t data[256]{};
    uint32_t readable = 256, writable = 256;
    void (*onRead)() = nullptr;
    uint32_t readBytes(unsigned off, void *dst, uint32_t n) {
        assert(!lock.held && off == 0 && n <= sizeof(data));
        if (onRead) onRead();
        if (n > readable) n = readable;
        memcpy(dst, data, n);
        return n;
    }
    uint32_t writeBytes(unsigned off, const void *src, uint32_t n) {
        assert(!lock.held && off == 0 && n <= sizeof(data));
        if (n > writable) n = writable;
        memcpy(data, src, n);
        return n;
    }
};

#include "UvcTypes.inc"

struct Req {
    IOService *dev;
    UsbSetupPacket setup{};
    IOMemoryDescriptor buf{};
    uint32_t len = 0, xfer = 0;
    void *pipe = nullptr;
    bool hasSetup = true;
    unsigned done = 0;
    int status = 0;
};
static Req &request(void *p) { return *static_cast<Req *>(p); }
static IOService *uvc_req_get_device(void *p) { return request(p).dev; }
static uint16_t uvc_dev_get_address(IOService *d) { return d->addr; }
static void *uvc_req_get_pipe(void *p) { return request(p).pipe; }
static const void *uvc_pipe_get_ep_desc(void *p, uint32_t) { return p; }
static const void *uvc_req_get_setup(void *p) { return request(p).hasSetup ? &request(p).setup : nullptr; }
static IOMemoryDescriptor *uvc_req_get_buffer(void *p) { return &request(p).buf; }
static uint32_t uvc_req_get_io_length(void *p) { return request(p).len; }
static void uvc_req_set_status(void *p, int s) { request(p).status = s; }
static void uvc_req_set_bytes_transferred(void *p, uint32_t n) { request(p).xfer = n; }
static void uvc_req_set_timestamp(void *, uint64_t) {}
static void uvc_req_complete(void *p) { assert(!lock.held && ++request(p).done == 1); }
static uint64_t mach_absolute_time() { return 100; }
using thread_t = void *;
constexpr int KERN_SUCCESS = 0;
static int kernel_thread_start(void (*)(void *, int), void *, thread_t *) { return KERN_SUCCESS; }
static void thread_deallocate(thread_t) {}
static unsigned closes[kOpdCamCount]{};
extern "C" void opd2404_camera_stream_close(uint32_t cam) {
    assert(!lock.held && cam < kOpdCamCount);
    ++closes[cam];
}

struct Controller {
    IOService *next = nullptr;
    IOService *HC_CREATE_IOUSB_DEVICE(uint32_t, uint16_t addr, uint32_t) {
        assert(!lock.held && next);
        next->addr = addr;
        return next;
    }
    static void bulkStreamerEntry(void *, int) {}
    #include "UvcHandlers.inc"

    void connect(unsigned port, IOService *d) {
        next = d;
        assert(HC_CREATE_DEVICE(kUsbSpeedHigh, port, 0) == d);
    }
    int submit(Req &r) {
        assert(!ctrlDoneCnt && !r.done);
        const int rc = HC_IO_GATED(&r);
        assert(!lock.held);
        if (rc != kIOReturnSuccess) {
            assert(!ctrlDoneCnt && !r.done);
            return rc;
        }
        assert(ctrlDoneCnt == 1 && ctrlDoneQ[0] == &r && !r.done);
        uvc_req_complete(ctrlDoneQ[--ctrlDoneCnt]);
        return r.status;
    }
};

static Controller hc;
static IOService rear, front, replacement;
static void configure(IOService *dev, uint8_t hint, uint16_t n) {
    Req set{dev, {0,9,1,0,0}}, commit{dev, {0x21,1,0x200,1,n}};
    assert(!hc.submit(set));
    commit.buf.data[0] = hint;
    commit.len = n;
    assert(!hc.submit(commit) && commit.xfer == n);
}
static unsigned value(IOService *dev, unsigned field) {
    Req get{dev};
    if (!field) get.setup = {0x80,8,0,0,1};
    else get.setup = {0xa1,0x81,uint16_t(field << 8),1,34};
    get.len = get.setup.wLength;
    assert(!hc.submit(get) && get.xfer == get.len);
    return get.buf.data[0];
}
static void reconnect() {
    assert(!hc.HC_DESTROY_DEVICE(&rear));
    hc.connect(1, &replacement);
}
static void testDetach() {
    configure(&rear, 7, 26);
    configure(&front, 9, 34);
    uint8_t irq[]{7,5,0x82,3,16,0,8}, bulk[]{7,5,0x81,2,0,2,0};
    Req pending[4]{{&rear},{&front},{&rear},{&front}};
    for (unsigned i = 0; i < 4; ++i) {
        pending[i].pipe = i < 2 ? irq : bulk;
        assert(!hc.HC_IO_GATED(&pending[i]));
    }
    assert(hc.qCount == 4);
    reconnect();
    printf("detach pending=%zu rear_done=%u,%u new_cfg=%u probe=%u commit=%u\n",
           hc.qCount, pending[0].done, pending[2].done, value(&replacement,0),
           value(&replacement,1), value(&replacement,2));
    assert(hc.qCount == 2 && closes[0] == 1 && !closes[1]);
    for (unsigned i : {0u, 2u}) {
        assert(pending[i].done == 1 && pending[i].status == kIOReturnAborted && !pending[i].xfer);
        assert(!pending[i+1].done);
    }
    assert(!value(&replacement,0) && value(&replacement,1)==1 && value(&replacement,2)==1);
    assert(value(&front,0)==1 && value(&front,1)==9 && value(&front,2)==9);
    assert(!hc.HC_DESTROY_DEVICE(&front));
    assert(!hc.qCount && pending[1].done && pending[3].done);
}
static void testLength() {
    Req shortGet{&rear, {0x80,6,0x200,0,9}};
    shortGet.len = sizeof(kConfigDesc);
    memset(shortGet.buf.data, 0xcd, sizeof(shortGet.buf.data));
    assert(!hc.submit(shortGet));
    printf("GET_DESCRIPTOR requested=9 available=182 xfer=%u\n", shortGet.xfer);
    assert(shortGet.xfer == 9 && shortGet.buf.data[9] == 0xcd);
    Req shortSet{&rear, {0x21,1,0x100,1,34}};
    shortSet.len = 26;
    assert(hc.submit(shortSet) == kIOReturnBadArgument);
    Req padded{&rear, {0x21,1,0x100,1,26}};
    padded.len = 34;
    padded.buf.readable = 26;
    padded.buf.data[0] = 13;
    assert(!hc.submit(padded) && padded.xfer == 26 && value(&rear,1) == 13);
    Req broken{&rear, {0x21,1,0x100,1,26}};
    broken.len = 26;
    broken.buf.readable = 25;
    assert(hc.submit(broken) == kIOReturnBadArgument && value(&rear,1) == 13);
    Req noConfig{&rear, {0,9,2,0,0}};
    assert(hc.submit(noConfig) != kIOReturnSuccess && !value(&rear,0));
}
static void testRace() {
    Req stale{&rear, {0x21,1,0x200,1,34}};
    stale.len = 34;
    stale.buf.data[0] = 77;
    stale.buf.onRead = reconnect;
    int rc = hc.submit(stale);
    printf("late commit status=%d new_hint=%u\n", rc, value(&replacement,2));
    assert(rc == kIOReturnNoDevice && value(&replacement,2)==1 && value(&replacement,1)==1);
}
static void testEndpoints() {
    Req bad{&rear};
    bad.hasSetup = false;
    int rc = hc.HC_IO_GATED(&bad);
    printf("missing setup status=%d queued=%zu\n", rc, hc.qCount);
    assert(rc == kIOReturnBadArgument && hc.qCount == 0);
    uint8_t ep[]{7,5,0x83,3,16,0,8};
    bad.pipe = ep;
    for (unsigned i=0; i<3; ++i) {
        assert(hc.HC_IO_GATED(&bad) != kIOReturnSuccess && !hc.qCount);
        ep[2] = uint8_t(0x81 + i);
        ep[3] = i ? 2 : 3;
    }
}

int main(int argc, char **argv) {
    assert(argc == 2);
    setbuf(stdout, nullptr);
    hc.qLock = &lock;
    hc.routes = nx769j::uvcPorts(true,true);
    for (unsigned i=0; i<kOpdCamCount; ++i)
        hc.probeState[i] = hc.commitState[i] = defaultProbeCommit();
    hc.connect(1, &rear);
    hc.connect(2, &front);
    if (!strcmp(argv[1],"detach")) testDetach();
    else if (!strcmp(argv[1],"length")) testLength();
    else if (!strcmp(argv[1],"race")) testRace();
    else if (!strcmp(argv[1],"endpoints")) testEndpoints();
    else return 1;
}
