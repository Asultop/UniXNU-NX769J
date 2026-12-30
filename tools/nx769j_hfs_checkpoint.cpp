// SPDX-License-Identifier: BSD-2-Clause-Patent
// Offline 24A446 clean shutdown check. Read exactly six saved HFSX pages.
#define NX769J_HFS_16G 1
#include "../package/storage/Nx769jHfsWindow.h"
#include <cstdio>
#include <cstring>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

namespace {
constexpr unsigned page = 4096;
constexpr uint64_t sectors[] = {0, 1, 25, 26, 4858, NX_HFS_BLOCKS - 1};
static_assert(NX_HFS_BLOCKS == 4194304 && NX_HFS_FIRST == 119807744);
uint8_t pages[6][page], scratch[3 * page];

int reject(const char *field) {
    std::fprintf(stderr, "Invalid 16 GiB checkpoint: %s\n", field);
    return 1;
}
}

int main() {
#ifdef _WIN32
    if (_setmode(_fileno(stdin), _O_BINARY) < 0) return reject("binary input");
#endif
    if (std::fread(pages, 1, sizeof(pages), stdin) != sizeof(pages) ||
        std::fgetc(stdin) != EOF || std::ferror(stdin)) return reject("length");

    unsigned seen = 0;
    auto read = [&](uint64_t lba, uint8_t *dest) {
        for (unsigned i = 0; i < 6; ++i) {
            if (lba != sectors[i]) continue;
            seen |= 1u << i;
            std::memcpy(dest, pages[i], page);
            return true;
        }
        return false;
    };
    nx_hfs::Journal j{};
    if (auto error = nx_hfs::checkJournal(read, scratch, sizeof(scratch),
                                          0x145e1624, 0x85db3cbd, j))
        return reject(error);
    if (seen != 63 || j.dirty) return reject("uncommitted journal");

    // A real mount can replay a dirty journal. This narrower check only
    // qualifies a completed clean shutdown. The alternate counters may lag.
    const uint8_t *vh = pages[0] + 1024;
    using nx_hfs::be32;
    if ((be32(vh + 4) & 0x0900u) != 0x0100u) return reject("unclean volume");
    const uint8_t *log = pages[3];
    uint32_t seq = be32(log + 44);
    if (be32(log) != 0x4a4e4c78) seq = __builtin_bswap32(seq);
    std::printf("{\"blocks\":%u,\"free\":%u,\"files\":%u,\"folders\":%u,"
                "\"write_count\":%u,\"modified_hfs\":%u,\"sector\":%u,"
                "\"journal_sequence\":%u,\"clean\":true}\n",
                be32(vh + 44), be32(vh + 48), be32(vh + 32), be32(vh + 36),
                be32(vh + 68), be32(vh + 20), j.sector, seq);
    return 0;
}
