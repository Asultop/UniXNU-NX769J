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
    static const struct step primary[] = {
        {0x8400000a,0xc4000012,0,0,0,0}, {0xc2000601,1,0x02000110,0,0,1},
        {0xc2000501,1,0x01fd9000,0,0,0x30}, {0xc2000110,2,1,0,0,0},
        {0xc4000012,0,0,0,-1,0}, {0x8400000a,0x84000012,0,0,0,0},
        {0x84000012,0,0,0,-1,0}, {0xc2000110,2,0x30,0,0,0}
    };
    RUN(primary, "PSCI WARM UNSUPPORTED");
    static const struct step fallback[] = {
        {0x8400000a,0xc4000012,0,0,-1,0}, {0xc2000601,1,0x02000110,0,0,0},
        {0xc2000501,1,0x01fd9000,0,0,0x10}, {0xc2000502,2,0x01fd9000,1,0,0},
        {0xc2000501,1,0x01fd9000,0,0,1}, {0x8400000a,0x84000012,0,0,-1,0},
        {0xc2000502,2,0x01fd9000,0x10,0,0}
    };
    RUN(fallback, "PSCI WARM UNSUPPORTED");
    struct step failed[sizeof(primary) / sizeof(primary[0])];
    memcpy(failed, fallback, sizeof(fallback));
    failed[4].value = 0;
    failed[5] = fallback[6];
    run(failed, 6, "MODE READBACK");
    memcpy(failed, primary, sizeof(primary));
    failed[3].status = -1;
    run(failed, 4, "SCM SET");
    memcpy(failed, primary, sizeof(primary));
    failed[4].status = -3; /* A denial must not trigger another reset. */
    failed[5] = primary[7];
    run(failed, 6, "PSCI RESET RETURNED");
    memcpy(failed, primary, sizeof(primary));
    failed[5].status = -3; /* 32-bit feature query denied. */
    failed[6] = primary[7];
    run(failed, 7, "PSCI FEATURES");
    memcpy(failed, primary, sizeof(primary));
    failed[6].status = -3; /* 32-bit warm reset denied. */
    run(failed, 8, "PSCI RESET RETURNED");
    /* Replay the revision 19 register path, including both unsupported calls. */
    static const struct step handset[] = {
        {0x8400000a,0xc4000012,0,0,0,0}, {0xc2000601,1,0x02000110,0,0,0},
        {0xc2000501,1,0x01fd9000,0,0,0x10}, {0xc2000502,2,0x01fd9000,1,0,0},
        {0xc2000501,1,0x01fd9000,0,0,1}, {0xc4000012,0,0,0,-1,0},
        {0x8400000a,0x84000012,0,0,0,0}, {0x84000012,0,0,0,-1,0},
        {0xc2000502,2,0x01fd9000,0x10,0,0}
    };
    RUN(handset, "PSCI WARM UNSUPPORTED");
    puts("EDL framing, replay, firmware selection, failed arm and rollback passed");
    return 0;
}
