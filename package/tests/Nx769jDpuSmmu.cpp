// SPDX-License-Identifier: BSD-2-Clause-Patent
// Link the production driver against a register model and a minimal IOKit.
#include "../display/Nx769jDpuSmmu.h"
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOLib.h>

#include <array>
#include <cassert>
#include <cstdio>
#include <cstring>

using namespace nx769j_dpu_smmu;
extern "C" {
extern volatile uint32_t nx769j_display_dpu_state;
uint32_t nx769j_display_dpu_map(unsigned, const uint64_t *, unsigned);
void nx769j_display_dpu_start();
}

namespace {
constexpr uint32_t cb = (128 + 2) * 4096;
constexpr uint64_t tablePa = 0x212345000ull;
constexpr uint32_t oldSctlr = 0x20;
constexpr uint32_t enabled = 0x1027;
constexpr uint64_t pages[] = {0x10002000ull, 0x10003000ull, 0x200000000ull};
std::array<uint32_t, kSmmuBytes / 4> regs{};
std::array<uint64_t, kTableBytes / 8> tables{};
const char *scenario;
bool test(const char *name) { return std::strcmp(scenario, name) == 0; }
bool allocated, mapped, locked, shared, lockAllocated;
unsigned elapsed, lockCalls;
uint32_t &word(uint32_t offset)
{
    assert(offset % 4 == 0 && offset < kSmmuBytes);
    return regs[offset / 4];
}

void seed()
{
    regs.fill(0);
    word(0) = 0x240406;
    word(0x20) = 0x4c017e6b;
    word(0x24) = 0x60000047;
    word(0x28) = 0x5111;
    word(0x804) = 0x80001c00;
    word(0xc04) = 2;
    word(0x1008) = 0x1f300;
    word(0x1808) = 1;
    word(cb) = oldSctlr;
    word(cb + 0x10) = 1;
    word(cb + 0x30) = 0x20;
    word(cb + 0x20) = 0xabc000;
    word(cb + 0x24) = 0x30005;
    word(cb + 0x38) = 0x44;
    // An unrelated stream uses ASIDs 1 and 2. No writes may touch it.
    word(0x800) = 0x80000060;
    word(0xc00) = 1;
    word(cb - 4096 + 0x24) = 1u << 16;
    word(cb - 4096 + 0x2c) = 2u << 16;
}

bool inspectModel(Probe &probe)
{
    auto read = [](uint64_t address) {
        assert(address >= kSmmuBase && address < kSmmuBase + kSmmuBytes);
        return word(uint32_t(address - kSmmuBase));
    };
    return inspect(read, probe);
}

// Independent 32-bit input, 4 KiB granule walk. No assumptions about which
// page holds a given level. Missing descriptors must be entirely zero.
uint64_t walk(uint32_t va)
{
    uint64_t base = tablePa;
    for (unsigned shift : {30u, 21u, 12u}) {
        assert(base >= tablePa && base < tablePa + kTableBytes);
        const uint64_t entry = tables[(base - tablePa) / 8 + ((va >> shift) & 511)];
        if (!entry) return 0;
        assert((entry & 3u) == 3);
        if (shift == 12) return entry;
        assert((entry & 0xfffu) == 3);
        const uint64_t next = entry & ~0xfffull;
        assert(next != base && next != tablePa);
        base = next;
    }
    assert(false);
    return 0;
}

void planner()
{
    Probe probe{};
    seed();
    assert(inspectModel(probe));
    assert(probe.groups == 107 && probe.valid == 2 && probe.banks == 71 && probe.pages == 128);
    assert(probe.slot == 1 && probe.bank == 2 && probe.asid == 3 && probe.inputBits == 36);
    auto refuse = [&](uint32_t offset, uint32_t value) {
        seed();
        word(offset) = value;
        assert(!inspectModel(probe));
    };
    refuse(0, 1);
    refuse(0, 8);
    refuse(0x20, 0x08000002);
    refuse(0x20, 0x48000081);
    refuse(0x24, 0x70000047);
    refuse(0x28, 0x111);
    refuse(0x28, 0x5118);
    refuse(0x804, 0);
    refuse(0x800, 0x80001c00);
    refuse(0x808, 0x80011c01);
    refuse(0xc00, 2);
    refuse(0xc04, 2 | (1u << 16));
    refuse(0xc04, 71);
    refuse(0x1008, 0);
    refuse(0x1808, 0);
    refuse(cb, 1);
    refuse(cb + 0x58, 2);
    refuse(cb + 0x7f4, 1);
    seed();
    word(0x808) = 0x80000040;
    word(0xc08) = 2;
    assert(!inspectModel(probe));
    word(0xc08) |= 1u << 16; // BYPASS ignores CBNDX.
    assert(inspectModel(probe));

    assert(minimumAddressBits(0x555) == 48 && minimumAddressBits(0) == 32);
    assert(!minimumAddressBits(0x006) && !minimumAddressBits(0x888));
    constexpr uint64_t attrs = 0xf40;
    assert(!buildTables(nullptr, kTableBytes, tablePa, attrs, 36));
    assert(!buildTables(tables.data(), kTableBytes - 1, tablePa, attrs, 36));
    assert(!buildTables(tables.data(), kTableBytes, tablePa + 1, attrs, 36));
    assert(!buildTables(tables.data(), kTableBytes, (1ull << 36) - 4096, attrs, 36));
    assert(buildTables(tables.data(), kTableBytes, tablePa, attrs, 36));
    // Exhaustively check all 1,048,576 possible input pages before any slot is filled.
    for (uint64_t va = 0; va < (1ull << 32); va += 4096)
        assert(walk(uint32_t(va)) == (va >= kSplash && va < kSplashEnd ? va | attrs | 3 : 0));
    assert(slotTable(tables.data(), kSlots) == nullptr);
    assert(slotTable(nullptr, 0) == nullptr);
    constexpr uint32_t n = kSlotBytes / 4096;
    std::array<uint64_t, n> full{};
    for (unsigned i = 0; i < n; ++i) full[i] = (1ull << 36) - (i + 1) * 4096ull;
    for (unsigned slot = 0; slot < kSlots; ++slot) {
        assert(fillSlot(tables.data(), slot, full.data(), n, attrs, 36));
        for (unsigned i = 0; i < n; ++i)
            assert(walk(kWindow + slot * kSlotBytes + i * 4096) == (full[i] | attrs | 3));
    }
    const uint64_t unaligned[] = {0x10002000ull, 0x10003001ull};
    assert(!fillSlot(tables.data(), 0, unaligned, 2, attrs));
    assert(!fillSlot(tables.data(), 0, pages, 3, attrs, 32));
    assert(!fillSlot(tables.data(), 0, pages, 3, attrs, 49));
    assert(!fillSlot(tables.data(), kSlots, pages, 3, attrs));
    assert(!fillSlot(tables.data(), 0, pages, n + 1, attrs));
    assert(walk(kWindow) == (full[0] | attrs | 3));
    assert(fillSlot(tables.data(), 0, nullptr, 0, attrs));
    assert(!walk(kWindow) && !walk(kWindow + kSlotBytes - 4096));
    assert(walk(kWindow + kSlotBytes) == (full[0] | attrs | 3));
    std::puts("PASS NX769J display stream inspection, 4 GiB walk and all 65536 slot leaves");
}
} // namespace

