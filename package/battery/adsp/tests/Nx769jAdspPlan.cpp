// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../Nx769jAdspPlan.h"
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <string>
#include <vector>

using namespace nx769j_adsp;

static std::vector<uint8_t> readFile(const char *path, size_t n) {
    std::ifstream input(path, std::ios::binary);
    assert(input);
    std::vector<uint8_t> bytes(n);
    input.read(reinterpret_cast<char *>(bytes.data()), static_cast<std::streamsize>(n));
    assert(input.gcount() == static_cast<std::streamsize>(n));
    return bytes;
}

static void check(const char *path, const char *name, size_t n, unsigned family,
                  uint32_t expectedEnd, uint64_t loaded, uint64_t zero,
                  uint32_t expectedHash) {
    const auto bytes = readFile(path, n);
    Plan plan = {};
    assert(parse(name, bytes.data(), bytes.size(), plan) == Error::None);
    assert(plan.count == (std::strcmp(name, "adsp") == 0 ? 57u : 3u));
    assert(plan.load_segments == (std::strcmp(name, "adsp") == 0 ? 55u : 1u));
    assert(plan.loaded_bytes == loaded && plan.zero_bytes == zero);
    assert(plan.image_end == expectedEnd && plan.items[plan.count - 1].file_offset == expectedHash);
    assert(matchesFamily(plan, family));
    assert(!matchesFamily(plan, 0) && !matchesFamily(plan, 3));
    if (plan.count == 57) {
        assert(!matchesFamily(plan, 3 - family) && plan.files == 55 && plan.bss_files == 2);
        assert(plan.items[25].bss_only && plan.items[55].bss_only);
    } else assert(plan.family == 3 && plan.files == 3 && !plan.bss_files);
}

static void malformed(const char *path) {
    auto bytes = readFile(path, AdspHeaderBytes);
    Plan plan = {};
    const auto original = bytes;
    auto reject = [&](unsigned at, uint32_t word, Error error) {
        bytes = original;
        for (unsigned i = 0; i < 4; ++i) bytes[at + i] = uint8_t(word >> (8 * i));
        assert(parse("adsp", original.data(), original.size(), plan) == Error::None);
        assert(parse("adsp", bytes.data(), bytes.size(), plan) == error);
        assert(!plan.count && !plan.load_segments && !plan.loaded_bytes && !plan.zero_bytes && !plan.family);
    };
    assert(parse("other", bytes.data(), bytes.size(), plan) == Error::BadName);
    assert(parse("adsp", nullptr, bytes.size(), plan) == Error::Null);
    for (size_t n = 0; n < original.size(); ++n)
        assert(parse("adsp", bytes.data(), n, plan) == Error::Truncated);
    reject(4, 2, Error::BadElf);
    reject(52 + 16, 0xff, Error::BadSentinel);
    reject(52 + 32 + 12, AdspBase - 1, Error::Outside);
    reject(52 + 32 + 12, 0xfffff000, Error::Overflow);
    reject(52 + 32 * 2 + 12, AdspBase, Error::Overlap);
    reject(52 + 32 * 55 + 20, 0x1167001, Error::Outside);
    reject(52 + 32 * 56 + 4, 0x1735000, Error::BadHash);

}

int main(int argc, char **argv) {
    assert(argc == 5);
    check(argv[1], "adsp", AdspHeaderBytes, 1, 0xa1f80000u, 24215265, 43412688, 0x1736000u);
    check(argv[2], "adsp_dtb", DtbHeaderBytes, 1, 0x9de8dc90u, 56464, 0, 0xe000u);
    check(argv[3], "adsp", AdspHeaderBytes, 2, 0xa1f80000u, 24231064, 43396913, 0x1738000u);
    check(argv[4], "adsp_dtb", DtbHeaderBytes, 2, 0x9de8dc90u, 56464, 0, 0xe000u);
    malformed(argv[1]);
    std::puts("nx769j adsp plan: ok");
}
