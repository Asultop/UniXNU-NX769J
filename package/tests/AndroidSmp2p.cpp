// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host memory only. Exercise the production endpoint with a synthetic peer.
#include "../battery/transport/tests/Smp2pEdge.h"

using namespace nx769j_power;
using Result = Smp2pEndpoint::Result;

extern "C" int smp2p_cycle(unsigned slot, uint32_t initial, uint8_t *item, unsigned *out) {
    if (slot >= Smp2p::MaxEntries || (initial & 1)) return 0;
    Smp2pEdge m;
    Smp2pEndpoint endpoint;
    // The board owner permits only a cold publication at slot zero. The
    // portable endpoint also supports appending after other named slots.
    if (slot) {
        m.addAp();
        m.ap[3] |= slot << 16;
        for (unsigned i = 0; i < slot; ++i) m.ap[5 + i * 5] = 'a' + i;
    }
    if (endpoint.prepare(1, m.smpOwner()) != Result::Ok || m.bells != 1) return 0;
    std::memcpy(item, m.ap, Smp2p::ItemBytes);
    m.addPeer();
    auto &value = m.ap[9 + 5 * slot];
    value = initial;
    for (unsigned i = 0; i < 4; ++i) {
        const unsigned before = m.bells;
        if (endpoint.setStop(1, i < 2) != Result::Ok) return 0;
        out[2 * i] = value;
        out[2 * i + 1] = m.bells - before;
    }
    return Smp2p::ItemBytes;
}
