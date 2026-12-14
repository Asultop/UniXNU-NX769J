// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <cassert>
#include "GpuPowerObserve.h"
#include "GpuReadPolicy.h"

struct Fixture {
    unsigned count, fail, closed, last;
};
static int readRegister(void *opaque, unsigned win, uint32_t off, uint32_t *word) {
    auto &f = *static_cast<Fixture *>(opaque);
    assert(hgr_allowed(win, off));
    assert(f.last <= win);
    f.last = win;
    ++f.count;
    *word = 0;
    if (f.count == f.fail) {
        *word = UINT32_MAX;
        return 0;
    }
    if (win == GGP_GCC) *word = off == 4 ? 0x80000003 : 1;
    if (win == GGP_GPUCC && off == 0x9168) *word = 1u << 31;
    if (win == GGP_GPUCC && off == 0x7000) *word = 1;
    if (f.count == f.closed) *word = off == 0x9108 ? 1 : off == 0x911c ? 0x80000000 : 0;
    return 0;
}
static ggp_report run(Fixture &f) {
    ggp_report r = {};
    const ggp_io io = {&f, readRegister};
    ggp_observe(&io, &r);
    return r;
}
int main() {
    unsigned words = 0;
    for (unsigned w = 0; w <= GGP_WINDOWS; ++w)
        for (unsigned i = 0; i < 0x10000; ++i) words += hgr_allowed(w, i);
    assert(words == 13);
    Fixture f = {};
    auto r = run(f);
    assert(f.count == 13 && r.stage == GGP_OBSERVED && r.valid_fields == 0x1fff);
    for (unsigned i = 1; i <= 13; ++i) {
        f = {0, i, 0, 0};
        assert(run(f).stage == GGP_IO_ERROR && f.count == i);
    }
    for (unsigned i = 1; i <= 7; ++i) {
        f = {0, 0, i, 0};
        r = run(f);
        assert(r.stage == (i == 1 ? GGP_CFG_OFF : i == 4 || i == 5 ? GGP_CX_OFF : GGP_CLOCK_OFF));
        assert(f.last < GGP_SMMU && (i != 1 || !f.last));
    }
}
