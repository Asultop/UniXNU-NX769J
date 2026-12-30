// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX789J-style AMFI policy syscalls for the 24A446 user space.
//
// libamfi reaches AMFI through __mac_syscall("AMFI", call, arg). Without a
// registered policy of that name XNU returns ENOPOLICY. The real 24A446 AMFI
// switches on 0x5a..0x69. Nothing is enforced here: dyld policy is allowed,
// launch constraints match, and CMS blob components validate.
#include <sys/param.h>
#include <sys/errno.h>
#include <sys/proc_internal.h>
#include <sys/proc_private.h>
#include <sys/systm.h>
#include <libkern/libkern.h>
#include <libkern/section_keywords.h>
#include <pexpert/pexpert.h>
#include <security/mac_framework.h>
#include <security/mac_policy.h>

#define NX_AMFI_SYSCALL_CHECK_DYLD_POLICY   0x5a
#define NX_AMFI_SYSCALL_CMS_BLOB_VERIFY     0x5f
#define NX_AMFI_SYSCALL_QUERY_BOOTARG_STATE 0x60
#define NX_AMFI_SYSCALL_CONSTRAINT_MATCH    0x66
#define NX_AMFI_DYLD_OUTPUT_ALLOW_ALL       0x3ffULL
#define NX_AMFI_BOOTARG_STATE_NOT_ENFORCING 0x86ULL

static int
nx_amfi_policy_syscall(struct proc *p, int call, user_addr_t arg)
{
    static unsigned seen_5a, seen_5f, seen_60, seen_66;
    static uint32_t seen_other;
    unsigned index = 0;
    bool log = false;
    struct {
        uint64_t input_flags;
        user_addr_t output_flags;
    } args;
    uint64_t flags = NX_AMFI_DYLD_OUTPUT_ALLOW_ALL;
    uint64_t state = NX_AMFI_BOOTARG_STATE_NOT_ENFORCING;
    int error;

    if (call == NX_AMFI_SYSCALL_CHECK_DYLD_POLICY) {
        index = __atomic_fetch_add(&seen_5a, 1, __ATOMIC_RELAXED);
        log = index < 2;
    } else if (call == NX_AMFI_SYSCALL_CMS_BLOB_VERIFY) {
        index = __atomic_fetch_add(&seen_5f, 1, __ATOMIC_RELAXED);
        log = index < 4;
    } else if (call == NX_AMFI_SYSCALL_QUERY_BOOTARG_STATE) {
        index = __atomic_fetch_add(&seen_60, 1, __ATOMIC_RELAXED);
        log = index < 2;
    } else if (call == NX_AMFI_SYSCALL_CONSTRAINT_MATCH) {
        index = __atomic_fetch_add(&seen_66, 1, __ATOMIC_RELAXED);
        log = index < 4;
    } else {
        uint32_t bit = (call >= 0x5a && call < 0x5a + 32) ? (1u << (call - 0x5a)) : 0x80000000u;
        uint32_t old = __atomic_fetch_or(&seen_other, bit, __ATOMIC_RELAXED);
        log = (old & bit) == 0;
    }
    if (log) {
        printf("NX769J AMFI syscall pid=%d call=0x%x\n",
            p != NULL ? proc_getpid(p) : 0, call);
    }
    if (call == NX_AMFI_SYSCALL_CMS_BLOB_VERIFY) {
        struct {
            user_addr_t blob;
            uint32_t size;
            uint32_t pad;
            uint64_t result;
        } verify;

        error = copyin(arg, &verify, sizeof(verify));
        if (error) return error;
        if (index < 4) {
            printf("NX769J AMFI cms blob=%llx size=%u\n",
                (unsigned long long)verify.blob, verify.size);
        }
        verify.result = 0x7ULL; /* all three components validate */
        return copyout(&verify, arg, sizeof(verify));
    }
    if (call == NX_AMFI_SYSCALL_QUERY_BOOTARG_STATE) {
        return copyout(&state, arg, sizeof(state));
    }
    if (call == NX_AMFI_SYSCALL_CONSTRAINT_MATCH) {
        struct {
            uint8_t     token[32];
            user_addr_t constraint;
            uint32_t    constraint_size;
            uint32_t    pad;
            user_addr_t result;
            uint32_t    result_size;
        } match;
        uint32_t matched = 0;

        error = copyin(arg, &match, sizeof(match));
        if (index < 4) {
            printf("NX769J AMFI constraint token=%02x c=%llx cs=%u r=%llx rs=%u err=%d\n",
                match.token[0], (unsigned long long)match.constraint, match.constraint_size,
                (unsigned long long)match.result, match.result_size, error);
        }
        if (error == 0 && match.result != 0 && match.result_size >= sizeof(matched)) {
            error = copyout(&matched, match.result, sizeof(matched));
        }
        return error;
    }
    if (call != NX_AMFI_SYSCALL_CHECK_DYLD_POLICY) {
        return ENOPOLICY;
    }
    // boot-arg inject_strict=1 clears the "failed insertions allowed" bit for
    // backboardd, matching the NX789J miniamfi policy syscall.
    {
        uint32_t strict = 0;

        if (PE_parse_boot_argn("inject_strict", &strict, sizeof(strict)) && strict &&
            p != NULL && strcmp(proc_best_name(p), "backboardd") == 0) {
            flags &= ~0x20ULL;
        }
    }
    error = copyin(arg, &args, sizeof(args));
    if (error == 0) {
        if (index < 2) {
            printf("NX769J AMFI dyld in=0x%llx out=%llx\n",
                (unsigned long long)args.input_flags, (unsigned long long)args.output_flags);
        }
        error = copyout(&flags, args.output_flags, sizeof(flags));
    }
    return error;
}

static const struct mac_policy_ops nx_amfi_ops = {
    .mpo_policy_syscall = nx_amfi_policy_syscall,
};

SECURITY_READ_ONLY_LATE(static struct mac_policy_conf) nx_amfi_conf = {
    .mpc_name = "AMFI",
    .mpc_fullname = "NX769J AMFI policy syscall provider",
    .mpc_ops = &nx_amfi_ops,
};

SECURITY_READ_ONLY_LATE(static mac_policy_handle_t) nx_amfi_handle;

void nx769j_amfi_register(void);
void nx769j_amfi_register(void)
{
    int error = mac_policy_register(&nx_amfi_conf, &nx_amfi_handle, NULL);
    if (error) {
        printf("NX769J AMFI policy registration failed %d\n", error);
    }
}