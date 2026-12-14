// SPDX-License-Identifier: BSD-2-Clause-Patent
// Exercise production headers against Houji's portable peer in ordinary RAM.
#include "../Transport.h"
#include "MappedEdge.h"
#include "QcomGlink.h"
#include "QcomSmp2p.h"
#include <cassert>
#include <cstring>

using namespace nx769j_power;
using Step = BatteryTransport::Step;

struct Adsp {
    static constexpr unsigned Size = 256;
    uint32_t txTail = 0, txHead = 0, rxTail = 0, rxHead = 0;
    uint8_t tx[Size] = {}, rx[Size] = {}, storage[4 * 256] = {};
    QcomGlink link{};
    QcomGlinkChannel *channel;
    uint8_t answer[24] = {};
    bool connected = false, pending = false;
    unsigned gets = 0;

    static void state(void *ctx, QcomGlinkChannel *, int up) {
        static_cast<Adsp *>(ctx)->connected = up != 0;
    }
    static void receive(void *ctx, QcomGlinkChannel *, const uint8_t *p, uint32_t size) {
        auto &a = *static_cast<Adsp *>(ctx);
        assert(!a.pending && size == 24);
        const uint8_t ids[] = {4, 2, 0, 0, 7, 12, 9, 14, 17, 16, 15};
        const uint8_t i = a.gets++ % 11;
        const uint8_t op = i == 3 ? 0x32 : 0x30;
        const uint8_t get[24] = {10, 128, 0, 0, 1, 0, 0, 0, op, 0, 0, 0, 0, 0, 0, 0, ids[i]};
        assert(!std::memcmp(get, p, 24));
        std::memcpy(a.answer, get, 24);
        a.answer[12] = ids[i];
        a.answer[16] = i == 0 ? 75 : 1;
        a.pending = true;
    }
    explicit Adsp(MappedEdge *m = nullptr) {
        if (m) {
            // Reverse the AP directions. Only the peer advances d[0] and d[3].
            qcom_glink_init(&link, {m->d + 3, m->d + 2, reinterpret_cast<uint8_t *>(m->rx), m->RxSize},
                            {m->d + 1, m->d, reinterpret_cast<uint8_t *>(m->tx), m->TxSize}, nullptr, nullptr);
        } else {
            qcom_glink_init(&link, {&rxHead, &rxTail, rx, Size}, {&txHead, &txTail, tx, Size}, nullptr, nullptr);
        }
        const QcomGlinkClient client{state, receive};
        channel = qcom_glink_channel(&link, "PMIC_RTR_ADSP_APPS", 256, 4, storage, &client, this, 1);
        assert(channel);
    }
    void pump() {
        assert(qcom_glink_poll(&link) >= 0);
        if (pending) {
            assert(connected && qcom_glink_send(&link, channel, answer, sizeof(answer)) == QcomGlinkOk);
            pending = false;
        }
    }
    void accept(const BatteryTransport::Output &out) {
        assert((out.bytes <= GlinkCursors{txTail, txHead, rxTail, rxHead}.txRoom(Size)));
        for (unsigned i = 0; i < out.bytes; ++i) tx[(txHead + i) % Size] = out.tx[i];
        txHead = (txHead + out.bytes) % Size;
        rxTail = (rxTail + out.consumed) % Size;
    }
};

static void mappedPeer() {
    MappedEdge m;
    Adsp adsp(&m);
    GlinkAdapter a;
    QcomSmp2p peer{};
    qcom_smp2p_init_out(&peer, m.in, 2, 0);
    assert(qcom_smp2p_add_entry(&peer, "slave-kernel") == 0);
    assert(a.bind(7, m.owner()) && !a.up() && !m.kicks);
    assert(qcom_smp2p_update(&peer, 0, 2, 2));
    unsigned cycles = 0;
    Battmgr::Result event{};
    for (unsigned ms = 1; ms <= 512 && cycles < 8; ++ms) {
        const BatteryTransport::Stamp time{7, ms};
        for (unsigned step = 0; step < 16; ++step) {
            const auto rc = a.service(time, event);
            if (rc == Step::Idle || rc == Step::Blocked) break;
            assert(rc == Step::Progress);
            if (event == Battmgr::Result::Done) {
                const auto *s = a.fresh(time);
                assert(a.up() && s && s->valid == 2047 && s->value[0] == 75);
                assert(!a.refresh(6));
                if (++cycles < 8) assert(a.refresh(7));
            }
        }
        adsp.pump();
    }
    assert(cycles == 8 && adsp.gets == 88 && adsp.link.rx_data == 88 && m.kicks >= 88);
    assert(qcom_smp2p_update(&peer, 0, 1, 1));
    assert(!a.fresh({7, 600}) && !a.up() && !a.bound());
    assert(a.service({7, 601}, event) == Step::Stale);
}

int main() {
    mappedPeer();
    BatteryTransport t;
    uint32_t words[QCOM_SMP2P_ITEM_BYTES / 4];
    QcomSmp2p peer{};
    qcom_smp2p_init_out(&peer, words, 2, 0);
    assert(qcom_smp2p_add_entry(&peer, "sleepstate_see") == 0);
    assert(qcom_smp2p_add_entry(&peer, "slave-kernel") == 1);
    const auto *snapshot = reinterpret_cast<const uint8_t *>(words);
    assert(!t.smp2p(snapshot, sizeof(words)).ready);
    assert(qcom_smp2p_update(&peer, 1, 2, 2));
    assert(t.smp2p(snapshot, sizeof(words)).ready);
    assert(t.start(1, 31));
    Adsp adsp;
    BatteryTransport::Output out{};
    unsigned cycles = 0;
    for (unsigned ms = 1; ms <= 512 && cycles < 8; ++ms) {
        const BatteryTransport::Stamp time{1, ms};
        for (unsigned step = 0; step < 16; ++step) {
            const GlinkCursors c{adsp.txTail, adsp.txHead, adsp.rxTail, adsp.rxHead};
            const auto room = c.txRoom(adsp.Size);
            Step rc = c.rxBytes(adsp.Size) ?
                t.receive(time, {adsp.rx, adsp.Size, adsp.rxTail, adsp.rxHead}, room, out) :
                t.poll(time, room, out);
            if (rc == Step::Idle || rc == Step::Blocked) break;
            assert(rc == Step::Progress);
            adsp.accept(out);
            if (out.event == Battmgr::Result::Done) {
                const auto *s = t.fresh(time);
                assert(s && s->valid == 2047 && s->value[0] == 75);
                if (++cycles < 8) assert(t.refresh(1));
            }
        }
        adsp.pump();
    }
    assert(cycles == 8 && adsp.gets == 88 && adsp.link.rx_data == 88);
    assert(qcom_smp2p_update(&peer, 1, 1, 1));
    assert(!t.smp2p(snapshot, sizeof(words)).ready && !t.up() && !t.fresh({1, 600}));
}
