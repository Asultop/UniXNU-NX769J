// SPDX-License-Identifier: BSD-2-Clause-Patent
// Packet-only tests. No audio device, DSP or sample buffer is accessed.
#include "../Nx769jSpeakerSession.h"
#include <cassert>
#include <cstdio>
#include <cstring>

namespace {
using Session = nx_audio::SpeakerSession;
using Reply = Session::Reply;
using Fault = Session::Fault;
constexpr uint64_t base=0x120001000ull;
constexpr uint32_t port=0x2117, handle=0x314, span=8192;
constexpr PadArI2sIntf bus{PAD_AR_NX769J_I2S_LPAIF,PAD_AR_NX769J_I2S_INTERFACE,
    PAD_AR_NX769J_I2S_DATA_LINE,PAD_AR_NX769J_I2S_WS_SOURCE};
static_assert(Session::PeriodBytes==1920 && Session::Frames==480);

uint32_t word(const uint8_t *p) {
    uint32_t value;
    std::memcpy(&value,p,4);
    return value;
}

struct Client {
    Session s;
    uint8_t out[GPR_MAX_PACKET]{}, in[GPR_MAX_PACKET]{};
    uint64_t generation=51, now=100;
    bool owned=true;
    unsigned checksToLoss=0;
    GprPacket sent{};
    static bool live(void *ctx,uint64_t gen) {
        auto &c=*static_cast<Client *>(ctx);
        if (c.checksToLoss && !--c.checksToLoss) c.owned=false;
        return c.owned && gen==c.generation;
    }
    Session::Link link() { return {this,live,generation,port}; }
    void begin(uint32_t token=21) {
        assert(s.begin(link(),token,base,span,bus));
        assert(!s.begin(link(),0,base,span,bus));
    }
    void checkPacket(uint32_t n) {
        assert(n && n<=sizeof out && s.waiting());
        assert(gpr_decode(out,n,&sent)==GprOk && sent.size==n && sent.token==s.lastToken());
        assert(sent.src_port==port && sent.dst_domain==GPR_DOMAIN_ADSP && sent.src_domain==GPR_DOMAIN_APPS);
        assert(!s.next(out,sizeof out,now,now+7));
    }
    void next() {
        const auto prior=s.lastToken();
        assert(!s.next(out,12,now,now+7) && !s.waiting() && s.lastToken()==prior);
        checkPacket(s.next(out,sizeof out,now,now+7));
        assert(sent.token==prior+1);
    }
    GprPacket response(uint32_t opcode) {
        GprPacket r{};
        r.src_domain=GPR_DOMAIN_ADSP;
        r.dst_domain=GPR_DOMAIN_APPS;
        r.src_port=sent.dst_port;
        r.dst_port=port;
        r.token=sent.token;
        r.opcode=opcode;
        return r;
    }
    Reply reply(GprPacket p,const uint32_t *body,unsigned bytes) {
        const uint32_t n=gpr_encode(in,sizeof in,&p,body,bytes);
        assert(n);
        return s.receive(generation,now,in,n);
    }
    Reply basic(uint32_t status=0) {
        const uint32_t body[]={sent.opcode,status};
        return reply(response(GPR_OP_BASIC_RESULT),body,sizeof body);
    }
    Reply answer() {
        if (sent.opcode==GPR_OP_APM_GET_SPF_STATE) {
            const uint32_t value=1;
            return reply(response(GPR_OP_APM_SPF_STATE),&value,4);
        }
        if (sent.opcode==PAD_AR_OP_MEM_MAP) return reply(response(PAD_AR_OP_MEM_MAP_DONE),&handle,4);
        return basic();
    }
    void setup(unsigned count=2+PadArSpeakerSteps, uint32_t token=21) {
        begin(token);
        for (unsigned i=0;i<count;++i) {
            next();
            if (!i) assert(sent.opcode==GPR_OP_APM_GET_SPF_STATE);
            else if (i==1) {
                assert(sent.opcode==PAD_AR_OP_MEM_MAP && word(out+32)==uint32_t(base) &&
                       word(out+36)==uint32_t(base>>32) && word(out+40)==span);
            } else {
                uint8_t expected[GPR_MAX_PACKET];
                const auto n=pad_ar_nx769j_speaker_step(expected,sizeof expected,port,sent.token,
                    static_cast<PadArSpeakerStep>(i-2),&bus);
                assert(n==sent.size && !std::memcmp(out,expected,n));
                assert(sent.dst_port==(i-2==PadArConfigureInput ? PAD_AR_IID_PLAY_SHMEM : PAD_AR_APM_IID));
            }
            assert(answer()==Reply::Advanced && !s.waiting());
            assert(answer()==Reply::Ignored);
        }
    }
    void write(uint32_t offset) {
        checkPacket(s.writePeriod(out,sizeof out,now,now+7,offset,Session::PeriodBytes));
        assert(sent.opcode==PAD_AR_OP_WRITE && sent.dst_port==PAD_AR_IID_PLAY_SHMEM);
        assert(word(out+24)==uint32_t(base+offset) && word(out+28)==uint32_t((base+offset)>>32));
        assert(word(out+32)==handle && word(out+36)==Session::PeriodBytes);
    }
    Reply done(uint64_t addr,uint32_t map,uint32_t status=0) {
        const uint32_t body[]={uint32_t(addr),uint32_t(addr>>32),map,status};
        return reply(response(PAD_AR_OP_WRITE_DONE),body,sizeof body);
    }
};

void rejectedPackets() {
    Client c;
    c.begin();
    c.next();
    assert(c.basic()==Reply::Ignored);
    const uint32_t yes=1,no=0;
    auto r=c.response(GPR_OP_APM_SPF_STATE);
    for (unsigned i=0;i<5;++i) {
        auto bad=r;
        if (i==0) ++bad.token;
        if (i==1) ++bad.src_port;
        if (i==2) ++bad.dst_port;
        if (i==3) ++bad.src_domain;
        if (i==4) ++bad.dst_domain;
        assert(c.reply(bad,&yes,4)==Reply::Ignored && c.s.waiting());
    }
    const auto n=gpr_encode(c.in,sizeof c.in,&r,&yes,4);
    assert(c.s.receive(c.generation-1,c.now,c.in,n)==Reply::Ignored);
    assert(c.s.receive(c.generation,c.now,c.in,n+1)==Reply::Ignored);
    assert(c.s.receive(c.generation,c.now,c.in,n-1)==Reply::Ignored);
    assert(c.reply(r,&no,4)==Reply::NotReady && !c.s.ready());
    c.next();
    assert(c.reply(r,&yes,4)==Reply::Ignored);
    assert(c.answer()==Reply::Advanced);
    c.next();
    assert(c.basic()==Reply::Ignored && c.s.mappingPinned());
    assert(c.reply(c.response(PAD_AR_OP_MEM_MAP_DONE),&no,4)==Reply::Failed);
    assert(c.s.error()==Fault::Rejected && c.s.mappingPinned());
}

void flow() {
    Client c;
    c.setup();
    assert(c.s.ready() && c.s.mappingPinned());
    assert(!c.s.next(c.out,sizeof c.out,c.now,c.now+1));
    assert(!c.s.writePeriod(c.out,sizeof c.out,c.now,c.now+1,0,4096));
    assert(!c.s.writePeriod(c.out,sizeof c.out,c.now,c.now+1,1,1920));
    assert(!c.s.writePeriod(c.out,sizeof c.out,c.now,c.now+1,span-1916,1920));
    c.write(0);
    assert(!c.s.writePeriod(c.out,sizeof c.out,c.now,c.now+1,1920,1920));
    assert(c.basic()==Reply::Ignored && c.done(base+4,handle)==Reply::Ignored);
    assert(c.done(base,handle+1)==Reply::Ignored && !c.s.completedFrames());
    assert(c.done(base,handle)==Reply::Written && c.s.completedFrames()==480);
    assert(c.done(base,handle)==Reply::Ignored);
    c.write(span-1920);
    assert(c.s.stop(c.now) && !c.s.ready() && !c.s.released());
    assert(!c.s.next(c.out,sizeof c.out,c.now,c.now+1));
    assert(c.done(base+span-1920,handle)==Reply::Written && c.s.completedFrames()==960);
    for (unsigned i=0;i<4;++i) {
        c.next();
        assert(c.sent.opcode==(i<2 ? PAD_AR_OP_GRAPH_STOP : PAD_AR_OP_GRAPH_CLOSE));
        assert(word(c.out+60)==(i%2 ? PAD_AR_SG_SPEAKER : PAD_AR_SG_PLAY));
        const uint32_t bad[]={PAD_AR_OP_GRAPH_OPEN,0};
        assert(c.reply(c.response(GPR_OP_BASIC_RESULT),bad,sizeof bad)==Reply::Ignored);
        assert(c.basic()==Reply::Advanced && c.s.mappingPinned());
    }
    c.next();
    assert(c.sent.opcode==PAD_AR_OP_MEM_UNMAP && word(c.out+24)==handle);
    assert(c.basic()==Reply::Closed && !c.s.mappingPinned() && c.s.released());
    assert(!c.s.next(c.out,sizeof c.out,c.now,c.now+1));
}

void drainStartup() {
    for (unsigned i=0;i<2+PadArSpeakerSteps;++i) {
        Client c;
        c.setup(i);
        c.next();
        assert(c.s.stop(c.now));
        const auto rc=c.answer();
        assert(rc==(i ? Reply::Advanced : Reply::Closed));
        unsigned count=0;
        while (!c.s.released()) {
            assert(++count<=5);
            c.next();
            assert(c.sent.opcode==PAD_AR_OP_GRAPH_STOP || c.sent.opcode==PAD_AR_OP_GRAPH_CLOSE ||
                   c.sent.opcode==PAD_AR_OP_MEM_UNMAP);
            const auto r=c.basic();
            assert(r==(c.sent.opcode==PAD_AR_OP_MEM_UNMAP ? Reply::Closed : Reply::Advanced));
        }
        assert(count==(i>=1)+(i>=2)+(i>=4)+(i>=9)+(i>=10)+0u);
    }
}

void tokenBoundary() {
    constexpr unsigned startup = 2 + PadArSpeakerSteps;
    constexpr unsigned shutdown = 5;
    // Reserve one complete period and all five teardown messages. Even
    // the last SPF retry can consume a token before the map decision.
    for (unsigned room=1;room<startup+1+shutdown;++room) {
        Client c;
        c.setup(1,UINT32_MAX-room);
        assert(!c.s.next(c.out,sizeof c.out,c.now,c.now+7));
        assert(c.s.error()==Fault::Exhausted && !c.s.waiting() && !c.s.mappingPinned());
    }
    Client retry;
    retry.begin(UINT32_MAX-(startup+1+shutdown));
    retry.next();
    const uint32_t no=0;
    assert(retry.reply(retry.response(GPR_OP_APM_SPF_STATE),&no,4)==Reply::NotReady);
    retry.next();
    assert(retry.answer()==Reply::Advanced);
    assert(!retry.s.next(retry.out,sizeof retry.out,retry.now,retry.now+7));
    assert(retry.s.error()==Fault::Exhausted && !retry.s.mappingPinned());
    for (unsigned periods=1;periods<=2;++periods) {
        Client c;
        c.setup(startup,UINT32_MAX-(startup+periods+shutdown));
        for (unsigned j=0;j<periods;++j) {
            assert(c.s.ready());
            c.write(0);
            assert(c.done(base,handle)==Reply::Written);
        }
        assert(!c.s.ready() && c.s.error()==Fault::None && c.s.mappingPinned());
        assert(c.s.completedFrames()==periods*Session::Frames);
        assert(!c.s.writePeriod(c.out,sizeof c.out,c.now,c.now+7,0,Session::PeriodBytes));
        if (periods==2) assert(c.s.stop(c.now));
        for (unsigned j=0;j<shutdown;++j) {
            c.next();
            assert(c.sent.opcode==(j<2 ? PAD_AR_OP_GRAPH_STOP :
                   j<4 ? PAD_AR_OP_GRAPH_CLOSE : PAD_AR_OP_MEM_UNMAP));
            assert(c.s.mappingPinned());
            assert(c.basic()==(j<4 ? Reply::Advanced : Reply::Closed));
        }
        assert(c.s.lastToken()==UINT32_MAX && c.s.released() && !c.s.mappingPinned());
    }
}

void failedShutdown() {
    for (unsigned step=0;step<5;++step) {
        Client c;
        c.setup();
        assert(c.s.stop(c.now));
        for (unsigned j=0;j<step;++j) {
            c.next();
            assert(c.basic()==Reply::Advanced);
        }
        c.next();
        // Revoke between decode and commit. A late success cannot unpin DMA.
        c.checksToLoss=2;
        assert(c.basic()==Reply::Failed && c.s.error()==Fault::Revoked);
        c.owned=true;
        assert(c.basic()==Reply::Failed && c.s.mappingPinned() && !c.s.released());
        assert(!c.s.next(c.out,sizeof c.out,c.now,c.now+7));
    }
}

void errors() {
    for (unsigned i=0;i<7;++i) {
        Client c;
        c.setup();
        c.write(0);
        if (i==0) c.now+=7;
        if (i==1) --c.now;
        if (i==2) c.owned=false;
        if (i==3) c.checksToLoss=2;
        if (i==4) c.s.uncertain();
        if (i==5) assert(c.basic(1)==Reply::Failed);
        assert(c.done(base,handle,i==6)==Reply::Failed);
        assert(!c.s.completedFrames() && c.s.mappingPinned() && !c.s.released());
        const Fault reasons[]={Fault::Timeout,Fault::Clock,Fault::Revoked,Fault::Revoked,
                               Fault::Uncertain,Fault::Rejected,Fault::Rejected};
        assert(c.s.error()==reasons[i]);
        c.owned=true;
        assert(!c.s.poll(c.now) && !c.s.stop(c.now) && !c.s.next(c.out,sizeof c.out,c.now,c.now+1));
    }
    Client c;
    assert(!c.s.begin(c.link(),1,base+1,span,bus));
    assert(!c.s.begin(c.link(),1,base,4097,bus));
    assert(!c.s.begin(c.link(),1,UINT64_MAX-4095,8192,bus));
    c.begin(UINT32_MAX-1);
    c.next();
    assert(c.answer()==Reply::Advanced && !c.s.next(c.out,sizeof c.out,c.now,c.now+1));
    assert(c.s.error()==Fault::Exhausted);
}

void codec() {
    Client c;
    assert(!pad_ar_map(c.out,sizeof c.out,port,1,UINT64_MAX-4095,4097));
    assert(!pad_ar_map(c.out,sizeof c.out,port,1,UINT64_MAX-255,16));
    assert(!pad_ar_write(c.out,sizeof c.out,port,1,UINT64_MAX-3,handle,1920));
    assert(pad_ar_map(c.out,sizeof c.out,port,1,UINT64_MAX-4095,4096));
    assert(pad_ar_write(c.out,sizeof c.out,port,1,UINT64_MAX-1919,handle,1920));
    const auto r=c.response(PAD_AR_OP_MEM_MAP_DONE);
    PadArAnswer a{},empty{};
    const auto n=gpr_encode(c.in,sizeof c.in,&r,&handle,4);
    assert(pad_ar_parse(c.in,n,&a)==PadArMapped && a.handle==handle);
    assert(pad_ar_parse(nullptr,n,&a)==PadArBad && !std::memcmp(&a,&empty,sizeof a));
    const auto shortReply=gpr_encode(c.in,sizeof c.in,&r,nullptr,0);
    assert(pad_ar_parse(c.in,shortReply,&a)==PadArBad && !std::memcmp(&a,&empty,sizeof a));
}
}
int main() {
    codec();
    rejectedPackets();
    flow();
    drainStartup();
    tokenBoundary();
    failedShutdown();
    errors();
    std::puts("PASS NX769J MI2S packet lifecycle, 11 startup drains, 7 terminal faults, no device I/O");
    std::puts("PASS 19 token boundary cases and 5 shutdown revocations");
}
