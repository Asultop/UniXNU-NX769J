// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included by the single XNU modem worker. Keep the two PAS contexts
// separate from IPA, the firmware staging allocation and the remote DSM.
#pragma once
#include "Nx769jMpssPas.h"

namespace nx_mpss {
namespace {
alignas(64) volatile NX_MPSS_RECORD mpssRecord = {NX_MPSS_TAG, 0, 0, 0, 0};

class Target {
    const Owner &platform;
    Session session{};
    bool reserved = false;

    // As in the caihong PAS adapter, x6 carries a resumed SCM exchange.
    // Only the documented SiP PIL calls and INFO availability query are used.
    Reply scm(uint32_t fn, uint32_t types, uint32_t id, uint64_t arg, uint32_t length, unsigned expected) {
        uint64_t first = fn, cookie = 0;
        unsigned busy = 0;
        for (unsigned i = 0; i < 128; ++i) {
            if (!reserved || !owned()) return Reply::Unknown;
            register uint64_t x0 asm("x0") = first, x1 asm("x1") = types;
            register uint64_t x2 asm("x2") = id, x3 asm("x3") = arg, x4 asm("x4") = length;
            register uint64_t x5 asm("x5") = 0, x6 asm("x6") = cookie, x7 asm("x7") = 0;
            __asm__ volatile("smc #0" : "+r"(x0), "+r"(x1), "+r"(x2), "+r"(x3),
                             "+r"(x4), "+r"(x5), "+r"(x6), "+r"(x7)
                             :: "x8","x9","x10","x11","x12","x13","x14","x15","x16","x17","memory","cc");
            if (x0 == 1) { first = 1; cookie = x6; continue; }
            if (int64_t(x0) == -12 && busy++ < 3) {
                first = fn;
                cookie = 0;
                IOSleep(30);
                continue;
            }
            if (x0) return Reply::Unknown;
            return x1 == expected ? Reply::Accepted : Reply::Rejected;
        }
        return Reply::Unknown;
    }

    // Only full words and uncached, identity-checked device mappings.
    // Metadata occupies two dedicated 8 KiB slots below 4 GiB. No part of
    // the public filesystem or the private kernel image is handed to SCM.
    bool store(uint64_t address, const uint8_t *data, uint32_t count, uint32_t bytes) {
        if (!reserved || !owned() || !data || !count || count > bytes || ((address | count | bytes) & 3))
            return false;
        IODeviceMemory *mem = IODeviceMemory::withRange(address, bytes);
        IOMemoryMap *map = mem ? mem->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;
        OSSafeReleaseNULL(mem);
        bool ok = map && map->getPhysicalAddress() == address && map->getVirtualAddress() &&
                  !(map->getVirtualAddress() & 3) && map->getLength() >= bytes;
        if (ok) {
            auto *out = reinterpret_cast<volatile uint32_t *>(map->getVirtualAddress());
            for (uint32_t offset = 0; ok && offset < bytes;) {
                const uint32_t end = bytes - offset > 0x10000 ? offset + 0x10000 : bytes;
                if (!owned()) { ok = false; break; }
                for (; offset < end; offset += 4) {
                    uint32_t word = 0;
                    if (offset < count) __builtin_memcpy(&word, data + offset, 4);
                    out[offset / 4] = word;
                }
            }
            __asm__ volatile("dsb sy" ::: "memory");
        }
        OSSafeReleaseNULL(map);
        return ok && owned();
    }

public:
    explicit Target(const Owner &p) : platform(p) {}
    uint64_t generation() const { return platform.edge.generation; }
    unsigned family() const { return platform.family; }
    bool owned() const {
        const auto &io = platform.edge;
        return NxMpssUsable(&mpssRecord) && generation() == mpssRecord.Generation &&
               io.owns && io.owns(io.context, generation(), nullptr) == 1;
    }
    bool request(Request step, uint64_t low) {
        if (!owned() || !platform.request || low != mpssRecord.Metadata ||
            !platform.request(platform.edge.context, step, &nx769j_baseband_sm8650, low)) return false;
        if (step == Request::Reserve) reserved = true;
        return owned();
    }
    bool supported() {
        constexpr Command ops[] = {Command::Supported, Command::Init, Command::Setup,
                                   Command::Auth, Command::Shutdown};
        for (Command op : ops)
            if (scm(0x42000601, 1, 0x02000200 | unsigned(op), 0, 0, 1) != Reply::Accepted)
                return false;
        return call(Command::Supported, 38, 0, 0) == Reply::Accepted &&
               call(Command::Supported, 4, 0, 0) == Reply::Accepted;
    }
    Reply call(Command op, uint32_t id, uint64_t arg, uint32_t length) {
        if (id != 4 && id != 38) return Reply::Rejected;
        const bool dtb = id == 38;
        uint32_t types = 1;
        switch (op) {
        case Command::Init:
            if (length || arg != mpssRecord.Metadata + (dtb ? 0 : 8192)) return Reply::Rejected;
            types = 0x82; // QCOM_SCM_ARGS(2, VAL, RW)
            break;
        case Command::Setup:
            if (arg != (dtb ? 0x9b000000 : 0x8bc00000) ||
                length != (dtb ? 0x4000 : 0xe200000)) return Reply::Rejected;
            types = 3;
            break;
        case Command::Supported: case Command::Auth: case Command::Shutdown:
            if (arg || length) return Reply::Rejected;
            break;
        default: return Reply::Rejected;
        }
        return scm(0x42000200 | unsigned(op), types, id, arg, length, op == Command::Supported);
    }
    bool metadata(uint64_t pa, const uint8_t *data, unsigned bytes) {
        if (!((pa == mpssRecord.Metadata && bytes == 4620) ||
              (pa == mpssRecord.Metadata + 8192 && bytes == 8140))) return false;
        return store(pa, data, bytes, 8192);
    }
    bool copy(uint32_t pa, const uint8_t *data, unsigned bytes) {
        const uint64_t end = uint64_t(pa) + bytes;
        if (!((pa >= 0x8bc00000 && end <= 0x99e00000) ||
              (pa >= 0x9b000000 && end <= 0x9b004000))) return false;
        return store(pa, data, bytes, bytes);
    }
    bool prepare(const nx769j_mpss_workspace &work, const uint8_t *data, size_t bytes, bool submit) {
        auto *plan = static_cast<Plan *>(IOMallocData(sizeof(Plan)));
        if (!plan) return false;
        const bool ok = plan->prepare(work, bytes);
        printf("NX769J MPSS plan ok=%u dtb=%u modem=%u mask=0x%x metadata=%u gen=%llu\n",
               unsigned(ok), plan->dtb.count, plan->modem.count, mpssRecord.Mask,
               unsigned(NxMpssUsable(&mpssRecord)), mpssRecord.Generation);
        const bool started = ok && submit && session.launch(*this, mpssRecord, work, data, bytes, *plan);
        IOFreeData(plan, sizeof(Plan));
        return started;
    }
    bool stop() { return session.stop(*this); }
};
} // namespace
} // namespace nx_mpss
