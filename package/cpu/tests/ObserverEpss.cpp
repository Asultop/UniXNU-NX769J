// SPDX-License-Identifier: BSD-2-Clause-Patent
// Exercise the production D94AP observer without XNU or MMIO.
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#define NX769J_OPP_HOST_TEST 1
constexpr int VM_PROT_READ = 1;
static unsigned maps, reads, option = 1;
static bool failTm;
static uint32_t domains[4096], sensors[3072];
static bool PE_parse_boot_argn(const char *name, unsigned *out, unsigned size) {
    assert(!std::strcmp(name, "nx769j-opp-ro") && size == sizeof(*out));
    *out = option;
    return true;
}
static uintptr_t ml_io_map_with_prot(uint64_t base, unsigned size, int prot) {
    assert(prot == VM_PROT_READ);
    ++maps;
    if (base == 0x17d91000 && size == sizeof(domains)) return reinterpret_cast<uintptr_t>(domains);
    assert(base == 0x0c228000 && size == sizeof(sensors));
    return failTm ? 0 : reinterpret_cast<uintptr_t>(sensors);
}
struct processor { unsigned ticks[4]; } cpus[7];
static processor *cpu_to_processor(int cpu) {
    assert(cpu >= 0 && cpu < 7);
    ++reads;
    return cpus + cpu;
}
static void processor_cpu_load_info(processor *cpu, unsigned ticks[4]) {
    for (unsigned i = 0; i < 4; ++i) {
        assert(!ticks[i]);
        ticks[i] += cpu->ticks[i];
    }
}
#include "../ObserverEpss.cpp"

int main(int argc, char **argv) {
    if (argc > 1 && !std::strcmp(argv[1], "off")) option = 0;
    failTm = argc > 1 && !std::strcmp(argv[1], "no-tm");
    for (unsigned d = 0; d < 4; ++d) {
        auto regs = domains + d * 1024;
        regs[0] = 1;
        regs[0x20/4] = 50 + d;
        regs[0xb0/4] = d != 0;
        auto lut = regs + 0x100/4;
        lut[0] = 0;
        lut[1] = 0x40020020;
        lut[2] = 0x40020050;
        lut[3] = lut[4] = 0x40010060;
        regs[0x320/4] = 2;
        regs[0x324/4] = 1;
        regs[0x328/4] = 42;
    }
    for (auto &word : sensors) word = (1u << 21) | 428;
    sensors[2 * 1024 + 0xa0/4 + 4] = 0;
    uint32_t original[4096];
    std::memcpy(original, domains, sizeof(domains));
    nx769j_opp_report(0, 1);
    assert(!reads && !maps);
    nx769j_opp_report(1, 0);
    assert(!reads && maps == option && !epss);
    assert(bool(tm) == (option && !failTm));
    nx769j_opp_report(1, 1);
    if (!option) return reads || maps;
    if (failTm) return reads || maps != 1;
    assert(maps == 2 && reads == 7);
    for (auto &t : tables) assert(t.scanned && t.rows == 2 && t.lowest == 614400 &&
                                  t.highest == 1536000 && t.boost == 1843200);
    for (unsigned i = 0; i < 7; ++i) {
        cpus[i].ticks[0] = i * 10;
        cpus[i].ticks[2] = 100 - i * 10;
    }
    nx769j_opp_report(1, 0);
    assert(maps == 2 && reads == 14 && !std::memcmp(original, domains, sizeof(domains)));
    nx769j_opp_report(0, 0);
    assert(reads == 14);
    for (auto &l : loads) assert(!l.cpu);
    domains[0] = 0;
    domains[1024] = UINT32_MAX;
    nx769j_opp_report(1, 1);
    assert(!tables[0].scanned && !tables[1].scanned);
    domains[0x100/4 + 2] = 0x40020008;
    assert(!scan(domains).scanned);
    domains[0x100/4 + 2] = UINT32_MAX;
    assert(!scan(domains).scanned);
    Load l = {};
    cpus[0].ticks[0] = 0xfffffff0;
    assert(l.update(0) == -1);
    assert(l.update(0) == -1);
    cpus[0].ticks[0] = 0x10;
    cpus[0].ticks[2] += 32;
    assert(l.update(0) == 50);
}
