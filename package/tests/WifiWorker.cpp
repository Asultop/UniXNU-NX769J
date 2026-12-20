// SPDX-License-Identifier: BSD-2-Clause-Patent
// The Python fixture removes only XNU includes from the production translation unit.
#include <cassert>
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include "WifiPlatform.h"
#include "WifiNet.h"

#ifdef _WIN32
#include <windows.h>
#include <wincrypt.h>
using caddr_t = char *;
struct SHA256_CTX { const uint8_t *data; unsigned size; };
void SHA256_Init(SHA256_CTX *c) { *c = {}; }
void SHA256_Update(SHA256_CTX *c, const uint8_t *data, unsigned size) { *c = {data, size}; }
void SHA256_Final(uint8_t *out, SHA256_CTX *c) {
    DWORD bytes = 32;
    assert(CryptHashCertificate2(L"SHA256", 0, nullptr, c->data, c->size, out, &bytes) && bytes == 32);
}
#else
#define OPENSSL_API_COMPAT 0x10100000L
#include <openssl/sha.h>
#endif

extern "C" { volatile int native_gpu_addon_stage; }
namespace {
enum Fault { None, Open, Attr, Type, Unsupported, Size, Alloc, Read, Short, Digest,
             Timeout, Start, Attach, Quarantine, Create, Provider };
struct Fixture {
    Fault fault;
    unsigned opens, closes, sleeps, starts, steps, signal, arms, cleared, blocks;
    bool providerCalled;
    uint8_t *live[4];
    std::string order;
    void (*wake)();
} f;

using vnode_t = const char *;
using vfs_context_t = int;
constexpr int FREAD = 1, O_NOFOLLOW_ANY = 2, VREG = 3, UIO_READ = 4, UIO_SYSSPACE = 5,
              IO_NOAUTH = 6, EAUTH = 80;
struct vnode_attr { bool wanted; unsigned va_data_size; };
#define VATTR_INIT(a) (*(a) = {})
#define VATTR_WANTED(a, field) ((a)->wanted = true)
#define VATTR_IS_SUPPORTED(a, field) ((a)->wanted && f.fault != Unsupported)
int vfs_context_kernel() { return 7; }
int vfs_context_ucred(int ctx) { assert(ctx == 7); return 8; }
int vfs_context_proc(int ctx) { assert(ctx == 7); return 9; }
int vnode_open(const char *path, int flags, int mode, int options, vnode_t *out, int ctx) {
    static const char *names[] = {"amss.bin", "m3.bin", "board.bin", "regdb.bin"};
    assert(f.opens < 4 && path == std::string("/private/var/ngpu/firmware/ath12k/WCN7850/hw2.0/") + names[f.opens]);
    assert(flags == (FREAD | O_NOFOLLOW_ANY) && !mode && !options && ctx == 7);
    ++f.opens;
    if (f.fault == Open) return ENOENT;
    *out = path;
    return 0;
}
int vnode_getattr(vnode_t vp, vnode_attr *attr, int ctx) {
    assert(vp && ctx == 7 && attr->wanted);
    attr->va_data_size = 16 + f.opens + (f.fault == Size);
    return f.fault == Attr ? EACCES : 0;
}
int vnode_vtype(vnode_t) { return f.fault == Type ? 0 : VREG; }
void vnode_close(vnode_t vp, int flags, int ctx) {
    assert(vp && flags == FREAD && ctx == 7 && f.opens == f.closes + 1);
    ++f.closes;
}
void *IOMallocData(unsigned n) {
    assert(n == 16 + f.opens && f.opens <= 4 && !f.live[f.opens - 1]);
    if (f.fault == Alloc) return nullptr;
    return f.live[f.opens - 1] = new uint8_t[n];
}
void IOFreeData(void *p, unsigned n) {
    assert(n >= 17 && n <= 20 && p && p == f.live[n - 17] && f.closes >= n - 16);
    delete[] f.live[n - 17];
    f.live[n - 17] = nullptr;
}
int vn_rdwr(int op, vnode_t vp, caddr_t p, int n, int offset, int space, int flags,
            int cred, int *resid, int proc) {
    assert(op == UIO_READ && vp && !offset && space == UIO_SYSSPACE && flags == IO_NOAUTH);
    assert(cred == 8 && proc == 9 && n == 16 + int(f.opens) && !*resid);
    memset(p, int(f.opens), n);
    if (f.fault == Short) *resid = 1;
    if (f.fault == Digest && f.opens == 3) p[n - 1] ^= 1;
    return f.fault == Read ? EIO : 0;
}

using wait_result_t = int;
using kern_return_t = int;
using thread_t = Fixture *;
using event_t = unsigned *;
constexpr int THREAD_UNINT = 1, THREAD_WAITING = 2, THREAD_AWAKENED = 3,
              NSEC_PER_MSEC = 1000000, THREAD_CONTINUE_NULL = 0, KERN_SUCCESS = 0;
void IOSleep(int ms) {
    assert(ms == 500 && f.sleeps < 180);
    if (++f.sleeps == 2 && f.fault != Timeout) native_gpu_addon_stage = 1;
}
thread_t current_thread() { return &f; }
void thread_wakeup(event_t event) { assert(*event == 1); ++f.signal; }
int assert_wait_timeout(event_t event, int mode, unsigned ms, int scale) {
    assert(!*event && mode == THREAD_UNINT && ms == 10 && scale == NSEC_PER_MSEC);
    if (++f.arms == 1) f.wake(); // signal arrives between wait setup and thread_block
    return THREAD_WAITING;
}
void clear_wait(thread_t t, int state) { assert(t == &f && state == THREAD_AWAKENED); ++f.cleared; }
void thread_block(int cont) { assert(cont == THREAD_CONTINUE_NULL); ++f.blocks; }
void thread_terminate(thread_t t) { assert(t == &f); f.order += 'T'; }
void thread_deallocate(thread_t t) { assert(t == &f); f.order += 'D'; }
int kernel_thread_start(void (*fn)(void *, wait_result_t), void *arg, thread_t *out) {
    assert(!arg && !*out && ++f.starts == 1);
    if (f.fault == Create) return EAGAIN;
    *out = &f;
    fn(arg, 0);
    return KERN_SUCCESS;
}
} // namespace

