// SPDX-License-Identifier: BSD-2-Clause-Patent
// No hardware access. Model separate shadow writes and the post-flush edge.
#include "../display/Nx769jTb710Dpu.h"
#include <cassert>
#include <map>
#include <utility>
#include <vector>

namespace {
using namespace nx769j_tb710_dpu;
using Word = std::pair<uint32_t, uint32_t>;

Surface companion(unsigned slot) {
    return {iova(slot), 81920, 4608, 128, 11509760};
}

struct Fake {
    std::map<uint32_t, uint32_t> words;
    std::vector<Word> writes;
    uint32_t tear = UINT32_MAX, reads = 0, when = 2;

    explicit Fake(uint32_t page = latch::kSplash) {
        // R378 paired readback. Extra plane and mode registers are test
        // inputs, not claims about the unmeasured firmware defaults.
        words = {{0, 0xa0000000}, {0x160f4, 2}, {0x160e8, 3}, {0x160fc, 0x30000},
                 {latch::kFlush, 0}, {latch::kAutoRefresh, 0x80000001}, {latch::kIntfConfig, 0},
                 {latch::kIntfFrame, 17}, {latch::kMdpFrame, 811}};
        for (uint32_t p : {latch::kVig0, latch::kVig1}) {
            words[p] = 0x9b0022e;
            words[p+8] = p == latch::kVig0 ? 0 : 558;
            words[p+0x14] = page;
            words[p+0x1c] = 0;
            words[p+0x24] = 0x1170;
            words[p+0x28] = 0;
            words[p+0x30] = 0x237ff;
            words[p+0x34] = 0x3020001;
            words[p+0x38] = p == latch::kVig0 ? 0x80000000 : 0;
            words[p+0x44] = p == latch::kVig0 ? 0 : 0x40000000;
            words[p+0x12c] = words[p+0x138] = 0;
        }
    }

    uint32_t operator()(uint32_t offset) {
        assert(words.count(offset));
        if (offset == tear && ++reads == when) return words.at(offset) ^ 0x80000000u;
        return words.at(offset);
    }

    void write(uint32_t offset, uint32_t value) {
        assert(words.count(offset) && !words[latch::kFlush]);
        writes.emplace_back(offset, value);
        words[offset] = value;
    }

