// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../storage/Nx769jMpssPower.h"
#include <cassert>
#include <cstring>

using namespace nx_mpss;
using A = nx769j_power::AdspBandwidth;
using B = nx769j_power::AdspBcm;
alignas(4096) static uint32_t page[1024];
static NX_MPSS_RECORD box{NX_MPSS_TAG, 19, NX_MPSS_HEAP_FIRST, NX_MPSS_REGIONS, 1};
static bool granted, cold, hlos, refuse, stalled;
static unsigned issued, releaseCount, sends, unknown, high;
static uint32_t payload[17];
static bool owns(void *, uint64_t gen) { return granted && gen == 19; }
static bool release(void *, uint64_t gen) { ++releaseCount; return owns(nullptr, gen); }
static bool initial(void *, uint64_t) { return hlos; }
static bool idle(void *, uint64_t) { return cold; }

struct Memory {
    bool assigned = false;
    bool assign(const DsmGrant &, const volatile NX_MPSS_RECORD &) {
        assert(cold && hlos && issued == 2);
        if (refuse) return false;
        assigned = true;
        return true;
    }
    bool pinned() const { return assigned; }
    bool reclaim() {
        assert(cold && assigned && sends == 2);
        assigned = false;
        return true;
    }
};
struct Io {
    bool bind(const DsmGrant &) { return true; }
    TcsResult submit(const TcsWord *w, unsigned count) {
        assert(modem_tcs::allowed(w, count));
        ++issued;
        if (unknown == issued) return TcsResult::Unknown;
        if (w[0].address == 0x30000) assert(!high && (w[0].data == 7 || w[0].data == 2));
        if (count == 7) assert(w[0].address == 0x50000 && w[6].address == 0x50068);
        return TcsResult::Done;
    }
    void close() { assert(granted); }
    bool open() { return payload[0] == 0; }
    uint32_t read(unsigned off) {
        const uint32_t desc[] = {0x4d41494c, 1, 0, 65535, 65535, 65535, 65535,
                                 104, 192, 65535, 65535, 65535, 65535, 728, 296};
        if (off < sizeof(desc)) return desc[off / 4];
        if (off == 192) return 0;
        assert(off >= 296 && off <= 360);
        return payload[(off - 296) / 4];
    }
    void writeBox(unsigned off, uint32_t value) { payload[(off - 296) / 4] = value; }
    void messageKick() {
        const char on[64] = "{class: image, res: load_state, name: modem, val: on}";
        const char off[64] = "{class: image, res: load_state, name: modem, val: off}";
        assert(payload[0] == 64 && !memcmp(payload + 1, sends ? off : on, 64));
        ++sends;
    }
    bool wait(unsigned) { if (!stalled) payload[0] = 0; return !stalled; }
};
using Device = Power<Io, Memory>;
static PowerGrant reset() {
    granted = cold = hlos = true;
    refuse = stalled = false;
    issued = sends = releaseCount = unknown = high = 0;
    memset(payload, 0, sizeof(payload));
    PowerGrant g{};
    g.family = 2;
    g.dsm = {nullptr, 19, box.Metadata, box.Metadata + 0x4000, page, owns, initial, idle};
    g.release = release;
    g.supply = owns;
    for (unsigned i : ModemResources::order)
        g.bcm.rows[i] = {A::entries[i].address, B::Valid | 1, B::Source::OwnedActive};
    for (unsigned i = 0; i < 3; ++i)
        g.arc[i] = {ModemResources::addr[i], 2, B::Source::OwnedActive};
    return g;
}
int main() {
    for (unsigned n = 0; n < 3; ++n) {
        Device d;
        auto g = reset();
        if (n == 1) { high = 1; g.arc[1].data = 9; }
        assert(d.attach(g, box) && !d.request(Request::Power));
        assert(d.request(Request::Reserve) && d.request(Request::Power));
        cold = false;
        assert(!d.request(Request::Handover) && !d.finish());
        assert(d.request(Request::Ready) && !d.request(Request::Ready));
        if (n != 2) assert(d.request(Request::Handover));
        assert(d.request(Request::Stop) && !d.finish());
        cold = true;
        assert(d.finish() && sends == 2 && releaseCount == 1 && !d.finish());
    }
    for (unsigned i = 0; i < 10; ++i) {
        Device d;
        auto g = reset();
        if (i < 7) g.bcm.rows[ModemResources::order[i]].source = B::Source::ReadResponse;
        else g.arc[i - 7].data = 100;
        assert(!d.attach(g, box) && !issued && !sends);
    }
    {
        Device d;
        auto g = reset();
        hlos = false;
        assert(!d.attach(g, box));
        hlos = true;
        assert(d.attach(g, box) && d.request(Request::Reserve));
        refuse = true;
        assert(!d.request(Request::Power) && d.finish() && !sends && releaseCount == 1);
    }
    for (unsigned i = 0; i < 3; ++i) {
        Device d;
        auto g = reset();
        assert(d.attach(g, box) && d.request(Request::Reserve));
        if (!i) stalled = true;
        if (i == 1) unknown = 3;
        if (i == 2) granted = false;
        assert(!d.request(Request::Power) && !d.finish() && !releaseCount);
    }
}
