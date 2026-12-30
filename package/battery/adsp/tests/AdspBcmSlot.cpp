// SPDX-License-Identifier: BSD-2-Clause-Patent
// Register replay with independent v3 constants and an emulated prior writer.
#include "AdspBcmFixture.h"
using namespace bcm_fixture;
static B::Batch route() {
    B::Batch batch{};
    batch.commands[0]={0x5001c,0x20004001,0};
    batch.commands[1]={0x50010,0x60004001,1};
    batch.commands[2]={0x50034,0x60004001,1};
    batch.count=3;
    return batch;
}
static void transactions() {
    for (unsigned path : {A::Lpass,A::Crypto}) {
        Bus b; Owner owner(b); Tx tx(owner); auto db=database();
        assert(tx.begin(db)==Result::Ok && b.samples==16);
        const unsigned other=path==A::Lpass ? A::Crypto : A::Lpass;
        assert(tx.request(path)==Result::Ok);
        assert(tx.request(other)==Result::Ok && tx.paths()==3);
        assert(b.actual[A::ACV]==0x20000009 && b.actual[A::MC0]==0x2fffffff &&
               b.actual[A::SH0]==0x2fffffff && b.actual[A::SH1]==0x20000001);
        assert(tx.withdraw(path)==Result::Ok && tx.paths()==other);
        assert(b.actual[A::ACV]==0x20000009);
        assert(tx.rollback()==Result::Ok && !owner.held() && !tx.held());
        assert(b.issued==4 && b.clearCount==4 && b.restored());
        for (unsigned i=0;i<8;++i) assert(b.actual[i]==orig[i]);
    }
    for (unsigned bad=1;bad<=16;++bad) {
        Bus b; Owner owner(b); Tx tx(owner); auto db=database(); b.badResponse=bad;
        assert(tx.begin(db)==Result::Lost && tx.held() && owner.held() && !b.issued);
    }
    {
        Bus b; Owner owner(b); Tx tx(owner); auto db=database(); b.untrusted=true;
        assert(tx.begin(db)==Result::Unknown && !tx.held() && !b.writes);
    }
    {
        Bus b; Owner owner(b); Tx tx(owner); auto db=database();
        assert(tx.begin(db)==Result::Ok); b.corrupt=true;
        assert(tx.request(A::Lpass)==Result::Lost && tx.held() && b.issued==1);
        assert(tx.rollback()==Result::Lost && b.issued==1);
    }
    {
        Bus b; Owner owner(b); Tx tx(owner); auto db=database();
        assert(tx.begin(db)==Result::Ok); b.delayed=true;
        assert(tx.request(A::Crypto)==Result::Pending && tx.pending() && !tx.paths());
        assert(tx.rollback()==Result::Pending && b.issued==1 && !b.clearCount);
        b.delayed=false; b.complete();
        assert(tx.resume()==Result::Ok && b.issued==1 && tx.paths()==A::Crypto);
        assert(tx.rollback()==Result::Ok && b.restored());
    }
}
int main() {
    const auto test=route();
    for (unsigned bad=0; bad<9; ++bad) {
        auto x=test;
        switch (bad) {
        case 0:x.count=0;break;
        case 1:x.count=9;break;
        case 2:x.commands[0].address=0x30030;break;
        case 3:x.commands[1]=x.commands[0];break;
        case 4:x.commands[0].data|=0x40000000; x.commands[0].wait=1;break;
        case 5:x.commands[1].data=0x40000000;break;
        case 6:x.commands[2].wait=0;break;
        case 7:x.commands[1].wait=2;break;
        case 8:x.commands[2].data|=0x80000000;break;
        }
        Bus b; Slot s(b);
        assert(s.submit(42,x)==Reply::NotIssued && !b.writes && !s.held());
    }
    Bus good; Slot ref(good);
    assert(ref.submit(42,test)==Reply::Complete && !ref.held() && good.restored());
    for (unsigned lost=1;lost<=good.writes;++lost) {
        Bus b; Slot s(b); b.lose=lost;
        assert(s.submit(42,test)==Reply::Uncertain && s.held() && b.writes==lost);
        b.epoch=43;
        assert(s.retire(42,test)==Reply::Uncertain && b.writes==lost);
    }
    for (unsigned miss=1;miss<=good.writes;++miss) {
        Bus b; Slot s(b); b.ignore=miss;
        auto r=s.submit(42,test);
        if (r==Reply::Uncertain) assert(s.held());
        else assert(b.restored() && (r==Reply::Complete)==bool(b.issued));
    }
    Bus refused; Slot stopped(refused); refused.refuse=2;
    assert(stopped.submit(42,test)==Reply::NotIssued && !refused.issued && refused.restored());
    for (unsigned at : {0xd00,0xd04,0xd2c,0xfc0,0xfc4,0xfc8,0xfcc,0xfd4,0xff0,0x100c,0x126c}) {
        Bus b; Slot trial(b); b.changed=at;
        assert(trial.submit(42,test)==Reply::Uncertain && !b.issued && trial.held());
        assert(!trial.waiting() && !b.clearCount);
    }
    for (unsigned at : {0xd00,0xfc0,0xfc4,0xfcc,0xfd4,0xff0,0x100c}) {
        Bus b; Slot trial(b); b.delayed=true;
        assert(trial.submit(42,test)==Reply::Uncertain && trial.waiting());
        b.complete(); b.reg(at)^=at==0xd00 ? 2u : 1u;
        assert(trial.retire(42,test)==Reply::Uncertain && trial.held() && !trial.waiting());
        assert(!b.clearCount && b.issued==1);
    }
    Bus late; Slot s(late); late.partial=true;
    assert(s.submit(42,test)==Reply::Uncertain && s.waiting() && late.polls==9999);
    auto foreign=test; foreign.commands[1].data++;
    assert(s.retire(42,foreign)==Reply::Uncertain && !late.clearCount);
    assert(s.retire(41,test)==Reply::Uncertain && !late.clearCount);
    late.partial=false; late.complete();
    assert(s.retire(42,test)==Reply::Complete && late.issued==1 && late.restored());
    transactions();
    std::printf("BCM v3 slot and paired readback passed, %u write boundaries\n",good.writes);
}
