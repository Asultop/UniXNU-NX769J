// SPDX-License-Identifier: BSD-2-Clause-Patent
// Calibrate DRV2 reads against the completed Goodix TCS0 request.
// A PMIC setpoint is required independently. No vote data is written.
#pragma once
#include "../battery/adsp/AdspRails.h"
#include "Nx769jAmcFloor.h"

namespace nx_touch_readback {
using namespace nx769j_power;
template<class Port>
class Control {
    Port &port;
    bool started = false, borrowed = false, fault = false, calibrated = false, scanning = false;
    Survey survey{};
    bool paired = false;
    uint64_t stamp = 0;
    bool expired = false;
    static constexpr unsigned pairedCount = 3+2*Survey::count;
    using Reader = AdspRails<Control,0>;
    Reader reader;
    bool permitted(uint32_t addr) const {
        if (issued<3) return addr==0x41600+issued*4 && !scanning;
        if (paired) return issued>=pairedCount && issued<pairedCount+2 && addr==0x50050;
        return calibrated && scanning && issued<pairedCount &&
            addr==survey.address[(issued-3)%Survey::count];
    }
    bool triggerAllowed() const {
        return port.live() && port.read(0) == 0x30200 &&
            port.read(0xd34) == 0x108 && permitted(port.read(0xd38)) &&
            port.read(0xd2c) == 1 && !port.read(0xd20) && port.read(0xd24) == 0x10000 &&
            !(port.read(0xd04) & 7) && port.read(0xd28) == 1;
    }
    friend Reader;
    bool acquire(AdspVotes &) {
        if (borrowed || fault || !port.live() || !port.owned()) return false;
        borrowed = true;
        return true;
    }
    void release() { borrowed = false; }
    bool owned() const { return borrowed && !fault && port.owned() && port.observationStamp()==stamp; }
    bool window(uint64_t generation) {
        if (!generation || generation!=stamp || !paired || expired || held() ||
            issued!=pairedCount || observed!=issued) return false;
        if (port.observationStamp()!=stamp || !port.live() || !port.owned() ||
            port.observationStamp()!=stamp) expired=true;
        return !expired;
    }
    unsigned touchAddress() const { return port.touchAddress(); }
    bool canRaise() const { return false; }
    void delay(unsigned us) { port.delay(us); }
    uint32_t read(unsigned at) {
        if (!owned()) return ~0u;
        const uint32_t value = port.read(at);
        // Capture the first pending sample and retain the regular
        // post-completion sample separately. Neither can authorize a vote.
        if (at == 0xd04 && value != ~0u && (value & 1) && issued && observed < issued) {
            early[observed] = port.read(0xd44);
            ++observed;
        }
        return value;
    }
    void write(unsigned at, uint32_t value) {
        if (!owned()) { fault = true; return; }
        switch (at) {
        case 0xd00:
            if ((port.read(at) ^ value) & ~1u) { fault = true; return; }
            break;
        case 0xd08:
            if (value != 1 || !issued || observed != issued) { fault = true; return; }
            break;
        case 0xd24:
            if (value == 0x1010000) {
                if (!triggerAllowed()) { fault = true; return; }
                ++issued;
            } else if (value && value != 0x10000) { fault = true; return; }
            break;
        case 0xd2c:
            if (value > 1) { fault = true; return; }
            break;
        case 0xd20: case 0xd34: case 0xd38:
            break; // saved fields are restored with command enable clear
        default:
            fault = true;
            return;
        }
        port.write(at,value);
    }
public:
    explicit constexpr Control(Port &p) : port(p), reader(*this) {}
    typename Reader::TouchCheck check{};
    uint32_t early[pairedCount+2] = {~0u,~0u,~0u};
    unsigned observed = 0, issued = 0;
    bool held() const { return borrowed || reader.held() || fault; }
    AdspRailResult run(bool pmicMatch) {
        if (started || !pmicMatch || !port.live() || !port.owned() ||
            port.touchAddress() != 0x41600) return AdspRailResult::Invalid;
        started = true;
        stamp = port.observationStamp();
        if (!stamp) return AdspRailResult::Invalid;
        const auto result = reader.touchControl(check);
        if (result != AdspRailResult::Ok) return result;
        if (held() || issued != 3 || observed != 3) return AdspRailResult::Incomplete;
        for (unsigned i=0; i<3; ++i)
            if (early[i] != check.raw[i]) return AdspRailResult::VerifyFailed;
        calibrated = true;
        return AdspRailResult::Ok;
    }
    const Survey &values() const { return survey; }
    AdspRailResult capture(const volatile uint32_t *db) {
        if (!calibrated || scanning || held() || !port.live() || !port.owned() ||
            port.observationStamp()!=stamp ||
            port.touchAddress()!=0x41600) return AdspRailResult::Invalid;
        scanning = true;
        if (!survey.prepare(db) || !port.live()) return AdspRailResult::Invalid;
        const auto result = reader.readOnlyValues(survey.address, survey.first,
                                                  Survey::count, survey.second);
        if (result != AdspRailResult::Ok) return result;
        if (held() || issued != 3+2*Survey::count || observed != issued) return AdspRailResult::Incomplete;
        for (unsigned i=0;i<Survey::count;++i) {
            if (survey.first[i]!=survey.second[i] || survey.first[i]!=early[3+i] ||
                survey.second[i]!=early[3+Survey::count+i]) return AdspRailResult::VerifyFailed;
        }
        if (port.observationStamp()!=stamp || !port.owned()) return AdspRailResult::Lost;
        paired = true;
        return AdspRailResult::Ok;
    }
    // The returned summary is diagnostic. Only this object compares live
    // response words, while the original preparation still owns DRV2.
    bool amcFloor(uint64_t generation, AmcFloor::Summary &out) {
        out = {};
        AmcFloor::Summary result{};
        if (!window(generation) || !AmcFloor::decode(survey,result) || !window(generation)) return false;
        out = result;
        return true;
    }
    AmcFloor::Match compareAmc(uint64_t generation, const uint32_t (&read)[AdspBandwidth::Count]) {
        AmcFloor::Summary prior{};
        if (!amcFloor(generation,prior)) return AmcFloor::Match::Unavailable;
        const auto result=AmcFloor::compare(prior,read);
        return window(generation) ? result : AmcFloor::Match::Unavailable;
    }
    bool lpassCold() const {
        const auto *r=survey.first;
        return paired && !expired && port.observationStamp()==stamp &&
            issued==pairedCount && observed==issued && !held() &&
            survey.address[3]==0x50050 && r[3]==0 && r[0]==0 && r[1]==0 && r[2]==3 &&
            r[6]==0x20004001 && r[7]==0x20000001 && r[8]==0x2113e6ac &&
            r[9]==0x2113e6ac && r[10]==0x20000008;
    }
    bool lpassRead(uint32_t &out) {
        const uint32_t addr=0x50050;
        const unsigned prior=issued;
        if (!paired || held() || prior<pairedCount || prior>=pairedCount+2 ||
            !port.live() || !port.owned()) return false;
        uint32_t value=~0u;
        if (reader.readOnlyValues(&addr,&value,1)!=AdspRailResult::Ok || held() ||
            issued!=prior+1 || observed!=issued || value!=early[prior]) return false;
        out=value;
        return true;
    }
};
}
