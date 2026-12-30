// SPDX-License-Identifier: BSD-2-Clause-Patent
// Run after Data installation, independently of display and storage startup.
#include <IOKit/IOLib.h>
#include <kern/thread.h>
#include <kern/task.h>
#include <sys/systm.h>
#include <sys/proc.h>
#include <sys/vnode.h>
#include <sys/uio.h>
#include <sys/fcntl.h>
#include <sys/kauth.h>
#include <libkern/crypto/sha2.h>
#include "WifiPlatform.h"
#include "WifiNet.h"
#include "Nx769jWifiProvider.h"
#include "../firmware/charger/owner/NxRailReport.h"

extern "C" volatile int native_gpu_addon_stage;

namespace {
using namespace nx_wifi;
using transport::Resources;
using transport::Blob;
struct File {
    const char *path;
    unsigned size;
    uint8_t digest[32];
    Blob Resources::*field;
};
constexpr File files[] = {
#include "Nx769jWifiFiles.inc"
};
static_assert(sizeof(files) / sizeof(File) == 4);
unsigned launched, pending;

// The loader populates this inert, file-backed report only on the physical
// XNU path. Do not use a provider cache as a WCN, camera or PCIe grant.
alignas(64) volatile NX_RAIL_REPORT railReport = {NX_RAIL_TAG, 0, 0, 0, 0, {}};

void reportRails() {
    const bool valid = NxRailValid(&railReport);
    printf("NX769J RAIL cache result=%u count=%u valid=%u status=0x%llx gen=%llu\n",
           railReport.Result, railReport.Count, unsigned(valid), railReport.Status, railReport.Epoch);
    if (!valid) return;
    for (unsigned i = 0; i < NX_RAIL_WORDS; ++i) {
        const auto &s = railReport.Samples[i];
        printf("NX769J RAIL word=%u addr=0x%x state=%u cached=%u/%u active=%u/%u dirty=%u flight=%u\n",
               i, s.Address, s.State, s.CachedPresent, s.CachedPresent ? s.Cached : 0,
               s.ActivePresent, s.ActivePresent ? s.Active : 0, s.Dirty, s.InFlight);
    }
}

int load(const File &file, Blob &out) {
    vfs_context_t ctx = vfs_context_kernel();
    vnode_t vp = nullptr;
    int error = vnode_open(file.path, FREAD | O_NOFOLLOW_ANY, 0, 0, &vp, ctx);
    if (error) return error;
    vnode_attr attr;
    VATTR_INIT(&attr);
    VATTR_WANTED(&attr, va_data_size);
    error = vnode_getattr(vp, &attr, ctx);
    if (!error && (vnode_vtype(vp) != VREG || !VATTR_IS_SUPPORTED(&attr, va_data_size) ||
                   attr.va_data_size != file.size)) error = EINVAL;
    uint8_t *buffer = nullptr;
    if (!error) {
        buffer = static_cast<uint8_t *>(IOMallocData(file.size));
        if (!buffer) error = ENOMEM;
    }
    if (!error) {
        int resid = 0;
        error = vn_rdwr(UIO_READ, vp, reinterpret_cast<caddr_t>(buffer), int(file.size), 0,
                        UIO_SYSSPACE, IO_NOAUTH, vfs_context_ucred(ctx), &resid, vfs_context_proc(ctx));
        if (!error && resid) error = EIO;
    }
    vnode_close(vp, FREAD, ctx);
    if (!error) {
        SHA256_CTX state;
        uint8_t digest[32];
        SHA256_Init(&state);
        SHA256_Update(&state, buffer, file.size);
        SHA256_Final(digest, &state);
        if (memcmp(digest, file.digest, sizeof(digest))) error = EAUTH;
    }
    if (!error) out = {buffer, file.size};
    else if (buffer) IOFreeData(buffer, file.size);
    return error;
}

void wake() {
    if (!__atomic_exchange_n(&pending, 1u, __ATOMIC_RELEASE)) thread_wakeup(event_t(&pending));
}

void waitRadio(unsigned ms) {
    if (!ms || __atomic_exchange_n(&pending, 0u, __ATOMIC_ACQUIRE)) return;
    if (assert_wait_timeout(event_t(&pending), THREAD_UNINT, ms, NSEC_PER_MSEC) != THREAD_WAITING) return;
    // Close the window between consuming the signal and arming the wait.
    if (__atomic_exchange_n(&pending, 0u, __ATOMIC_ACQUIRE)) clear_wait(current_thread(), THREAD_AWAKENED);
    else thread_block(THREAD_CONTINUE_NULL);
}

void worker(void *, wait_result_t) {
    Resources fw{};
    for (unsigned i = 0; i < 180 && native_gpu_addon_stage < 1; ++i) IOSleep(500);
    int error = native_gpu_addon_stage < 1 ? ETIMEDOUT : 0;
    unsigned count = 0;
    for (const auto &file : files) {
        if (error) break;
        error = load(file, fw.*file.field);
        if (!error) ++count;
    }
    Result state = error ? Result::Invalid : platform::start(fw, wake, net::events());
    printf("NX769J WIFI worker files=%u error=%d result=%u stage=%s\n",
           count, error, unsigned(state), platform::status());
    bool attached = false;
    while (state == Result::Ok) {
        unsigned delay = 0;
        state = step(delay);
        if (state != Result::Ok) break;
        if (!attached && stationReady()) {
            error = net::attach(wake);
            printf("NX769J WIFI worker station=1 attach=%d\n", error);
            if (error) {
                state = stop();
                break;
            }
            attached = true;
        }
        if (attached) net::service();
        waitRadio(delay);
    }
    if (state != Result::Quarantined) {
        for (const auto &file : files) {
            auto &blob = fw.*file.field;
            if (blob.data) IOFreeData(const_cast<uint8_t *>(blob.data), blob.bytes);
        }
    }
    printf("NX769J WIFI worker exit=%u attach=%u error=%d\n", unsigned(state), unsigned(attached), error);
    thread_terminate(current_thread());
}
} // namespace

extern "C" void nx769j_wifi_start() {
    if (__atomic_exchange_n(&launched, 1u, __ATOMIC_ACQ_REL)) return;
    // A rejected baseline prevents worker creation. Report the loader result first.
    reportRails();
    const char *why = nullptr;
    if (!provider::install(&railReport, &why)) {
        printf("NX769J WIFI provider fail=%s\n", why ? why : provider::status());
        return;
    }
    thread_t thread = nullptr;
    kern_return_t kr = kernel_thread_start(worker, nullptr, &thread);
    if (kr == KERN_SUCCESS) thread_deallocate(thread);
    else printf("NX769J WIFI worker create=%d\n", kr);
}

extern "C" {
void (*nx769j_wifi_late)(void) = nx769j_wifi_start;
}
