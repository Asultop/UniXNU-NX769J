// SPDX-License-Identifier: BSD-2-Clause-Patent
// Run the resident 16 GiB admission checks on an offline six-page snapshot.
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
constexpr uint64_t offsets[] = {0, 1, 25, 26, 4858, NX_HFS_BLOCKS - 1};
static_assert(NX_HFS_BLOCKS == 4194304 && NX_HFS_FIRST == 119807744);
uint8_t pages[6][page], scratch[3 * page];

int reject(const char *reason) {
    std::fprintf(stderr, "16 GiB HFSX admission failed: %s\n", reason);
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
            if (lba != offsets[i]) continue;
            seen |= 1u << i;
            std::memcpy(dest, pages[i], page);
            return true;
        }
        return false;
    };
    nx_hfs::Journal j{};
    if (const auto *error = nx_hfs::checkJournal(read, scratch, sizeof(scratch),
                                                 0x145e1624, 0x85db3cbd, j))
        return reject(error);
    if (seen != 63) return reject("incomplete checkpoint");
    using nx_hfs::be32;
    const auto *vh = pages[0] + 1024;
    std::printf("{\"blocks\":%u,\"free\":%u,\"write_count\":%u,\"attributes\":%u,"
                "\"writer\":%u,\"info\":%u,\"first\":%u,\"journal_pages\":%u,"
                "\"sector\":%u,\"dirty\":%s}\n",
                be32(vh+44), be32(vh+48), be32(vh+68), be32(vh+4), be32(vh+8),
                j.info, j.first, j.blocks, j.sector, j.dirty ? "true" : "false");
}
