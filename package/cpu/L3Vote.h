// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J SM8650 L3 EPSS vote encoding (0x17d90000) and the RPMh DRV2 BCM command
// words for SH0, MC0 and ACV. Nothing here touches a register: every function
// returns the value its owner writes, so a governor can vote a level on the host.
//
// L3 EPSS, single shared domain (no per-core request slot):
//   +0x00 enable (bit 0)    +0x90 shared vote (a LUT row)    +0x100 LUT (40 rows x 4 bytes)
//   The stock node declares l3-base 0x17d90000..0x4000, l3tbl-base 0x17d90100 with
//   0xa0 bytes (40 rows) and the shared path at 0x90.
//   Bits 31:30 source (0 = alternate clock, 1..3 = XO), 7:0 L_VAL; rate = L_VAL x 19.2 MHz.
//   A source of 0 is the alternate level at 300 MHz; L_VAL 0 on any other source, or a raw
//   zero past the first row, ends the table. Bits 18:16 are a core count on the CPU
//   domains; L3 keeps every row including a one-core row (PadCpuFreq.cpp:386 passes the
//   turbo filter off), so a vote may name any row of the table.
//
// The requested-kHz to LUT-row mapping is a ceiling: the first row at or above the
// request, the lowest row below the table (CpuDvfs.cpp:181-189 row_for). A request above
// the highest row is refused instead of clamped, so a thermal cap cannot be overridden
// by a stale high vote; that is the one deliberate difference from row_for.
//
// package/cpu/CpuDvfs.cpp owns the four CPU domains and is not modified here. This file
// carries the L3 counterpart of its vocabulary: kRows, kXoKhz, row_khz as rowKhz, the
// usable-row list behind Domain::khz/index as Table, and row_for as choose.
//
// RPMh: addresses come from the AOP command database, votes go through the APSS RSC
// drv-2 window; one BCM command per resource, commit bit only on the last command of a
// VCD. This file owns the shape of the command word and the TCS slot rules, not the
// TCS programming: package/QcomRpmh.c turns the addresses and words into writes.
#pragma once

#include <stdint.h>
#include "../QcomRpmh.h"

