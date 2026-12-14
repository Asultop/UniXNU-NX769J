// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../ProxyPower.h"
#include <cassert>
#include <initializer_list>
using namespace nx769j_power;

int main() {
    Resource cx = {0x30000, 4, {0, 128, 384, 512}};
    Resource mx = {0x30004, 3, {0, 256, 416}};
    Resource xo = {0x30008, 4, {0, 1, 2, 3}};
    ProxyPlan plan = {};
    assert(plan.resolve(cx, mx, xo) && plan.cxIndex == 2 && plan.mxLevel == 416);
    assert(!plan.resolve(cx, cx, xo) && !plan.cxLevel);
    mx.count = 2;
    assert(!plan.resolve(cx, mx, xo));
    uint32_t rsc[AppsRsc::Size / 4] = {};
    AppsRsc r = {};
    auto reg = [&](unsigned offset) { assert(offset < sizeof(rsc) && !(offset & 3)); return rsc[offset/4]; };
    assert(!r.inspect(reg));
    for (unsigned version : {2u, 3u}) {
        rsc[0] = version << 16;
        const unsigned status = (AppsRsc::Tcs + (version == 3 ? 0x28 : 0x18)) / 4;
        for (unsigned i = 0; i < 3; ++i) rsc[status + 168 * i] = 1;
        rsc[status + 1] = 7;
        rsc[AppsRsc::Tcs / 4 + 1] = 4;
        assert(r.inspect(reg) && r.idle == 2 && r.pending == 4);
        rsc[status + 168 - 1] = 1u << 24;
        assert(r.inspect(reg) && !r.idle);
    }
    Aoss a = {};
    uint32_t d[256] = {0x4d41494c, 1};
    d[13] = 0x100; d[14] = 0x100;
    auto qmp = [&](unsigned off) { assert(!(off & 3) && (off < 60 || off == 256)); return d[off / 4]; };
    assert(a.inspect(qmp) == Aoss::Closed);
    for (unsigned i = 3; i <= 6; ++i) d[i] = d[i+6] = Aoss::Up;
    assert(a.inspect(qmp) == Aoss::Open && a.up == 255);
    d[64] = 100;
    assert(a.inspect(qmp) == Aoss::Busy);
    assert(a.inspect([&](unsigned off){ if (off == 256) ++d[4]; return qmp(off); }) == Aoss::Changed);
    d[7] = 256; d[8] = 252;
    assert(a.inspect(qmp) == Aoss::Invalid);
    d[7] = d[8] = 0;
    for (auto offset : {0u, 61u, 0x3fcu, 0xfffffffcu}) {
        d[14] = offset;
        assert(a.inspect(qmp) == Aoss::Invalid);
    }
}
