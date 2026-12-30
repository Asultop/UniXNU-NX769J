// SPDX-License-Identifier: BSD-2-Clause-Patent
// No device access. Each failure must prevent all subsequent translations.
#include <cassert>
#include <cstdio>
#include <initializer_list>
#include "../Nx769jAdspPhysical.h"
using namespace nx769j_power;

struct Model {
    uint64_t epoch = 7;
    bool active = true, hlos = true, idle = true;
    AdspOwnership owner;
    static bool live(void *ctx, uint64_t gen) {
        auto &s = *static_cast<Model *>(ctx);
        return s.active && s.epoch == gen;
    }
    static bool initial(void *ctx, uint64_t) { return static_cast<Model *>(ctx)->hlos; }
    static bool quiet(void *ctx, uint64_t) { return static_cast<Model *>(ctx)->idle; }
    void arm() { assert(owner.arm(epoch,{this,live,initial,quiet})); }
};

// Exercise the same gate called by the IOKit mapper, including the
// optional preexisting normalRam callback and owner identity at use time.
static void binding() {
    constexpr uint32_t pa=0x9f1f7000;
    constexpr uintptr_t va=0xfffffff042808000ULL;
    struct Call {
        const AdspOwnership *owner;
        uint64_t generation;
        bool active = true;
        bool operator()() const { return active; }
    };
    for (unsigned mode=0; mode<10; ++mode) {
        Model a,b;
        a.arm();
        b.arm();
        AdspTailMapping guard(a.owner);
        Call call{&a.owner,a.epoch};
        struct Policy {
            unsigned mode, calls;
            Call *call;
            static bool approve(void *ctx, uint32_t address, uintptr_t mapped, uint32_t size) {
                auto &p = *static_cast<Policy *>(ctx);
                ++p.calls;
                assert(address==pa && mapped==va && size==82);
                if (p.mode==5) p.call->active=false;
                if (p.mode==6) ++p.call->generation;
                return p.mode!=4;
            }
        } policy{mode,0,&call};
        AdspPhysicalMapper mapper{&policy,Policy::approve};
        if (mode) mapper.tails=&guard;
        if (mode==1) call.owner=&b.owner; // Distinct grant, identical epoch.
        if (mode==2) ++call.generation;
        if (mode==3) call.active=false;
        if (mode==9) mapper.normalRam=nullptr;
        unsigned probes=0;
        auto read = [&](uintptr_t at, bool writing) {
            ++probes;
            assert(at==va && writing==(probes==2));
            if (mode==7) call.owner=&b.owner;
            return uint64_t(0x4400000000000880ULL | pa);
        };
        const bool ok=mapper.verifyTail(pa,va,82,true,call,read);
        assert(ok==(mode>=8));
        assert(policy.calls==unsigned(mode>=4 && mode!=9));
        assert(probes==(mode<7 ? 0u : mode==7 ? 1u : 2u));
    }
    std::puts("PASS 10 mapping caller, generation, legacy veto and revocation cases");
}

int main() {
    binding();
    constexpr uintptr_t va = 0xfffffff042808000ULL;
    constexpr uint64_t pa = 0xa0c00000;
    constexpr unsigned bytes = 80855;
    constexpr uint64_t nc = 0x4400000000000880ULL;
    const auto absent = [](uintptr_t, bool) -> uint64_t { assert(false); return 1; };
    for (unsigned reason = 0; reason < 6; ++reason) {
        Model s;
        if (reason) s.arm();
        if (reason == 1) s.active = false;
        if (reason == 2) s.hlos = false;
        if (reason == 3) s.idle = false;
        AdspTailMapping gate(s.owner);
        if (reason == 4) s.active = false;
        if (reason == 5) ++s.epoch;
        assert(!gate.check(pa,va,bytes,true,absent));
        s.active = s.hlos = s.idle = true;
        s.epoch = 7;
        assert(!gate.live());
    }
    for (unsigned which = 0; which < 8; ++which) {
        Model s;
        s.arm();
        AdspTailMapping gate(s.owner);
        uint32_t phys = pa, size = bytes;
        uintptr_t virt = va;
        if (which == 0) virt = 0;
        if (which == 1) virt += 4;
        if (which == 2) phys += 1;
        if (which == 3) phys = NX_ADSP_DTB_BASE;
        if (which == 4) virt = UINTPTR_MAX - 4095;
        if (which == 5) size = 0;
        if (which == 6) size = 4;
        if (which == 7) phys = NX_ADSP_BASE + NX_ADSP_SIZE - 4096;
        assert(!gate.check(phys,virt,size,true,absent) && !gate.live());
    }
    unsigned faults = 0;
    for (bool writing : {false,true}) {
        for (unsigned position = 0; position < 40; ++position) {
            for (unsigned fault = 0; fault < 6; ++fault) {
                Model s;
                s.arm();
                AdspTailMapping gate(s.owner);
                unsigned probes = 0;
                auto translate = [&](uintptr_t at, bool write) {
                    unsigned index = probes++;
                    assert(at == va + (index / 2) * 4096);
                    assert(write == (writing && (index & 1)));
                    uint64_t par = nc | (pa + at - va);
                    if (index == position) {
                        if (!fault) par |= 1;
                        if (fault == 1) par &= ~(0xffULL << 56);
                        if (fault == 2) par ^= 4096;
                        if (fault == 3) par |= 1ULL << 51;
                        if (fault == 4) s.active = false;
                        if (fault == 5) ++s.epoch;
                    }
                    return par;
                };
                assert(!gate.check(pa,va,bytes,writing,translate));
                assert(probes == position + 1);
                s.active = true;
                s.epoch = 7;
                assert(!gate.check(pa,va,bytes,writing,absent));
                ++faults;
            }
        }
    }
    Model s;
    s.arm();
    AdspTailMapping gate(s.owner);
    unsigned reads = 0, writes = 0;
    auto good = [&](uintptr_t at, bool write) {
        ++(write ? writes : reads);
        return nc | ((pa + at - va) & ~4095ULL);
    };
    assert(gate.check(pa,va,bytes,true,good) && reads == 20 && writes == 20);
    assert(gate.check(pa,va,bytes,false,good) && reads == 60 && writes == 20);
    assert(gate.check(pa+4092,va+4092,7,true,good) && reads == 62 && writes == 22);
    assert(gate.check(pa+4092,va+4092,3,false,good) && reads == 64 && writes == 22);
    auto changed = [&](uintptr_t at, bool write) { return good(at,write) ^ (write ? 128 : 0); };
    assert(!gate.check(pa,va,bytes,true,changed) && !gate.live());
    std::printf("PASS 6 ownership cases, 8 interval checks, %u injected translation failures, "
                "readback remap, page boundaries and attribute change\n", faults);
}
