/* SPDX-License-Identifier: GPL-2.0-only */
/* The SM8650 video clock controller sequences against a register model.
 * Adapted from UniXNU-sm8550-common package/tests/video_platform.c and the
 * SM8650 data in Linux drivers/clk/qcom/videocc-sm8550.c at
 * 741be8d29b7ed4f9410ff8e70589e93b816f150a. */
#include "Sm8650VideoCc.h"
#include <errno.h>
#include <assert.h>
#include <stdio.h>
#include <string.h>

struct model {
    uint32_t gcc[0x40000 / 4], cc[0x10000 / 4];
    unsigned delays, writes;
    int stuck_pll;          /* PLL0 never locks */
    uint32_t order[64];     /* videocc offsets written to an enable bit, in order */
    unsigned ordered;
};
static uint32_t *reg(struct model *m, enum sm8650_video_cc_window w, uint32_t offset)
{
    if (w == Sm8650VideoGcc) {assert(offset >= 0x30000 && offset < 0x40000); return &m->gcc[offset / 4];}
    assert(offset < sizeof m->cc);
    return &m->cc[offset / 4];
}
static uint32_t rd(void *p, enum sm8650_video_cc_window w, uint32_t offset)
{
    struct model *m = p;
    uint32_t *r = reg(m, w, offset);
    if (w == Sm8650VideoCc) {
        /* PLL MODE: lock detect after RUN */
        if ((offset == 0x0000 || offset == 0x1000) && !(m->stuck_pll && offset == 0)) {
            if (m->cc[(offset + 4) / 4] & 1) *r |= 1u << 31; else *r &= ~(1u << 31);
        }
        /* RCG CMD: update completes, root follows ROOT_EN */
        if (offset == 0x8000) {
            *r &= ~1u;
            if (*r & 2) *r &= ~(1u << 31); else *r |= 1u << 31;
        }
        /* GDSC CFG: power state follows SW_COLLAPSE */
        if (offset == 0x804c + 4 || offset == 0x80a4 + 4) {
            const uint32_t gdscr = m->cc[(offset - 4) / 4];
            *r = (gdscr & 1) ? (1u << 15) : (1u << 16);
        }
    }
    /* branches: CLK_OFF follows the enable bit */
    if ((w == Sm8650VideoCc && (offset == 0x8064 || offset == 0x80b8)) || (w == Sm8650VideoGcc && offset == 0x32018)) {
        if (*r & 1) *r &= ~(1u << 31); else *r |= 1u << 31;
    }
    return *r;
}
static void wr(void *p, enum sm8650_video_cc_window w, uint32_t offset, uint32_t value)
{
    struct model *m = p;
    uint32_t *r = reg(m, w, offset);
    if (w == Sm8650VideoCc && (offset == 0x8064 || offset == 0x80b8 || offset == 0x804c || offset == 0x80a4) && m->ordered < 64)
        m->order[m->ordered++] = offset | (value & 1) << 31;
    *r = value;
    m->writes++;
}
static void delay(void *p, unsigned us) {struct model *m = p; m->delays += us;}

_Static_assert(SM8650_VIDEO_CC_BASE == 0xaaf0000ULL && SM8650_VIDEO_CC_SIZE == 0x10000ULL,
               "video CC window must match the Official Pineapple v2 DTB");
_Static_assert(SM8650_GCC_BASE == 0x100000ULL && SM8650_GCC_SIZE == 0x1f4200ULL,
               "GCC window must match the Official Pineapple v2 DTB");

