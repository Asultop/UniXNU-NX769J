// SPDX-License-Identifier: BSD-2-Clause-Patent
// Replay the board read path using captured GPT copies and both firmware families.
#include "../storage/Nx769jMpssReader.h"
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <openssl/sha.h>
#include <vector>

namespace {
using namespace nx_mpss;
struct Media {
    uint8_t main[6 * Block], backup[5 * Block];
    FILE *volume;
    unsigned reads, failAt;
};
bool transfer(void *ctx, uint32_t lun, uint32_t lba, uint32_t count, void *to) {
    auto &m = *static_cast<Media *>(ctx);
    assert(lun == 4 && count && count <= 16 && to);
    static const unsigned order[] = {1, 2, Last, Backup, Backup + 1, Backup + 2};
    const auto index = m.reads++;
    if (index < 6) {
        assert(lba == order[index] && count == (index == 1 ? 3u : 1u));
        if (m.reads == m.failAt) return false;
        const auto *base = index < 2 ? m.main + Block * lba : m.backup + Block * (lba - Backup);
        memcpy(to, base, Block * count);
        return true;
    }
    assert(lba >= nx_modem::First && uint64_t(lba) + count <= nx_modem::First + nx_modem::Blocks);
    if (index == 6) assert(lba == nx_modem::First && count == 1);
    if (m.reads == m.failAt) return false;
    return !fseek(m.volume, long(lba - nx_modem::First) * Block, SEEK_SET) &&
           fread(to, Block, count, m.volume) == count;
}
bool sha384(const void *data, size_t size, uint8_t *out) {
    return SHA384(static_cast<const unsigned char *>(data), size, out) != nullptr;
}
void capture(const char *name, uint8_t *p, size_t n) {
    FILE *file = fopen(name, "rb");
    assert(file && fread(p, 1, n, file) == n && fgetc(file) == EOF);
    fclose(file);
}
void fixCrc(uint8_t *h) {
    const auto crc = houji_fw_crc32(h, 92, 1);
    memcpy(h + 16, &crc, 4);
}
void refusal(Media &m) {
    Reader reader{};
    m.reads = 0;
    assert(!reader.mount(&m, transfer) && m.reads <= 6);
    const auto n = m.reads;
    assert(!reader.mount(&m, transfer) && m.reads == n);
}
}

int main(int argc, char **argv) {
    assert(argc == 4 || argc == 5);
    Media m{};
    capture(argv[1], m.main, sizeof(m.main));
    capture(argv[2], m.backup, sizeof(m.backup));
    for (unsigned i = 1; i <= 6; ++i) {
        m.failAt = i;
        refusal(m);
    }
    m.failAt = 0;
    for (unsigned i : {0u, 16u, 24u, 32u, 40u, 48u, 56u, 72u, 80u, 84u, 88u}) {
        Media bad = m;
        uint8_t *header = bad.backup + 4 * Block;
        header[i] ^= 1;
        if (i != 16) fixCrc(header);
        refusal(bad);
    }
    for (unsigned off : {0u, Block, 2 * Block}) {
        Media bad = m;
        bad.backup[off + 34] ^= 1;
        refusal(bad);
        bad = m;
        bad.main[2 * Block + off + 34] ^= 1;
        refusal(bad);
    }
    std::vector<uint8_t> memory(NX769J_MPSS_STAGE_BYTES);
    nx769j_mpss_workspace work{};
    for (unsigned family = 1; family <= unsigned(argc - 3); ++family) {
        m.volume = fopen(argv[family + 2], "rb");
        assert(m.volume);
        for (unsigned fail : {0u, 8u}) {
            Reader probe{};
            m.reads = 0;
            m.failAt = fail;
            assert(probe.inventory(&work, sha384) == NxMpssInput && !m.reads);
            assert(probe.mount(&m, transfer));
            const auto result = probe.inventory(&work, sha384);
            assert((result == NxMpssOk) == !fail);
            assert(work.family == (fail ? 0u : family) && !work.loads && !work.copied);
            assert(probe.phase == Reader::Phase::Closed && probe.blocks < 512);
            const auto reads = m.reads;
            assert(probe.stage(&work, memory.data(), memory.size(), sha384) == NxMpssInput);
            assert(probe.inventory(&work, sha384) == NxMpssInput && m.reads == reads);
        }
        for (unsigned mode = 0; mode < 6; ++mode) {
            Reader reader{};
            m.reads = 0;
            m.failAt = mode == 1 ? 7 : mode == 2 ? 1024 : 0;
            assert(reader.stage(&work, memory.data(), memory.size(), sha384) == NxMpssInput);
            assert(!m.reads);
            const bool mounted = reader.mount(&m, transfer);
            if (mode == 1) { assert(!mounted && m.reads == 7); continue; }
            assert(mounted && !reader.mount(&m, transfer));
            if (mode == 3) reader.blocks = MaxBlocks;
            if (mode == 4) reader.commands = MaxCommands;
            if (mode == 5) reader.calls = MaxCalls;
            const auto status = reader.stage(&work, memory.data(), memory.size(), sha384);
            const unsigned n = m.reads;
            assert(reader.phase == Reader::Phase::Closed);
            assert(reader.stage(&work, memory.data(), memory.size(), sha384) == NxMpssInput);
            assert(m.reads == n && reader.calls <= MaxCalls && reader.blocks <= MaxBlocks &&
                   reader.commands <= MaxCommands);
            if (mode) {
                assert(status != NxMpssOk && work.family == 0 && n == (mode == 2 ? 1024u : 7u));
                continue;
            }
            assert(status == NxMpssOk && work.loads == 49 && work.family == family);
            uint8_t digest[32];
            assert(SHA256(memory.data(), memory.size(), digest));
            printf("%u %u %u %u %u ", family, work.loads, reader.blocks, reader.commands, reader.calls);
            for (uint8_t b : digest) printf("%02x", b);
            puts("");
        }
        fclose(m.volume);
    }
}
