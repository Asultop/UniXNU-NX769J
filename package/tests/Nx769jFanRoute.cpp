#include "../keys/Nx769jFanRoute.h"
#include <cassert>
#include <cstdio>
using namespace nx_fan_route;
int main() {
    unsigned owner=0, attempts=0, change=0, reads=0;
    auto identity=[&](unsigned ppid,unsigned apid,unsigned &got) {
        ++attempts;
        got=attempts==change?1:owner;
        return ppid==pwmGPIO && apid==564;
    };
    auto read=[&](int id,unsigned off,uint8_t &v) {
        assert(id==564);
        ++reads;
        v=off==4?0x10:off==5?0x13:0;
        return true;
    };
    Peripheral r{};
    assert(!observe(0x1ee,564,identity,read,r) && !reads && !attempts);
    assert(!observe(pwmGPIO,-1,identity,read,r) && !reads);
    assert(!observe(pwmGPIO,565,identity,read,r) && !reads);
    assert(observe(pwmGPIO,564,identity,read,r) && r.compatible(pwmGPIO));
    owner=3;
    assert(observe(pwmGPIO,564,identity,read,r) && !r.compatible(pwmGPIO));
    owner=0;change=attempts+3;
    assert(!observe(pwmGPIO,564,identity,read,r) && !r.valid);
    for(unsigned i=0;i<16;++i) {
        unsigned step=0;
        assert(!observe(pwmGPIO,564,identity,[&](int id,unsigned off,uint8_t &v) {
            return step++!=i && read(id,off,v);
        },r) && !r.valid);
    }
    unsigned step=0;
    assert(!observe(pwmGPIO,564,identity,[&](int,unsigned,uint8_t &v) {
        v=++step==15;return true;
    },r));
    assert(observe(pwmLPG,566,[](unsigned p,unsigned id,unsigned &o) {
        o=0;return p==pwmLPG && id==566;
    },[](int,unsigned off,uint8_t &v) {
        assert(off!=0x40);
        v=off==4?0x13:off==5?0xb:off==0x41?4:0;return true;
    },r) && r.compatible(pwmLPG) && !r.compatible(pwmGPIO));
    puts("PASS NX769J GPIO9 and LPG, read scope, owner drift and torn samples");
}
