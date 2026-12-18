// SPDX-License-Identifier: BSD-2-Clause-Patent
// Run one simulated boot per process. Replace only kernel IO, time and
// preemption. Exercise the entire production service and wire codecs.
#include "../PilService.cpp"
#include "../../../../firmware/charger/Nx769jChargerMailbox.h"
#include "Smp2pEdge.h"
#include <initializer_list>
#include <cstdlib>

static Smp2pEdge m;
static uint32_t hwlock;
static uint32_t sender[1024];
unsigned mode;
unsigned maps;
extern "C" vm_offset_t ml_io_map_with_prot(vm_offset_t addr, vm_size_t bytes, vm_prot_t prot) {
    assert(prot == 3);
    ++maps;
    if (addr == SmemBase && bytes == SmemSize) return uintptr_t(m.mem);
    if (addr == 0x1f43000 && bytes == 4096) return uintptr_t(&hwlock);
    if (addr == 0x406000 && bytes == 4096) return mode == 1 ? 0 : uintptr_t(sender);
    assert(false);
    return 0;
}
static void push(std::initializer_list<uint32_t> words) {
    for (uint32_t w : words) {
        m.rx[m.d[3] / 4] = w;
        m.d[3] = (m.d[3] + 4) % m.RxSize;
        assert(m.d[3] != m.d[2]);
    }
}
int main(int argc, char **argv) {
    assert(argc == 2);
    mode = std::atoi(argv[1]);
    constexpr unsigned AP = 1u << 16, DSP = 7u << 16;
    alignas(64) NX769J_CHARGER_MAILBOX box{NX_CHARGE_TAG, 0, 0, 0, {}};
    NX769J_CHARGER_PROOF launched{11, 7, NX769J_CHARGER_MAGIC, 'a', {}}, proof{};
    assert(NxChargerVacant(&box) && !NxChargerRead(&box, &proof));
    assert(NxChargerBegin(&box, 11) && !NxChargerRead(&box, &proof));
    if (mode == 8) {
        assert(NxCaptureColdEdge(m.mem, sizeof(m.mem), &launched.Baseline));
        m.in = m.ap;
        m.item(m.Ap, 443, 344, 4);
        m.part[3] = m.Free + 360;
        m.in[0] = 0x504d5324;
        m.in[1] = 0x101;
        m.in[2] = 2;
        m.in[3] = 0x10010;
        std::memcpy(m.in + 5, "slave-kernel", 13);
        m.in[9] = Smp2p::Ready;
        assert(NxEdgeSnapshot(m.mem, sizeof(m.mem), 0));
    }
    assert(!NxChargerPublish(&box, &launched, 0));
    assert(NxChargerPublish(&box, &launched, NX_CHARGE_EXCLUSIVE));
    assert(NxChargerRead(&box, &proof) && !NxChargerBegin(&box, 12));
    nx769j_battery_state out{};
    auto poll = [&](uint64_t now) {
        bool ok = nx769j_pil_service_sample(&out, sizeof(out), now);
        assert(!preempt);
        return ok;
    };
    assert(!poll(7));
    if (mode == 2) hwlock = 1;
    if (mode == 3) hwlock = 2;
    if (mode == 4) proof.Magic = 0;
    const bool start = nx769j_pil_service_start(&proof);
    assert(!preempt);
    assert(!nx769j_pil_service_start(&proof));
    if (mode >= 1 && mode <= 4) {
        assert(!start && !sender[3] && !m.d[1] && !poll(100));
        assert(maps == (mode == 4 ? 0u : 3u));
        if (mode == 2 || mode == 3) assert(hwlock == mode - 1);
        return 0;
    }
    assert(start && maps == 3 && !hwlock && sender[3] == (3u << 16) && m.d[1] == 8);
    assert(!nx769j_pil_service_sample(&out, sizeof(out) - 1, 101));
    if (mode == 5) {
        assert(!poll(99) && !poll(200));
        assert(service.phase == Retired && !service.link.bound());
        return 0;
    }
    if (mode != 8) m.addPeer();
    m.d[0] = 8;
    assert(!poll(200));
    m.in[9] = Smp2p::Ready;
    assert(!poll(300));
    m.addRx();
    push({AP | glink::VersionAck, glink::Reuse, DSP | glink::Open, 19, 0, 0, 0, 0, 0, 0});
    std::memcpy(m.rx + 4, BatteryTransport::Channel, sizeof(BatteryTransport::Channel));
    push({AP | glink::OpenAck, 0, DSP | glink::Intent, 1, 256, 73});
    assert(!poll(400) && m.d[1] == 160);
    if (mode == 6) {
        assert(!poll(15401) && service.phase == Retired && !service.link.bound());
        return 0;
    }
    uint64_t now = 400;
    constexpr uint32_t values[] = {6734,    1,       1,       1,       4300000, 2750, 4500000, 3000000,
                                   4900000, 5000000, 80,      2,       4500000, 1,    3600,    0,
                                   9000000, 0,       9000000, 3000000, 2500000, 6,    6,       3100,
                                   8,       1,       0,       1,       1};
    for (unsigned cycle = 0; cycle < 2; ++cycle) {
        const bool complete = mode != 7 || cycle != 0;
        for (unsigned i = 0; i < Battmgr::Fields; ++i) {
            auto *g = m.tx + (m.d[1] - 40) / 4;
            assert(g[0] == (AP | glink::Data) && g[4] == 0x800a && (g[6] == 0x30 || g[6] == 0x32));
            m.d[0] = m.d[1];
            const unsigned error = !complete && i == Battmgr::Temperature;
            push({DSP | glink::DoneReuse, 73, DSP | glink::Data, 1, 24, 0, 0x800a, 1, g[6], g[8],
                  values[i], error});
            if (mode == 9 || mode == 10) {
                now += mode == 9 ? 1500 : 1400;
                const bool last = i == Battmgr::Charge;
                assert(poll(now) == (last && mode == 9));
                if (!last) continue;
                if (mode == 10) {
                    // The first optional request already owns an intent.
                    // Do not publish until it expires.
                    assert(!poll(now + 1999));
                    now += 2000;
                    assert(poll(now));
                }
                assert(out.size == sizeof(out) && out.current_ua == 4500000 && out.status == 1);
                assert(service.phase == Online && service.pendingRefresh && !hwlock);
                assert(!poll(now + 2000) && service.phase == Online && !service.pendingRefresh);
                return 0;
            }
            now += 100;
            assert(poll(now) == (complete && i + 1 == Battmgr::Fields));
        }
        if (complete)
            assert(out.size == sizeof(out) && out.current_ua == 4500000 && out.usb_current_ua == 0 &&
                   out.status == 1);
        else
            assert(!out.size && service.phase == Online && service.rejected == 1);
        out = {};
        unsigned at = m.d[1];
        assert(!poll(now) && !poll(now + 1999) && !out.size && m.d[1] == at);
        now += 2000;
        assert(!poll(now) && m.d[1] == at + 40 && !out.size);
    }
    m.in[9] = Smp2p::Fatal;
    assert(!poll(now + 100) && service.phase == Retired && !service.link.bound());
    assert(!poll(now + 200) && !nx769j_pil_service_start(&proof));
    assert(!preempt && !hwlock);
}