void *kernel_task;
bool PE_parse_boot_argn(const char *key, void *out, unsigned size)
{
    assert(size == 4);
    if (!test("disabled") || std::strcmp(key, "dpu-scanout")) return false;
    *static_cast<unsigned *>(out) = 0;
    return true;
}

extern "C" bool sm8650_apps_smmu_lock()
{
    assert(!shared);
    return shared = !test("refused-lock");
}
extern "C" void sm8650_apps_smmu_unlock() { assert(shared); shared = false; }
IOLock *IOLockAlloc()
{
    static IOLock lock;
    assert(!lockAllocated);
    lockAllocated = true;
    return &lock;
}
void IOLockFree(IOLock *) { assert(lockAllocated && !locked); lockAllocated = false; }
void IOLockLock(IOLock *) { assert(lockAllocated && !locked); locked = true; ++lockCalls; }
void IOLockUnlock(IOLock *) { assert(locked); locked = false; }
void IODelay(unsigned us)
{
    assert(word(cb) == enabled && shared);
    elapsed += us;
    if (elapsed == 50000 && (test("fault") || test("rollback"))) word(cb + 0x58) = 0x40000002;
}
IOBufferMemoryDescriptor *IOBufferMemoryDescriptor::inTaskWithOptions(void *, unsigned, size_t bytes, size_t align)
{
    static IOBufferMemoryDescriptor desc;
    assert(bytes == kTableBytes && align == 4096 && !allocated);
    allocated = true;
    return &desc;
}
void *IOBufferMemoryDescriptor::getBytesNoCopy() { return tables.data(); }
uint64_t IOBufferMemoryDescriptor::getPhysicalSegment(size_t, size_t *length, unsigned)
{
    *length = test("short-table") ? kTableBytes - 4096 : kTableBytes;
    return tablePa;
}
void IOBufferMemoryDescriptor::release() { assert(allocated && !(word(cb) & 1)); allocated = false; }
IODeviceMemory *IODeviceMemory::withRange(uint64_t base, uint64_t bytes)
{
    static IODeviceMemory region;
    assert(base == kSmmuBase && bytes == kSmmuBytes);
    return &region;
}
IOMemoryMap *IODeviceMemory::map(uint32_t)
{
    static IOMemoryMap mapping;
    assert(!mapped);
    mapped = true;
    return &mapping;
}
void IODeviceMemory::release() {}
void IOMemoryMap::release() { assert(mapped); mapped = false; }
uint64_t IOMemoryMap::getLength() { return test("short-map") ? 2 : kSmmuBytes; }
uintptr_t IOMemoryMap::getVirtualAddress()
{
    assert(mapped);
    // Model dropped writes, a stuck sync, and the write-one-to-clear FSR.
    if (test("readback") && word(cb + 0x24) == 0x30002) word(cb + 0x24) = 0;
    if (test("enable") && word(cb) == enabled) word(cb) = oldSctlr;
    if (test("rollback") && elapsed == 50000 && word(cb) == oldSctlr) word(cb) = enabled;
    if (test("sync-timeout") && word(cb + 0x610)) word(cb + 0x7f4) = 1;
    if (test("fault") && word(cb) == oldSctlr && word(cb + 0x58)) {
        static unsigned accesses;
        if (++accesses == 9) word(cb + 0x58) = 0;
    }
    return reinterpret_cast<uintptr_t>(regs.data());
}

