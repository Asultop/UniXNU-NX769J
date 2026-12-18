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
        if (address == nx769j_panel::kIntfBase + nx769j_panel::kIntfFrame) return frame;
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
