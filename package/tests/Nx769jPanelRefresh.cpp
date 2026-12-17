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
    uint32_t triggers = 0;
    uint32_t failedTriggers = 0;
    std::vector<uint32_t> words;

    uint32_t get(uint64_t address) const {
        if (address == nx769j_panel::kIntfBase + nx769j_panel::kIntfFrame) return frame;
        for (const Reg &reg : regs) if (reg.address == address) return reg.value;
        return address == nx769j_panel::kDsiBase + nx769j_panel::kDsiCtrl ? 1u : 0u;
    }
    void put(uint64_t address, uint32_t value) {
        if (address == nx769j_panel::kDsiBase + nx769j_panel::kDsiCmdDmaData) words.push_back(value);
        if (address == nx769j_panel::kDsiBase + nx769j_panel::kDsiCmdTrigger) {
            ++triggers;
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
    void wait(uint32_t us) { frame += uint32_t((uint64_t(rate) * us) / 1000000ull); }
    uint32_t frame = 100;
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
    model.put(nx769j_panel::kDsiBase + nx769j_panel::kDsiCtrl, 1);
    model.put(nx769j_panel::kDsiBase + nx769j_panel::kDsiCmdModeDma, 0);
    model.put(nx769j_panel::kDsiBase + nx769j_panel::kDsiCmdDmaCtrl, 0);
    model.put(nx769j_panel::kIntfBase + nx769j_panel::kIntfTearVsync, 100);
    model.put(nx769j_panel::kIntfBase + nx769j_panel::kIntfAutoRefresh, 0x80000002u);
}

} // namespace

int main() {
    {
        Model model; seed(model); model.rate = 120;
        nx769j_panel::Result result;
        assert(run(model, 120, &result) == 120);
        assert(result == nx769j_panel::Result::Ok);
        assert(model.triggers == 38);
        assert(model.words.size() > 38);
    }
    {
        Model model; seed(model); model.rate = 60;
        model.failedTriggers = 1;
        nx769j_panel::Result result;
        assert(run(model, 120, &result) == 60);
        assert(result == nx769j_panel::Result::Measure);
        assert(model.triggers >= 37);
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
