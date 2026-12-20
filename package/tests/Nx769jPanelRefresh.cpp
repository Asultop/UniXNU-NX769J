// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host regression for stateful Magic9 refresh switching and rollback.
#include "../display/Nx769jPanelRefresh.h"

#include <cassert>
#include <cstdio>
#include <vector>

namespace {

struct Model {
    struct Reg { uint64_t address; uint32_t value; };
    std::vector<Reg> regs;
    uint32_t rate = 60;
    uint32_t switchRate = 0;
    uint32_t changeAt = 0;
    uint32_t fifoWords = 0;
    uint32_t triggers = 0;
    uint32_t failedTriggers = 0;
    std::vector<uint32_t> words;

    uint32_t get(uint64_t address) const {
        if (address == nx769j_panel::kIntfBase + 0xa4) return useMdp ? frame : stationary;
        if (address == nx769j_panel::kIntfBase + 0xac) return useMdp ? stationary : frame;
        for (const Reg &reg : regs) if (reg.address == address) return reg.value;
        return address == nx769j_panel::kDsiBase + nx769j_panel::kDsiCtrl ? 1u : 0u;
    }
    void put(uint64_t address, uint32_t value) {
        using namespace nx769j_panel;
        if (address == kDsiBase + kDsiCmdDmaCtrl) {
            assert(!(value & ~(kInterruptMasks | 1u)));
            value = (get(address) & ~kInterruptMasks & ~value) | (value & kInterruptMasks);
        }
        if (address == kDsiBase + kDsiCmdDmaData) {
            words.push_back(value);
            ++fifoWords;
        }
        if (address == nx769j_panel::kDsiBase + nx769j_panel::kDsiCmdTrigger) {
            ++triggers;
            const uint32_t bytes = get(kDsiBase + kDsiDmaLength);
            assert(fifoWords == ((bytes + 7) / 8) * 2);
            if (bytes % 8) assert(words.back() == 0);
            fifoWords = 0;
            if (triggers == changeAt) rate = switchRate;
            if (failedTriggers) --failedTriggers;
            else {
                for (Reg &reg : regs)
                    if (reg.address == nx769j_panel::kDsiBase + nx769j_panel::kDsiCmdDmaCtrl)
                        reg.value |= 1u;
            }
        }
        for (Reg &reg : regs) if (reg.address == address) { reg.value = value; return; }
        regs.push_back({address, value});
    }
    uint32_t value(uint64_t address, uint32_t fallback = 0) const {
        for (const Reg &reg : regs) if (reg.address == address) return reg.value;
        return fallback;
    }
    void wait(uint32_t us) {
        const uint64_t numerator = uint64_t(rate) * us + fraction;
        frame += uint32_t(numerator / 1000000ull);
        fraction = uint32_t(numerator % 1000000ull);
    }
    uint32_t frame = 100;
    uint32_t fraction = 0;
    uint32_t stationary = 600;
    bool useMdp = true;
};

uint32_t run(Model &model, uint32_t target, nx769j_panel::Result *resultOut = nullptr) {
    auto read = [&](uint64_t address) { return model.get(address); };
    auto write = [&](uint64_t address, uint32_t value) { model.put(address, value); };
    auto delay = [&](uint32_t us) { model.wait(us); };
    nx769j_panel::Switcher<decltype(read), decltype(write), decltype(delay)> switcher{read, write, delay};
    const uint32_t measured = switcher.run(target);
    if (resultOut) *resultOut = switcher.result;
    return measured;
}

void seed(Model &model) {
    model.put(nx769j_panel::kDsiBase + nx769j_panel::kDsiCtrl, 5);
    model.put(nx769j_panel::kDsiBase + nx769j_panel::kDsiCmdModeDma, 0);
    model.put(nx769j_panel::kDsiBase + nx769j_panel::kDsiCmdDmaCtrl, 0);
    model.put(nx769j_panel::kIntfBase + nx769j_panel::kIntfTearVsync, 100);
    model.put(nx769j_panel::kIntfBase + nx769j_panel::kIntfAutoRefresh, 0x80000002u);
}

} // namespace