static void check_power_on(void)
{
    static struct model m;
    memset(&m, 0, sizeof m);
    m.cc[0x804c / 4] = 1;   /* both domains collapsed at reset */
    m.cc[0x80a4 / 4] = 1;
    m.cc[0x80c4 / 4] = 2;   /* hardware dividers: /3 and /2 */
    m.cc[0x8070 / 4] = 1;
    struct sm8650_video_cc_io io = {&m, rd, wr, delay};
    struct sm8650_video_cc_state s = {0};
    assert(!sm8650_video_cc_configure(&io, &s, 1000000000u));   /* not a table rate */
    assert(sm8650_video_cc_configure(&io, &s, 1140000000u));
    /* PLL0 at 1140 MHz: L 59, alpha 0.375; PLL1 at SM8650 default 840 MHz. */
    assert(m.cc[0x0010 / 4] == (0x3bu | 0x44u << 16 | 0x44u << 24));
    assert(m.cc[0x0014 / 4] == 0x6000);
    assert(m.cc[0x1010 / 4] == (0x2bu | 0x44u << 16 | 0x44u << 24) && m.cc[0x1014 / 4] == 0xc000);
    assert(m.cc[0x0020 / 4] == 0x20485699 && m.cc[0x0038 / 4] == 0x34 && m.cc[0x001c / 4] == 5);
    assert((m.cc[0x0000 / 4] & 5) == 4 && m.cc[0x0004 / 4] == 0);   /* reset released, output off, standby */
    assert((m.gcc[0x32004 / 4] & 1) && (m.gcc[0x32030 / 4] & 1));
    /* SM8650 lives at 0x8150; the SM8550 0x8140 location stays untouched. */
    assert((m.cc[0x80f4 / 4] & 1) && (m.cc[0x8124 / 4] & 1) && (m.cc[0x8150 / 4] & 1));
    assert((m.cc[0x8140 / 4] & 1) == 0);
    assert((m.cc[0x804c / 4] & 0xfff006) == (2u << 20 | 2u << 16 | 6u << 12));
    assert(s.mvs0_div == 3 && s.mvs0c_div == 2);

    assert(!sm8650_video_cc_hardware_on(&io, &s));   /* the controller first */
    m.ordered = 0;
    assert(sm8650_video_cc_controller_on(&io, &s));
    assert((m.cc[0x0000 / 4] & 1) && m.cc[0x0004 / 4] == 1 && (m.cc[0x0018 / 4] & 7) == 7);
    assert((m.cc[0x8004 / 4] & 0x71f) == (1u << 8 | 1u));    /* PLL0, pre-divider 1 */
    assert(!(m.cc[0x8000 / 4] & 2));                          /* force enable released */
    assert((m.gcc[0x32018 / 4] & 5) == 1);                    /* AXI on, reset released */
    assert(sm8650_video_cc_hardware_on(&io, &s));
    /* MVS0C domain powered (collapse cleared, then retention), then its clock */
    assert(m.order[0] == 0x804cu && m.order[1] == 0x804cu && m.order[2] == (0x8064u | 1u << 31));
    assert(sm8650_video_cc_hardware_mode(&io, &s, true) && (m.cc[0x80a4 / 4] & 2));
    sm8650_video_cc_controller_off(&io, &s);
    assert(s.controller_on);                                   /* the core stays on while the hardware is */
    sm8650_video_cc_hardware_off(&io, &s);
    assert(!(m.cc[0x80a4 / 4] & 2) && (m.cc[0x80a4 / 4] & 1) && !s.hardware_on);
    sm8650_video_cc_controller_off(&io, &s);
    assert(!s.controller_on && (m.cc[0x804c / 4] & 1) && !(m.cc[0x0000 / 4] & 1) && (m.cc[0x8004 / 4] & 0x71f) == 0);
    printf("SM8650 video clocks: configure, controller/core on, hardware mode, off: ok (%u writes, %u us)\n", m.writes, m.delays);
}

static void check_rate_table(void)
{
    const uint32_t good[] = {588000000u, 900000000u, 1140000000u, 1305000000u, 1440000000u, 1600000000u};
    for (unsigned i = 0; i < sizeof good / sizeof good[0]; i++) {
        struct model m;
        memset(&m, 0, sizeof m);
        struct sm8650_video_cc_io io = {&m, rd, wr, delay};
        struct sm8650_video_cc_state s = {0};
        assert(sm8650_video_cc_configure(&io, &s, good[i]));
    }
    assert(!sm8650_video_cc_configure(NULL, NULL, 588000000u));
    printf("SM8650 video clocks: all six MVS0 rates accepted, invalid arguments refused\n");
}

static void check_pll_timeout(void)
{
    static struct model m;
    memset(&m, 0, sizeof m);
    m.stuck_pll = 1;
    m.cc[0x804c / 4] = 1;
    struct sm8650_video_cc_io io = {&m, rd, wr, delay};
    struct sm8650_video_cc_state s = {0};
    assert(sm8650_video_cc_configure(&io, &s, 1140000000u));
    assert(!sm8650_video_cc_controller_on(&io, &s));
    assert(s.failed_step == Sm8650VideoStepPll0Lock && !s.controller_on);
    printf("SM8650 video clocks: a PLL that never locks fails the controller\n");
}

int main(void)
{
    check_power_on();
    check_rate_table();
    check_pll_timeout();
    puts("PASS: SM8650 video clock sequences and register model");
    return 0;
}
