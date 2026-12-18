// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jMpss.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

#define AT(off) smem[(off) / 4]
static uint32_t smem[0x200000 / 4];
static uint32_t torn, hits;

static int
read_word(void *ctx, uint32_t off, uint32_t *word)
{
    assert(ctx == smem && !(off & 3) && off < sizeof(smem));
    *word = AT(off);
    if (off == torn && ++hits == 2) *word ^= 8;
    return 1;
}

static uint32_t
item(uint32_t id, uint32_t bytes)
{
    uint32_t at = 4096 + AT(4096 + 12);
    AT(at) = id << 16 | 0xa5a5;
    AT(at + 4) = (bytes + 7) & ~7u;
    AT(at + 8) = AT(at + 4) - bytes;
    AT(4096 + 12) += 16 + AT(at + 4);
    return at + 16;
}

int
main(void)
{
    struct nx769j_mpss_workspace work = {.family = 2};
    assert(nx769j_mpss_stage(NULL, &work, NULL, 0) == NxMpssInput && !work.family);
    struct nx769j_mpss_sample s = {0};
    const uint32_t toc = sizeof(smem) - 4096, entry = toc + 32;
    assert(!nx769j_mpss_observe(read_word, smem, &s));
    AT(toc) = 0x434f5424;
    AT(toc + 4) = AT(toc + 8) = 1;
    AT(entry) = 4096;
    AT(entry + 4) = 8192;
    AT(entry + 12) = 1 << 16;
    AT(entry + 16) = 64;
    AT(4096) = 0x54525024;
    AT(4100) = AT(entry + 12);
    AT(4104) = AT(4112) = AT(entry + 4);
    AT(4108) = 32;
    uint32_t input = item(435, 340), slave = input + 36;
    AT(input) = 0x504d5324;
    AT(input + 4) = 0x101;
    AT(input + 8) = 1;
    AT(input + 12) = 1 << 16 | 16;
    memcpy(&AT(input + 20), "slave-kernel", 13);
    AT(slave) = 2;
    assert(nx769j_mpss_observe(read_word, smem, &s) && !s.ready_edge && !s.rings_valid);
    AT(slave) = 0;
    assert(nx769j_mpss_observe(read_word, smem, &s) && !s.ready_edge);
    uint32_t desc = item(478, 32);
    item(479, 1024);
    uint32_t rx = item(480, 2048);
    AT(desc + 4) = 64;
    AT(desc + 8) = 2040;
    AT(desc + 12) = 8;
    AT(rx + 2040) = 2 | 37 << 16;
    AT(rx + 2044) = 7 | 1 << 16;
    memcpy(&AT(rx), "IPCRTR", 7);
    AT(slave) = 6;
    assert(nx769j_mpss_observe(read_word, smem, &s) && s.ready_edge && s.rings_valid);
    assert(s.ipcrtr_open_pending && s.rx_pending == 16 && s.tx_pending == 64);
    AT(rx) ^= 1;
    assert(nx769j_mpss_observe(read_word, smem, &s) && !s.ready_edge && !s.ipcrtr_open_pending);
    for (unsigned bit = 1; bit <= 128; bit <<= 1) {
        if (bit != 1 && bit != 8 && bit != 128) continue;
        AT(slave) = 0;
        assert(nx769j_mpss_observe(read_word, smem, &s));
        AT(slave) = bit | 2;
        assert(nx769j_mpss_observe(read_word, smem, &s) && !s.ready_edge);
    }
    AT(slave) = 0;
    assert(nx769j_mpss_observe(read_word, smem, &s));
    AT(input + 16) = 1;
    AT(slave) = 2;
    assert(nx769j_mpss_observe(read_word, smem, &s) && !s.ready_edge);
    torn = slave;
    assert(!nx769j_mpss_observe(read_word, smem, &s) && !s.input);
    torn = desc;
    hits = 0;
    assert(!nx769j_mpss_observe(read_word, smem, &s) && !s.rings_valid);
    torn = 0;
    AT(desc + 8) = 2048;
    assert(!nx769j_mpss_observe(read_word, smem, &s));
    AT(desc + 8) = 4;
    assert(!nx769j_mpss_observe(read_word, smem, &s));
    AT(desc + 8) = 0;
    AT(input + 12) = 2 << 16 | 16;
    memcpy(&AT(input + 40), "slave-kernel", 13);
    assert(!nx769j_mpss_observe(read_word, smem, &s));
    AT(input + 12) = 1 << 16 | 16;
    AT(input + 8) = 2;
    assert(!nx769j_mpss_observe(read_word, smem, &s));
    AT(input + 8) = 1;
    AT(entry + 12) = AT(4100) = 2 << 16;
    assert(!nx769j_mpss_observe(read_word, smem, &s));
    puts("PASS: MPSS SMP2P edge and GLINK IPCRTR observation");
    return 0;
}
