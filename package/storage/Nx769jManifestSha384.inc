// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included by Nx769jResidentRoot.cpp for the two authenticated, wired
// envelopes. The provider owns the digest state, byte count and padding.
#include <kern/cpu_data.h>
// register_crypto.h imports the empty ccchacha20poly1305_info C tag.
// Only the SHA-384 and digest function pointers are consumed here.
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wextern-c-compat"
#include <libkern/crypto/crypto_internal.h>
#pragma clang diagnostic pop

extern "C" void nx769j_manifest_sha512_compress(ccdigest_state_t, size_t, const void *);

#if defined(NX769J_MANIFEST_HELPER) && NX769J_MANIFEST_HELPER
#include <kern/sched_prim.h>
#include <sys/proc.h>
extern "C" {
int nx769j_boot_parallel(uint32_t,int (*)(void *,uint32_t,uint32_t),void *);
bool waitq_wait_possible(thread_t);
extern unsigned processor_count;
extern uint32_t processor_avail_count;
extern volatile uint32_t armcpu_boot_mpidr;
}
enum : unsigned { nxManifestOpen, nxManifestCaller, nxManifestHelper };
#endif

struct NxManifestSample {
    uint64_t peak;
    unsigned seen, checked, failed;
#if defined(NX769J_MANIFEST_HELPER) && NX769J_MANIFEST_HELPER
    unsigned *offer;
    bool ceded;
#endif
};

static bool nx_manifest_has_sha512()
{
    uint64_t el, isar, cpacr, pfr;
    __asm__ volatile("mrs %0, CurrentEL" : "=r"(el));
    if (el != 4) return false;
    __asm__ volatile("mrs %0, ID_AA64ISAR0_EL1" : "=r"(isar));
    __asm__ volatile("mrs %0, ID_AA64PFR0_EL1" : "=r"(pfr));
    __asm__ volatile("mrs %0, CPACR_EL1" : "=r"(cpacr));
    // SHA2=1 covers only SHA-256. SHA-384 needs the SHA-512 instructions.
    return ((isar >> 12) & 15) == 2 && ((pfr >> 20) & 15) <= 1 &&
           ((pfr >> 16) & 15) <= 1 && (cpacr & (1ull << 20));
}

