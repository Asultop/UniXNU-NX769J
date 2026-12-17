// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host fixture for package/cpu/L3Vote.h. No device, no XNU, no register: the L3 LUT is
// a table of words the owner would have read from 0x17d90100 and the command database is
// a byte image with the layout package/QcomRpmh.c parses.
//
//   gcc -std=c11 -Wall -Wextra -Werror -c package/QcomRpmh.c -o QcomRpmh.o
//   c++ -std=c++17 -Wall -Wextra -Werror package/cpu/tests/L3Vote.cpp QcomRpmh.o -o L3Vote
#include "../L3Vote.h"
#include <cassert>
#include <cstdio>
#include <cstring>
#include <initializer_list>

using namespace nx769j_l3vote;

// The L3 rows the fixture votes on. 1152000, 1344000 and 2035200 kHz are the rates the
// reference port runs L3 at (PadCpuFreq.cpp:475,684); 403200 and 940800 are filler rows
// so the ceiling policy has neighbours to choose between. Every rate is a multiple of
// 19.2 MHz, which is what a LUT row can encode.
static const uint32_t kL3Khz[] = {403200u, 940800u, 1152000u, 1344000u, 2035200u};

static void fillLut(uint32_t *lut, unsigned rows, bool repeatLast)
{
    std::memset(lut, 0, kRows * sizeof(uint32_t));
    for (unsigned i = 0; i < rows; ++i) lut[i] = rowRaw(kL3Khz[i]);
    if (repeatLast) lut[rows] = lut[rows - 1];
}

static void l3Decode()
{
    static_assert(Base == 0x17d90000 && kRegVote == 0x90 && kRegLut == 0x100, "L3 window");
    static_assert(kRows * 4 == 0xa0, "the stock l3tbl-base window is 40 four-byte rows");
    static_assert(kXoKhz == 19200 && kAltKhz == 300000, "EPSS sources");

    uint32_t khz = 0;
    assert(rowKhz(rowRaw(2035200), khz) && khz == 2035200 && rowRaw(2035200) == ((1u << 30) | 106u));
    assert(rowKhz(rowRaw(1152000), khz) && khz == 1152000 && rowRaw(1152000) == ((1u << 30) | 60u));
    assert(rowKhz(rowRaw(1344000), khz) && khz == 1344000);
    assert(rowKhz(0, khz) && khz == kAltKhz);            // source 0: GPLL0 / 2, not an end marker
    assert(rowKhz(0xffffffffu, khz) && khz == 255u * kXoKhz);
    assert(!rowKhz(1u << 30, khz));                      // L_VAL 0 on the XO source ends the table
    assert(rowRaw(kAltKhz) == 0);
}

static void l3Table()
{
    uint32_t lut[kRows];
    Table t{};

    fillLut(lut, 5, true);
    assert(scan(lut, kRows, t) == Scan::Ok && t.rows == 5);
    for (unsigned i = 0; i < t.rows; ++i) {
        assert(t.row[i] == i && t.khz[i] == kL3Khz[i]);
    }

    // A repeated rate ends the table; a higher row behind the end marker is not a level.
    fillLut(lut, 5, false);
    lut[5] = lut[4];
    lut[6] = rowRaw(2265600);
    assert(scan(lut, kRows, t) == Scan::Ok && t.rows == 5);

    // A descending table is unusable, not silently sorted.
    fillLut(lut, 5, false);
    lut[2] = rowRaw(480000);
    assert(scan(lut, kRows, t) == Scan::NotMonotonic && t.rows == 0);

    // No row, no table.
    std::memset(lut, 0, sizeof lut);
    lut[0] = 1u << 30;
    assert(scan(lut, kRows, t) == Scan::Empty && t.rows == 0);
    assert(scan(lut, 0, t) == Scan::Empty);

    // The alternate-clock row is a real level at 300 MHz and the table continues.
    std::memset(lut, 0, sizeof lut);
    lut[0] = 0;
    lut[1] = rowRaw(1152000);
    assert(scan(lut, kRows, t) == Scan::Ok && t.rows == 2);
    assert(t.khz[0] == kAltKhz && t.khz[1] == 1152000 && t.row[1] == 1);
}

