// SPDX-License-Identifier: BSD-2-Clause-Patent
// Build peer packets independently of the pinned request encoder.
#include "../Nx769jSsc.h"
#include <cassert>
#include <cstdio>
#include <cstring>
#include <vector>

using namespace nx_ssc;
using Bytes = std::vector<uint8_t>;
static void put(Bytes &v, uint64_t n, unsigned count) {
    while (count--) {v.push_back(n & 255);n>>=8;}
}
static void append(Bytes &v,const Bytes &b) {v.insert(v.end(),b.begin(),b.end());}
static void slice(Bytes &v,unsigned tag,const Bytes &data) {
    assert(data.size()<16384);
    v.push_back(tag);
    if (data.size()>=128) v.push_back(128|(data.size()&127));
    v.push_back(data.size()>=128?data.size()>>7:data.size());
    append(v,data);
}
static Bytes text(const char *s) {return Bytes(s,s+strlen(s));}
static Bytes suid(uint64_t id) {
    Bytes b{9}; put(b,id,8);b.push_back(17);put(b,id,8);return b;
}
static Bytes header(unsigned type,unsigned txn,const Bytes &body,unsigned id=32) {
    Bytes p{uint8_t(type)};put(p,txn,2);put(p,id,2);put(p,body.size(),2);append(p,body);return p;
}
static Bytes ack(unsigned txn,uint64_t client=91,uint8_t result=0) {
    Bytes b{2,4,0,result,0,0,0,16,8,0};put(b,client,8);return header(2,txn,b);
}
static Bytes event(uint32_t id,uint64_t ticks,const Bytes &payload) {
    Bytes e{13};put(e,id,4);e.push_back(17);put(e,ticks,8);slice(e,26,payload);return e;
}
static Bytes report(uint64_t id,const std::vector<Bytes> &events,uint64_t client=91,unsigned msg=33) {
    Bytes pb; slice(pb,10,suid(id));
    for(const auto &e:events)slice(pb,18,e);
    Bytes b{1,8,0};put(b,client,8);b.push_back(2);
    put(b,pb.size()+2,2);put(b,pb.size(),2);append(b,pb);return header(4,0,b,msg);
}
static Bytes lookup(const char *type,uint64_t id=123) {
    Bytes p; slice(p,10,text(type));slice(p,18,suid(id));
    return report(0xababababababababULL,{event(768,4,p)});
}
static Bytes attributes(const char *model,bool change,bool available=true) {
    Bytes p;
    auto attr=[&](uint8_t id,const Bytes &data){
        Bytes a{8,id}, values;
        slice(values,10,data);slice(a,18,values);slice(p,10,a);
    };
    Bytes name,stream{33},rate{29};
    slice(name,18,text(model));attr(0,name);
    attr(3,{40,uint8_t(available)});
    put(stream,change,8);attr(16,stream);
    if(!change){put(rate,0x41a00000,4);attr(6,rate);}
    return report(123,{event(128,5,p)},91,34);
}
static Bytes vectorEvent(uint64_t t, bool packed=true,uint32_t first=0x3f800000) {
    Bytes values,body;
    for (uint32_t bit : {first,0xc0000000u,0x3f000000u}) {
        if (!packed)values.push_back(13);
        put(values,bit,4);
    }
    if (packed)slice(body,10,values);else body=values;
    append(body,{16,3});
    return event(1025,t,body);
}

