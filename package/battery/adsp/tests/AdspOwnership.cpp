// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <cassert>
#include <cstdio>
#include "../Nx769jAdspOwnership.h"
using namespace nx769j_power;

struct ProofState {
    uint64_t generation = 11;
    bool live = true, hlos = true, quiesced = true;
    bool revokeHlos = false, revokeQuiesce = false;
    unsigned calls = 0;
    static bool Live(void *p, uint64_t g) { auto &s=*static_cast<ProofState*>(p); ++s.calls; return s.live && g==s.generation; }
    static bool Hlos(void *p, uint64_t g) {
        auto &s=*static_cast<ProofState*>(p); ++s.calls;
        if (s.revokeHlos) s.live=false;
        return s.hlos && g==s.generation;
    }
    static bool Quiesced(void *p, uint64_t g) {
        auto &s=*static_cast<ProofState*>(p); ++s.calls;
        assert(s.live);
        if (s.revokeQuiesce) s.live=false;
        return s.quiesced && g==s.generation;
    }
    AdspOwnership::Proof proof() { return {this, Live, Hlos, Quiesced}; }
};

int main() {
    ProofState state;
    AdspOwnership own;
    assert(!own.arm(0, state.proof()));
    assert(!own.arm(11, {}));
    state.hlos = false; assert(!own.arm(11, state.proof())); state.hlos = true;
    state.quiesced = false; assert(!own.arm(11, state.proof())); state.quiesced = true;
    state.live = false; assert(!own.arm(11, state.proof())); state.live = true;
    state.revokeHlos = true; assert(!own.arm(11, state.proof()) && !own.armed()); state = {};
    state.revokeQuiesce = true; assert(!own.arm(11, state.proof()) && !own.armed()); state = {};
    assert(own.arm(11, state.proof()) && own.armed() && own.generation() == 11);
    assert(own.cold() && own.live());
    state.live = false; assert(!own.live() && !own.cold());
    state.live = true; state.hlos = false; assert(!own.cold() && own.live());
    state.hlos = true; assert(own.cold());
    state.revokeHlos = true; assert(!own.cold()); state = {};
    state.revokeQuiesce = true; assert(!own.cold()); state = {};
    assert(!own.arm(12, state.proof()));
    std::puts("PASS: ADSP ownership generation, proof revocation and no rebind");
    return 0;
}