namespace nx769j_l3vote {

// ---------------------------------------------------------------- L3 EPSS window
constexpr uint64_t Base = 0x17d90000;  // sm8650.dtsi:6977-6978; PadCpuFreq.cpp:38
constexpr unsigned kRows = 40;         // qcom-cpufreq-hw.c:26; PadCpuFreq.cpp:46
constexpr uint32_t kRegEnable = 0x0;   // PadCpuFreq.cpp:40
constexpr uint32_t kRegVote = 0x90;    // houji.dts:16378 shared-offset; PadCpuFreq.cpp:42
constexpr uint32_t kRegLut = 0x100;    // houji.dts:16371 l3tbl-base; PadCpuFreq.cpp:44
constexpr uint32_t kXoKhz = 19200;     // bi_tcxo_div2; PadCpuFreq.cpp:47
constexpr uint32_t kAltKhz = 300000;   // GPLL0 600 MHz / CLK_HW_DIV 2; PadCpuFreq.cpp:48,141

// One LUT word to its rate. False when the row has no rate and therefore ends the
// table (L_VAL 0 with a non-zero source). Source 0 is a fixed alternate rate, not an
// end marker: qcom-cpufreq-hw.c:337-340 and PadCpuFreq.cpp:138-142 both decode it.
inline bool rowKhz(uint32_t raw, uint32_t &khz)
{
    khz = (raw >> 30) ? (raw & 0xffu) * kXoKhz : kAltKhz;
    return khz != 0;
}

// The word that encodes khz on the XO source. The inverse of rowKhz for every multiple
// of 19.2 MHz; kAltKhz encodes as zero, the alternate-clock row.
inline uint32_t rowRaw(uint32_t khz)
{
    return khz == kAltKhz ? 0u : (1u << 30) | (khz / kXoKhz);
}

// Usable rows in LUT order. row[] holds the hardware row of each level and is the
// value the vote register takes.
struct Table {
    unsigned rows;
    uint8_t row[kRows];
    uint32_t khz[kRows];
};

enum class Scan { Ok, Empty, NotMonotonic };

// Scans up to kRows words the owner read from +0x100. A repeated rate ends the table
// (PadCpuFreq.cpp:312) and a rate below its predecessor rejects the whole table
// (CpuDvfs.cpp:132-137 leaves no usable row either). A zero word after the first row is
// an unprogrammed row and ends the table: the alternate-clock level exists only at the
// head, so the "source 0 means 300 MHz" decode must not turn an empty tail into levels
// (PadCpuFreq.cpp:141 is the decode, not a table-length rule).
inline Scan scan(const uint32_t *lut, unsigned words, Table &t)
{
    t.rows = 0;
    uint32_t prev = 0;
    for (unsigned i = 0; i < words && i < kRows; ++i) {
        uint32_t khz = 0;
        if (i && !lut[i]) break;
        if (!rowKhz(lut[i], khz)) break;
        if (i && khz == prev) break;
        if (khz < prev) {
            t.rows = 0;
            return Scan::NotMonotonic;
        }
        prev = khz;
        t.row[t.rows] = uint8_t(i);
        t.khz[t.rows] = khz;
        ++t.rows;
    }
    return t.rows ? Scan::Ok : Scan::Empty;
}

// Exact: a row runs at the requested rate. Rounded: no row does, the vote takes the
// next row up. Above: the request is past the last row and no vote is produced.
// Empty: the table supplied no usable row.
enum class Pick { Exact, Rounded, Above, Empty };

struct Choice {
    Pick status;
    unsigned at;    // level index in the filtered table
    unsigned row;   // hardware LUT row, the value of kRegVote
    uint32_t khz;   // the rate that row runs at
};

inline Choice choose(const Table &t, uint32_t khz)
{
    if (!t.rows) return Choice{Pick::Empty, 0, 0, 0};
    if (khz > t.khz[t.rows - 1]) return Choice{Pick::Above, 0, 0, 0};
    unsigned at = 0;
    while (at + 1 < t.rows && t.khz[at] < khz) ++at;
    const Pick picked = t.khz[at] == khz ? Pick::Exact : Pick::Rounded;
    return Choice{picked, at, t.row[at], t.khz[at]};
}

struct Plan {
    Choice choice;
    bool write;     // false when the row already holds the vote or the request was refused
    uint32_t value; // the value of kRegVote
};

// voted is the row read back from kRegVote, or -1 when no vote is known. A repeated
// vote produces no write (PadCpuFreq.cpp:363-365).
inline Plan plan(const Table &t, uint32_t khz, int voted)
{
    const Choice picked = choose(t, khz);
    const bool ok = picked.status == Pick::Exact || picked.status == Pick::Rounded;
    const Plan out{picked, ok && int(picked.row) != voted, ok ? uint32_t(picked.row) : 0u};
    return out;
}

// ------------------------------------------------------------- RPMh DRV2 votes
constexpr uint64_t RscBase = 0x17a20000;   // sm8650.dtsi:6871 drv-2; PadCpuFreq.cpp:53
constexpr uint32_t TcsOffset = 0xd00;      // sm8650.dtsi:6883; PadCpuFreq.cpp:55
constexpr unsigned ActiveTcs = 3;          // sm8650.dtsi:6885; PadCpuFreq.cpp:56
constexpr unsigned OwnedTcs = 2;           // PadCpuFreq.cpp:56
constexpr uint32_t TcsIdle = 1;            // PadCpuFreq.cpp:261
constexpr uint64_t CmdDbBase = 0x81c60000; // PadCpuFreq.cpp:57
constexpr uint32_t CmdDbSize = 0x20000;    // PadCpuFreq.cpp:58

// BCM command word. Commit releases the command, valid keeps the resource voted; the
// index fills both halves for a bandwidth BCM and only the low half for a fixed one.
constexpr uint32_t kCommit = 0x40000000;     // PadCpuFreq.cpp:218
constexpr uint32_t kValid = 0x20000000;      // PadCpuFreq.cpp:221
constexpr uint32_t kVoteMask = 0x3fff;       // PadCpuFreq.cpp:227
constexpr uint32_t kPerfmode = 4;            // a6xx_catalog.c:1470; PadCpuFreq.cpp:223
constexpr uint32_t kPerfmodeKbps = 10687500; // a6xx_catalog.c:1471; PadCpuFreq.cpp:223

constexpr unsigned kBcms = 3;
constexpr unsigned kDdrLevels = 10;        // PadCpuFreq.cpp:59-63
// The CPU-side bandwidth of each level in kBps, the reference port's table. The GPU
// votes its own share through the same BCMs; these are board policy, not a decode.
constexpr uint32_t DdrKbps[kDdrLevels] = {
    0u, 2136718u, 3000000u, 6074218u, 6671875u,
    8171875u, 10687500u, 12449218u, 14398437u, 16500000u
};

// --------------------------------------------------------------- TCS slots
struct Slot {
    unsigned index;
    uint32_t irqBit;
    uint32_t irqEnable; // the value to write to TcsOffset + 0x00
};

enum class SlotStatus { Ok, NotOwned, Busy, Stuck };

// The RSC has three active TCS slots and this voter owns the last one; slots 0 and 1
// serve the rest of the board, so a vote must hold the board's RPMh serialization and
// never program them (PadCpuFreq.cpp:52,56,256). A slot is only programmable when its
// interrupt bit is clear and the slot reports idle.
inline SlotStatus claim(unsigned slot, uint32_t irqEnable, uint32_t irqStatus, uint32_t tcsStatus, Slot &out)
{
    if (slot != OwnedTcs || slot >= ActiveTcs) return SlotStatus::NotOwned;
    if (irqEnable == UINT32_MAX || tcsStatus == UINT32_MAX) return SlotStatus::Stuck;
    const uint32_t bit = 1u << slot;
    if (irqStatus & bit) return SlotStatus::Busy;
    if (tcsStatus != TcsIdle) return SlotStatus::Busy;
    out.index = slot;
    out.irqBit = bit;
    out.irqEnable = irqEnable | bit;
    return SlotStatus::Ok;
}

// The irq-enable value that returns the slot to the state it had before the request
// (PadCpuFreq.cpp:285).
inline uint32_t restore(uint32_t irqEnable, uint32_t before, unsigned slot)
{
    const uint32_t bit = 1u << slot;
    return (irqEnable & ~bit) | (before & bit);
}

// ------------------------------------------------------------- BCM commands
// One command database resource. unit, width and vcd are the eight aux bytes of a BCM
// slave entry: a u32 unit, a u16 width and a u8 vcd (a6xx_gmu.c:1408-1414).
struct Bcm {
    uint32_t address;
    uint32_t unit;
    uint32_t busWidth;  // 16 for SH0, 4 for MC0, unused for ACV (a6xx_catalog.c:1465-1471)
    uint16_t width;
    uint8_t vcd;
    bool fixed;      // ACV: the vote carries a perfmode, not a bandwidth
    bool vcdKnown;
    bool valid;
};

enum class BcmStatus { Ok, Shape, AuxShort, UnitWidth };

// The shared command database parser returns the aux bytes of a BCM entry as its 16-bit
// level words (package/QcomRpmh.c:30-36), so a full aux arrives as four words. It stops
// at the first zero word after the first, and a BCM with a small unit or a zero width
// loses its vcd that way: vcdKnown then stays false and build() refuses instead of
// assuming a VCD. Widening package/QcomRpmh.h is the fix, not a second parser here.
inline BcmStatus decode(Bcm &out, const QcomRpmhResource &r, uint32_t busWidth, bool fixed)
{
    if (!r.address) return BcmStatus::Shape;
    const unsigned words = r.level_count;
    if (words < 2) return BcmStatus::AuxShort;
    const uint32_t unit = uint32_t(r.levels[0]) | (uint32_t(r.levels[1]) << 16);
    const uint16_t width = words >= 3 ? r.levels[2] : 0u;
    const uint8_t vcd = words >= 4 ? uint8_t(r.levels[3] & 0xffu) : 0u;
    if (!fixed && (!unit || !width)) return BcmStatus::UnitWidth;
    out.address = r.address;
    out.unit = unit;
    out.busWidth = busWidth;
    out.width = width;
    out.vcd = vcd;
    out.fixed = fixed;
    out.vcdKnown = words >= 4;
    out.valid = true;
    return BcmStatus::Ok;
}

// The vote half of a command word: bandwidth BCMs carry the index in both halves
// (a6xx_gmu.c:1419-1420 for A7xx), a fixed BCM only in the low half (a6xx_gmu.c:1404).
inline uint32_t voteWord(uint32_t index, bool commit, bool on, bool fixed)
{
    uint32_t word = commit ? kCommit : 0u;
    if (!on) return word;
    word |= kValid;
    const uint32_t value = index > kVoteMask ? kVoteMask : index;
    return fixed ? word | value : word | (value << 14) | value;
}

// kBps to the BCM's own unit: the bus width scales the request, the unit converts it
// (a6xx_gmu.c:1408-1416). The clamp keeps a saturated vote rather than wrapping.
inline uint32_t peakIndex(const Bcm &b, uint32_t kbps)
{
    uint64_t peak = uint64_t(kbps) * b.width / b.busWidth;
    peak = peak * 1000u / b.unit;
    if (peak > kVoteMask) peak = kVoteMask;
    return peak ? uint32_t(peak) : 1u;
}

struct Request {
    unsigned count;
    uint32_t addresses[kBcms];
    uint32_t words[kBcms];
};

enum class RequestStatus { Ok, Count, Level, Missing, UnitWidth, Vcd };

// The command list of one DDR level, ready for qcom_rpmh_active_request
// (package/QcomRpmh.c:64-85): one address and one word per BCM, in TCS order, with the
// commit bit only on the last command of a VCD (a6xx_gmu.c:1386-1389). Level 0 releases
// every BCM (a6xx_gmu.c:1391-1393).
inline RequestStatus build(Request &out, const Bcm *bcms, unsigned count, unsigned level)
{
    if (!count || count > kBcms) return RequestStatus::Count;
    if (level >= kDdrLevels) return RequestStatus::Level;
    for (unsigned i = 0; i < count; ++i) {
        if (!bcms[i].valid) return RequestStatus::Missing;
    }
    const uint32_t kbps = DdrKbps[level];
    for (unsigned i = 0; i < count; ++i) {
        const Bcm &b = bcms[i];
        bool commit = true;
        if (i + 1 < count) {
            if (!b.vcdKnown || !bcms[i + 1].vcdKnown) return RequestStatus::Vcd;
            commit = b.vcd != bcms[i + 1].vcd;
        }
        const bool on = kbps != 0;
        uint32_t index = 0;
        if (on) {
            if (b.fixed) {
                index = kbps >= kPerfmodeKbps ? kPerfmode : 0u;
            } else {
                if (!b.unit || !b.width || !b.busWidth) return RequestStatus::UnitWidth;
                index = peakIndex(b, kbps);
            }
        }
        out.addresses[i] = b.address;
        out.words[i] = voteWord(index, commit, on, b.fixed);
    }
    out.count = count;
    return RequestStatus::Ok;
}

} // namespace nx769j_l3vote