struct Fixture {
    bool granted=true, denySend=false, revokeSend=false;
    unsigned count=0;
    Bytes tx;
    Client c;
    Batch b{};
    Owner grant{{10,400,7,300,9},this,live,send};
    static bool live(void *p,const Endpoint &e) {
        auto &f=*static_cast<Fixture *>(p);
        return f.granted && f.grant.endpoint.matches(e);
    }
    static bool send(void *p,const Endpoint &e,const uint8_t *v,size_t n) {
        auto &f=*static_cast<Fixture *>(p);
        assert(live(p,e));
        f.tx.assign(v,v+n);
        ++f.count;
        if (f.revokeSend) f.granted=false;
        return !f.denySend;
    }
    bool rx(const Bytes &p,uint64_t now=20) {
        return c.receive(grant.endpoint,p.data(),p.size(),now,b);
    }
    void request(unsigned txn,unsigned message) {
        const auto &v=tx;
        assert(count==txn && v.size()>=49 && v[0]==0 && v[1]==txn && v[2]==0 && v[3]==32);
        assert(v[5]+7u==v.size() && v[10]+16u==v.size() && v[7]==1);
        const auto *pb=v.data()+12;
        assert(pb[0]==10 && pb[1]==18 && pb[20]==21 && pb[21]+pb[22]*256u==message);
        assert(pb[25]==26 && pb[26]==4 && pb[28]==1 && pb[30]==1);
        assert(v[v.size()-4]==16 && v.back()==1);
    }
    void setup(Kind kind,const char *type,const char *chip,bool change,bool reverse) {
        assert(c.open(kind,grant,10));
        request(1,512);
        assert(!rx(ack(7)) && !rx(lookup("bad")) && !rx(lookup(type,0)));
        if(reverse)assert(rx(lookup(type)) && rx(ack(1)));
        else assert(rx(ack(1)) && rx(lookup(type)));
        request(2,1);
        assert(!c.attributes() && !rx(attributes("bmi26x",change)) &&
               !rx(attributes(chip,change,false)) && !rx(ack(2,90)));
        assert(!rx(ack(2,90,1)) && c.phase()==Phase::Attributes);
        if(reverse)assert(rx(ack(2)) && rx(attributes(chip,change)));
        else assert(rx(attributes(chip,change)) && rx(ack(2)));
        assert(c.phase()==Phase::Ready && c.attributes() && !c.mayBeStreaming());
        assert(!c.enable(19999,20));
    }
    void configure(bool change) {
        assert(c.enable(change?0:20000,20) && !c.attributes() && c.mayBeStreaming());
        request(3,change?514:513);
        if(!change)assert(tx[tx.size()-8]==0 && tx[tx.size()-6]==0xa0 && tx[tx.size()-5]==0x41);
    }
    void start() {
        setup(Kind::Accel,"accel","lsm6dso",false,false);
        configure(false);
        assert(rx(ack(3)));
    }
};

static void full(Kind kind,const char *type,const char *chip,bool change,bool reverse) {
    Fixture f;
    f.setup(kind,type,chip,change,reverse);
    f.configure(change);
    assert(f.rx(ack(3)) && f.c.phase()==Phase::Streaming);
    if (kind==Kind::Proximity) {
        assert(!f.rx(report(123,{event(769,1,{8,2})})));
        assert(f.rx(report(123,{event(769,1,{8,1}),event(1031,2,{8,0})})));
        assert(f.b.count==2 && f.b.samples[0].nearState==1 && !f.b.samples[1].nearState);
    } else if (kind==Kind::Light) {
        assert(!f.rx(report(123,{event(1025,10,{13,0,0,128,191})})));
        assert(f.rx(report(123,{event(1025,10,{13,0,0,72,66})})));
        assert(f.b.count==1 && f.b.samples[0].milli[0]==50000);
    } else {
        assert(f.rx(report(123,{vectorEvent(41),vectorEvent(42,false)})));
        assert(f.b.count==2);
        for(unsigned i=0;i<2;++i) {
            const auto &s=f.b.samples[i];
            assert(s.milli[0]==1000 && s.milli[1]==-2000 && s.milli[2]==500 && s.accuracy==3);
        }
    }
    assert(f.c.stop(21) && f.c.mayBeStreaming() && f.c.stop(22));
    f.request(4,10);
    assert(!f.rx(ack(3),22) && f.c.mayBeStreaming());
    assert(!f.rx(ack(4,90,1),22) && f.c.phase()==Phase::Disabling && f.c.mayBeStreaming());
    assert(f.rx(ack(4),23) && !f.c.mayBeStreaming() && f.c.phase()==Phase::Closed);
    assert(!f.c.open(kind,f.grant,24) && !f.rx(report(123,{vectorEvent(61)}),25) && !f.b.count);
}

