// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../drivers/Nx769jLocalPower.h"
#include <cassert>
#include <cstdio>
using namespace nx_local_power;
int main() {
    // Raw R297 register tuple, including charger disabled despite USB.
    nx769j_scpq::Snapshot power{};
    power.state = 0x87; power.usb = 0x29; power.dc = 4; power.path = 0xe2;
    power.plug = 0x20; power.usbinRt = 17; power.command = 1; power.batifRt = 0;
    // Synthetic phase and fault combinations. Input voltage and mere USB
    // presence cannot establish that the charger is currently active.
    for (unsigned phase=0; phase<8; ++phase) {
        for (int cmd=-1; cmd<=1; ++cmd) {
            for (unsigned suspended=0; suspended<=1; ++suspended) {
                auto input = power;
                input.state = phase;
                input.command = cmd;
                input.path |= suspended << 3;
                Window live{};
                const auto period = VoltageHold::Period;
                assert(live.accept(4085,&input,period)==Hold);
                assert(live.accept(4085,&input,2*period)==Hold);
                assert(live.accept(4085,&input,3*period)==Publish);
                const bool capable = !suspended && cmd==1 && phase>=1 && phase<=5;
                assert(live.last.external && live.last.capable==capable);
                assert(live.last.charging==(capable && phase<5));
                for (unsigned which=0; which<8; ++which) {
                    auto next = live;
                    auto bad = input;
                    auto now = 4*period;
                    if (which==0) bad.state |= 0x1000;
                    if (which==1) bad.usbinRt |= 2;
                    if (which==2) bad.usbinRt |= 4;
                    if (which==3) bad.usbinRt |= 8;
                    if (which==4) bad.batifRt = 2;
                    if (which==5) bad.plug = -1;
                    if (which==6) now += period;
                    const auto result = next.receive(4085,&bad,now,now+(which==7 ? 1000000000ULL : 0));
                    assert(result==(capable ? Withdraw : Hold));
                    assert(next.live!=capable);
                }
            }
        }
    }
    Window stamped{};
    const uint64_t sec = 1000000000ULL;
    assert(stamped.receive(3936,&power,sec,2*sec-1)==Hold && stamped.lastPoll==sec && stamped.count==1);
    assert(stamped.receive(3936,&power,6*sec,7*sec)==Hold && !stamped.count);
    assert(stamped.receive(3936,&power,12*sec,11*sec)==Hold && !stamped.count);
    assert(stamped.receive(3936,&power,0,16*sec)==Hold && !stamped.count);
    for (unsigned i=1;i<=3;++i) {
        const auto observed=(16+5*i)*sec;
        const auto update=stamped.receive(3936,&power,observed,observed+2000000);
        assert(stamped.lastPoll==observed && update==(i==3 ? Publish : Hold));
    }
    assert(stamped.live && stamped.last.percent==67);
    assert(stamped.receive(3936,&power,36*sec,37*sec)==Hold && !stamped.count);
    assert(stamped.receive(3936,&power,41*sec,42*sec)==Hold);
    assert(stamped.receive(3936,&power,46*sec,47*sec)==Withdraw && !stamped.live);
    // R313's three actual codes. A sample 3 mV below a curve point must
    // not lose a full ten points on the local display.
    assert(estimate(3687)==21 && estimate(3737)==30 && estimate(3786)==38);
    assert(nx769j_battery_percent_from_voltage(3737000)==20);
    assert(estimate(3550)==10 && estimate(3440)==3 && estimate(4350)==100);
    for (unsigned mv=3000;mv<=4650;++mv) {
        assert(estimate(mv)<=100 && estimate(mv-1)<=estimate(mv));
        assert(estimate(mv-50)<=estimate(mv) && estimate(mv)<=estimate(mv+50));
    }
    Window w{};
    uint64_t now = 0;
    auto sample = [&](unsigned mv, const nx769j_scpq::Snapshot *s) {
        now += VoltageHold::Period;
        return w.accept(mv, s, now);
    };
    assert(sample(3836, &power) == Hold && !w.live);
    assert(sample(3786, &power) == Hold && !w.live);
    assert(sample(3836, &power) == Publish && w.live);
    assert(w.last.percent == 48 && w.last.cellMv == 3836 && w.last.external && !w.last.capable && !w.last.charging);
    assert(sample(3836, &power) == Hold);
    assert(sample(3836, &power) == Hold);
    assert(sample(3786, &power) == Hold);
    assert(sample(3786, &power) == Publish && w.last.cellMv == 3786 && w.last.percent == 48);
    for (int i = 0; i < 11; ++i) assert(sample(3786, &power) == Hold);
    assert(sample(3786, &power) == Publish && w.last.percent == 47);
    for (unsigned p = 46; p >= 38; --p) assert(sample(3786, &power) == Publish && w.last.percent == p);
    power.state = 5;
    assert(sample(3786, &power) == Publish && w.last.capable && !w.last.charging);
    power.state = 3;
    assert(sample(3786, &power) == Publish && w.last.charging && w.last.capable);
    power.path |= 8;
    assert(sample(3786, &power) == Publish && !w.last.charging && !w.last.capable);
    power.path &= ~8;
    power.command = -1;
    assert(sample(3786, &power) == Hold && !w.last.charging);
    power.usb = 0; power.plug = 0; power.usbinRt = 0; power.path = 0;
    assert(sample(3786, &power) == Publish && !w.last.external && !w.last.charging);
    assert(sample(0, nullptr) == Hold);
    assert(sample(0, &power) == Hold);
    assert(sample(5000, &power) == Withdraw && !w.live);
    assert(sample(0, nullptr) == Hold);
    for (unsigned field=0; field<7; ++field) {
        auto bad = power;
        switch (field) {
        case 0: bad.plug = -1; break;
        case 1: bad.batifRt = -1; break;
        case 2: bad.batifRt = 2; break;
        case 3: bad.usbinRt = -1; break;
        case 4: bad.state |= 0x1000; break;
        case 5: bad.dc = 1; break;
        case 6: bad.usb = 0x20; break;
        }
        assert(sample(3836, &power) == Hold);
        assert(sample(3836, &power) == Hold);
        assert(sample(3836, &bad) == Hold && !w.live && !w.count);
    }
    assert(sample(3836, &power) == Hold && sample(3886, &power) == Hold);
    assert(sample(3786, &power) == Publish && w.last.cellMv == 3836);
    sample(3440, &power);
    assert(sample(3440, &power) == Publish && w.last.percent == 3);
    puts("PASS local cell median, source changes, charge phases, invalidation and recovery");
}