    void advance() {
        words[latch::kFlush] = 0;
        words[latch::kMdpFrame]++;
    }
};

void testLayout() {
    assert(iova(4) == 0x18000000 && iova(5) == 0x1a000000 && iova(6) == 0x1c000000);
    assert(!iova(3) && !iova(7) && !iova(UINT32_MAX));
    assert(kPages == 2810 && kPages * 4096 == kTotalBytes);
    std::vector<uint64_t> pages(kPages);
    for (unsigned i = 0; i < kPages; ++i) pages[i] = 0x100000000ull + uint64_t(i) * 8192;
    assert(validPages(pages.data(), kPages));
    assert(!validPages(nullptr, kPages) && !validPages(pages.data(), kPages-1) &&
           !validPages(pages.data(), kPages+1));
    for (uint64_t pa : std::vector<uint64_t>{0, 0x1001, 1ull << 48, latch::kSplash,
                                           latch::kSlot0, smmu::kSplashEnd-4096}) {
        pages.back() = pa;
        assert(!validPages(pages.data(), kPages));
    }
    for (auto field : {&Surface::iova, &Surface::pixelOffset, &Surface::pixelPitch,
                       &Surface::flagPitch, &Surface::totalBytes}) {
        Fake io;
        Scanout dpu;
        auto s = companion(4);
        assert(valid(s));
        ++(s.*field);
        assert(!valid(s) && !dpu.post(io, latch::kSplash, s));
        assert(!dpu.active() && io.writes.empty());
    }
    for (uint32_t page : {0u, 1u, smmu::kSplashEnd, latch::kSlot0+4096u, iova(5)}) {
        Fake io(page);
        Scanout dpu;
        assert(!dpu.post(io, page, companion(4)) && io.writes.empty());
    }
}

void testInitialRefusal() {
    const Fake baseline;
    for (const auto &entry : baseline.words) {
        const auto reg = entry.first;
        if (reg == latch::kIntfFrame) continue;
        Fake io;
        io.words[reg] = UINT32_MAX;
        Scanout dpu;
        assert(!dpu.post(io, latch::kSplash, companion(4)));
        assert(!dpu.pending() && !dpu.active() && io.writes.empty());
    }
    for (uint32_t reg : {0x160f4u, 0x160e8u, 0x160fcu, latch::kMdpFrame,
                         latch::kVig0+0x14, latch::kVig1+0x14, latch::kVig1+0x1c,
                         latch::kVig0+0x24, latch::kVig1+0x28, latch::kVig0+0x30,
                         latch::kVig1+0x34, latch::kVig0+0x38, latch::kVig1+0x44}) {
        Fake io;
        io.tear = reg;
        Scanout dpu;
        assert(!dpu.post(io, latch::kSplash, companion(4)) && io.writes.empty());
    }
    Fake io;
    Scanout dpu;
    io.words[latch::kFlush] = 0x400;
    assert(!dpu.post(io, latch::kSplash, companion(4)) && io.writes.empty());
    io.words[latch::kFlush] = 0;
    io.words[latch::kVig1+0x38] = 1;
    assert(!dpu.post(io, latch::kSplash, companion(4)) && io.writes.empty());
    io.words[latch::kVig1+0x38] = 0;
    io.words[latch::kVig0+0x14] = latch::kSlot0;
    assert(!dpu.post(io, latch::kSplash, companion(4)) && io.writes.empty());
}

void testLifecycle() {
    Fake io(latch::kSlot0);
    const auto original = io.words;
    Scanout dpu;
    assert(dpu.post(io, latch::kSlot0, companion(4)));
    assert(dpu.active() && !dpu.active(io) && dpu.pinned(4) && !dpu.pinned(5));
    assert(!dpu.owned(io) && dpu.owned(io, true));
    io.words[latch::kFlush] |= 0x40;
    assert(!dpu.owned(io, true));
    io.words[latch::kFlush] = 3;
    assert(dpu.pendingSlot() == 4 && dpu.frontSlot() == -1);
    assert(io.writes.size() == 17 && io.writes.back() == Word(latch::kFlush, 3));
    for (uint32_t p : {latch::kVig0, latch::kVig1}) {
        assert(io.words[p+0x14] == 0x18014000 && io.words[p+0x1c] == 0x18000000);
        assert(io.words[p+0x24] == 4608 && io.words[p+0x28] == 128);
        assert(io.words[p+0x30] == 0x800237ff && io.words[p+0x34] == 0x03010002);
        assert(io.words[p+0x38] == (original.at(p+0x38) | 1) && io.words[p+0x44] == 0x40000000);
        assert(io.words[p+8] == original.at(p+8));
    }
    uint32_t frame = 99;
    assert(!dpu.confirm(io, &frame) && frame == 99);
    assert(!dpu.post(io, latch::kSlot0, companion(5)));
    assert(!dpu.restore(io, latch::kSplash) && io.writes.size() == 17);
    io.words[latch::kFlush] = 0;
    assert(!dpu.confirm(io, &frame) && !dpu.active(io));
    io.advance();
    assert(dpu.confirm(io, &frame) && frame == 812 && dpu.frontSlot() == 4);
    assert(dpu.active(io) && !dpu.pending() && !dpu.confirm(io, nullptr));
    assert(!dpu.post(io, latch::kSlot0, companion(4)));
    for (unsigned i = 1; i <= 96; ++i) {
        const unsigned slot = 4+i%3;
        const unsigned old = unsigned(dpu.frontSlot());
        io.writes.clear();
        assert(dpu.post(io, latch::kSlot0, companion(slot)));
        assert(dpu.pinned(old) && dpu.pinned(slot) && !dpu.pinned(7));
        assert(io.writes.size() == 5 && io.writes.back() == Word(latch::kFlush, 3));
        io.advance();
        assert(dpu.confirm(io, &frame) && !dpu.pinned(old) && dpu.pinned(slot));
        assert(!dpu.pending() && dpu.active(io));
    }
    io.writes.clear();
    assert(!dpu.restore(io, iova(4)) && io.writes.empty());
    assert(dpu.restore(io, latch::kSplash) && dpu.restoring() && dpu.pending());
    assert(!dpu.restore(io, latch::kSplash) && !dpu.post(io, latch::kSlot0, companion(5)));
    assert(io.writes.size() == 17 && dpu.pinned(4) && !dpu.confirm(io, nullptr));
    io.advance();
    assert(dpu.confirm(io, nullptr) && !dpu.pinned(4) && !dpu.active());
    for (const auto &entry : original) {
        const auto reg = entry.first;
        if (reg == latch::kMdpFrame) continue;
        const bool address = reg == latch::kVig0+0x14 || reg == latch::kVig1+0x14;
        assert(io.words[reg] == (address ? latch::kSplash : entry.second));
    }
    assert(latch::splashReady(io));
}

void testFaultRecovery() {
    for (uint32_t pipe : {latch::kVig0, latch::kVig1}) {
        for (uint32_t reg : {0x12cu, 0x138u}) {
            Fake io;
            Scanout dpu;
            assert(dpu.post(io, latch::kSplash, companion(4)));
            io.advance();
            assert(dpu.confirm(io, nullptr));
            assert(dpu.post(io, latch::kSlot0, companion(5)));
            io.advance();
            io.words[pipe+reg] = 1;
            assert(!dpu.confirm(io, nullptr) && !dpu.active(io) && !dpu.check(io));
            unsigned bit = unsigned(pipe == latch::kVig1) + 2u*unsigned(reg == 0x12c);
            assert(dpu.errors() == (1u << bit));
            assert(dpu.pinned(4) && dpu.pinned(5));
            assert(dpu.restore(io, latch::kSlot0) && dpu.pinned(4) && dpu.pinned(5));
            io.advance();
            assert(dpu.confirm(io, nullptr) && !dpu.active() && !dpu.pinned(4) && !dpu.pinned(5));
            assert(io.words[pipe+reg] == 1);
            io.words[pipe+reg] = 0;
            assert(!dpu.post(io, latch::kSlot0, companion(6)));
        }
    }
}

void testUncertainFlip() {
    Fake io;
    Scanout dpu;
    assert(dpu.post(io, latch::kSplash, companion(5)));
    io.advance();
    io.tear = latch::kVig1+0x1c;
    assert(!dpu.confirm(io, nullptr));
    io.tear = UINT32_MAX;
    assert(!dpu.confirm(io, nullptr));
    io.advance();
    assert(dpu.confirm(io, nullptr));
    assert(dpu.post(io, latch::kSlot0, companion(6)));
    io.advance();
    io.words[latch::kVig0+0x14] = iova(5)+kPixelOffset;
    assert(!dpu.owned(io, true) && !dpu.confirm(io, nullptr) && !dpu.restore(io, latch::kSplash));
    assert(dpu.pinned(5) && dpu.pinned(6));
    io.words[latch::kVig0+0x14] = iova(6)+kPixelOffset;
    assert(dpu.restore(io, latch::kSplash));
    io.advance();
    io.words[latch::kAutoRefresh] = 0;
    assert(!dpu.confirm(io, nullptr) && dpu.pinned(5) && dpu.pinned(6));
    ++io.words[latch::kIntfFrame];
    assert(dpu.confirm(io, nullptr) && !dpu.active());
    io.words[latch::kIntfFrame] = UINT32_MAX-1;
    assert(dpu.post(io, latch::kSplash, companion(4)));
    io.words[latch::kFlush] = 0;
    io.words[latch::kIntfFrame] = 0;
    assert(dpu.confirm(io, nullptr));
    assert(dpu.post(io, latch::kSlot0, companion(5)));
    io.words[latch::kFlush] = 0;
    io.words[latch::kIntfFrame] = UINT32_MAX;
    assert(!dpu.confirm(io, nullptr));
    io.words[latch::kIntfFrame] = 1;
    assert(!dpu.confirm(io, nullptr));
    io.words[latch::kIntfFrame] = 2;
    assert(dpu.confirm(io, nullptr));
}
} // namespace

int main() {
    testLayout();
    testInitialRefusal();
    testLifecycle();
    testFaultRecovery();
    testUncertainFlip();
}
