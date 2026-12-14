// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <cassert>
#include <cstring>
#include <map>
#include "../Survey.h"
#include "../CmdDb.h"
using namespace nx769j_power;

static uint32_t smem[SmemSize / 4], db[CmdDbSize / 4];
static constexpr unsigned part = 0x19f000, toc = SmemSize - 0x1000;
static bool change, moveCursor;
static int readWord(void *, uint32_t offset, uint32_t *word) {
    assert(offset % 4 == 0 && offset < SmemSize);
    // Only the first four cursor words. No TX bytes or unused descriptor words.
    assert(offset < part + 64 || offset >= part + 80);
    assert(offset < part + 96 || offset >= part + 96 + 16384);
    *word = smem[offset / 4];
    if (moveCursor && offset == part + 48) smem[offset / 4] += 8;
    if (change && offset == part + 32) smem[(part + 12) / 4] += 8;
    return 1;
}
static int scan(Survey &out, unsigned budget = 8192) {
    HoujiSmemReader r = {readWord, nullptr, SmemSize, 0, budget, 0, 0};
    return out.scan(r);
}
static void survey() {
    Survey out = {};
    assert(scan(out) == HoujiSmemNoTable);
    auto table = smem + toc / 4;
    table[0] = 0x434f5424; table[1] = 1; table[2] = 15;
    auto entry = table + 8 + 12; // AP/ADSP follows the TOC entry.
    entry[0] = part; entry[1] = 0x60000; entry[3] = 2u << 16; entry[4] = 32;
    auto p = smem + part / 4;
    p[0] = 0x54525024; p[1] = entry[3]; p[2] = p[4] = entry[1];
    p[3] = 96 + 16384;
    p[8] = 478u << 16 | 0xa5a5; p[9] = 32;
    p[20] = 479u << 16 | 0xa5a5; p[21] = 16384;
    HoujiSmemReader r = {readWord, nullptr, SmemSize, 0, 8192, 0, 0};
    assert(!out.scan(r) && out.present == 12 && out.valid == 12 && !out.hasSlave);
    assert(r.reads == 89 && r.last_offset == 0x19f010);
    assert(out.offsets[Survey::Desc] == part + 48 && out.offsets[Survey::Tx] == part + 96);
    assert(!out.offsets[Survey::Rx] && out.txLayout() && !out.fifoLayout());
    SmemWindow mapped{smem, sizeof(smem)};
    auto reader = mapped.reader();
    assert(!out.scan(reader) && out.txLayout() && !out.fifoLayout() && reader.reads == 89);
    mapped.bytes -= 4;
    reader = mapped.reader();
    assert(out.scan(reader) == HoujiSmemInvalid && !reader.reads && !out.txLayout());
    assert(!scan(out));
    assert(out.cursors.txValid(out.sizes[3]) && !out.cursors.rxValid(out.sizes[4]));
    moveCursor = true;
    assert(scan(out) == HoujiSmemChanged && !out.valid);
    assert(!out.offsets[Survey::Desc] && !out.offsets[Survey::Tx] && !out.part.offset);
    moveCursor = false;
    assert(scan(out, 10) == HoujiSmemBudget && !out.present);
    auto item = p + p[3] / 4;
    p[3] += 360;
    item[0] = 443u << 16 | 0xa5a5; item[1] = 344; item[2] = 4;
    auto in = item + 4;
    in[0] = 0x504d5324; in[1] = 1; in[2] = 2; in[3] = 16 | (1u << 16);
    std::memcpy(in + 5, "slave-kernel", 13); in[9] = 2;
    assert(!scan(out) && out.hasSlave && out.slave == 2 && out.valid == 13);
    Smp2p link;
    assert(!out.observe(link).ready);
    in[9] = 0;
    assert(!scan(out) && !out.observe(link).ready);
    in[9] = 2;
    assert(!scan(out) && out.observe(link).ready);
    // A peer-sized RX slot can arrive after ready. Survey skips its payload.
    auto rx = p + p[3] / 4;
    p[3] += 16 + 256;
    rx[0] = 480u << 16 | 0xa5a5; rx[1] = 256;
    assert(!scan(out) && out.fifoLayout() && out.sizes[Survey::Rx] == 256);
    assert(out.offsets[Survey::Rx] == part + p[3] - 256);
    p[15] = 256;
    assert(!scan(out) && !out.fifoLayout());
    p[15] = 0;
    p[3] -= 16 + 256;
    // A cached allocation is diagnostic only, even with valid cursors.
    p[4] = p[2] - 32 - 256;
    auto cached = p + (p[2] - 32) / 4;
    cached[0] = rx[0]; cached[1] = 256;
    assert(!scan(out) && out.sizes[Survey::Rx] == 256 && !out.fifoLayout());
    p[4] = p[2];
    in[2] = 1;
    assert(!scan(out) && !out.hasSlave && out.present == 13 && out.valid == 12);
    assert(!out.observe(link).ready && !link.ready());
    item[1] = UINT32_MAX;
    assert(scan(out) == HoujiSmemInvalid && !out.present);
    item[1] = 344; change = true;
    assert(scan(out) == HoujiSmemChanged && !out.present);
}
static void bootBattery() {
    // Only listed words are readable. No other payload, gap, or word 7.
    struct Image {
        std::map<unsigned, uint32_t> words;
        unsigned trigger = 0, mutate = 0, fail = 0;
    } image;
    auto &w = image.words;
    auto read = [](void *ctx, uint32_t offset, uint32_t *word) -> int {
        auto &im = *static_cast<Image *>(ctx);
        assert(!(offset & 3) && offset < SmemSize && im.words.count(offset));
        if (offset == im.fail) return 0;
        *word = im.words.at(offset);
        if (offset == im.trigger) {
            im.words.at(im.mutate) ^= 8;
            im.trigger = 0;
        }
        return 1;
    };
    BootBattery boot = {};
    HoujiSmemReader r = {};
    auto check = [&](int rc, const char *reason = nullptr, unsigned budget = 2048, unsigned extent = SmemSize) {
        r = {read, &image, extent, 0, budget, 0, 0};
        assert(boot.scan(r) == rc && r.reads <= budget && r.reads <= 2048);
        if (rc) {
            assert(boot.reason && reason && !std::strcmp(boot.reason, reason));
            for (unsigned i = 0; i < 3; ++i) assert(!boot.mv[i] && !boot.soc[i]);
        } else assert(!boot.reason);
    };
    constexpr unsigned base = 0x1000, size = 0xb2000, entry = toc + 32 + 13 * 48;
    check(HoujiSmemInvalid, "smem-size", 2048, SmemSize + 4096);
    assert(!r.reads);
    w[toc] = 0; w[toc + 4] = 1; w[toc + 8] = 15;
    check(HoujiSmemNoTable, "toc-invalid");
    w[toc] = 0x434f5424;
    for (unsigned i = 0; i < 15; ++i) w[toc + 32 + i * 48 + 12] = UINT32_MAX;
    w[toc + 32 + 48 + 12] = 2u << 16;
    check(HoujiSmemMissing, "global-missing");
    assert(r.reads == 19 && !boot.globalOffset);
    image.trigger = entry + 12; image.mutate = toc + 8;
    check(HoujiSmemChanged, "smem-changed");
    w[toc + 8] = 15;
    w[entry] = base; w[entry + 4] = toc; w[entry + 12] = 0xfffefffe; w[entry + 16] = 32;
    check(HoujiSmemInvalid, "global-invalid");
    w[entry + 4] = size;
    w[base] = 0x54525024; w[base + 4] = 0xfffefffe; w[base + 8] = w[base + 16] = size;
    w[base + 12] = 32;
    check(HoujiSmemMissing, "item81-missing");
    assert(boot.globalOffset == base && !boot.headers.uncached && !boot.headers.cached);

    // RAM28 geometry with synthetic unrelated items. The old walk ended at 76.
    auto add = [&](unsigned at, unsigned id, unsigned pads = 0) {
        w[at] = (id << 16) | 0xa5a5; w[at + 4] = 32; w[at + 8] = pads;
    };
    constexpr unsigned first = base + 32, last = first + 14 * 48, data = last + 16;
    for (unsigned i = 0; i < 15; ++i) add(first + 48 * i, 100 + i);
    w[base + 12] = 32 + 15 * 48;
    check(HoujiSmemBudget, "read-budget", 76);
    assert(r.reads == 76 && r.last_offset == last + 8);
    check(HoujiSmemMissing, "item81-missing");
    assert(r.reads == 81 && r.last_offset == base + 16);
    assert(boot.headers.uncached == 15 && !boot.headers.cached);
    image.trigger = last; image.mutate = base + 12;
    check(HoujiSmemChanged, "smem-changed");
    w[base + 12] ^= 8;
    w[last] ^= 1;
    check(HoujiSmemInvalid, "items-invalid");
    w[last] ^= 1;
    w[last + 4] = UINT32_MAX;
    check(HoujiSmemInvalid, "items-invalid");
    add(last, 81, 4);
    check(HoujiSmemInvalid, "item81-size");
    add(last, 81); w[data] = 2;
    check(HoujiSmemInvalid, "item81-version");
    w[data] = 1; w[data + 4] = w[data + 8] = UINT32_MAX;
    w[data + 12] = 7854; w[data + 16] = 101; w[data + 20] = 7855; w[data + 24] = 58;
    check(HoujiSmemOk);
    assert(r.reads == 100); // 76 header reads, 2 partition checks, 2 x 7 data words.
    assert(boot.mv[0] == -1 && boot.soc[0] == -1 && boot.mv[1] == 7854 && boot.soc[1] == -1);
    assert(boot.mv[2] == 7855 && boot.soc[2] == 58);
    image.trigger = data + 24; image.mutate = data + 20;
    check(HoujiSmemChanged, "item81-changed");
    image.trigger = data + 20; image.mutate = base + 12;
    check(HoujiSmemChanged, "smem-changed");
    w[base + 12] ^= 8;
    image.fail = data + 12;
    check(HoujiSmemReadFailed, "read-failed");
    image.fail = 0;
    w[data + 12] = 0; w[data + 20] = 12001;
    check(HoujiSmemMissing, "item81-no-voltage");
    w[data + 12] = 7854; w[data + 16] = UINT32_MAX;
    check(HoujiSmemOk);
    assert(boot.mv[1] == 7854 && boot.soc[1] == -1 && boot.soc[2] == -1);
    check(HoujiSmemBudget, "read-budget", 99);

    // Cached data lies below its header. Skip the unrelated top slot.
    for (unsigned i = 0; i < 7; ++i) w.erase(data + 4 * i);
    add(last, 114);
    constexpr unsigned top = base + size - 32, second = top - 64;
    add(top, 120, 16u << 16); add(second, 81, 16u << 16);
    w[base + 16] = size - 128;
    for (unsigned i = 0; i < 7; ++i) w[second - 32 + 4 * i] = UINT32_MAX;
    w[second - 32] = 1; w[second - 12] = 7800; w[second - 8] = 0;
    check(HoujiSmemOk);
    assert(boot.headers.uncached == 15 && boot.headers.cached == 2);
    assert(boot.mv[2] == 7800 && boot.soc[2] == 0);
    w[base + 16] = size - 124;
    check(HoujiSmemInvalid, "items-invalid");
    w[base + 16] = size - 68;
    check(HoujiSmemInvalid, "items-invalid");
    w[base + 16] = size - 64; w[top + 8] = 33;
    check(HoujiSmemInvalid, "items-invalid");
    w[top + 8] = 8u << 16;
    check(HoujiSmemInvalid, "items-invalid");
    w[top + 8] = 16u << 16;
    check(HoujiSmemMissing, "item81-missing");
    assert(boot.headers.uncached == 15 && boot.headers.cached == 1);

    w[base + 16] = size; w[base + 12] = 32 + 700 * 48;
    for (unsigned i = 15; i < 700; ++i) add(first + 48 * i, 100 + i);
    check(HoujiSmemBudget, "read-budget", 8192);
    assert(r.reads == 2048);
}
static void commands() {
    CmdDb c = {db, 0};
    Resource r = {};
    assert(!c.find("ldob14\0\0", 4, r));
    db[1] = 0x0c0330db; db[2] = 4; db[3] = 1u << 16;
    auto ent = db + 144 / 4;
    std::memcpy(ent, "ldob14\0\0", 8); ent[4] = 0x41600;
    assert(c.find("ldob14\0\0", 4, r) && r.address == 0x41600);
    db[3] = 2u << 16; std::memcpy(ent + 6, ent, 24);
    assert(!c.find("ldob14\0\0", 4, r));
    db[2] = 3; db[3] = (1u << 16) | 24u;
    std::memcpy(ent, "xo.lvl\0\0", 8); ent[4] = 0x30001; ent[5] = 6;
    ent[6] = 16u << 16; ent[7] = 32;
    assert(c.find("xo.lvl\0\0", 3, r) && r.count == 3 && r.levels[2] == 32);
    ent[7] = 1; assert(!c.find("xo.lvl\0\0", 3, r));
    ent[5] = 34; assert(!c.find("xo.lvl\0\0", 3, r));
    c.reads = 8192; assert(!c.find("xo.lvl\0\0", 3, r));
}
int main() { survey(); bootBattery(); commands(); }
