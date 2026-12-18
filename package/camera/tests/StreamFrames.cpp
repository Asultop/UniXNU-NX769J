// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../Nx769jStream.h"
#include <cassert>
#include <cstring>
#include <initializer_list>

namespace {

uint8_t pixels[kOpdCamCount][kOpdCamOutYuy2Bytes];

struct Buffer {
    uint8_t data[nx769j::maxPayload]{};
    unsigned shortAt = UINT32_MAX;

    uint32_t writeBytes(unsigned offset, const void *src, uint32_t count) {
        assert(count && offset + count <= sizeof(data));
        if (shortAt == offset) --count;
        std::memcpy(data + offset, src, count);
        return count;
    }
};

void testCompletion()
{
    const uint64_t a = 0x180000000ull, n = nx769j::ifeSlotBytes;
    assert(nx769j::ifeSlot(a, n, 0) && nx769j::ifeSlot(a + n, n, a));
    assert(nx769j::ifeSlot(a, n, a + n) && nx769j::ifeSlot((1ull << 36) - n, n, a));
    assert(!nx769j::ifeSlot(a + n - 0x4000, n, a));
    assert(!nx769j::ifeSlot(a, n, a) && !nx769j::ifeSlot(a, n - 1, 0));
    assert(!nx769j::ifeSlot((1ull << 36) - n + 0x4000, n, 0));
    assert(!nx769j::ifeSlot(a + 4, n, 0) && !nx769j::ifeSlot(0, n, 0));
    assert(!nx769j::rdi0Done(0));
    assert(!nx769j::rdi0Done(UINT32_MAX));
    assert(!nx769j::rdi0Done(0x1d));
    assert(nx769j::rdi0Done(2));
    assert(!nx769j::freshFrame(0, 0, 0));
    assert(!nx769j::freshFrame(8, 8, 1));
    assert(!nx769j::freshFrame(9, 8, 1));
    assert(nx769j::freshFrame(9, 8, 0));
    assert(nx769j::freshFrame(10, 9, 1));
}

void testShortTransfers()
{
    nx769j::UvcFrame frame;
    Buffer buffer;
    assert(!frame.send(&buffer, 128, pixels[0], 1));
    frame.begin(23);
    assert(!frame.send<Buffer>(nullptr, 128, pixels[0], 1));
    assert(!frame.send(&buffer, 128, nullptr, 1));
    assert(!frame.send(&buffer, 12, pixels[0], 1));
    for (unsigned offset : {0u, 12u}) {
        buffer.shortAt = offset;
        assert(!frame.send(&buffer, 128, pixels[0], 1));
        assert(frame.offset == 0);
    }
    buffer.shortAt = UINT32_MAX;
    assert(frame.send(&buffer, 128, pixels[0], 1) == 128);
    assert(frame.offset == 116);
}

void testInterleavedFrames()
{
    nx769j::UvcFrame frame[kOpdCamCount]{};
    unsigned delivered[kOpdCamCount]{};
    unsigned packets[kOpdCamCount]{};
    Buffer buffer;
    for (unsigned i = 0; i < kOpdCamCount; ++i) {
        frame[i].begin(12345 + i);
        for (unsigned j = 0; j < kOpdCamOutYuy2Bytes; ++j)
            pixels[i][j] = uint8_t(j + 71u * i);
    }
    while (!frame[0].empty() || !frame[1].empty()) {
        for (unsigned i = 0; i < kOpdCamCount; ++i) {
            if (frame[i].empty()) continue;
            const unsigned length = i ? 16384 : 131072;
            const unsigned sent = frame[i].send(&buffer, length, pixels[i], 55);
            assert(sent > 12 && sent <= length && sent <= nx769j::maxPayload);
            uint32_t pts = 0;
            std::memcpy(&pts, buffer.data + 2, sizeof(pts));
            assert(buffer.data[0] == 12 && pts == 12345 + i);
            assert((buffer.data[1] & 1) == 1);
            assert(!std::memcmp(buffer.data + 12, pixels[i] + delivered[i], sent - 12));
            delivered[i] += sent - 12;
            ++packets[i];
            assert(bool(buffer.data[1] & 2) == (delivered[i] == kOpdCamOutYuy2Bytes));
        }
    }
    assert(packets[0] == 29 && packets[1] == 113);
    assert(delivered[0] == kOpdCamOutYuy2Bytes && delivered[1] == kOpdCamOutYuy2Bytes);
    frame[1].begin(789);
    assert(frame[1].fid == 0 && frame[0].fid == 1 && frame[0].empty());
}

} // namespace

int main()
{
    testCompletion();
    testShortTransfers();
    testInterleavedFrames();
}
