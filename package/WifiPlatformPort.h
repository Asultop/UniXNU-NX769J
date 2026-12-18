// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "WifiPlatform.h"
#include "WifiRadio.h"
#include "battery/adsp/CmdDb.h"

namespace nx_wifi::platform {
constexpr uint32_t gcc = Base, vote = 0x152000, ref = 0x1ff1100;
constexpr uint32_t wlan = 0xf110000, perst = 0xf15e000;
constexpr uint32_t bar = 0x60400000, barBytes = 0x200000, high = 1u << 31;
constexpr uint32_t translator = 0x17150040; // GITS_TRANSLATER, ITS base 0x17140000
constexpr uint32_t iccMaster = 0x138b, iccSlave = 0x1588;
static_assert(transport::its_device == 0x1401 && transport::sid == 0x1401);

// Resolve the active command DB independently of the firmware cache. These
// are RPMh addresses only. None of them establish a prior vote.
struct Commands {
    uint32_t vrm[8], bcm[5];

    bool resolve(const uint32_t *db, size_t bytes) {
        *this = {};
        if (!db || (uintptr_t(db) & 3) || bytes != nx_radio::CmdDbSize) return false;
        Commands result{};
        for (unsigned i = 0; i < 8; ++i) {
            nx769j_power::CmdDb copy{db, 0};
            nx769j_power::Resource rail{};
            if (!copy.find(nx_radio::supplies[i].key, 4, rail) ||
                !nx_radio::wcnVoltageAddress(rail.address)) return false;
            for (unsigned j = 0; j < i; ++j)
                if (result.vrm[j] == rail.address) return false;
            result.vrm[i] = rail.address;
        }
        uint32_t votes[6]{};
        if (!crm::detail::bandwidth(reinterpret_cast<const uint8_t *>(db), bytes, votes))
            return false;
        for (unsigned i = 0; i < 5; ++i) {
            char key[9]{};
            __builtin_memcpy(key, crm::detail::path[i].name, 8);
            nx769j_power::CmdDb copy{db, 0};
            nx769j_power::Resource resource{};
            if (!copy.find(key, 5, resource) || resource.address < 0x50000 ||
                resource.address > 0x5fffc) return false;
            result.bcm[i] = resource.address;
        }
        *this = result;
        return true;
    }
};

inline bool validVectors(const Vectors &v) {
    return v.device == transport::its_device && v.count == 32 && v.translatorPa == translator &&
           !(v.firstEvent & 31) && v.firstEvent <= 0xffe0 && v.irqBase > 0 &&
           v.irqBase <= INT32_MAX - 31;
}

// A private page absorbs all 32 endpoint writes in polling mode. Its data
// words are never interpreted as interrupts. IRQ 1000 is a local lx_rt
// dispatch key (as on caihong), unrelated to any GIC INTID.
struct Msi {
    Vectors vectors;
    uint64_t sink;

