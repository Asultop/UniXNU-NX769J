// SPDX-License-Identifier: BSD-2-Clause-Patent
// PMIC5 control blocks from the AOP bitmap and R309. A VSET word is
// an aggregate regulator setting. It never supplies a prior DRV2 vote.
#pragma once
#include <stdint.h>

namespace nx_rail_sense {
struct Route {
    const char *name;
    unsigned ppid;
    uint16_t identity;
    unsigned low, high;
};
// The eight Kiwi supplies follow Nx769jWifiBoard.h order. The last two
// entries are VRM aliases. Neither represents an ARC level index.
// The active SMPS control is 0x9b + 3*(index-1). Only the 0x111c
// controller returned a unique in-range pair on R309. Exclude both peers.
// Millivolt limits are common to the official and HyperOS4 AOP tables.
constexpr Route routes[] = {
    {"ldob14",0x1ce,0x9104,3200,3200},
    {"ldob15",0x1cf,0xae04,1800,1800},
    {"ldoc3",0x2c3,0xad04,1200,1200},
    {"ldok6",0xac6,0xad04,1776,1860},
    {"smpc1",0x29b,0x111c,1224,1348},
    {"smpc3",0x2a1,0x111c,904,1068},
    {"smpc6",0x2aa,0x111c,1856,2000},
    {"smpc2",0x29e,0x111c,500,1036},
    {"smpi4",0x8a4,0x111c,300,1004},
    {"smpd4",0x3a4,0x111c,300,920},
    {"ldod2",0x3c2,0xad04,300,960}
};
constexpr unsigned count = sizeof(routes)/sizeof(routes[0]);

enum class Result : unsigned { Stable, NoRoute, Mismatch, Transfer, Changed, OutOfRange };
struct Sample {
    int apid;
    uint16_t identity, setting, control;
    bool enabled() const { return (control & 0x8000) != 0; }
    unsigned mode() const { return control & 0xff; }
    bool matchesTouch() const {
        return identity == 0x9104 && setting == 3200 && control == 0x8007;
    }
};

template<class Lookup, class Read>
Result sample(unsigned index, Lookup lookup, Read read, Sample &out)
{
    out = {-1,0,0,0};
    if (index >= count) return Result::NoRoute;
    const auto &route = routes[index];
    const unsigned ppid = route.ppid;
    const int apid = lookup(ppid);
    if (apid < 0 || apid >= 1024) return Result::NoRoute;
    out.apid = apid;
    Sample first{};
    for (unsigned pass = 0; pass < 2; ++pass) {
        Sample s{};
        if (!read(apid,4,s.identity)) return Result::Transfer;
        out.identity = s.identity;
        if (s.identity != route.identity) return Result::Mismatch;
        if (!read(apid,0x40,s.setting) || !read(apid,0x45,s.control)) return Result::Transfer;
        if (lookup(ppid) != apid || s.setting == 0xffff || s.control == 0xffff ||
            (pass && (s.identity != first.identity || s.setting != first.setting ||
                      s.control != first.control))) return Result::Changed;
        first = s;
    }
    out.setting = first.setting;
    out.control = first.control;
    return first.setting >= route.low && first.setting <= route.high ?
        Result::Stable : Result::OutOfRange;
}
}
