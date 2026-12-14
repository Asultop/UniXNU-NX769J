// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <cassert>
#include <cstring>
#include "../Survey.h"
#include "../CmdDb.h"
using namespace nx769j_power;

static uint32_t smem[SmemSize / 4], db[CmdDbSize / 4];
static constexpr unsigned part = 0x4000, toc = SmemSize - 0x1000;
static bool change;
static int readWord(void *, uint32_t offset, uint32_t *word) {
    assert(offset % 4 == 0 && offset < SmemSize);
    // Neither the GLINK descriptor nor a byte of TX data can be read.
    assert(offset < part + 48 || offset >= part + 80);
    assert(offset < part + 96 || offset >= part + 96 + 16384);
    *word = smem[offset / 4];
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
    table[0] = 0x434f5424; table[1] = table[2] = 1;
    table[8] = part; table[9] = 0x10000; table[11] = 2u << 16; table[12] = 64;
    auto p = smem + part / 4;
    p[0] = 0x54525024; p[1] = table[11]; p[2] = p[4] = table[9];
    p[3] = 96 + 16384;
    p[8] = 478u << 16 | 0xa5a5; p[9] = 32;
    p[20] = 479u << 16 | 0xa5a5; p[21] = 16384;
    assert(!scan(out) && out.present == 12 && out.valid == 12 && !out.hasSlave);
    assert(scan(out, 10) == HoujiSmemBudget && !out.present);
    auto item = p + p[3] / 4;
    p[3] += 360;
    item[0] = 443u << 16 | 0xa5a5; item[1] = 344; item[2] = 4;
    auto in = item + 4;
    in[0] = 0x504d5324; in[1] = 1; in[2] = 2; in[3] = 16 | (1u << 16);
    std::memcpy(in + 5, "slave-kernel", 13); in[9] = 2;
    assert(!scan(out) && out.hasSlave && out.slave == 2 && out.valid == 13);
    in[2] = 1;
    assert(!scan(out) && !out.hasSlave && out.present == 13 && out.valid == 12);
    item[1] = UINT32_MAX;
    assert(scan(out) == HoujiSmemInvalid && !out.present);
    item[1] = 344; change = true;
    assert(scan(out) == HoujiSmemChanged && !out.present);
}
static void bootBattery() {
    constexpr unsigned base = 0x20000;
    auto table = smem + toc / 4;
    auto p = smem + base / 4;
    auto data = p + 12;
    auto read = [](void *modify, uint32_t offset, uint32_t *word) -> int {
        assert(offset >= toc || (offset >= base && offset < base + 76));
        *word = smem[offset / 4];
        if (modify && offset == base + 68) ++smem[offset / 4];
        return 1;
    };
    BootBattery boot = {};
    auto run = [&](bool modify = false, unsigned budget = 2048) {
        HoujiSmemReader r = {read, modify ? p : nullptr, SmemSize, 0, budget, 0, 0};
        return boot.scan(r);
    };
    assert(run() == HoujiSmemMissing);
    table[8] = base; table[11] = 0xfffefffe;
    p[0] = 0x54525024; p[1] = table[11]; p[2] = p[4] = table[9]; p[3] = 80;
    p[8] = 81u << 16 | 0xa5a5; p[9] = 32;
    data[0] = 1; data[1] = data[2] = UINT32_MAX;
    data[3] = 7854; data[4] = 101; data[5] = 7855; data[6] = 58;
    assert(!run() && boot.mv[0] == -1 && boot.soc[0] == -1 && boot.mv[1] == 7854 && boot.soc[1] == -1);
    assert(boot.mv[2] == 7855 && boot.soc[2] == 58);
    assert(run(true) == HoujiSmemChanged && !boot.mv[2]);
    assert(run(false, 5) == HoujiSmemBudget);
    data[0] = 2; assert(run() == HoujiSmemInvalid);
    data[0] = 1; p[10] = 4; assert(run() == HoujiSmemInvalid);
    p[10] = 0; p[8] += 1u << 16; assert(run() == HoujiSmemMissing);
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
