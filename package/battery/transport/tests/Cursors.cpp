// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../Glink.h"
#include <cassert>

using nx769j_power::GlinkCursors;

int main() {
    constexpr unsigned size = 0x4000;
    constexpr GlinkCursors empty{};
    static_assert(empty.valid(size, size));
    static_assert(empty.txRoom(size) == size - 24 && empty.rxBytes(size) == 0);
    constexpr GlinkCursors wrapped{32, size - 24, size - 8, 16};
    static_assert(wrapped.txRoom(size) == 32 && wrapped.rxBytes(size) == 24);
    constexpr GlinkCursors before{size - 8, 16, size - 24, size - 8};
    static_assert(GlinkCursors{8, 16, size - 24, 8}.follows(before, size, size));
    static_assert(!GlinkCursors{24, 16, size - 24, 8}.follows(before, size, size)); // past TX head
    static_assert(!GlinkCursors{8, 16, size - 24, size - 16}.follows(before, size, size)); // RX shrank
    static_assert(!GlinkCursors{8, 24, size - 24, 8}.follows(before, size, size)); // foreign AP head
    static_assert(!GlinkCursors{8, 16, size - 16, 8}.follows(before, size, size)); // foreign AP tail
    static_assert(!before.follows(before, size, 0));
    static_assert(wrapped.txValid(size) && !wrapped.valid(size, 0)); // 480 missing
    constexpr GlinkCursors full{0, size - 8, 8, 0};
    static_assert(full.txRoom(size) == 0 && full.rxBytes(size) == size - 8);
    for (unsigned i = 0; i < size + 8; ++i) {
        const bool aligned = i < size && i % 8 == 0;
        GlinkCursors a{i, 0, 8, i}, b{0, i, i, 0};
        assert(a.valid(size, size) == aligned && b.valid(size, size) == aligned);
    }
    GlinkCursors bad{0, 0, 0, 0xffffffff};
    assert(!bad.rxValid(size) && bad.txValid(size) && bad.rxBytes(size) == 0);
    assert(!empty.rxValid(0) && !empty.txValid(24) && !empty.txValid(size - 1));
    assert(!empty.rxValid(size_t(-1)) && !wrapped.rxValid(0x2000));
}
