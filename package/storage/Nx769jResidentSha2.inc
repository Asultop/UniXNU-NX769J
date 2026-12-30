// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included by the resident BSD verifier. Both callers supply wired buffers.
// Use the registered SHA-256 implementation for initialization, buffering
// and finalization. Only the compression callback for a full input changes.
#include <kern/cpu_data.h>
#include <machine/machine_routines.h>
#include <libkern/crypto/crypto_internal.h>

extern void nx769j_sha256_compress(ccdigest_state_t, size_t, const void *);
int nx769j_try_sha256(const void *, size_t, uint8_t *);
void nx769j_sha2_report(void);

static unsigned long nx_sha2_pages, nx_sha2_slots, nx_sha2_fallback;
static unsigned nx_sha2_pass, nx_sha2_failed;

static bool
nx_sha2_available(void)
{
	uint64_t el, isar, cpacr, pfr;
	__asm__ volatile("mrs %0, CurrentEL" : "=r"(el));
	if (el != 4) {
		return false;
	}
	__asm__ volatile("mrs %0, ID_AA64ISAR0_EL1" : "=r"(isar));
	__asm__ volatile("mrs %0, ID_AA64PFR0_EL1" : "=r"(pfr));
	__asm__ volatile("mrs %0, CPACR_EL1" : "=r"(cpacr));
	const unsigned sha2 = (unsigned)((isar >> 12) & 15);
	return (sha2 == 1 || sha2 == 2) && ((pfr >> 20) & 15) <= 1 &&
	       ((pfr >> 16) & 15) <= 1 && (cpacr & (1ull << 20));
}

int
nx769j_try_sha256(const void *data, size_t n, uint8_t *digest)
{
	if ((n != 4096 && n != 16384) || !preemption_enabled() ||
	    !ml_get_interrupts_enabled() || ml_at_interrupt_context()) {
		goto fallback;
	}
	const struct ccdigest_info *base = g_crypto_funcs->ccsha256_di;
	if (base->state_size != CCSHA256_STATE_SIZE || base->block_size != CCSHA256_BLOCK_SIZE ||
	    base->output_size != CCSHA256_OUTPUT_SIZE) {
		goto fallback;
	}
	// Do not copy a v14 descriptor as the larger XNU type. Initialize
	// authenticated function pointers at their actual storage addresses.
	const struct ccdigest_info di = {
		.output_size = base->output_size, .state_size = base->state_size,
		.block_size = base->block_size, .oid_size = base->oid_size,
		.oid = base->oid, .initial_state = base->initial_state,
		.compress = nx769j_sha256_compress, .final = base->final,
		.impl = CC_IMPL_SHA256_VNG_ARM,
	};
	SHA256_CTX ctx;
	SHA256_Init(&ctx);
	// Keep the feature check and at most 16 KiB of compression on one
	// core. Interrupts remain enabled. The kernel assembly saves SIMD.
	disable_preemption();
	const unsigned cpu = (unsigned)cpu_number();
	if (cpu >= 8 || !nx_sha2_available()) {
		enable_preemption();
		goto fallback;
	}
	const unsigned bit = 1u << (cpu + (n == 16384 ? 8 : 0));
	if (os_atomic_load(&nx_sha2_failed, relaxed) & bit) {
		enable_preemption();
		goto fallback;
	}
	g_crypto_funcs->ccdigest_update_fn(&di, ctx.ctx, n, data);
	enable_preemption();
	SHA256_Final(digest, &ctx);

	// A core and size pair earns its first use against the normal KPI.
	// Compare before returning anything to either verifier.
	if (!(os_atomic_load(&nx_sha2_pass, relaxed) & bit)) {
		uint8_t check[SHA256_DIGEST_LENGTH];
		SHA256_Init(&ctx);
		SHA256_Update(&ctx, data, n);
		SHA256_Final(check, &ctx);
		if (bcmp(digest, check, sizeof(check))) {
			os_atomic_or(&nx_sha2_failed, bit, relaxed);
			goto fallback;
		}
		os_atomic_or(&nx_sha2_pass, bit, relaxed);
	}
	if (n == 4096) {
		os_atomic_inc(&nx_sha2_pages, relaxed);
	} else {
		os_atomic_inc(&nx_sha2_slots, relaxed);
	}
	return 1;
fallback:
	os_atomic_inc(&nx_sha2_fallback, relaxed);
	return 0;
}

void
nx769j_sha2_report(void)
{
	printf("NX769J SHA2 pages=%lu slots=%lu fallback=%lu pass=%x failed=%x\n",
	    os_atomic_load(&nx_sha2_pages, relaxed), os_atomic_load(&nx_sha2_slots, relaxed),
	    os_atomic_load(&nx_sha2_fallback, relaxed), os_atomic_load(&nx_sha2_pass, relaxed),
	    os_atomic_load(&nx_sha2_failed, relaxed));
}
