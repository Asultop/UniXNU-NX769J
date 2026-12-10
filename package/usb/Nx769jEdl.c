/* SPDX-License-Identifier: MIT */
#include "Nx769jEdl.h"

void nx_edl_hex(char out[16], uint64_t number)
{
    static const char digits[] = "0123456789abcdef";
    for (unsigned i = 16; i; --i) {
        out[i - 1] = digits[number & 15];
        number >>= 4;
    }
}

enum nx_edl_request nx_edl_byte(struct nx_edl_input *s, uint8_t byte)
{
    static const char prepare[] = "NX769J EDL PREPARE";
    static const char go[] = "NX769J EDL GO ";
    if (byte != '\n') {
        if (byte < 32 || byte > 126 || s->used == sizeof(s->line)) s->discard = 1;
        if (!s->discard) s->line[s->used++] = (char)byte;
        return NX_EDL_NONE;
    }
    unsigned length = s->used;
    s->used = 0;
    if (s->discard) {
        s->discard = 0;
        s->challenge = 0;
        return NX_EDL_NONE;
    }
    if (length == sizeof(prepare) - 1 && !__builtin_memcmp(s->line, prepare, length))
        return NX_EDL_PREPARE;
    char token[16];
    nx_edl_hex(token, s->challenge);
    int valid = s->challenge && length == sizeof(go) - 1 + sizeof(token) &&
                !__builtin_memcmp(s->line, go, sizeof(go) - 1) &&
                !__builtin_memcmp(s->line + sizeof(go) - 1, token, sizeof(token));
    s->challenge = 0;
    return valid ? NX_EDL_GO : NX_EDL_NONE;
}

/* NX769J qcom-dload-mode.ko and qcom-scm.ko from HyperOS4 vendor_boot:
 * prefer BOOT_SET_DLOAD_MODE. Only the unavailable-service path uses the
 * DT's qcom,dload-mode syscon plus offset (0x01fc0000 + 0x19000). */
#define SCM_INFO_AVAILABLE 0xc2000601u
#define SCM_BOOT_SET_DLOAD 0xc2000110u
#define SCM_BOOT_QUERY_ID  0x02000110u
#define SCM_IO_READ        0xc2000501u
#define SCM_IO_WRITE       0xc2000502u
#define BOOT_MISC          0x01fd9000u
#define PSCI_FEATURES      0x8400000au
#define PSCI_WARM32        0x84000012u
#define PSCI_WARM64        0xc4000012u
#define PSCI_UNSUPPORTED   (-1)

/* The ordinary SYSTEM_RESET boots XNU again on NX769J. Only a supported
 * warm reset can complete this request. A return leaves rollback to the caller. */
static const char *warm_restart(nx_edl_call call, int32_t warm64_features)
{
    if (warm64_features >= 0 && call(PSCI_WARM64, 0, 0, 0).status != PSCI_UNSUPPORTED)
        return "PSCI RESET RETURNED";
    int32_t features = call(PSCI_FEATURES, PSCI_WARM32, 0, 0).status;
    if (features < PSCI_UNSUPPORTED) return "PSCI FEATURES";
    if (features == PSCI_UNSUPPORTED || call(PSCI_WARM32, 0, 0, 0).status == PSCI_UNSUPPORTED)
        return "PSCI WARM UNSUPPORTED";
    return "PSCI RESET RETURNED";
}

const char *nx_edl_reset(nx_edl_call call)
{
    struct nx_edl_result feature = call(PSCI_FEATURES, PSCI_WARM64, 0, 0);
    if (feature.status < PSCI_UNSUPPORTED) return "PSCI FEATURES";
    struct nx_edl_result available = call(SCM_INFO_AVAILABLE, 1, SCM_BOOT_QUERY_ID, 0);
    if (available.status) return "SCM QUERY";
    struct nx_edl_result previous = call(SCM_IO_READ, 1, BOOT_MISC, 0);
    const char *failure;
    uint32_t old_mode = (uint32_t)previous.value;
    if (available.value) {
        if (call(SCM_BOOT_SET_DLOAD, 2, 1, 0).status) return "SCM SET";
        failure = warm_restart(call, feature.status);
        /* When the mode register is unreadable, cancel our EDL request. */
        if (call(SCM_BOOT_SET_DLOAD, 2, previous.status ? 0 : old_mode, 0).status)
            return "SCM RESTORE";
        return failure;
    }
    if (previous.status) return "MODE READ";
    if (call(SCM_IO_WRITE, 2, BOOT_MISC, 1).status) return "MODE WRITE";
    struct nx_edl_result check = call(SCM_IO_READ, 1, BOOT_MISC, 0);
    if (!check.status && (uint32_t)check.value == 1) {
        failure = warm_restart(call, feature.status);
    } else {
        failure = "MODE READBACK";
    }
    if (call(SCM_IO_WRITE, 2, BOOT_MISC, old_mode).status) return "MODE RESTORE";
    return failure;
}
