// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../drivers/Nx769jReport.h"
#include <cassert>
#include <cstdio>
#include <cstring>
using namespace nx_report;
struct Request { uint32_t n, padding; Interest items[count]; };
int main() {
    Request req{count, 0, {}};
    for (unsigned i = 0; i < count; ++i)
        req.items[i] = {77, channels[i], 1, 0, 0x100, 1, 0};
    Selection sub{};
    Record out[count]{};
    uint64_t n = 3;
    auto read = [&](uint64_t id, uint64_t &v) { v = n + (id == channels[0]); return true; };
    assert(!sub.update(out, sizeof(out), 7, false, 0, read));
    for (size_t size = 0; size < sizeof(req); ++size)
        assert(!sub.configure(&req, size, 77) && !sub.size);
    assert(!sub.configure(nullptr,sizeof(req),77));
    for (unsigned i = 0; i < 11; ++i) {
        Request bad = req;
        switch (i) {
        case 0: bad.n=0; break;
        case 1: bad.n=UINT32_MAX; break;
        case 2: bad.items[1].provider++; break;
        case 3: bad.items[2].channel=1; break;
        case 4: bad.items[1].channel=channels[0]; break;
        case 5: bad.items[1].format=2; break;
        case 6: bad.items[2].reserved=1; break;
        case 7: bad.items[1].categories=0; break;
        case 8: bad.items[0].elements=0; break;
        case 9: bad.items[0].elements=2; break;
        case 10: bad.items[1].index=-1; break;
        }
        assert(!sub.configure(&bad,sizeof(bad),77) && !sub.size);
    }
    assert(sub.configure(&req,sizeof(req),77) && sub.size==count);
    assert(!sub.configure(&req,sizeof(req),77));
    assert(!sub.update(out,sizeof(out)-1,6,false,0,read));
    assert(sub.update(out,sizeof(out),7,false,0,read));
    assert(out[0].value==4 && out[1].value==3 && out[2].timestamp==7);
    assert(sub.update(out,sizeof(out),8,true,99,read) && out[0].value==4);
    assert(!sub.update(out,sizeof(out),9,true,98,read));
    n=12;
    assert(sub.update(out,sizeof(out),10,true,99,read));
    for (auto &v:out) assert(v.value==9 && v.timestamp==10 && !v.reserved[2]);
    Record prev[count];
    memcpy(prev,out,sizeof(prev));
    n=2;
    assert(!sub.update(out,sizeof(out),11,true,99,read));
    assert(!memcmp(prev,out,sizeof(out)));
    n=14;
    assert(sub.update(out,sizeof(out),12,true,99,read) && out[0].value==2);
    puts("PASS 24A446 interest bounds, per-client IDs, samples and deltas");
}
