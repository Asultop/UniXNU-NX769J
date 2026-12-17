/* SPDX-License-Identifier: MIT */
#include "Nx769jEdl.h"

#ifndef NX_EDL_QUIET_ONLY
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
#endif

/* HyperOS4 ResetRuntimeDxe, EfiResetPlatformSpecific("EDL"). The cookie
 * address is DloadCookieAddr from the stock uefiplat.cfg. Use the SCM I/O
 * convention already exercised from XNU, and the stock RAM dump and reset
 * calls. The last call takes no arguments and must not return. */
#define SCM_IO_READ             0xc2000501u
#define SCM_IO_WRITE            0xc2000502u
#define BOOT_MISC               0x01fd9000u
#define TZ_CONFIG_HW_FOR_RAM_DUMP 0x02000109u
#define STOCK_WARM_RESET        0xc3000922u

static const char *request_stock_reset(nx_edl_call call)
{
    if (call(SCM_IO_WRITE, 2, BOOT_MISC, 0).status) return "MODE CLEAR";
    if (call(TZ_CONFIG_HW_FOR_RAM_DUMP, 2, 1, 0).status) return "RAM DUMP CONFIG";
    if (call(SCM_IO_WRITE, 2, BOOT_MISC, 1).status) return "MODE ARM";
    struct nx_edl_result check = call(SCM_IO_READ, 1, BOOT_MISC, 0);
    if (check.status || (uint32_t)check.value != 1) return "MODE READBACK";
    call(STOCK_WARM_RESET, 0, 0, 0);
    return "STOCK RESET RETURNED";
}

const char *nx_edl_reset(nx_edl_call call)
{
    struct nx_edl_result previous = call(SCM_IO_READ, 1, BOOT_MISC, 0);
    if (previous.status) return "MODE READ";
    const char *failure = request_stock_reset(call);
    uint32_t saved = (uint32_t)previous.value;
    if (call(SCM_IO_WRITE, 2, BOOT_MISC, saved).status) return "MODE RESTORE";
    struct nx_edl_result check = call(SCM_IO_READ, 1, BOOT_MISC, 0);
    if (check.status || (uint32_t)check.value != saved) return "MODE RESTORE READBACK";
    return failure;
}
