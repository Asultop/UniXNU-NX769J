/* SPDX-License-Identifier: MIT */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "Nx769jEdl.h"

static enum nx_edl_request feed(struct nx_edl_input *s, const char *bytes)
{
    enum nx_edl_request last = NX_EDL_NONE;
    while (*bytes) last = nx_edl_byte(s, (uint8_t)*bytes++);
    return last;
}

/* Match each firmware call, its argument registers and its return in order. */
struct step { uint32_t fid; uint64_t x1, x2, x3; int32_t status; uint64_t value; };
static const struct step *steps;
static size_t remaining;
static struct nx_edl_result monitor(uint32_t fid, uint64_t x1, uint64_t x2, uint64_t x3)
{
    assert(remaining > 0);
    const struct step *s = steps++;
    remaining--;
    assert(s->fid == fid && s->x1 == x1 && s->x2 == x2 && s->x3 == x3);
    return (struct nx_edl_result){s->status, s->value};
}
static void run(const struct step *sequence, size_t count, const char *expected)
{
    steps = sequence;
    remaining = count;
    assert(strcmp(nx_edl_reset(monitor), expected) == 0 && !remaining);
}
static void run_clear(const struct step *sequence, size_t count, const char *expected)
{
    steps = sequence;
    remaining = count;
    assert(strcmp(nx_edl_clear_dload(monitor), expected) == 0 && !remaining);
}
#define RUN(s, reason) run(s, sizeof(s) / sizeof(s[0]), reason)

int main(void)
{
    struct nx_edl_input input = {0};
    assert(feed(&input, "NX769J EDL GO 0000000000000000\n") == NX_EDL_NONE);
    assert(feed(&input, "NX769J EDL PRE") == NX_EDL_NONE);
    assert(feed(&input, "PARE\n") == NX_EDL_PREPARE);
    input.challenge = 0xabcdef01;
    assert(feed(&input, "NX769J EDL GO 00000000abcdef01\n") == NX_EDL_GO);
    assert(feed(&input, "NX769J EDL GO 00000000abcdef01\n") == NX_EDL_NONE);
    input.challenge = 1;
    assert(feed(&input, "NX769J EDL GO 0000000000000002\n") == NX_EDL_NONE);
    assert(!input.challenge);
    for (int i = 0; i < 80; i++) nx_edl_byte(&input, 'x');
    assert(feed(&input, "NX769J EDL PREPARE\n") == NX_EDL_NONE);
    assert(feed(&input, "NX769J EDL PREPARE\n") == NX_EDL_PREPARE);
    /* HyperOS4 EDL sequence. The previous value comes from the handset. */
    static const struct step stock[] = {
        {0xc2000501,1,0x01fd9000,0,0,0x10},
        {0xc2000502,2,0x01fd9000,0,0,0},
        {0x02000109,2,1,0,0,0},
        {0xc2000502,2,0x01fd9000,1,0,0},
        {0xc2000501,1,0x01fd9000,0,0,1},
        {0xc3000922,0,0,0,-1,0},
        {0xc2000502,2,0x01fd9000,0x10,0,0},
        {0xc2000501,1,0x01fd9000,0,0,0x10}
    };
    RUN(stock, "STOCK RESET RETURNED");
    static const struct step clear0[] = {
        {0xc2000501,1,0x01fd9000,0,0,0},
        {0x02000109,2,1,0,0,0},
        {0xc2000501,1,0x01fd9000,0,0,0}
    };
    run_clear(clear0, 3, "DLOAD CLEAR");
    static const struct step clear[] = {
        {0xc2000501,1,0x01fd9000,0,0,0x10},
        {0x02000109,2,1,0,0,0},
        {0xc2000502,2,0x01fd9000,0,0,0},
        {0xc2000501,1,0x01fd9000,0,0,0}
    };
    run_clear(clear, 4, "DLOAD CLEAR");
    struct step badclear[4];
    memcpy(badclear, clear, sizeof(clear));
    badclear[0].status = -1;
    run_clear(badclear, 1, "DLOAD READ");
    memcpy(badclear, clear, sizeof(clear));
    badclear[1].status = -2;
    run_clear(badclear, 4, "DLOAD SDI");
    memcpy(badclear, clear, sizeof(clear));
    badclear[2].status = -2;
    run_clear(badclear, 3, "DLOAD WRITE");
    memcpy(badclear, clear, sizeof(clear));
    badclear[3].value = 1;
    run_clear(badclear, 4, "DLOAD READBACK");
    memcpy(badclear, clear, sizeof(clear));
    badclear[3].status = -3;
    run_clear(badclear, 4, "DLOAD READBACK");
    struct step failed[sizeof(stock) / sizeof(stock[0])];
    memcpy(failed, stock, sizeof(stock));
    failed[0].status = -1;
    run(failed, 1, "MODE READ");
    /* Each failing preparation step must skip the reset and restore the cookie. */
    const char *reasons[] = {"MODE CLEAR", "RAM DUMP CONFIG", "MODE ARM", "MODE READBACK"};
    for (size_t step = 1; step <= 4; step++) {
        memcpy(failed, stock, sizeof(stock));
        failed[step].status = -3;
        memcpy(&failed[step + 1], &stock[6], 2 * sizeof(stock[0]));
        run(failed, step + 3, reasons[step - 1]);
    }
    memcpy(failed, stock, sizeof(stock));
    failed[4].value = 0;
    memcpy(&failed[5], &stock[6], 2 * sizeof(stock[0]));
    run(failed, 7, "MODE READBACK");
    memcpy(failed, stock, sizeof(stock));
    failed[5].status = 0; /* Even a zero return means the reset did not happen. */
    RUN(failed, "STOCK RESET RETURNED");
    failed[6].status = -1;
    run(failed, 7, "MODE RESTORE");
    failed[6].status = 0;
    failed[7].value = 1;
    RUN(failed, "MODE RESTORE READBACK");
    puts("EDL framing, stock reset sequence, dload clear and cookie rollback passed");
    return 0;
}