static void l3Select()
{
    uint32_t lut[kRows];
    Table t{};
    fillLut(lut, 5, true);
    assert(scan(lut, kRows, t) == Scan::Ok && t.rows == 5);

    // An exact row votes that hardware row.
    for (unsigned i = 0; i < 5; ++i) {
        const Choice c = choose(t, kL3Khz[i]);
        assert(c.status == Pick::Exact && c.at == i && c.row == i && c.khz == kL3Khz[i]);
    }

    // No exact row: the first row above the request, never below it.
    const Choice up = choose(t, 1000000);
    assert(up.status == Pick::Rounded && up.at == 2 && up.row == 2 && up.khz == 1152000);
    assert(choose(t, 1152001).khz == 1344000);
    assert(choose(t, 1344001).khz == 2035200);

    // Below the table the lowest row is the floor, not a refusal: L3 has no off vote.
    const Choice low = choose(t, 1000);
    assert(low.status == Pick::Rounded && low.row == 0 && low.khz == 403200);
    const Choice zero = choose(t, 0);
    assert(zero.status == Pick::Rounded && zero.row == 0 && zero.khz == 403200);

    // Out of range: refused, no vote value, so a stale high vote cannot outlive its cap.
    for (uint32_t khz : {2035201u, 2500000u, UINT32_MAX}) {
        const Plan p = plan(t, khz, -1);
        assert(p.choice.status == Pick::Above && !p.write && p.value == 0);
        assert(p.choice.row == 0 && p.choice.at == 0);
    }

    // A repeated vote produces no write; a changed one does.
    const Plan same = plan(t, 1344000, 3);
    assert(same.choice.status == Pick::Exact && !same.write && same.value == 3);
    const Plan move = plan(t, 1344000, 2);
    assert(move.write && move.value == 3);
    const Plan first = plan(t, 2035200, -1);
    assert(first.write && first.value == 4);

    // An empty table refuses every request.
    Table empty{};
    const Plan none = plan(empty, 1000000, -1);
    assert(none.choice.status == Pick::Empty && !none.write && none.value == 0);
}

// ---------------------------------------------------------------- RPMh DRV2 votes
static const uint32_t kSh0Addr = 0x0000b000, kMc0Addr = 0x0000b100, kAcvAddr = 0x0000b200;

struct Image {
    uint8_t bytes[512];
    uint32_t count;
};

// The command database layout package/QcomRpmh.c parses: header at 0, slave records at 8,
// entries at 144, aux data after them. The aux bytes of a BCM entry are unit(u32),
// width(u16), vcd(u8), pad(u8).
static void makeDb(Image &img, uint32_t sh0Unit, uint32_t mc0Unit, uint8_t acvVcd)
{
    std::memset(img.bytes, 0, sizeof img.bytes);
    img.count = 0;
    uint8_t *db = img.bytes;
    auto put32 = [](uint8_t *p, uint32_t v) {
        p[0] = uint8_t(v); p[1] = uint8_t(v >> 8); p[2] = uint8_t(v >> 16); p[3] = uint8_t(v >> 24);
    };
    auto put16 = [](uint8_t *p, uint16_t v) { p[0] = uint8_t(v); p[1] = uint8_t(v >> 8); };
    put32(db + 4, QCOM_CMD_DB_MAGIC);
    put16(db + 8, 5);                 // BCM slave
    put16(db + 8 + 2, 0);             // entries at 144
    put16(db + 8 + 4, 3 * 24);        // aux data after the three entries
    put16(db + 8 + 6, 3);             // three entries
    const char names[3][8] = {"SH0", "MC0", "ACV"};
    const uint32_t addresses[3] = {kSh0Addr, kMc0Addr, kAcvAddr};
    const uint32_t units[3] = {sh0Unit, mc0Unit, 1000000u};
    const uint16_t widths[3] = {16, 4, 4};
    const uint8_t vcds[3] = {1, 1, acvVcd};
    for (unsigned i = 0; i < 3; ++i) {
        uint8_t *ent = db + 144 + 24 * i;
        std::memcpy(ent, names[i], 8);
        put32(ent + 16, addresses[i]);
        put16(ent + 20, 8);           // aux length
        put16(ent + 22, uint16_t(8 * i));
        uint8_t *aux = db + 144 + 3 * 24 + 8 * i;
        put32(aux, units[i]);
        put16(aux + 4, widths[i]);
        aux[6] = vcds[i];
    }
    img.count = 144 + 3 * 24 + 3 * 8;
}

