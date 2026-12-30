// SPDX-License-Identifier: BSD-2-Clause-Patent
// Private to the two vr_open calls before disk publication.
#if NX769J_TABLE_SHA256 != 1 || NX769J_RESIDENT_SHA2 != 1
#error "Root table hashing requires the Resident kernel SHA-256 compressor"
#endif
#include <kern/cpu_data.h>
#include <kern/sched_prim.h>
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wextern-c-compat"
#include <libkern/crypto/crypto_internal.h>
#pragma clang diagnostic pop

extern "C" void nx769j_sha256_compress(ccdigest_state_t, size_t, const void *);

struct NxTableSample {
    uint64_t peak;
    unsigned seen, checked, failed;
};

static bool nx_table_has_sha2()
{
    uint64_t el, isar, cpacr, pfr;
    __asm__ volatile("mrs %0, CurrentEL" : "=r"(el));
    if (el != 4) return false;
    __asm__ volatile("mrs %0, ID_AA64ISAR0_EL1" : "=r"(isar));
    __asm__ volatile("mrs %0, ID_AA64PFR0_EL1" : "=r"(pfr));
    __asm__ volatile("mrs %0, CPACR_EL1" : "=r"(cpacr));
    const unsigned sha2 = unsigned((isar >> 12) & 15);
    return (sha2 == 1 || sha2 == 2) && ((pfr >> 20) & 15) <= 1 &&
           ((pfr >> 16) & 15) <= 1 && (cpacr & (1ull << 20));
}

static bool nx_table_stream(const uint8_t *p, size_t n, uint8_t *out, NxTableSample &sample)
{
    constexpr size_t chunk = 16384;
    if (n % chunk || !preemption_enabled() || !ml_get_interrupts_enabled() ||
        ml_at_interrupt_context() || !g_crypto_funcs || !g_crypto_funcs->ccdigest_update_fn) return false;
    const auto *base = g_crypto_funcs->ccsha256_di;
    if (!base || base->state_size != CCSHA256_STATE_SIZE || base->block_size != CCSHA256_BLOCK_SIZE ||
        base->output_size != CCSHA256_OUTPUT_SIZE) return false;
    // Use the registered provider for state, buffering and final padding.
    // Construct the authenticated pointers in place as in the page verifier.
    const struct ccdigest_info di = {
        .output_size = base->output_size, .state_size = base->state_size,
        .block_size = base->block_size, .oid_size = base->oid_size,
        .oid = base->oid, .initial_state = base->initial_state,
        .compress = nx769j_sha256_compress, .final = base->final,
        .impl = CC_IMPL_SHA256_VNG_ARM,
    };
    SHA256_CTX ctx = {}, before;
    SHA256_Init(&ctx);
    for (size_t offset = 0; offset < n; offset += chunk) {
        // Only the feature check and one complete chunk need the same CPU.
        disable_preemption();
        const uint64_t start = mach_absolute_time();
        const unsigned cpu = (unsigned)cpu_number();
        const unsigned bit = cpu < 7 ? 1u << cpu : 0;
        sample.seen |= bit;
        if (!bit || !nx_table_has_sha2()) {
            enable_preemption();
            return false;
        }
        const bool probe = !(sample.checked & bit);
        if (probe) memcpy(&before, &ctx, sizeof(ctx));
        g_crypto_funcs->ccdigest_update_fn(&di, ctx.ctx, chunk, p + offset);
        const uint64_t ticks = mach_absolute_time() - start;
        enable_preemption();
        if (sample.peak < ticks) sample.peak = ticks;
        if (probe) {
            SHA256_CTX after;
            memcpy(&after, &ctx, sizeof(ctx));
            uint8_t expected[32], actual[32];
            SHA256_Update(&before, p + offset, chunk);
            SHA256_Final(expected, &before);
            SHA256_Final(actual, &after);
            if (memcmp(actual, expected, sizeof(actual))) {
                sample.failed |= bit;
                return false;
            }
            sample.checked |= bit;
        }
    }
    SHA256_Final(out, &ctx);
    return true;
}

static int nx_table_sha256(const void *data, size_t bytes, uint8_t digest[32])
{
    static_assert(header == 544 && VR_BLOCK_BYTES == 4096, "VerifiedRoot 24A446 envelope");
    constexpr size_t lengths[2] = {79872000, 47054848};
    for (unsigned i = 0; i < 2; ++i) {
        if (bytes != lengths[i] || !envelopes[i] || data != envelopes[i] + header ||
            nxRootBytes[i] != (bytes / 32) * VR_BLOCK_BYTES) continue;
        const uint64_t start = mach_absolute_time();
        NxTableSample sample = {};
        const bool fast = nx_table_stream(static_cast<const uint8_t *>(data), bytes, digest, sample);
        // No partial output escapes. On rejection the original provider
        // receives the complete table, including the first chunk.
        const int ok = fast ? 1 : vr_xnu_crypto.sha256(data, bytes, digest);
        uint64_t ns, peak;
        absolutetime_to_nanoseconds(mach_absolute_time() - start, &ns);
        absolutetime_to_nanoseconds(sample.peak, &peak);
        IOLog("NX769J TABLESHA volume=%u bytes=%llu sha256=%u seen=%x checked=%x failed=%x us=%llu peak_us=%llu hash_ok=%d\n",
              i, (unsigned long long)bytes, unsigned(fast), sample.seen, sample.checked, sample.failed,
              (unsigned long long)(ns / 1000), (unsigned long long)((peak + 999) / 1000), ok);
        return ok;
    }
    // In particular the public key and signed header use the original KPI.
    return vr_xnu_crypto.sha256(data, bytes, digest);
}

static struct vr_crypto nx_table_crypto()
{
    return {vr_xnu_crypto.sha256 ? nx_table_sha256 : nullptr, vr_xnu_crypto.rsa3072_sha256};
}