    bool valid(bool polling) const {
        if (!polling) return !sink && validVectors(vectors);
        return sink >= 0x80000000ull && sink < (1ull << 36) && !(sink & 4095) &&
               !vectors.device && !vectors.count && !vectors.translatorPa &&
               !vectors.firstEvent && !vectors.irqBase;
    }
    uint64_t page() const { return sink ? sink : (vectors.translatorPa & ~4095u); }
    void publish(transport::Resources &r, uint32_t iova) const {
        r.polling = sink != 0;
        r.doorbellIova = iova + (vectors.translatorPa & 4095);
        r.firstEvent = vectors.firstEvent;
        r.irqBase = sink ? 1000 : vectors.irqBase;
    }
};

// Keep the general PCIe state machine away from all shared vote registers,
// BT GPIOs, BAR, SMMU and reserved windows. Config and DBI need byte and
// halfword accesses. Only the trained endpoint's first function is mapped.
inline bool accessible(uint32_t pa, unsigned width, bool write) {
    if ((width != 1 && width != 2 && width != 4) || (pa & (width - 1))) return false;
    if (transport::contains(0x60100000, 4096, pa, width) ||
        transport::contains(0x60000000, 0xf1d, pa, width)) return true;
    if (width != 4) return false;
    if (transport::contains(0x1c00000, 0x3000, pa, 4) ||
        transport::contains(0x1c06000, 0x2000, pa, 4) ||
        transport::contains(0x60001000, 0x1000, pa, 4) ||
        pa == gcc + 0x70 || pa == perst + 4) return true;
    if (write) return false;
    if (pa == ref || pa == gcc || pa == gcc + 0x101c || pa == 0x60000f28 ||
        pa == wlan || pa == wlan + 4 || pa == perst || pa == perst + 0x1000 ||
        pa == perst + 0x2000) return true;
    for (unsigned offset : Offsets) if (pa == gcc + offset) return true;
    return false;
}

// Pineapple GCC, TCSR and pinctrl. Keep masked snapshots so rollback cannot
// overwrite unrelated votes acquired by another driver on the same words.
struct Port {
    struct Saved { uint32_t pa, mask, value; };
    Saved undo[20];
    unsigned count;
    unsigned bandwidthAt;
    bool powered;

    template<class IO>
    bool cold(IO &io) {
        Report clocks{};
        nx_radio::Pins pins{};
        auto gpio = [&](unsigned pin, unsigned off) {
            return io.read(nx_radio::PinsBase + pin * nx_radio::PinStride + off);
        };
        return io.owned() &&
               inspect([&](unsigned off) { return io.read(gcc + off); }, clocks) == Status::Stable &&
               (clocks.core & (high | 1)) == 1 && (clocks.phy & (high | 1)) == 1 &&
               (clocks.off & 0x3f) == 0x3f &&
               nx_radio::inspectPins(gpio, pins) == Status::Stable &&
               !pins.mux && !pins.oe && !(pins.input & 0x1f) && !(pins.latch & 0x13) &&
               !(io.read(gcc) & 1) && !(io.read(gcc + 0x101c) & 1) &&
               !(io.read(vote + 8) & 0x3f) && io.owned();
    }

    template<class IO>
    bool mapCold(IO &io, const char *&reason) {
        reason = "pcie-map";
        if (!io.map(vote, 4096) || !io.map(gcc, 8192) ||
            !io.map(wlan, 0x4000) || !io.map(perst, 0x3000)) return false;
        reason = "pcie-not-cold";
        return cold(io);
    }

    // External grant mode. The CRM owner authenticates the supplied image
    // now and again at the actual switch. No early CRM mapping is needed.
    template<class IO>
    bool admit(IO &io, const crm::Grant &grant, const uint32_t *db, const char *&reason) {
        reason = "pcie-credentials";
        if (!db || !io.owned() || !grant.owned(grant.context) ||
            !grant.authenticate(grant.context, grant.prior,
                                reinterpret_cast<const uint8_t *>(db), nx_radio::CmdDbSize) ||
            !grant.owned(grant.context)) return false;
        return mapCold(io, reason);
    }

    template<class IO>
    bool wait(IO &io, uint32_t pa, uint32_t mask, uint32_t bits) {
        for (unsigned i = 0; i < 2000 && io.owned(); ++i) {
            const uint32_t v = io.read(pa);
            if (v == UINT32_MAX) return false;
            if ((v & mask) == bits) return true;
            io.delay(10);
        }
        return false;
    }

    template<class IO>
    bool change(IO &io, uint32_t pa, uint32_t mask, uint32_t bits) {
        const uint32_t old = io.read(pa);
        if (old == UINT32_MAX || count == sizeof(undo) / sizeof(*undo)) return false;
        undo[count++] = {pa, mask, old & mask};
        return io.update(pa, mask, bits);
    }

    template<class IO>
    bool latch(IO &io, uint32_t cfg) {
        // UPDATE clears itself. Do not use the persistent vote readback helper.
        const uint32_t cmd = io.read(cfg - 4);
        return !(cmd & 1) && io.write(cfg - 4, cmd | 1) && wait(io, cfg - 4, 1, 0);
    }