int main() {
    for(unsigned fault=0;fault<7;++fault) {
        using namespace nx769j_panel;
        Model m; seed(m);
        m.put(kIntfBase+kIntfAutoRefresh,0x80000001);
        m.put(kIntfBase+0x284,9);
        m.put(kIntfBase+kIntfTearVsync,0x18007d);
        m.put(kMdssBase+0x160fc,0x30000);
        m.put(kMdssBase+0x5014,0xe3940000);
        m.put(kMdssBase+0x7014,fault==1?0:0xe3940000);
        m.put(kDsiBase+kDsiTriggerControl,0x80000002);
        if(fault==2)m.rate=30;
        if(fault==3)m.failedTriggers=1;
        if(fault==6)m.failedTriggers=2;
        m.changeAt=38;
        m.switchRate=fault==4?60:120;
        static uint64_t now;
        now=0;
        unsigned windows=0;
        auto read=[&](uint64_t a){return m.get(a);};
        auto write=[&](uint64_t a,uint32_t v){
            if(a==kDsiBase+kDsiCmdTrigger){
                assert(m.get(kIntfBase+kIntfAutoRefresh)==1);
                assert(m.get(kDsiBase+kDsiTriggerControl)==0x80000004);
            }
            m.put(a,v);
        };
        auto delay=[&](uint32_t us){
            if(us==250000 && ++windows==3 && fault==5)m.rate=60;
            now+=us;
            m.wait(us);
        };
        Switcher<decltype(read),decltype(write),decltype(delay)> sw{read,write,delay,[](){return now;}};
        auto result=sw.paired120();
        assert(m.get(kDsiBase+kDsiTriggerControl)==0x80000002);
        assert(m.get(kIntfBase+kIntfAutoRefresh)==0x80000001);
        assert(m.get(kIntfBase+kIntfTearVsync)==(fault?0x18007du:0x18003eu));
        if(!fault)assert(result==Result::Ok && sw.measuredHz==120 && sw.firstFrames==30 &&
                         sw.frames==30 && sw.packets==38 && windows==3);
        if(fault==1 || fault==2)assert(result==Result::Busy && !m.triggers);
        if(fault==3)assert(result==Result::SendFailed && sw.measuredHz==60 && m.triggers==37);
        if(fault==4 || fault==5)assert(result==Result::Measure && sw.measuredHz==60 && m.triggers==74);
        if(fault==6)assert(result==Result::RollbackFailed && !sw.measuredHz);
    }
    for(unsigned mode=0;mode<6;mode++) {
        using namespace nx769j_panel;
        uint32_t ar=mode==3?0x80000001u:0x80000002u,frame=UINT32_MAX-3;
        unsigned writes=0;
        uint64_t time=100;
        auto read=[&](uint64_t address)->uint32_t {
            if(address==kIntfBase+kIntfAutoRefresh)return ar;
            if(address==kIntfBase+0x284)return mode==2?0:9;
            if(address==kIntfBase+kIntfTearVsync)return 0x18007d;
            if(address==kIntfBase+kIntfMdpFrame)return frame;
            if(address==kMdssBase+0x160fc)return 0x30000;
            if(address==kMdssBase+0x16018)return 0;
            if(address==kMdssBase+0x5014 || address==kMdssBase+0x7014)return 0xe3940000;
            assert(false);return 0;
        };
        auto write=[&](uint64_t addr,uint32_t value) {
            assert(addr==kIntfBase+kIntfAutoRefresh);
            ++writes;
            if(mode!=4)ar=value;
        };
        auto wait=[&](unsigned ms) {
            time+=ms*1000u;
            if(ms==250) {
                if(mode==5)time+=100000;
                frame+=ar==0x80000001 && mode!=1?15:8;
            }
        };
        AutoCadence sample{};
        assert(sample.run(read,write,wait,[&](){return time;})==(mode==0 || mode==3));
        assert(writes==(mode==0?1u:mode==1 || mode==4?2u:0u));
        assert(ar==((mode==0 || mode==3)?0x80000001u:0x80000002u));
    }
    {
        auto classify = [](uint32_t frames, uint32_t target) {
            return nx769j_panel::Switcher<Model, Model, Model>::classify(frames, target);
        };
        assert(classify(14, 120) == 120);
        assert(classify(13, 120) != 120);
        assert(classify(15, 120) == 120);
        assert(classify(16, 120) != 120);
        assert(classify(10, 90) == 90);
        assert(classify(11, 90) == 90);
        assert(classify(12, 90) != 90);
        assert(classify(7, 60) == 60);
        assert(classify(8, 60) == 60);
        assert(classify(9, 60) != 60);
        assert(classify(0, 120) == 0);
    }
    {
        Model model; seed(model); model.switchRate = 120; model.changeAt = 38;
        for (auto &reg : model.regs)
            if (reg.address == nx769j_panel::kDsiBase + nx769j_panel::kDsiCmdDmaCtrl)
                reg.value = 0x303; // stale DMA done and unrelated frame interrupt
        nx769j_panel::Result result;
        assert(run(model, 120, &result) == 120);
        assert(result == nx769j_panel::Result::Ok);
        assert(model.triggers == 38);
        assert(model.words.size() > 38);
        assert(model.get(nx769j_panel::kDsiBase + nx769j_panel::kDsiCmdDmaCtrl) == 0x302);
        assert(model.value(nx769j_panel::kIntfBase + nx769j_panel::kIntfTearVsync) == 50);
        assert(model.value(nx769j_panel::kIntfBase + nx769j_panel::kIntfAutoRefresh) == 0x80000001u);
    }
    {
        Model model; seed(model); model.switchRate = 90; model.changeAt = 34;
        nx769j_panel::Result result;
        assert(run(model, 90, &result) == 90);
        assert(result == nx769j_panel::Result::Ok);
        assert(model.triggers == 34);
        assert(model.value(nx769j_panel::kIntfBase + nx769j_panel::kIntfTearVsync) == 100);
        assert(model.value(nx769j_panel::kIntfBase + nx769j_panel::kIntfAutoRefresh) == 0x80000001u);
    }
    {
        Model model; seed(model); model.rate = 90; model.switchRate = 60; model.changeAt = 36;
        nx769j_panel::Result result;
        assert(run(model, 60, &result) == 60);
        assert(result == nx769j_panel::Result::Ok);
        assert(model.triggers == 36);
        assert(model.value(nx769j_panel::kIntfBase + nx769j_panel::kIntfTearVsync) == 100);
        assert(model.value(nx769j_panel::kIntfBase + nx769j_panel::kIntfAutoRefresh) == 0x80000001u);
    }
    {
        Model model; seed(model); model.rate = 120; model.frame = 0xfffffff0u;
        nx769j_panel::Result result;
        assert(run(model, 120, &result) == 120);
        assert(result == nx769j_panel::Result::Ok);
        assert(model.triggers == 0);
    }
    // Independent counters. A live non-selected register cannot substitute
    // for an unmoving selected one and must not cause any DSI writes.
    for (unsigned mode = 0; mode < 4; ++mode) {
        using namespace nx769j_panel;
        Model model; seed(model);
        model.put(kIntfBase + 0x2b4, (mode & 1) ? 0x80000001u : 0);
        model.put(kIntfBase + 4, (mode & 2) ? 0x80000000u : 0);
        model.useMdp = mode != 0;
        model.rate = 120;
        model.frame = 0xfffffff9u;
        Result result;
        assert(run(model, 120, &result) == 120 && result == Result::Ok && !model.triggers);
        model.useMdp = !model.useMdp;
        assert(!run(model, 120, &result) && result == Result::Busy && !model.triggers);
    }
    for (unsigned fault = 0; fault < 4; ++fault) {
        using namespace nx769j_panel;
        Model model; seed(model);
        model.rate = 120;
        model.stationary = model.frame + 14;
        auto read = [&](uint64_t address) { return model.get(address); };
        auto write = [](uint64_t, uint32_t) { assert(false && "untrusted sample caused panel write"); };
        auto delay = [&](uint32_t us) {
            model.wait(us);
            if (fault == 0) model.put(kIntfBase + 0x2b4, 0); // unrelated counters differ by 14
            if (fault == 1) model.put(kIntfBase + 4, UINT32_MAX);
            if (fault == 2) model.put(kIntfBase + 0x2b4, UINT32_MAX);
            if (fault == 3) model.frame = UINT32_MAX;
        };
        Switcher<decltype(read), decltype(write), decltype(delay)> sw{read, write, delay};
        assert(!sw.run(120) && sw.result == Result::Busy && !sw.frames && !sw.packets);
    }
    {
        Model model; seed(model); model.rate = 60;
        model.failedTriggers = 1;
        nx769j_panel::Result result;
        assert(run(model, 120, &result) == 60);
        assert(result == nx769j_panel::Result::SendFailed);
        assert(model.triggers == 37);
    }
    {
        Model model; seed(model);
        nx769j_panel::Result result;
        assert(run(model, 120, &result) == 60);
        assert(result == nx769j_panel::Result::Measure && model.triggers == 74);
        assert(model.value(nx769j_panel::kIntfBase + nx769j_panel::kIntfTearVsync) == 100);
        assert(model.value(nx769j_panel::kIntfBase + nx769j_panel::kIntfAutoRefresh) == 0x80000002u);
    }
    {
        Model model; seed(model); model.failedTriggers = 2;
        nx769j_panel::Result result;
        run(model, 120, &result);
        assert(result == nx769j_panel::Result::RollbackFailed);
    }
    {
        Model model; seed(model); model.put(nx769j_panel::kDsiBase + nx769j_panel::kDsiCtrl, 1);
        nx769j_panel::Result result;
        assert(!run(model, 120, &result));
        assert(result == nx769j_panel::Result::Busy && !model.triggers);
    }
    {
        Model model; seed(model);
        const uint32_t before = model.triggers;
        nx769j_panel::Result result;
        assert(run(model, 42, &result) == 0);
        assert(result == nx769j_panel::Result::Unsupported);
        assert(model.triggers == before);
    }
    std::printf("PASS NX769J Magic9 refresh switch, measurement and rollback\n");
    return 0;
}