static BcmStatus resolve(Image &img, const char *name, uint32_t busWidth, bool fixed, Bcm &out)
{
    QcomRpmhResource r{};
    if (qcom_cmd_db_find(img.bytes, img.count, name, &r) != QcomRpmhOk) return BcmStatus::Shape;
    return decode(out, r, busWidth, fixed);
}

static void tcsSlots()
{
    static_assert(RscBase == 0x17a20000 && TcsOffset == 0xd00 && ActiveTcs == 3 && OwnedTcs == 2);
    static_assert(TcsIdle == 1 && CmdDbBase == 0x81c60000 && CmdDbSize == 0x20000);

    Slot slot{};
    assert(claim(2, 0x0, 0x0, TcsIdle, slot) == SlotStatus::Ok);
    assert(slot.index == 2 && slot.irqBit == 4 && slot.irqEnable == 0x4);
    // Slots 0 and 1 belong to the rest of the board; slot 2 is the last active one.
    for (unsigned other : {0u, 1u, 3u, 4u}) {
        assert(claim(other, 0x0, 0x0, TcsIdle, slot) == SlotStatus::NotOwned);
    }
    assert(claim(2, 0x0, 0x4, TcsIdle, slot) == SlotStatus::Busy);   // our interrupt bit set
    assert(claim(2, 0x0, 0x0, 0x2, slot) == SlotStatus::Busy);       // not idle
    assert(claim(2, UINT32_MAX, 0x0, TcsIdle, slot) == SlotStatus::Stuck);
    assert(claim(2, 0x0, 0x0, UINT32_MAX, slot) == SlotStatus::Stuck);
    assert(claim(2, 0x1, 0x0, TcsIdle, slot) == SlotStatus::Ok && slot.irqEnable == 0x5);

    // The irq-enable word returns to its own prior bit, leaving other slots alone.
    assert(restore(0x4, 0x0, 2) == 0x0);
    assert(restore(0x4, 0x4, 2) == 0x4);
    assert(restore(0x5, 0x0, 2) == 0x1);
    assert(restore(0x7, 0x0, 2) == 0x3);
}

