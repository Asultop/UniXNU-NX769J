// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <cstdio>
#include <cstring>
#include "AdspRamFixture.h"
using namespace nx769j_power;

int main() {
    AdspTestSink sink;
    auto &ram = sink.mapper;
    AdspMemory<AdspTestSink> memory(sink);
    const uint8_t source[8] = {1,2,3,4,5,6,7,8};
    bool authorized = false;
    auto live = [&] { return authorized; };
    constexpr auto dsp = AdspBoot::Dsp, dtb = AdspBoot::Dtb;
    constexpr uint32_t base = NX_ADSP_BASE, end = base + NX_ADSP_SIZE;
    assert(!memory.place(dsp, base, source, 8, live));
    assert(!ram.writes && !ram.reads);
    authorized = true;
    for (unsigned n = 1; n <= 8; ++n) {
        const auto address = base + n * 16;
        assert(memory.place(dsp, address, source, n, live));
        assert(*ram.at(address - 1) == 0xbb && *ram.at(address + n) == 0xbb);
        assert(!std::memcmp(ram.at(address), source, n));
    }
    assert(memory.place(dtb, NX_ADSP_DTB_BASE + 0x200, source, 8, live));
    assert(*ram.at(NX_ADSP_DTB_BASE + 0x1ff) == 0xbb && *ram.at(NX_ADSP_DTB_BASE + 0x208) == 0xbb);
    assert(memory.place(dsp, end - 4, source, 3, live) && *ram.at(end - 1) == 0xbb);
    const auto writes = ram.writes;
    assert(!memory.place(7, base, source, 8, live));
    assert(!memory.place(dsp, base + 2, source, 8, live));
    assert(!memory.place(dsp, end - 4, source, 5, live));
    assert(!memory.place(dsp, end - 4, source, 8, live));
    assert(!memory.place(dsp, base, source, UINT32_MAX, live));
    assert(!memory.place(dtb, NX_ADSP_DTB_BASE - 4, source, 8, live));
    assert(!memory.place(dtb, NX_ADSP_DTB_BASE, source, 7, live));
    assert(!memory.place(dsp, base, nullptr, 8, live));
    assert(!memory.place(dsp, base, source, 0, live));
    assert(writes == ram.writes);

    // Reject the whole transfer before the first store on a Device mapping.
    ram.normal = false;
    assert(!memory.place(dsp, base, source, 7, live));
    for (unsigned i = 0; i < 8; ++i) assert(ram.at(base)[i] == 0xbb);
    ram.normal = true;
    ram.failWrite = true;
    assert(!memory.place(dsp, base, source, 8, live));
    ram.failWrite = false;
    ram.failVerify = true;
    assert(!memory.place(dsp, base, source, 8, live));
    ram.failVerify = false;
    ram.corruptTail = true;
    assert(!memory.place(dsp, base, source, 7, live));
    ram.corruptTail = false;

    // Revoke after the first word or one of the exact byte stores.
    for (unsigned n : {4u, 5u, 6u}) {
        const auto address = base + 0x200 + 16 * n;
        const auto reads = ram.reads;
        auto held = [&] { return ram.at(address)[n - 1] == 0xbb; };
        assert(!memory.place(dsp, address, source, 7, held));
        assert(!std::memcmp(ram.at(address), source, n));
        for (unsigned i = n; i < 8; ++i) assert(ram.at(address)[i] == 0xbb);
        assert(ram.reads == reads);
    }
    std::puts("PASS ADSP exact lengths, byte readback, ownership loss, Device rejection and gaps");
}