int main() {
    for(bool reverse:{false,true}) {
        full(Kind::Accel,"accel","lsm6dso",false,reverse);
        full(Kind::Gyro,"gyro","lsm6dso",false,reverse);
        full(Kind::Mag,"mag","ak0991x",false,reverse);
        full(Kind::Light,"ambient_light","stk_stk3a7x",true,reverse);
        full(Kind::Proximity,"proximity","stk_stk3a7x",true,reverse);
    }
    Fixture f;
    Owner wrong=f.grant;
    wrong.endpoint.service=0;
    assert(!f.c.open(Kind::Accel,wrong,10) && !f.count);
    f.start();
    auto packet=report(123,{vectorEvent(3)});
    for(size_t i=0;i<packet.size();++i)
        assert(!f.c.receive(f.grant.endpoint,packet.data(),i,20,f.b) && !f.b.count);
    auto moved=f.grant.endpoint;
    ++moved.generation;
    assert(!f.c.receive(moved,packet.data(),packet.size(),20,f.b));
    assert(!f.rx(report(123,{vectorEvent(1)},89)) && !f.rx(report(124,{vectorEvent(1)})));
    assert(!f.rx(report(123,{vectorEvent(1),vectorEvent(2,true,0x7fc00000)})) && !f.b.count);
    assert(!f.rx(report(123,{vectorEvent(1),vectorEvent(1)})) && !f.b.count);
    assert(f.rx(packet) && f.b.count==1 && !f.rx(packet) && !f.b.count);
    std::vector<Bytes> large;
    for(int n=0;n<65;++n)large.push_back(vectorEvent(10+n));
    assert(!f.rx(report(123,large)) && !f.b.count);
    large.pop_back();
    assert(f.rx(report(123,large)) && f.b.count==64);
    f.granted=false;
    assert(!f.rx(packet) && !f.b.count && f.c.phase()==Phase::Failed && f.c.mayBeStreaming());
    f.granted=true;
    assert(!f.c.stop(30));
    Fixture h;
    assert(h.c.open(Kind::Mag,h.grant,0));
    auto duplicate=ack(1);
    append(duplicate,{2,4,0,0,0,0,0});duplicate[5]+=7;
    assert(!h.rx(duplicate) && h.c.check(4999) && !h.c.check(5000));
    Fixture closing;
    closing.setup(Kind::Accel,"accel","lsm6dso",false,true);
    closing.configure(false);
    assert(closing.c.stop(21) && closing.rx(ack(3),22));
    assert(closing.c.phase()==Phase::Disabling && closing.c.mayBeStreaming());
    assert(!closing.c.check(5022) && closing.c.mayBeStreaming());
    Fixture drop;
    drop.start();
    drop.revokeSend=true;
    assert(!drop.c.stop(30) && drop.c.mayBeStreaming() && drop.c.phase()==Phase::Failed);
    Fixture denied;
    denied.setup(Kind::Accel,"accel","lsm6dso",false,false);
    denied.denySend=true;
    assert(!denied.c.enable(20000,21) && denied.c.mayBeStreaming());
    Fixture error;
    error.start();
    assert(!error.rx(report(123,{event(130,30,{8,1})})) && error.c.phase()==Phase::Failed);
    Fixture rejected;
    rejected.start();
    assert(rejected.c.stop(21) && !rejected.rx(ack(4,91,1),22));
    assert(rejected.c.phase()==Phase::Failed && rejected.c.mayBeStreaming());
    std::printf("PASS five sensors, ten sessions, %zu truncated packets, 64-event batch and lifecycle failures\n",
                packet.size());
}