static void bcmWords()
{
    static_assert(kCommit == 0x40000000 && kValid == 0x20000000 && kVoteMask == 0x3fff);
    static_assert(kPerfmode == 4 && kPerfmodeKbps == 10687500 && kDdrLevels == 10);
    static_assert(DdrKbps[0] == 0 && DdrKbps[1] == 2136718 && DdrKbps[9] == 16500000);
    static_assert(DdrKbps[6] == kPerfmodeKbps);

    // One resource, one word: valid keeps the vote, the index fills both halves.
    assert(voteWord(3000, false, true, false) == 0x22ee0bb8);
    assert(voteWord(3000, true, true, false) == 0x62ee0bb8);
    assert(voteWord(3000, false, false, false) == 0x0);
    assert(voteWord(3000, true, false, false) == kCommit);
    assert(voteWord(4, true, true, true) == 0x60000004);
    assert(voteWord(4, false, true, true) == 0x20000004);
    assert(voteWord(0x10000, false, true, false) == 0x2fffffffu);   // saturated, not wrapped

    Image img;
    makeDb(img, 1000000, 1000000, 1);
    Bcm bcms[kBcms] = {};
    assert(resolve(img, "SH0", 16, false, bcms[0]) == BcmStatus::Ok);
    assert(resolve(img, "MC0", 4, false, bcms[1]) == BcmStatus::Ok);
    assert(resolve(img, "ACV", 0, true, bcms[2]) == BcmStatus::Ok);
    assert(bcms[0].address == kSh0Addr && bcms[0].unit == 1000000 && bcms[0].width == 16 && bcms[0].vcd == 1);
    assert(bcms[1].address == kMc0Addr && bcms[1].busWidth == 4 && bcms[1].vcd == 1);
    assert(bcms[2].fixed && bcms[2].vcd == 1 && bcms[2].vcdKnown);
    for (const Bcm &b : bcms) assert(!b.fixed || b.busWidth == 0);

    // peak: kBps x width / buswidth, then x1000 / unit (a6xx_gmu.c:1408-1416).
    assert(peakIndex(bcms[0], 3000000) == 3000);
    assert(peakIndex(bcms[0], 16500000) == kVoteMask);
    assert(peakIndex(bcms[1], 3000000) == 3000);
    assert(peakIndex(bcms[0], 1) == 1);

    Request req{};
    // Level 9 with equal VCDs: the commit bit is only on the last command.
    assert(build(req, bcms, 3, 9) == RequestStatus::Ok && req.count == 3);
    assert(req.addresses[0] == kSh0Addr && req.addresses[1] == kMc0Addr && req.addresses[2] == kAcvAddr);
    assert(req.words[0] == 0x2fffffffu && req.words[1] == 0x2fffffffu && req.words[2] == 0x60000004u);
    std::printf("L3Vote level 9 words %08x %08x %08x\n", req.words[0], req.words[1], req.words[2]);

    // Level 2: unsaturated vote in both halves, ACV below its perfmode threshold.
    assert(build(req, bcms, 3, 2) == RequestStatus::Ok);
    assert(req.words[0] == 0x22ee0bb8u && req.words[1] == 0x22ee0bb8u && req.words[2] == 0x60000000u);
    std::printf("L3Vote level 2 words %08x %08x %08x\n", req.words[0], req.words[1], req.words[2]);

    // Level 0 releases every resource; only the last command commits.
    assert(build(req, bcms, 3, 0) == RequestStatus::Ok);
    assert(req.words[0] == 0x0 && req.words[1] == 0x0 && req.words[2] == kCommit);

    // A different VCD after MC0 commits MC0 as well.
    makeDb(img, 1000000, 1000000, 2);
    assert(resolve(img, "ACV", 0, true, bcms[2]) == BcmStatus::Ok && bcms[2].vcd == 2);
    assert(build(req, bcms, 3, 2) == RequestStatus::Ok);
    assert(req.words[0] == 0x22ee0bb8u && req.words[1] == 0x62ee0bb8u && req.words[2] == 0x60000000u);

    // Two commands: SH0 stays open because MC0 shares its VCD, and MC0 is last.
    assert(build(req, bcms, 2, 2) == RequestStatus::Ok && req.count == 2);
    assert(req.words[0] == 0x22ee0bb8u && req.words[1] == 0x62ee0bb8u);

    // Two different VCDs: both commands commit.
    Bcm split[kBcms] = {bcms[0], bcms[1], bcms[2]};
    split[1].vcd = 2;
    assert(build(req, split, 2, 2) == RequestStatus::Ok);
    assert(req.words[0] == 0x62ee0bb8u && req.words[1] == 0x62ee0bb8u);

    // Arguments outside the shapes are refused, never clamped.
    assert(build(req, bcms, 0, 2) == RequestStatus::Count);
    assert(build(req, bcms, 4, 2) == RequestStatus::Count);
    for (unsigned level = kDdrLevels; level < kDdrLevels + 3; ++level) {
        assert(build(req, bcms, 3, level) == RequestStatus::Level);
    }
    Bcm unset[kBcms] = {};
    assert(build(req, unset, 1, 2) == RequestStatus::Missing);
}

