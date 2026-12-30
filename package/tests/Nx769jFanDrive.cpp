#include "../keys/Nx769jFanDrive.h"
#include "../keys/Nx769jFanPolicy.h"
#include <cassert>
#include <cstdio>
#include <cstring>
#include <initializer_list>
using namespace nx_fan_route;
struct Bus {
    Image state{{560,0,{0x10,0x13,0,0,4,0,1,0x80},true},
                {566,0,{0x13,0xb,0,4,0,0,0,0},true},{pinBoot,0,pinBoot},0};
    unsigned writes=0, fail=0, polls=0, expire=0, pins=0, sync=0;
    unsigned jitterEvery=0, jitterUs=0, delays=0, halfPeriod=1000;
    bool armed=false, silent=false, lost=false, slow=false, noTimer=false;
    uint64_t us=1000;
    bool live() {return !expire || ++polls < expire;}
    bool capture(Image &out) {out=state;return true;}
    bool arm() {armed=!noTimer;return armed;}
    void disarm() {assert(!state.pins.output);armed=false;}
    bool off() {assert(armed);state.pins.output=0;return true;}
    bool on() {assert(armed && state.pins.supply==pinSupply);state.pins.output=2;return true;}
    bool waitMs(unsigned ms) {us+=ms*1000;return live();}
    bool configurePins() {++pins;state.pins={pinSupply,0,pinHall};return true;}
    bool restorePins(const Pins &p) {state.pins=p;return true;}
    bool put(unsigned ppid,unsigned reg,uint8_t v) {
        assert(allowed(ppid,reg) && armed);
        if(++writes==fail || (lost && writes>6))return false;
        if(reg==0x47) {assert(v==1);++sync;return true;}
        if(reg==0x43) {state.glitch=v;return true;}
        Peripheral &item=ppid==pwmGPIO?state.gpio:state.lpg;
        for(unsigned i=2;i<8;++i)if(offsets[i]==reg){item.values[i]=v;return true;}
        return false;
    }
    uint64_t nowUs() const {return us;}
    bool delayUs(unsigned n) {
        us += (jitterEvery && ++delays%jitterEvery==0) ? jitterUs : (slow ? 15000 : n);
        return true;
    }
    bool readHall(bool &v) {
        assert(state.pins.output==2 && state.gpio.values[5]==0x82 &&
            state.lpg.values[3]==3 && state.lpg.values[4]==0x22 &&
            state.lpg.values[7]==0x80 && state.lpg.values[5]==38 && sync==1);
        v=!silent && ((us/halfPeriod)%2);return true;
    }
};
int main(){
    uint64_t ticks=100;
    const auto read=[&] { return ticks; };
    const auto step=[&] { ticks+=8; };
    assert(hallInterval(100,19200000,read,step) && ticks==2020);
    assert(!hallInterval(100,24000000,read,step) && !hallInterval(0,19200000,read,step));
    assert(!hallInterval(100,19200000,read,[]{}));
    assert(!hallInterval(100,19200000,read,[&]{--ticks;}));
    for (int first=0; first<=2; ++first) for (int next=0; next<=2; ++next) {
        unsigned calls=0, pauses=0, retries=0;
        const int result=sampleOnceMore(2,[&] {return calls++ ? next : first;},
            [&] {++pauses; return true;},retries);
        assert(result==(first==2 ? next : first));
        assert(calls==1+retries && pauses==retries && retries==unsigned(first==2));
    }
    unsigned refused=0;
    assert(sampleOnceMore(2,[]{return 2;},[]{return false;},refused)==2 && !refused);
    // Only consecutive independent hot heartbeats can request a new read.
    TouchHeat heat{};
    uint32_t generation = 0;
    const uint64_t power = (1000ULL << 16) | 3737;
    heat.observe(1300,7,13,true);
    heat.observe(1350,7,13,true);
    assert(!heat.take(1350,power,generation));
    heat.observe(1400,8,14,true);
    assert(!heat.take(1400,power,generation));
    heat.observe(1500,8,15,true);
    assert(heat.take(1500,power,generation) && generation==8);
    assert(!heat.take(1500,power,generation));
    heat.observe(1600,8,16,true);
    assert(!heat.take(1600,power,generation));
    heat.observe(1700,8,17,true);
    heat.observe(1800,8,18,true);
    assert(heat.take(1800,power,generation));
    for (unsigned t=1900;t<7000;t+=100) {
        heat.observe(t,8,t/100,true);
        assert(!heat.take(t,power,generation));
    }
    heat.observe(7000,8,70,true);
    assert(heat.take(7000,power,generation));
    heat.observe(7100,8,71,false);
    heat.observe(7200,8,72,true);
    assert(!heat.take(7200,power,generation));
    heat.observe(7300,8,73,true);
    assert(!heat.take(7451,power,generation));
    heat.observe(7500,8,74,true);
    assert(!heat.take(7501,power,generation));
    heat.observe(7600,8,75,true);
    assert(!heat.take(7600,(7100ULL<<16)|3600,generation));
    heat.observe(7900,8,76,true);
    assert(!heat.take(7900,(7500ULL<<16)|3687,generation));
    Policy policy{};
    assert(!policy.poll(5000,451,3836,true));
    assert(!policy.poll(10000,449,3836,true));
    assert(!policy.poll(15000,450,3836,true));
    assert(policy.poll(20000,451,3836,true));
    assert(policy.poll(25000,421,3836,true));
    assert(!policy.poll(30000,420,3836,true));
    for(unsigned t=35000;t<=50000;t+=5000) assert(!policy.poll(t,480,3836,true));
    assert(policy.poll(55000,480,3836,true));
    assert(!policy.poll(60000,480,3600,true));
    assert(!policy.poll(74000,500,3800,true));
    policy.fail();
    assert(!policy.poll(80000,620,3800,true) && !policy.poll(85000,620,3800,true));
    Bus held;Pulse<Bus> continuous(held);
    assert(continuous.start(3) && held.armed && held.state.pins.output==2);
    assert(continuous.inspect() && continuous.edges.rpm()==10000);
    held.silent=true;
    assert(!continuous.inspect() && continuous.restored && !held.armed && held.state.cold());
    assert(continuous.failure==Failure::Rate);
    assert(!continuous.start(3));
    Bus twice;Pulse<Bus> restart(twice);
    assert(restart.start(3) && restart.stop());
    twice.sync=0;
    restart.reset();
    assert(restart.start(3) && restart.stop() && twice.state.cold());
    Bus b;Pulse<Bus> test(b);
    assert(test.run(3) && test.restored && !b.armed && b.state.cold());
    assert(test.edges.falling==250 && test.edges.rpm()==10000 && b.sync==2);
    assert(test.edges.periods==249 && test.edges.covered==498000);
    assert(!test.run(3));
    Bus revoked;
    Pulse<Bus> busy(revoked);
    assert(busy.start(3));
    revoked.expire=100;
    assert(!busy.inspect() && busy.edges.points==3960 && busy.failure==Failure::Supervision);
    assert(busy.restored && !revoked.armed && revoked.state.cold());
    for (unsigned jump: {500u, 1300u, 3800u, 8000u}) {
        Bus busy; busy.jitterEvery=900; busy.jitterUs=jump;
        Pulse<Bus> p(busy);
        assert(p.start(3) && p.edges.breaks && p.edges.gap==jump);
        assert(p.edges.skipped==p.edges.breaks*jump && p.edges.rpm()==10000);
        assert(p.edges.covered==p.edges.periods*2000 && p.edges.covered+p.edges.skipped<=500000);
        busy.jitterEvery=100; busy.jitterUs=2900;
        assert(!p.inspect() && !p.measured && p.step==Step::Measure && p.restored && busy.state.cold());
    }
    Tach stale{};
    assert(stale.add(100,true) && !stale.add(100,false));
    for (unsigned half: {250u, 2600u, 11000u}) {
        Bus wrong; wrong.halfPeriod=half;
        Pulse<Bus> p(wrong);
        assert(!p.run(3) && !p.measured && p.step==Step::Measure && !p.edges.rpm());
        assert(p.restored && wrong.state.cold());
    }
    unsigned writes=b.writes;
    for(unsigned i=1;i<=writes;i++){
        Bus broken;broken.fail=i;Pulse<Bus> p(broken);
        assert(!p.run(3) && !broken.armed && !broken.state.pins.output);
        if(i<=14)assert(p.restored && broken.state.cold());
    }
    for(unsigned i=1;i<=64;i++){
        Bus dropped;dropped.expire=i;Pulse<Bus> p(dropped);
        assert(!p.run(3) && !dropped.armed && dropped.state.cold());
    }
    for(unsigned i=0;i<11;++i){
        Bus bad;Pulse<Bus> p(bad);
        switch(i){
        case 0:bad.state.gpio.owner=1;break;
        case 1:bad.state.gpio.id=566;break;
        case 2:bad.state.pins.output=2;break;
        case 3:bad.state.pins.supply=pinSupply;break;
        case 4:bad.state.lpg.values[7]=0x80;break;
        case 5:bad.noTimer=true;break;
        case 6:bad.silent=true;break;
        case 7:bad.lost=true;break;
        case 8:bad.slow=true;break;
        case 9:bad.state.glitch=0x20;break;
        case 10:bad.state.lpg.values[1]=0xc;break;
        }
        assert(!p.run(3) && !bad.armed);
        if(i<6||i>8)assert(!bad.writes && !bad.pins);
        else assert(!bad.state.pins.output && !p.edges.rpm());
    }
    for(unsigned reg=0;reg<256;++reg)assert(!allowed(0x1ee,reg) && !allowed(0x71,reg));
    printf("PASS %u write failures, 64 revocations, ownership, 250 falling edges and exact restore\n",writes);
}