#include "Worker.inc"

namespace nx_wifi::provider {
bool install(const volatile NX_RAIL_REPORT *report, const char **why) {
    assert(report && report->Tag == NX_RAIL_TAG);
    f.providerCalled = true;
    f.order += 'I';
    if (why) *why = "fixture-provider";
    return f.fault != Provider;
}
const char *status() { return "fixture-provider"; }
} // namespace nx_wifi::provider

namespace nx_wifi {
namespace net {
const nw_wifi_events &events() { static const nw_wifi_events e{}; return e; }
int attach(void (*wake)()) {
    assert(wake == f.wake && f.steps == 2);
    f.order += 'A';
    return f.fault == Attach ? ENXIO : 0;
}
void service() { f.order += 'N'; }
} // namespace net

const char *platform::status() { return "fixture"; }
Result platform::start(const transport::Resources &fw, void (*wake)(), const nw_wifi_events &events) {
    assert(&events == &net::events() && wake && f.opens == 4 && f.closes == 4);
    unsigned i = 0;
    for (auto b : {fw.amss, fw.m3, fw.board, fw.regdb}) {
        assert(b.data == f.live[i] && b.bytes == 17 + i && b.data[0] == i + 1);
        ++i;
    }
    f.order += 'P';
    f.wake = wake;
    return f.fault == Start ? Result::Power : Result::Ok;
}
bool stationReady() { f.order += 'R'; return f.steps >= 2; }
Result stop() { f.order += 'X'; return Result::Ok; }
Result step(unsigned &delay) {
    assert(!delay && f.steps < 4);
    f.order += 'S';
    if (++f.steps == 4) return f.fault == Quarantine ? Result::Quarantined : Result::Fault;
    if (f.steps == 1) { f.wake(); f.wake(); } // one pending signal, no sleep
    delay = 10;
    return Result::Ok;
}
} // namespace nx_wifi

void reset(Fault fault) {
    f = {};
    f.fault = fault;
    launched = pending = 0;
    f.providerCalled = false;
    native_gpu_addon_stage = 0;
}
void run(Fault fault, const char *order, unsigned opened) {
    reset(fault);
    nx769j_wifi_late();
    nx769j_wifi_start();
    if (fault == Provider) {
        assert(f.providerCalled && !f.starts && f.order == order && !f.opens && !f.closes);
        return;
    }
    assert(f.providerCalled && f.starts == 1 && f.order == order && f.opens == opened && f.closes == opened);
    if (fault == Timeout) assert(f.sleeps == 180);
    if (fault == None) assert(f.signal == 2 && f.arms == 2 && f.cleared == 1 && f.blocks == 1);
    for (auto *p : f.live) {
        assert(bool(p) == (fault == Quarantine));
        delete[] p; // only the fixture can reclaim quarantined allocations
    }
}
int main() {
    const int errors[] = {0, ENOENT, EACCES, EINVAL, EINVAL, EINVAL, ENOMEM, EIO, EIO, EAUTH};
    for (int fault = Open; fault <= Digest; ++fault) {
        reset(Fault(fault));
        const unsigned index = fault == Digest ? 2 : 0;
        f.opens = f.closes = index;
        Blob out{};
        assert(load(files[index], out) == errors[fault]);
        assert(!out.data && !out.bytes && !f.live[index]);
        assert(f.opens == index + 1 && f.closes == index + (fault != Open));
    }
    run(Provider, "I", 0);
    run(Create, "I", 0);
    run(Timeout, "ITD", 0);
    run(Digest, "ITD", 3);
    run(Start, "IPTD", 4);
    run(Attach, "IPSRSRAXTD", 4);
    run(None, "IPSRSRANSNSTD", 4);
    run(Quarantine, "IPSRSRANSNSTD", 4);
    puts("PASS: WifiWorker 9 VFS failures, 7 lifecycle cases");
}