static void bcmAuxLimit()
{
    // unit 1000 puts a zero in the high half of the aux, so the shared parser stops after
    // one word (package/QcomRpmh.c:32-35). The resource is then unusable and no vote is
    // built from it: the shape is not guessed.
    Image img;
    makeDb(img, 1000, 1000000, 1);
    Bcm sh0{}, mc0{}, acv{};
    assert(resolve(img, "SH0", 16, false, sh0) == BcmStatus::AuxShort && !sh0.valid);
    assert(resolve(img, "MC0", 4, false, mc0) == BcmStatus::Ok && mc0.unit == 1000000);
    Bcm stuck[1] = {sh0};
    Request req{};
    assert(build(req, stuck, 1, 2) == RequestStatus::Missing);

    // A resource the caller built without a width, a unit or a bus width is refused the
    // same way rather than producing a zero vote.
    Bcm bare{};
    bare.address = kSh0Addr;
    bare.unit = 1000000;
    bare.busWidth = 16;
    bare.width = 0;
    bare.valid = true;
    Bcm lessWide[1] = {bare};
    assert(build(req, lessWide, 1, 2) == RequestStatus::UnitWidth);
    bare.width = 16;
    bare.busWidth = 0;
    assert(build(req, lessWide, 1, 2) == RequestStatus::UnitWidth);
    bare.busWidth = 16;
    bare.unit = 0;
    assert(build(req, lessWide, 1, 2) == RequestStatus::UnitWidth);

    // A decoded vcd decides the commit bit; an undecoded one refuses the pair.
    QcomRpmhResource r{};
    r.address = kSh0Addr;
    r.level_count = 3;
    r.levels[0] = 0x4240;
    r.levels[1] = 0x000f;
    Bcm shortVcd{};
    assert(decode(shortVcd, r, 16, false) == BcmStatus::UnitWidth && !shortVcd.valid);
    r.levels[2] = 16;
    assert(decode(shortVcd, r, 16, false) == BcmStatus::Ok && !shortVcd.vcdKnown);
    Bcm pair[2] = {mc0, shortVcd};
    assert(build(req, pair, 2, 2) == RequestStatus::Vcd);

    // A fixed resource still decodes its full aux and votes with the last command.
    makeDb(img, 1000000, 1000000, 1);
    assert(resolve(img, "ACV", 0, true, acv) == BcmStatus::Ok && acv.vcdKnown);
    Bcm fixedOnly[1] = {acv};
    assert(build(req, fixedOnly, 1, 9) == RequestStatus::Ok && req.words[0] == 0x60000004u);
    assert(build(req, fixedOnly, 1, 3) == RequestStatus::Ok && req.words[0] == 0x60000000u);

    // An unknown name, a missing database and a zero address are explicit, not a vote.
    assert(resolve(img, "SLP0", 4, false, sh0) == BcmStatus::Shape);
    QcomRpmhResource missing{};
    assert(qcom_cmd_db_find(img.bytes, img.count, "XYZ", &missing) == QcomRpmhMissing);
    assert(qcom_cmd_db_find(nullptr, img.count, "SH0", &missing) == QcomRpmhArgument);
    QcomRpmhResource empty{};
    Bcm zero{};
    assert(decode(zero, empty, 16, false) == BcmStatus::Shape && !zero.valid);
}

int main()
{
    l3Decode();
    l3Table();
    l3Select();
    tcsSlots();
    bcmWords();
    bcmAuxLimit();
    std::puts("PASS SM8650 L3 EPSS rows, no-exact-row policy, range refusal, DRV2 BCM words and TCS slots");
}
