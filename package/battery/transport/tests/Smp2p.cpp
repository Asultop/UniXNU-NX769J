// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../Smp2p.h"
#include <cassert>
#include <initializer_list>
#include <cstring>

using nx769j_power::Smp2p;

int main() {
    Smp2p link;
    uint8_t bytes[341] = {};
    uint8_t *p = bytes + 1;
    const uint8_t header[20] = {'$', 'S', 'M', 'P', 1, 3, 0, 0, 2, 0, 0, 0, 16, 0, 16};
    std::memcpy(p, header, 20);
    std::memcpy(p + 320, "slave-kernel", 13);
    const auto see = [&]() { return link.observe(p, 340); };
    assert(!link.observe(nullptr, 340).valid);
    for (unsigned n = 0; n < 340; ++n) assert(!link.observe(p, n).valid);
    for (unsigned i : {0u, 4u, 8u, 10u, 12u, 14u}) {
        p[i] ^= 1;
        assert(!see().valid);
        p[i] ^= 1;
    }
    p[12] = p[14] = 0;
    assert(!see().valid);
    p[12] = 16;
    assert(see().valid && !see().hasSlave);
    p[14] = 16;
    std::memcpy(p + 20, "slave-kernel", 13);
    assert(!see().valid); // Duplicate in the last slot.
    p[32] = 'x'; // A longer name cannot match.
    p[336] = 2;
    auto e = see();
    assert(e.valid && e.hasSlave && e.value == 2 && !e.ready && !e.changed && e.features == 1);
    assert(!see().ready && !link.ready());
    p[336] = 0;
    assert(see().changed == 2);
    p[336] = 6;
    e = see();
    assert(e.changed == 6 && e.ready && link.ready() && !e.restart);
    assert(see().ready && !see().changed);
    p[16] = 1;
    e = see();
    assert(e.restart && !e.ready && !e.changed && e.ackFlags == 2);
    assert(!see().restart && !link.ready());
    p[16] = 0;
    e = see();
    assert(e.restart && !e.ackFlags);
    p[5] = 0;
    assert(see().restart);
    p[16] = 1;
    assert(!see().restart && !see().ackFlags);
    p[336] = 0;
    assert(!see().ready);
    p[336] = 2;
    assert(see().ready);
    p[336] = 3;
    assert(!see().ready && !link.ready());
    p[336] = 2;
    assert(!see().ready);
    p[336] = 0;
    assert(!see().ready);
    p[336] = 2;
    assert(see().ready);
    p[14] = 15;
    assert(!see().hasSlave && !link.ready());
    p[14] = 16;
    assert(!see().ready);
    p[336] = 0;
    assert(!see().ready);
    p[336] = 2;
    assert(see().ready);
    assert(!link.observe(nullptr, 0).valid && !link.ready() && !see().ready);
    p[336] = 0;
    assert(!see().ready);
    std::memcpy(p + 20, p + 320, 20);
    p[320] = 0;
    p[36] = 2;
    assert(!see().ready); // Moving the entry breaks continuity.
    p[36] = 0;
    assert(!see().ready);
    p[36] = 2;
    assert(see().ready);
    p[36] |= Smp2p::StopAck;
    assert(!see().ready && !link.ready());
}