static bool nx_manifest_accelerate(const uint8_t *p, size_t n, uint8_t *digest,
                                    NxManifestSample &sample)
{
    constexpr size_t chunk = 16384;
    if (n < chunk || !preemption_enabled() || !ml_get_interrupts_enabled() ||
        ml_at_interrupt_context()) return false;
    const auto *base = g_crypto_funcs->ccsha384_di;
    if (base->state_size != CCSHA512_STATE_SIZE || base->block_size != CCSHA512_BLOCK_SIZE ||
        base->output_size != CCSHA384_OUTPUT_SIZE) return false;

    // Construct the authenticated pointers in place. The provider descriptor
    // can be shorter than the XNU descriptor, as in the resident SHA2 adapter.
    const struct ccdigest_info di = {
        .output_size = base->output_size, .state_size = base->state_size,
        .block_size = base->block_size, .oid_size = base->oid_size,
        .oid = base->oid, .initial_state = base->initial_state,
        .compress = nx769j_manifest_sha512_compress, .final = base->final,
        .impl = CC_IMPL_SHA384_VNG_ARM,
    };
    SHA384_CTX ctx = {}, before;
    SHA384_Init(&ctx);
    while (n >= chunk) {
        // Keep interrupts enabled. Migration is safe between updates.
        disable_preemption();
        const uint64_t start = mach_absolute_time();
        const unsigned cpu = (unsigned)cpu_number();
        const unsigned bit = cpu < 8 ? 1u << cpu : 0;
        sample.seen |= bit;
        if (!bit || !nx_manifest_has_sha512()) {
            enable_preemption();
            return false;
        }
        const bool probe = !(sample.checked & bit);
        if (probe) memcpy(&before, &ctx, sizeof(ctx));
        g_crypto_funcs->ccdigest_update_fn(&di, ctx.ctx, chunk, p);
        const uint64_t ticks = mach_absolute_time() - start;
        enable_preemption();
        if (sample.peak < ticks) sample.peak = ticks;

        // Compare the first complete prefix processed on each CPU against
        // the original KPI from the same starting state, outside the pin.
        if (probe) {
            SHA384_CTX after;
            memcpy(&after, &ctx, sizeof(ctx));
            uint8_t actual[48], expected[48];
            SHA384_Update(&before, p, chunk);
            SHA384_Final(expected, &before);
            SHA384_Final(actual, &after);
            if (memcmp(expected, actual, sizeof(actual))) {
                sample.failed |= bit;
                return false;
            }
            sample.checked |= bit;
#if defined(NX769J_MANIFEST_HELPER) && NX769J_MANIFEST_HELPER
            // The caller closes the offer after its first checked prefix.
            // A helper that won earlier starts its own digest from byte zero.
            if (sample.offer) {
                unsigned open = nxManifestOpen;
                auto *offer = sample.offer;
                sample.offer = nullptr;
                if (!__atomic_compare_exchange_n(offer, &open, nxManifestCaller, false,
                                                 __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
                    sample.ceded = true;
                    return false;
                }
            }
#endif
        }
        n -= chunk;
        p += chunk;
    }
    if (n) SHA384_Update(&ctx, p, n);
    SHA384_Final(digest, &ctx);
    return true;
}

#if defined(NX769J_MANIFEST_HELPER) && NX769J_MANIFEST_HELPER
struct NxManifestCore {
    int cpu;
    unsigned affinity, part;
};

static NxManifestCore nx_manifest_core()
{
    uint64_t midr, mpidr;
    disable_preemption();
    const int cpu = (int)cpu_number();
    __asm__ volatile("mrs %0, MIDR_EL1" : "=r"(midr));
    __asm__ volatile("mrs %0, MPIDR_EL1" : "=r"(mpidr));
    enable_preemption();
    // Only the seven XNU CPUs are eligible. Physical CPU1 owns the observer.
    if ((midr >> 24) != 0x41 || (mpidr & 0xff00000000ull)) return {-1, 0, 0};
    return {cpu, unsigned(mpidr & 0xffffff), unsigned((midr >> 4) & 0xfff)};
}

static bool nx_manifest_context()
{
    return preemption_enabled() && ml_get_interrupts_enabled() && !ml_at_interrupt_context();
}

struct NxManifestRoute {
    NxManifestCore caller, helper;
    const char *reason;
    bool helped;
};

struct NxManifestJob {
    const uint8_t *data;
    size_t bytes;
    unsigned owner;
    struct {
        NxManifestSample sample;
        uint8_t digest[48];
        bool ran, ok;
    } lane[2];
    NxManifestRoute *route;
};

// APFS can assign both items to one worker. Each worker owns just one
// lane and can run at most once. No lock, I/O or nested pool call here.
static int nx_manifest_job(void *arg, uint32_t item, uint32_t worker)
{
    if (item >= 2 || worker >= 2) return 1;
    auto &job = *static_cast<NxManifestJob *>(arg);
    auto &lane = job.lane[worker];
    if (lane.ran) return 0;
    if (__atomic_load_n(&job.owner, __ATOMIC_ACQUIRE) != nxManifestOpen) {
        if (worker) job.route->reason = "late";
        return 0;
    }
    if (worker) {
        if (!nx_manifest_context()) {
            job.route->reason = "helper-context";
            return 0;
        }
        const auto core = nx_manifest_core();
        job.route->helper = core;
        if (core.cpu < 1 || core.cpu > 6 || core.affinity != unsigned(core.cpu + 1) * 0x100 ||
            core.part != (core.cpu == 6 ? 0xd82u : 0xd81u)) {
            job.route->reason = "helper-cpu";
            return 0;
        }
        unsigned open = nxManifestOpen;
        if (!__atomic_compare_exchange_n(&job.owner, &open, nxManifestHelper, false,
                                         __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
            job.route->reason = "late";
            return 0;
        }
    } else {
        lane.sample.offer = &job.owner;
    }
    lane.ran = true;
    lane.ok = nx_manifest_accelerate(job.data, job.bytes, lane.digest, lane.sample);
    return 0;
}

static bool nx_manifest_dispatch(unsigned volume, const uint8_t *data, size_t bytes,
                                 uint8_t *digest, NxManifestSample &sample, NxManifestRoute &route)
{
    if (!nx_manifest_context()) {
        route.reason = "context";
        return false;
    }
    route.caller = nx_manifest_core();
    const auto &core = route.caller;
    if (core.cpu != 0 || core.affinity || core.part != 0xd80) route.reason = "caller-cpu";
    else if (volume > 1 || bytes != (volume ? 47055392u : 79872544u)) route.reason = "length";
    else if (proc_selfpid() != 1 || !waitq_wait_possible(current_thread())) route.reason = "caller-state";
    else if (processor_count != 7 || processor_avail_count != 7 ||
             (armcpu_boot_mpidr & 0xffffff) != 0x200 || ml_get_boot_cpu_number() != 1) route.reason = "topology";
    else {
        // Both read-only mounts have completed and the caller dropped the
        // root vnode. The synchronous pool joins every active helper on exit.
        NxManifestJob job = {data, bytes, nxManifestOpen, {}, &route};
        route.reason = "no-helper";
        const int status = nx769j_boot_parallel(2, nx_manifest_job, &job);
        const unsigned owner = __atomic_load_n(&job.owner, __ATOMIC_ACQUIRE);
        const auto &local = job.lane[0];
        const auto &result = job.lane[owner == nxManifestHelper];
        sample = result.sample;
        sample.offer = nullptr;
        if (status) {
            route.reason = "pool";
            return false;
        }
        if (local.ran && !local.ok && !local.sample.ceded) {
            sample.failed |= local.sample.failed;
            route.reason = "caller-check";
            return false;
        }
        // An ineligible helper may have consumed both items. The join
        // leaves the original caller free to run the normal adapter.
        if (owner == nxManifestOpen && !local.ran && !job.lane[1].ran) {
            if (nx_manifest_accelerate(data, bytes, digest, sample)) return true;
            route.reason = "caller-check";
            return false;
        }
        if (owner == nxManifestOpen || !result.ran) {
            route.reason = "pool";
            return false;
        }
        if (!result.ok) {
            route.reason = "helper-check";
            return false;
        }
        route.helped = owner == nxManifestHelper;
        if (route.helped) route.reason = local.sample.ceded ? "prefix" : "early";
        memcpy(digest, result.digest, sizeof(result.digest));
        return true;
    }
    if (nx_manifest_accelerate(data, bytes, digest, sample)) return true;
    route.reason = "caller-check";
    return false;
}
#endif

static void nx_manifest_sha384(unsigned volume, const uint8_t *data, size_t bytes, uint8_t *digest)
{
    const uint64_t start = mach_absolute_time();
    NxManifestSample sample = {};
#if defined(NX769J_MANIFEST_HELPER) && NX769J_MANIFEST_HELPER
    NxManifestRoute route = {{-1, 0, 0}, {-1, 0, 0}, "direct", false};
    const bool fast = nx_manifest_dispatch(volume, data, bytes, digest, sample, route);
#else
    const bool fast = nx_manifest_accelerate(data, bytes, digest, sample);
#endif
    if (!fast) {
        // Discard every partial update and hash the complete input again.
        SHA384_CTX ctx;
        SHA384_Init(&ctx);
        SHA384_Update(&ctx, data, bytes);
        SHA384_Final(digest, &ctx);
    }
    uint64_t ns, peak;
    absolutetime_to_nanoseconds(mach_absolute_time() - start, &ns);
    absolutetime_to_nanoseconds(sample.peak, &peak);
    IOLog("NX769J MANIFEST volume=%u bytes=%llu sha512=%u seen=%x checked=%x failed=%x us=%llu peak_us=%llu\n",
          volume, (unsigned long long)bytes, (unsigned)fast, sample.seen, sample.checked,
          sample.failed, (unsigned long long)(ns / 1000), (unsigned long long)((peak + 999) / 1000));
#if defined(NX769J_MANIFEST_HELPER) && NX769J_MANIFEST_HELPER
    IOLog("NX769J MHELP volume=%u cpu=%d/%d aff=%x/%x part=%x/%x owner=%s reason=%s\n",
          volume, route.caller.cpu, route.helper.cpu, route.caller.affinity, route.helper.affinity,
          route.caller.part, route.helper.part, fast ? (route.helped ? "helper" : "caller") : "provider",
          route.reason);
#endif
}