int main(int argc, char **argv)
{
    assert(argc == 2);
    scenario = argv[1];
    if (test("planner")) { planner(); return 0; }
    seed();
    if (test("shared")) word(0xc00) = 2;
    auto before = regs;
    assert(!nx769j_display_dpu_map(0, pages, 3));
    nx769j_display_dpu_start();
    nx769j_display_dpu_start();
    assert(!shared && !locked);
    if (test("disabled") || test("short-map") || test("short-table") || test("shared") || test("refused-lock")) {
        assert(before == regs && !mapped && !allocated && !lockAllocated);
    } else if (test("readback") || test("enable") || test("fault") || test("rollback") || test("sync-timeout")) {
        const bool retained = test("rollback") || test("sync-timeout");
        assert(mapped == retained && allocated == retained && lockAllocated == retained);
        if (test("fault")) assert(elapsed == 50000 && word(cb + 8) == 1);
        if (test("rollback")) {
            assert(word(cb) == enabled && word(cb + 0x20) == uint32_t(tablePa));
        } else {
            for (unsigned off : {0u, 0x10u, 0x20u, 0x24u, 0x30u, 0x38u, 0x58u})
                assert(word(cb + off) == before[(cb + off) / 4]);
        }
    } else {
        assert(nx769j_display_dpu_state == 0x80000002u);
        assert(mapped && allocated && lockAllocated && elapsed == 50000);
        assert(word(cb) == enabled && word(cb + 0x20) == uint32_t(tablePa));
        assert(word(cb + 0x24) == 0x30002 && word(cb + 0x10) == 0x38001 && word(cb + 0x610) == 3);
        assert(walk(kSplash) == (kSplash | 0xf43u));
        assert(!nx769j_display_dpu_map(kSlots, pages, 3));
        assert(!nx769j_display_dpu_map(0, pages, 0));
        assert(!nx769j_display_dpu_map(0, nullptr, 0));
        assert(!nx769j_display_dpu_map(0, nullptr, 3));
        assert(nx769j_display_dpu_map(1, pages, 3) == kWindow + kSlotBytes);
        assert(walk(kWindow + kSlotBytes + 8192) == 0x200000f43ull);
        assert(!nx769j_display_dpu_map(1, pages + 1, 1));
        assert(walk(kWindow + kSlotBytes) == 0x10002f43u);
        if (test("context-lost")) word(cb + 0x24) = 1;
        if (test("map-timeout") || test("unmap-timeout")) word(cb + 0x7f4) = 1;
        if (test("install")) {
            assert(nx769j_display_dpu_map(1, nullptr, 0) == kWindow + kSlotBytes);
            assert(!walk(kWindow + kSlotBytes));
            assert(nx769j_display_dpu_map(1, pages + 1, 1) == kWindow + kSlotBytes);
            assert(walk(kWindow + kSlotBytes) == 0x10003f43u);
            assert(!walk(kWindow + kSlotBytes + 4096));
            assert(lockCalls == 5);
            for (size_t i = 0; i < regs.size(); ++i)
                if (i < cb / 4 || i >= (cb + 4096) / 4) assert(before[i] == regs[i]);
        } else if (test("unmap-timeout")) {
            assert(!nx769j_display_dpu_map(1, nullptr, 0));
        } else {
            assert(!nx769j_display_dpu_map(0, pages, 3));
            assert(!walk(kWindow) && walk(kWindow + kSlotBytes) == 0x10002f43u);
        }
    }
    if (!test("install")) {
        assert(!nx769j_display_dpu_state);
        assert(!nx769j_display_dpu_map(0, pages, 3));
    }
    assert(!locked);
    std::printf("PASS NX769J display SMMU %s\n", scenario);
}