    template<class IO>
    bool enable(IO &io, const char *&reason) {
        reason = "gpio-reset";
        if (!change(io, perst + 4, 2, 0) || !change(io, perst, 0x3ff, 0x201) ||
            !change(io, perst + 0x1000, 0x3ff, 7) || !change(io, perst + 0x2000, 0x3ff, 3) ||
            !change(io, wlan + 4, 2, 0) || !change(io, wlan, 0x3ff, 0x3c3)) return false;
        io.delay(60000);
        if ((io.read(wlan + 0x1004) & 3) || !io.update(wlan + 4, 2, 2)) return false;
        io.delay(80000);
        if ((io.read(wlan + 0x1004) & 3) || (io.read(wlan + 4) & 2) != 2) return false;

        reason = "pcie-gdsc";
        if (!change(io, vote + 0x14c, 9, 0) || !change(io, gcc + 4, 1, 0) ||
            !change(io, gcc + 0x1000, 1, 0) || !wait(io, gcc + 4, high | 1, high) ||
            !wait(io, gcc + 0x1000, high | 1, high)) return false;
        reason = "pcie-bw";
        bandwidthAt = count;
        if (!io.takeBandwidth()) return false;
        reason = "pcie-clocks";
        // XO, GPLL0-even / 3, PIPE on XO. Preserve other GCC clients.
        constexpr uint32_t vote0 = (1u << 12) | (1u << 19) | (1u << 22);
        if ((io.read(gcc + 0x74) & 1) || (io.read(gcc + 0x58) & 1) ||
            !change(io, gcc + 0x78, 0x371f, 1) || !latch(io, gcc + 0x78) ||
            !change(io, gcc + 0x5c, 0x71f, 0x605) || !latch(io, gcc + 0x5c) ||
            !change(io, gcc + 0x70, 3, 2) || !change(io, vote + 8, 0x7f, 0x7f) ||
            !change(io, vote, vote0, vote0) || !change(io, ref, 1, 1)) return false;
        constexpr uint32_t branches[] = {0x110058, 0x110064, 0x110074, gcc + 0x20, gcc + 0x2c,
                                         gcc + 0x38, gcc + 0x3c, gcc + 0x1c, gcc + 0x54};
        for (uint32_t branch : branches) if (!wait(io, branch, high, 0)) return false;
        reason = "pcie-d0";
        if (!io.enterD0()) return false;
        reason = "pcie-reset";
        constexpr uint32_t resets[] = {gcc, gcc + 0x101c};
        for (uint32_t reset : resets) {
            if (!change(io, reset, 1, 1)) return false;
            io.delay(1000);
            if (!io.update(reset, 1, 0)) return false;
            io.delay(1000);
        }
        powered = true;
        return true;
    }

    template<class IO>
    bool quiesce(IO &io) {
        if (!count) return true;
        if (!io.update(perst + 4, 2, 0)) return false;
        io.delay(1000);
        if (count >= 5 && !io.update(wlan + 4, 2, 0)) return false;
        if (!powered) return true;
        if (!io.update(gcc + 0x70, 3, 2) || !io.update(gcc, 1, 1) ||
            !io.update(gcc + 0x101c, 1, 1)) return false;
        io.delay(1000);
        return true;
    }

    template<class IO>
    bool restore(IO &io) {
        while (count) {
            // Undo clock changes first. Drop the CRM votes before removing
            // the GDSCs, including a partially successful bandwidth claim.
            if (count == bandwidthAt) {
                if (!io.dropBandwidth()) return false;
                bandwidthAt = 0;
            }
            const auto &s = undo[count - 1];
            if (!io.update(s.pa, s.mask, s.value)) return false;
            if ((s.pa == gcc + 0x78 || s.pa == gcc + 0x5c) && !latch(io, s.pa)) return false;
            --count;
        }
        return true;
    }
};
} // namespace nx_wifi::platform
