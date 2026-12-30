// SPDX-License-Identifier: BSD-2-Clause-Patent
// One active-only LPASS bus request on DRV2. No shared memory, DDR, ARC,
// VRM or DSP operation. The caller holds the AP reservation throughout.
#pragma once
#include "../battery/adsp/AdspRails.h"

namespace nx_lpass {
using namespace nx769j_power;
enum class Result : unsigned { Skipped, RaiseFailed, Pending, Mismatch, Restored };
template<class Port, class Control>
class Owner {
    Port &port;
    Control &check;
    using Writer=AdspRails<Owner,1>;
    friend Writer;
    Writer writer;
    bool attempted=false, borrowed=false, fault=false, enabled=false, pending=false;
    bool owned() const { return borrowed && !fault && port.owned(); }
    bool acquire(AdspVotes &) {
        if (borrowed || fault || !port.owned()) return false;
        return borrowed=true;
    }
    void release() { borrowed=false; }
    bool canRaise() const { return false; }
    bool lpassAllowed(bool on) const {
        if (pending || enabled==on || !owned() || check.held()) return false;
        // A known outstanding request can still be withdrawn after the
        // initial power or USB observation ages out. Never issue it again.
        return on ? (!issued && port.live() && check.lpassCold()) : issued==1;
    }
    uint32_t read(unsigned at) const { return owned() ? port.read(at) : ~0u; }
    void delay(unsigned us) const { port.delay(us); }
    void write(unsigned at,uint32_t data) {
        if (!owned()) { fault=true; return; }
        switch (at) {
        case 0xd00:
            if ((read(at)^data)&~2u) { fault=true; return; }
            break;
        case 0xd08:
            if (data!=2 || !pending) { fault=true; return; }
            break;
        case 0xfc4:
            if (data==0x1010000) {
                if (!lpassAllowed(!enabled) || read(0)!=0x30200 || (read(0xd04)&7) ||
                    read(0xfc0)!=1 || read(0xfc4)!=0x10000 || read(0xfc8)!=1 ||
                    read(0xfcc)!=1 || read(0xfd4)!=0x10108 || read(0xfd8)!=0x50050 ||
                    read(0xfdc)!=(enabled ? 0x40000000u : 0x60004001u)) {
                    fault=true;
                    return;
                }
                pending=true;
                ++issued;
            } else if (data && data!=0x10000) { fault=true; return; }
            break;
        case 0xfcc:
            if (data>1) { fault=true; return; }
            break;
        case 0xfc0: case 0xfd4: case 0xfd8: case 0xfdc:
            if (read(0xfcc) || (read(0xfc4)&0x1000000)) { fault=true; return; }
            break;
        default:
            fault=true;
            return;
        }
        port.write(at,data);
    }
    bool submit(bool on) {
        status=writer.lpassCommand(on);
        if (status!=AdspRailResult::Ok || writer.held() || borrowed || !pending || !port.owned()) return false;
        pending=false;
        enabled=on;
        return true;
    }
public:
    constexpr Owner(Port &p, Control &c) : port(p),check(c),writer(*this) {}
    unsigned issued=0;
    uint32_t active=~0u, after=~0u;
    AdspRailResult status=AdspRailResult::Invalid;
    bool held() const { return pending || enabled || fault || borrowed || writer.held() || check.held(); }
    Result run() {
        if (attempted || !port.owned() || !port.live() || !check.lpassCold()) return Result::Skipped;
        attempted=true;
        if (!submit(true)) return held() ? Result::Pending : Result::RaiseFailed;
        const bool compared=check.lpassRead(active) && active==0x20004001;
        if (check.held() || !port.owned() || !submit(false)) return Result::Pending;
        if (!check.lpassRead(after) || after!=0 || !port.owned()) {
            fault=true;
            return Result::Pending;
        }
        return compared ? Result::Restored : Result::Mismatch;
    }
};
}
