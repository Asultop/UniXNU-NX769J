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
bool nx769j_display_dpu_live(unsigned);
const uint64_t *nx769j_display_dpu_checked_leaves(uint32_t,unsigned);
void nx769j_display_dpu_start();
}

namespace {
constexpr uint32_t cb = (128 + 2) * 4096;
constexpr uint64_t tablePa = 0x212345000ull;
constexpr uint32_t oldSctlr = 0x20;
constexpr uint32_t enabled = 0x27;
constexpr uint64_t pages[] = {0x10002000ull, 0x10003000ull, 0x200000000ull};
std::array<uint32_t, kSmmuBytes / 4> regs{};
std::array<uint64_t, kTableBytes / 8> tables{};
const char *scenario;
bool test(const char *name) { return std::strcmp(scenario, name) == 0; }
bool inherited() { return test("tbi") || test("no-hint") || test("both") || test("changed-tbi"); }
bool installed() { return test("paired") || test("install") || (inherited() && !test("changed-tbi")); }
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
    word(0x804) = (test("paired") || inherited()) ? kPairedSmr : kExactSmr;
    word(0xc04) = 2;
    word(0x1008) = 0x1f300;
    word(0x1808) = 1;
    word(cb) = oldSctlr;
    word(cb + 0x10) = 1;
    word(cb + 0x30) = 0x20;
    word(cb + 0x20) = 0xabc000;
    word(cb + 0x24) = 0x30005;
    word(cb + 0x38) = 0x44;
    if (inherited()) {
        word(0x1008) = 0x1f000;
        word(cb) = 0xe0;
        word(cb + 0x58) = 0x400; // AArch64 format, no pending fault.
        if (!test("no-hint")) word(cb + 0x10) |= 0x60u;
    }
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
    assert(probe.smr == kExactSmr);
    word(0x28) = 0x5121;
    assert(inspectModel(probe) && probe.paSize == 1 && probe.inputBits == 36);
    word(0x28) = 0x5112;
    assert(inspectModel(probe) && probe.paSize == 2 && probe.inputBits == 36);
    seed();
    // Replay the live FDT contract, not a claim about an observed slot.
    // A mask can ignore only bit 1, never the secure stream's bit 0.
    for (uint32_t sid=0; sid<=0x7fff; ++sid) {
        assert(matchesSid(kExactSmr, uint16_t(sid)) == (sid==0x1c00));
        assert(matchesSid(kPairedSmr, uint16_t(sid)) == (sid==0x1c00 || sid==0x1c02));
    }
    auto read = [](uint64_t a) { return word(uint32_t(a-kSmmuBase)); };
    Inspection d{};
    for (auto own : {kExactSmr, kPairedSmr}) {
        seed();
        word(0x804) = own;
        word(0x808) = 0x80001c01;
        word(0xc08) = 3;
        assert(inspect(read, probe, &d) && !d.reason && probe.smr == own);
        for (auto other : {kExactSmr, kPairedSmr, 0x80001c02u, 0x80011c03u,
                           0x80031c00u, 0x80021c02u, 0x80041c06u}) {
            for (unsigned i : {0u,2u}) {
                seed();
                word(0x804) = own;
                word(0x800+4*i) = other;
                word(0xc00+4*i) = 3;
                word(0x100c) = 0x1f300; word(0x180c) = 1;
                assert(!inspect(read,probe,&d) && d.reason);
                assert(!std::strcmp(d.reason, (other==kExactSmr || other==kPairedSmr) ?
                                    "duplicate" : "overlap"));
            }
        }
        for (unsigned i : {0u,2u}) {
            seed();
            word(0x804) = own;
            word(0x800+4*i) = 0x80000060;
            word(0xc00+4*i) = 2;
            assert(!inspect(read,probe,&d) && !std::strcmp(d.reason,"shared"));
            assert(d.peer==i && d.peerSmr==0x80000060 && d.peerRoute==2 && d.slot==1);
        }
    }
    // Canonical mask and alternate encoded SID are never interchangeable.
    for (uint32_t mask=0; mask<0x8000; ++mask) {
        word(0x808)=0;
        word(0x804)=0x80001c00u | (mask<<16);
        assert(inspectModel(probe) == (mask==0 || mask==2));
    }
    seed();
    word(0x804)=kPairedSmr;
    word(cb) = 0xe0;
    assert(inspect(read,probe,&d) && probe.sctlr==0xe0 && d.smr==kPairedSmr);
    word(0x804)=0x80001c02;
    assert(!inspect(read,probe,&d) && !std::strcmp(d.reason,"overlap"));
    word(0x804)=0;
    assert(!inspect(read,probe,&d) && !std::strcmp(d.reason,"no-route"));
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
    refuse(0x1808, UINT32_MAX);
    refuse(0x804, 0x80031c00);
    refuse(0x804, 0x80021c02);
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
extern "C" int PE_parse_boot_argn(const char *key, void *out, unsigned size)
{
    assert(size == 4);
    if (std::strcmp(key, "dpu-scanout")) return 0;
    *static_cast<unsigned *>(out) = test("disabled") ? 0 : 2;
    return 1;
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
bool IOLockTryLock(IOLock *p) {
    if (locked) return false;
    IOLockLock(p);
    return true;
}
void IOLockUnlock(IOLock *) { assert(locked); locked = false; }
void IODelay(unsigned us)
{
    assert(word(cb) == enabled && shared);
    elapsed += us;
    if (elapsed == 50000 && test("changed-tbi")) word(cb + 0x10) ^= 0x20u;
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
    if (test("route-change") && tables[0]) word(0x804) = kPairedSmr;
    // Reproduce the two independent quirks in the SM8650 GMU test peer.
    // Neither is assumed to be present on this display context bank.
    if (test("tbi") || test("both")) word(cb + 0x10) |= 0x60u;
    if (test("no-hint") || test("both")) word(cb) &= ~0x1000u;
    if (word(cb + 0x10) == 0x38011) {
        if (test("lost-as")) word(cb + 0x10) &= ~0x10u;
        if (test("lost-sep")) word(cb + 0x10) &= ~0x8000u;
        if (test("lost-pasize")) word(cb + 0x10) &= ~1u;
    }
    if (test("lost-tcr") && word(cb + 0x30) == 0x800020) word(cb + 0x30) = 0;
    if (test("lost-mair") && word(cb + 0x38) == 0xff) word(cb + 0x38) = 0;
    if (test("lost-low") && word(cb + 0x20) == uint32_t(tablePa)) word(cb + 0x20) = 0;
    if (test("lost-asid") && word(cb + 0x24) == 0x30002) word(cb + 0x24) = 2;
    if (test("lost-high") && word(cb + 0x24) == 0x30002) word(cb + 0x24) = 0x30000;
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
    if (test("peer")) { word(0x804)=kPairedSmr; word(0x808)=0x80001c02; word(0xc08)=3; }
    if (test("bad-cbar")) word(0x1008)=0;
    if (test("bad-cba2r")) word(0x1808)=0;
    if (test("bad-tlb")) word(cb+0x7f4)=1;
    if (test("bad-fsr")) word(cb+0x58)=2;
    auto before = regs;
    assert(!nx769j_display_dpu_map(0, pages, 3));
    nx769j_display_dpu_start();
    nx769j_display_dpu_start();
    assert(!shared && !locked);
    if (test("route-change")) {
        before[0x804/4] = kPairedSmr;
        assert(before == regs && !mapped && !allocated && !lockAllocated);
    } else if (test("disabled") || test("short-map") || test("short-table") || test("shared") ||
               test("refused-lock") || test("peer") || test("bad-cbar") || test("bad-cba2r") ||
               test("bad-tlb") || test("bad-fsr")) {
        assert(before == regs && !mapped && !allocated && !lockAllocated);
    } else if (test("readback") || test("enable") || test("fault") || test("rollback") ||
               test("sync-timeout") || !std::strncmp(scenario, "lost-", 5) || test("changed-tbi")) {
        if (test("changed-tbi")) assert(elapsed == 50000);
        if (!std::strncmp(scenario, "lost-", 5)) assert(!elapsed);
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
        assert(word(cb + 0x24) == 0x30002 && word(cb + 0x610) == 3);
        assert(word(cb + 0x10) == (0x38011u | (before[(cb + 0x10)/4] & 0x60u)));
        assert(word(cb + 0x30) == 0x800020 && word(cb + 0x38) == 0xff);
        assert(word(cb + 0x58) == before[(cb + 0x58)/4]);
        assert(walk(kSplash) == (kSplash | 0xf43u));
        assert(!nx769j_display_dpu_map(kSlots, pages, 3));
        assert(!nx769j_display_dpu_map(0, pages, 0));
        assert(!nx769j_display_dpu_map(0, nullptr, 0));
        assert(!nx769j_display_dpu_map(0, nullptr, 3));
        assert(nx769j_display_dpu_map(1, pages, 3) == kWindow + kSlotBytes);
        assert(walk(kWindow + kSlotBytes + 8192) == 0x200000f43ull);
        assert(!nx769j_display_dpu_map(1, pages + 1, 1));
        assert(walk(kWindow + kSlotBytes) == 0x10002f43u);
        const uint32_t slotOne=kWindow+kSlotBytes;
        const auto *leaves=nx769j_display_dpu_checked_leaves(slotOne,3);
        assert(leaves && leaves[0]==walk(slotOne) && leaves[2]==walk(slotOne+8192));
        assert(!nx769j_display_dpu_checked_leaves(slotOne,2));
        assert(!nx769j_display_dpu_checked_leaves(slotOne+4096,3));
        assert(!nx769j_display_dpu_checked_leaves(kWindow-1,3));
        assert(!nx769j_display_dpu_checked_leaves(kWindow+kSlots*kSlotBytes,3));
        if (test("context-lost")) {
            word(cb + 0x24) = 1;
            assert(!nx769j_display_dpu_checked_leaves(slotOne,3));
        }
        if (test("map-timeout") || test("unmap-timeout")) word(cb + 0x7f4) = 1;
        if (installed()) {
            assert(nx769j_display_dpu_map(1, nullptr, 0) == kWindow + kSlotBytes);
            assert(!walk(kWindow + kSlotBytes));
            assert(!nx769j_display_dpu_checked_leaves(slotOne,3));
            assert(nx769j_display_dpu_map(1, pages + 1, 1) == kWindow + kSlotBytes);
            assert(walk(kWindow + kSlotBytes) == 0x10003f43u);
            assert(!walk(kWindow + kSlotBytes + 4096));
            assert(lockCalls == 5 + 3); // Five map operations and three aligned leaf checks.
            assert(!nx769j_display_dpu_live(1));
            assert(!nx769j_display_dpu_live(4));
            assert(nx769j_display_dpu_map(4,pages,3)==kWindow+4*kSlotBytes);
            assert(nx769j_display_dpu_live(4));
            locked=true;
            assert(!nx769j_display_dpu_live(4) && locked);
            locked=false;
            word(cb+0x58)=2;
            assert(!nx769j_display_dpu_live(4));
            word(cb+0x58)=0;
            for (unsigned i : {5u,6u}) {
                assert(!nx769j_display_dpu_live(i));
                assert(nx769j_display_dpu_map(i,pages,3)==kWindow+i*kSlotBytes);
                assert(nx769j_display_dpu_live(i));
            }
            assert(!nx769j_display_dpu_live(7));
            const auto original=word(0x804);
            word(0x804)=original==kPairedSmr ? kExactSmr : kPairedSmr;
            assert(!nx769j_display_dpu_live(4) && !nx769j_display_dpu_live(5) &&
                   !nx769j_display_dpu_live(6));
            word(0x804)=original;
            for (size_t i = 0; i < regs.size(); ++i)
                if (i < cb / 4 || i >= (cb + 4096) / 4) assert(before[i] == regs[i]);
        } else if (test("unmap-timeout")) {
            assert(!nx769j_display_dpu_map(1, nullptr, 0));
        } else {
            assert(!nx769j_display_dpu_map(0, pages, 3));
            assert(!walk(kWindow) && walk(kWindow + kSlotBytes) == 0x10002f43u);
        }
    }
    if (!installed()) {
        assert(!nx769j_display_dpu_state);
        assert(!nx769j_display_dpu_map(0, pages, 3));
    }
    assert(!locked);
    std::printf("PASS NX769J display SMMU %s\n", scenario);
}
