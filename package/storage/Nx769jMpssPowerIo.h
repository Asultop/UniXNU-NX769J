// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included by the board worker. All mappings below use the NX769J FDT.
#pragma once
#include "Nx769jMpssPower.h"
#include "../battery/adsp/Drv2.h"

namespace nx_mpss {
namespace {
class ModemIo {
    using A = nx769j_power::Aoss;
    using Link = nx769j_power::AopLink;
    using Load = nx769j_power::AdspLoadState;
    using Drv = nx769j_power::Drv2;
    struct Window {
        IOMemoryMap *mapping = nullptr;
        volatile uint32_t *words = nullptr;
        bool map(uint32_t base, unsigned size, bool ro = false) {
            if (mapping) return false;
            auto *m = IODeviceMemory::withRange(base, size);
            if (!m) return false;
            mapping = m->map(kIOMapAnywhere | kIOMapInhibitCache | (ro ? kIOMapReadOnly : 0));
            OSSafeReleaseNULL(m);
            if (!mapping || mapping->getPhysicalAddress() != base || mapping->getLength() != size ||
                !mapping->getVirtualAddress() || (mapping->getVirtualAddress() & 3)) return false;
            words = reinterpret_cast<volatile uint32_t *>(mapping->getVirtualAddress());
            return true;
        }
        void close() {
            words = nullptr;
            if (mapping) OSSafeReleaseNULL(mapping);
        }
    };
    Window rsc{}, aoss{}, ipcc{};
    DsmGrant grant{};
    bool lost = false;
    static void order() {
#if defined(__aarch64__) || defined(__arm64__)
        __asm__ volatile("dsb sy" ::: "memory");
#else
        __atomic_thread_fence(__ATOMIC_SEQ_CST);
#endif
    }
    bool live() {
        if (!lost && (!grant.owns || !grant.owns(grant.context, grant.generation))) lost = true;
        return !lost;
    }
    struct Active {
        ModemIo &io;
        bool owned() {
            return io.live() && nx769j_power::appsDrv2.owned(Drv::Modem);
        }
        uint32_t read(unsigned offset) {
            if (!owned() || offset >= nx769j_power::AppsRsc::Size || (offset & 3)) return ~0u;
            uint32_t v = io.rsc.words[offset / 4];
            order();
            return v;
        }
        void write(unsigned offset, uint32_t value) {
            if (!owned() || offset >= nx769j_power::AppsRsc::Size || (offset & 3)) {
                io.lost = true;
                return;
            }
            order();
            io.rsc.words[offset / 4] = value;
            order();
        }
        void delay(unsigned us) { IODelay(us); }
    };
public:
    // A matching command database describes the ten resources, not the
    // current AP votes. This is the only mapping in the unowned survey.
    static bool catalog() {
        Window db{};
        bool ok = db.map(nx769j_power::CmdDbBase, nx769j_power::CmdDbSize, true) &&
                  ModemResources::identify(db.words);
        order();
        ok = ok && ModemResources::identify(db.words);
        db.close();
        return ok;
    }
    bool bind(const DsmGrant &g) {
        grant = g;
        return live() && catalog() && live() &&
               rsc.map(nx769j_power::AppsRsc::Base, nx769j_power::AppsRsc::Size) && live() &&
               aoss.map(A::Base, 4096) && live() && ipcc.map(Link::Ipcc, 4096) && open();
    }
    TcsResult submit(const TcsWord *words, unsigned count) {
        auto &reservation = nx769j_power::appsDrv2;
        if (!live() || !rsc.words) return TcsResult::Unknown;
        if (!reservation.acquire(Drv::Modem)) return TcsResult::Busy;
        Active port{*this};
        const auto result = issueTcs(port, words, count);
        if (result == TcsResult::Unknown || !port.owned() || !reservation.release(Drv::Modem))
            return TcsResult::Unknown;
        return result;
    }
    uint32_t read(unsigned off) {
        if (!live() || !aoss.words || (off & 3) || off >= A::Size) return ~0u;
        uint32_t v = aoss.words[off / 4];
        order();
        return v;
    }
    bool open() {
        A d{};
        return d.inspect([&](unsigned off) { return read(off); }) == A::Open && Link::idle(d) && live();
    }
    Load::Endpoint mailbox() {
        if (!live()) return {};
        return {this,aoss.words,ipcc.words,grant.generation};
    }
    void writeBox(unsigned offset, uint32_t value) {
        if (!live() || !aoss.words || offset < Link::Local || (offset & 3) ||
            offset > Link::Local + 64 || (offset == Link::Local && value != 64)) {
            lost = true;
            return;
        }
        order();
        aoss.words[offset / 4] = value;
        order();
    }
    Load::Receipt messageKick(Load::Receipt request) {
        if (!live() || !ipcc.words || request.generation != grant.generation ||
            (request.action != Load::Action::ModemOn && request.action != Load::Action::ModemOff)) {
            lost = true;
            return {};
        }
        order();
        ipcc.words[Link::Send / 4] = Link::AopQmp;
        order();
        return live() ? request : Load::Receipt{};
    }
    bool wait(unsigned poll) {
        if (poll <= 16) IODelay(10);
        else IOSleep(1);
        return live();
    }
    void close() {
        ipcc.close();
        aoss.close();
        rsc.close();
    }
};
} // namespace
} // namespace nx_mpss
