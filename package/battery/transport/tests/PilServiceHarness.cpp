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
    if (mode == 17) {
        assert(!poll(15099) && service.phase == Online);
        assert(!poll(15100) && service.phase == Retired && !service.link.bound());
        return 0;
    }
    m.in[9] = Smp2p::Ready;
    assert(!poll(300));
    m.addRx();
    push({AP | glink::VersionAck, glink::Reuse, DSP | glink::Open, 19, 0, 0, 0, 0, 0, 0});
    std::memcpy(m.rx + 4, BatteryTransport::Channel, sizeof(BatteryTransport::Channel));
    push({AP | glink::OpenAck, 0});
    uint64_t now = mode == 11 ? 15099 : 400;
    if (mode == 13 || mode == 14 || mode == 19) {
        assert(!poll(now) && m.d[1] == 128);
        assert(m.tx[30] == (AP | glink::IntentRequest) && m.tx[31] == 28);
        push({DSP | glink::IntentAck, mode == 14 ? 0u : 1u});
        if (mode == 19) {
            assert(!poll(now + 15000) && service.phase == Online && !service.querying);
            assert(!poll(now + 15001) && service.phase == Retired);
            return 0;
        }
        if (mode == 13) {
            assert(!poll(now + 3999) && m.d[1] == 128);
            now += 4000;
        }
        assert(!poll(now) && m.d[1] == 136);
        assert(m.tx[32] == (AP | glink::IntentRequest) && m.tx[33] == 24);
    }
    push({DSP | glink::Intent, 1, mode == 18 ? 24u : 256u, 73});
    assert(!poll(now));
    if (mode != 13 && mode != 14 && mode != 18) {
        assert(m.d[1] == 168 && !service.querying && service.opened);
        assert(m.tx[30] == (AP | glink::Data) && m.tx[31] == 73 && m.tx[32] == 28 && !m.tx[33]);
        assert(m.tx[34] == 0x800a && m.tx[35] == 2 && m.tx[36] == 4);
        for (unsigned i = 37; i < 42; ++i) assert(!m.tx[i]);
        m.d[0] = m.d[1];
        push({DSP | glink::DoneReuse, 73});
        if (mode == 11 || mode == 12) {
            // Wrong owner, wrong type and change hints cannot end the wait.
            push({DSP | glink::Data, 1, 16, 0, 0x800b, 1, 4, 0,
                  DSP | glink::Data, 1, 16, 0, 0x800a, 3, 4, 0,
                  DSP | glink::Data, 1, 16, 0, 0x800a, 2, 7, 0x32});
            assert(!poll(now + 1999) && !service.querying && !service.changed);
            now += 2000;
        } else {
            push({DSP | glink::Data, 1, 16, 0, 0x800a, 1, 4, 0});
            now += 100;
        }
        assert(!poll(now));
    }
    assert(service.querying && service.cycleMs == now && !out.size);
    if (mode == 6) {
        assert(!poll(now + 15001) && service.phase == Retired && !service.link.bound());
        return 0;
    }
    if (mode == 16) {
        assert(!poll(now + 1999) && service.phase == Online);
        assert(!poll(now + 2000) && service.phase == Retired);
        assert(!poll(now + 2100) && !nx769j_pil_service_start(&proof));
        return 0;
    }
    if (mode == 12) {
        // A late notify reply cannot satisfy Capacity or arm a fresh GET.
        unsigned at = m.d[1];
        push({DSP | glink::Data, 1, 16, 0, 0x800a, 1, 4, 0});
        assert(!poll(now) && m.d[1] == at + 8 && !service.changed);
    }
    constexpr uint32_t values[] = {6734,    1,       1,       1,       4300000, 2750, 4500000, 3000000,
                                   4900000, 5000000, 80,      2,       4500000, 1,    3600,    0,
                                   9000000, 0,       9000000, 3000000, 2500000, 6,    6,       3100,
                                   8,       1,       0,       1,       1};
    for (unsigned cycle = 0; cycle < 2; ++cycle) {
        const bool complete = mode != 7 || cycle != 0;
        for (unsigned i = 0; i < Battmgr::Fields; ++i) {
            auto *g = m.tx + (m.d[1] - 40 - (mode == 12 && !cycle && !i ? 8 : 0)) / 4;
            assert(g[0] == (AP | glink::Data) && g[4] == 0x800a && (g[6] == 0x30 || g[6] == 0x32));
            m.d[0] = m.d[1];
            const unsigned error = !complete && i == Battmgr::Temperature;
            uint32_t value = values[i];
            if (mode == 15 && cycle && i == Battmgr::UsbOnline) value = 0;
            push({DSP | glink::DoneReuse, 73, DSP | glink::Data, 1, 24, 0, 0x800a, 1, g[6], g[8],
                  value, error});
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
        if (mode == 15 && cycle)
            assert(out.size == sizeof(out) && !out.external && out.status == 3 && !out.usb_voltage_uv);
        else if (complete)
            assert(out.size == sizeof(out) && out.current_ua == 4500000 && out.usb_current_ua == 0 &&
                   out.status == 1);
        else
            assert(!out.size && service.phase == Online && service.rejected == 1);
        out = {};
        unsigned at = m.d[1];
        const bool unplug = mode == 15 && !cycle;
        if (unplug) {
            push({DSP | glink::Data, 1, 16, 0, 0x800a, 2, 7, 0x32,
                  DSP | glink::Data, 1, 16, 0, 0x800a, 2, 7, 0x80});
            at += 16;
        }
        assert(!poll(now) && !poll(now + (unplug ? 999 : 1999)) && !out.size && m.d[1] == at);
        now += unplug ? 1000 : 2000;
        assert(!poll(now) && m.d[1] == at + 40 && !out.size);
    }
    m.in[9] = Smp2p::Fatal;
    assert(!poll(now + 100) && service.phase == Retired && !service.link.bound());
    assert(!poll(now + 200) && !nx769j_pil_service_start(&proof));
    assert(!preempt && !hwlock);
}
