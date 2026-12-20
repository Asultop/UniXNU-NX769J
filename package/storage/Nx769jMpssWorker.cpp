// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J 24A446. This worker never runs under a storage or SMEM lock.
#include <IOKit/IOLib.h>
#include <IOKit/IODeviceMemory.h>
#include <libkern/libkern.h>
#include <libkern/crypto/sha2.h>
#include <mach/mach_time.h>
#include <mach/mach_vm.h>
#include <kern/task.h>
#include <kern/thread.h>
#include <pexpert/pexpert.h>
#include <vm/vm_kern.h>
#if __has_include(<vm/vm_kern_xnu.h>)
#include <vm/vm_kern_xnu.h>
#endif
#include <vm/vm_map.h>
#include "Nx769jMpssReader.h"
#include "Nx769jMpssHandoff.h"
#include "Nx769jMpssTarget.h"
#include "Nx769jMpssBoard.h"
#include "Nx769jMpssPowerIo.h"

extern "C" int native_ufs_part_read(uint32_t, uint64_t, uint32_t, void *);
extern "C" volatile uint32_t native_ufs_blocks_published;
extern "C" volatile int native_gpu_addon_stage;

namespace nx_mpss {
namespace {
enum { Empty, Installing, Registered, Started };
unsigned state;
Owner owner;
Board board;
Power<ModemIo> railOwner;
bool managed;

uint64_t clockMs() {
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    return ns / 1000000;
}

struct Budget {
    uint64_t start;
    unsigned sectors;
};

bool readBlocks(void *ctx, uint32_t lun, uint32_t lba, uint32_t count, void *to) {
    auto &budget = *static_cast<Budget *>(ctx);
    if (lun != 4 || !count || count > nx_modem::RunBlocks || !to ||
        native_ufs_blocks_published < 2 || clockMs() - budget.start > 60000) return false;
    // Return the host to UI and APFS clients between bursts. Never sleep
    // with an outstanding host request.
    if (budget.sectors >= 256) {
        IOSleep(1);
        budget.sectors = 0;
    }
    budget.sectors += count;
    return native_ufs_part_read(4, lba, count, to) != 0;
}

bool digest(const void *data, size_t bytes, uint8_t *out) {
    SHA384_CTX sha;
    SHA384_Init(&sha);
    auto *p = static_cast<const uint8_t *>(data);
    while (bytes) {
        const size_t n = bytes < (4u << 20) ? bytes : (4u << 20);
        SHA384_Update(&sha, p, n);
        p += n;
        bytes -= n;
        if (bytes) IOSleep(1);
    }
    SHA384_Final(out, &sha);
    return true;
}

// Read-only fallback. A high first sample does not count as a Ready edge.
void observe() {
    printf("NX769J MPSS resources count=10 valid=%u ro=1\n", unsigned(ModemIo::catalog()));
    const auto &region = nx769j_baseband_sm8650.smem;
    IODeviceMemory *mem = IODeviceMemory::withRange(region.base, region.size);
    IOMemoryMap *map = mem ? mem->map(kIOMapAnywhere | kIOMapReadOnly | kIOMapInhibitCache) : nullptr;
    OSSafeReleaseNULL(mem);
    nx769j_mpss_sample sample{};
    if (map && map->getVirtualAddress() && !(map->getVirtualAddress() & 3) &&
        map->getPhysicalAddress() == region.base && map->getLength() == region.size) {
        auto read = [](void *p, uint32_t off, uint32_t *value) -> int {
            if ((off & 3) || off > nx769j_baseband_sm8650.smem.size - 4) return 0;
            *value = static_cast<const volatile uint32_t *>(p)[off / 4];
            __asm__ volatile("dmb oshld" ::: "memory");
            return 1;
        };
        for (unsigned i = 0; i < 2; ++i) {
            if (i) IOSleep(100);
            const bool valid = nx769j_mpss_observe(read, reinterpret_cast<void *>(map->getVirtualAddress()), &sample);
            const bool cold = Edge::canPrepare(reinterpret_cast<const volatile uint32_t *>(map->getVirtualAddress()));
            printf("NX769J MPSS smem n=%u valid=%u slave=0x%x edge=%u rings=%u ipcrtr=%u cold=%u\n",
                   i, unsigned(valid), sample.slave, unsigned(sample.ready_edge), unsigned(sample.rings_valid),
                   unsigned(sample.ipcrtr_open_pending), unsigned(cold));
        }
    } else printf("NX769J MPSS smem unavailable\n");
    OSSafeReleaseNULL(map);
}

bool stage(bool registered, Target &target) {
    auto *reader = static_cast<Reader *>(IOMallocZero(sizeof(Reader)));
    if (!reader) return false;
    Budget budget{clockMs(), 0};
    const bool mounted = reader->mount(&budget, readBlocks);
    printf("NX769J MPSS media mount=%u phase=%u commands=%u\n", unsigned(mounted),
           unsigned(reader->phase), reader->commands);
    vm_offset_t memory = 0;
    constexpr size_t bytes = NX769J_MPSS_STAGE_BYTES;
    auto *w = mounted ? static_cast<nx769j_mpss_workspace *>(IOMallocData(sizeof(nx769j_mpss_workspace))) : nullptr;
    // Without a launch owner, stop at NX789J's read-only firmware inventory.
    // A later launch always mounts afresh and validates every segment.
    if (w && !registered) {
        const auto result = reader->inventory(w, digest);
        printf("NX769J MPSS inventory status=%u family=%u blocks=%u commands=%u ms=%llu metadata=%u stage=0 owner=0\n",
               unsigned(result), w->family, reader->blocks, reader->commands,
               static_cast<unsigned long long>(clockMs() - budget.start), unsigned(NxMpssUsable(&mpssRecord)));
        IOFreeData(w, sizeof(*w));
        IOFree(reader, sizeof(*reader));
        return false;
    }
    if (!w || kmem_alloc(kernel_map, &memory, bytes,
            static_cast<kma_flags_t>(KMA_KOBJECT | KMA_DATA | KMA_NOPAGEWAIT),
            VM_KERN_MEMORY_IOKIT) != KERN_SUCCESS) {
        if (w) IOFreeData(w, sizeof(*w));
        IOFree(reader, sizeof(*reader));
        if (mounted) printf("NX769J MPSS stage allocation failed\n");
        return false;
    }
    auto *image = reinterpret_cast<uint8_t *>(memory);
    const auto rc = reader->stage(w, image, bytes, digest);
    const bool sealed = rc == NxMpssOk && w->loads == 49 &&
        mach_vm_protect(kernel_map, memory, bytes, TRUE, VM_PROT_READ) == KERN_SUCCESS;
    printf("NX769J MPSS stage status=%u family=%u loads=%u blocks=%u commands=%u ms=%llu sealed=%u\n",
           unsigned(rc), w->family, w->loads, reader->blocks, reader->commands,
           static_cast<unsigned long long>(clockMs() - budget.start), unsigned(sealed));
    IOFree(reader, sizeof(*reader));
    bool launched = false;
    if (sealed) {
        const bool prepared = registered && (!board.registered() || board.prepare(owner, w->family));
        const auto &io = owner.edge;
        const bool linked = prepared && owner.family == w->family &&
            io.owns(io.context, io.generation, nullptr) == 1 && !nx769j_mpss_link_start(&io);
        // Require the same cold generation immediately before starting PAS.
        const bool submit = linked && io.owns(io.context, io.generation, nullptr) == 1;
        launched = target.prepare(*w, image, bytes, submit);
        if (linked && !launched) nx769j_mpss_link_stop();
    }
    kmem_free(kernel_map, memory, bytes);
    IOFreeData(w, sizeof(*w));
    return launched;
}

void worker(void *, wait_result_t) {
    // Wait for Data installation before competing with the signed root or
    // authenticated battery startup. The wait is off the boot path.
    for (unsigned i = 0; i < 240 && native_gpu_addon_stage < 1; ++i) IOSleep(500);
    const bool registered = owner.request != nullptr || board.registered();
    Target target(owner);
    if (!registered) observe();
    const bool launched = native_ufs_blocks_published >= 2 && stage(registered, target);
    printf("NX769J MPSS launch owner=%u started=%u\n", unsigned(registered), unsigned(launched));
    if (launched) {
        const uint64_t begin = clockMs();
        uint64_t lastDms = begin;
        uint32_t previous = UINT32_MAX;
        bool ready = false, handover = false;
        for (;;) {
            nx769j_mpss_status s{};
            const uint64_t now = clockMs();
            const int rc = nx769j_mpss_link_poll(now, &s);
            // Only the built-in board controller consumes proxy transitions.
            // Owners supplying their own endpoint keep their own lifecycle.
            if (!rc && managed && s.ready) {
                if ((!ready && !railOwner.request(Request::Ready)) ||
                    (s.handover && !handover && !railOwner.request(Request::Handover))) {
                    printf("NX769J MPSS resources failed ready=%u handover=%u\n",
                           unsigned(ready), unsigned(handover));
                    break;
                }
                ready = true;
                handover |= s.handover;
            }
            const unsigned flags = unsigned(s.ready) | (unsigned(s.channel) << 1) |
                (unsigned(s.dms) << 2) | (unsigned(s.mode_valid) << 3) | (unsigned(s.power_valid) << 4) |
                (unsigned(s.pd_mapper) << 5) | (unsigned(s.rmtfs) << 6) | (unsigned(s.handover) << 7);
            if (rc || flags != previous) {
                printf("NX769J MPSS link rc=%d ready=%u channel=%u dms=%u mode_valid=%u power_valid=%u "
                       "mapper=%u rmtfs=%u queries=%u requests=%u errors=%u handover=%u\n",
                       rc, unsigned(s.ready), unsigned(s.channel), unsigned(s.dms),
                       unsigned(s.mode_valid), unsigned(s.power_valid), unsigned(s.pd_mapper),
                       unsigned(s.rmtfs), s.pd_queries, s.rmtfs_requests, s.service_errors, unsigned(s.handover));
                previous = flags;
            }
            if (s.dms) lastDms = now;
            if (rc || (!s.ready && now - begin > 30000) || (!s.channel && now - begin > 45000) ||
                now - lastDms > 60000) break;
            IOSleep(s.dms ? 20 : 5);
        }
        nx769j_mpss_link_stop();
    }
    if (registered && (!target.stop() || !(board.registered() ? board.release() : owner.shutdown(owner.edge.context))))
        printf("NX769J MPSS retired grant retained\n");
    thread_terminate(current_thread());
}
} // namespace

bool install(const Owner &o) {
    const auto &edge = o.edge;
    unsigned empty = Empty;
    if (!o.request || !o.shutdown || (o.family != 1 && o.family != 2) ||
        !edge.generation || !edge.owns || !edge.read32 || !edge.write32 || !edge.kick ||
        !__atomic_compare_exchange_n(&state, &empty, Installing, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
        return false;
    owner = o;
    __atomic_store_n(&state, Registered, __ATOMIC_RELEASE);
    return true;
}

bool install(const Platform &p) {
    unsigned empty = Empty;
    if (!p.owns || !p.request || !p.shutdown || !p.generation || (p.family != 1 && p.family != 2) ||
        !NxMpssUsable(&mpssRecord) || p.generation != mpssRecord.Generation ||
        !p.owns(p.context, p.generation) ||
        !__atomic_compare_exchange_n(&state, &empty, Installing, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
        return false;
    board.attach(p, mpssRecord);
    __atomic_store_n(&state, Registered, __ATOMIC_RELEASE);
    return true;
}

bool install(const PowerGrant &g) {
    unsigned empty = Empty;
    if (!__atomic_compare_exchange_n(&state, &empty, Installing, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
        return false;
    if (!railOwner.attach(g, mpssRecord)) {
        __atomic_store_n(&state, Empty, __ATOMIC_RELEASE);
        return false;
    }
    const Platform p{
        &railOwner, g.dsm.generation, g.family,
        [](void *p, uint64_t gen) {
            return p == &railOwner && gen == mpssRecord.Generation && railOwner.live();
        },
        [](void *p, Request step, const nx769j_baseband_contract *c, uint64_t low) {
            return p == &railOwner && c == &nx769j_baseband_sm8650 &&
                   low == mpssRecord.Metadata && railOwner.request(step);
        },
        [](void *p) { return p == &railOwner && railOwner.finish(); }
    };
    board.attach(p, mpssRecord);
    managed = true;
    __atomic_store_n(&state, Registered, __ATOMIC_RELEASE);
    return true;
}

bool requested() {
    uint32_t enabled = UINT32_MAX;
    return PE_get_default("nx769j-mpss-stage", &enabled, sizeof(enabled)) && enabled == 1;
}

void start() {
    unsigned phase = __atomic_load_n(&state, __ATOMIC_ACQUIRE);
    if (!requested() || native_ufs_blocks_published < 2 ||
        (phase != Empty && phase != Registered) ||
        !__atomic_compare_exchange_n(&state, &phase, Started, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) return;
    thread_t thread = nullptr;
    const auto result = kernel_thread_start(worker, nullptr, &thread);
    if (result == KERN_SUCCESS) thread_deallocate(thread);
    else {
        printf("NX769J MPSS thread error=%d\n", result);
        if (phase == Registered && !(board.registered() ? board.release() : owner.shutdown(owner.edge.context)))
            printf("NX769J MPSS retired grant retained\n");
    }
}
} // namespace nx_mpss
