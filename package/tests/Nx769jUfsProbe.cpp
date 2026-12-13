// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <cassert>
#include "Nx769jUfsReadOnly.h"

static void testCommands()
{
    uint8_t q[32] = {};
    assert(nxUfsPermitted(q, 0, 0));
    q[0] = 0x16;
    q[5] = 1;
    q[12] = 3;
    q[13] = 2;
    assert(nxUfsPermitted(q, 0, 0));
    q[12] = 4;
    assert(!nxUfsPermitted(q, 0, 0));
    memset(q, 0, sizeof(q));
    q[0] = 1;
    assert(nxUfsPermitted(q, 0, 0));
    q[2] = 0xd0;
    q[16] = 0x1b;
    q[20] = 0x10;
    assert(nxUfsPermitted(q, 0, 0));
    q[20] = 0;
    assert(!nxUfsPermitted(q, 0, 0));
    q[2] = 0;
    q[1] = 0x40;
    q[16] = 0x25;
    assert(nxUfsPermitted(q, 2, 8));
    q[16] = 0x28;
    q[24] = 1;
    auto read = [&](uint32_t lba) {
        for (unsigned i = 0; i < 4; ++i) q[18 + i] = uint8_t(lba >> (24 - 8 * i));
        return nxUfsPermitted(q, 2, 4096);
    };
    assert(read(1) && read(2) && read(kNxFirst) && read(kNxLast));
    assert(!read(0) && !read(3) && !read(3302184) && !read(kNxFirst - 1) && !read(kNxLast + 1));
    assert(!read(UINT32_MAX));
    q[24] = 2;
    assert(!read(kNxLast));
    assert(!nxUfsPermitted(q, 2, 8192));
    assert(!nxUfsReadRange(1, 2) && !nxUfsReadRange(2, 2) && !nxUfsReadRange(kNxFirst, 2));
    assert(!nxUfsReadRange(kNxLast - 30, 32) && nxUfsReadRange(kNxLast - 31, 32));
    assert(!nxUfsReadRange(kNxFirst + 1, 0) && !nxUfsReadRange(kNxFirst + 1, 33));
    q[24] = 32;
    assert(!read(kNxFirst + 256) && nxUfsPermitted(q, 2, 131072));
    q[24] = 1;
    for (unsigned lun = 1; lun < 256; ++lun) {
        q[2] = uint8_t(lun);
        assert(!read(kNxFirst));
    }
    q[2] = 0;
    for (unsigned op = 0; op < 256; ++op) {
        q[16] = uint8_t(op);
        assert(!nxUfsPermitted(q, 1, 4096));
        assert(nxUfsPermitted(q, 2, 4096) == (op == 0x28));
        q[1] = 0x20;
        assert(!nxUfsPermitted(q, 1, 4096));
        q[1] = 0x40;
    }
}

#ifdef NX_UFS_LAYOUT
#include "SmmuTakeover.h"
static void testSmmu()
{
    static uint32_t regs[0xd0000 / 4];
    auto read = [](unsigned off) { assert(off < sizeof(regs)); return regs[off / 4]; };
    regs[0x20/4] = 0x4c017e6b;
    regs[0x24/4] = 0x60000047;
    regs[0x28/4] = 0x5111;
    // USB holds the last group and top bank on this fixture.
    regs[0x800/4 + 106] = 0x80000040;
    regs[0xc00/4 + 106] = 70;
    regs[(128 + 70) * 1024] = 1;
    auto plan = planUfsSmmu(0x60, 0x8c0000000ULL, 139264, read);
    assert(!plan.error && plan.slot == 105 && plan.bank == 69);
    auto write = [](unsigned off, uint32_t value) {
        assert(off == (128 + 69) * 4096 || off == 0x1800 + 4 * 69 || off == 0x1000 + 4 * 69 ||
               off == 0xc00 + 4 * 105 || off == 0x800 + 4 * 105);
        regs[off / 4] = value;
    };
    assert(!configureUfsSmmu(plan, 0x60, read, write));
    assert(read(0x800 + 106 * 4) == 0x80000040 && read(0xc00 + 106 * 4) == 70);
    regs[0x800/4 + 106] |= 0x00200000; // a masked group covering both SIDs
    assert(planUfsSmmu(0x60, 0x8c0000000ULL, 139264, read).error);
}

#include "RootDiagnostics.h"
static UfsRootDiagnostics gRootDiagnostic;
constexpr unsigned kDataMax = 131072, kIOReturnSuccess = 0;
static unsigned reads;
static int hostRead4k(uint8_t lun, uint64_t lba, uint32_t blocks, void *dst)
{
    constexpr uint32_t wanted[] = {1, 2, kNxFirst};
    assert(!lun && nxUfsReadRange(lba, blocks) && reads < 3 && wanted[reads] == lba);
    ++reads;
    return fread(dst, 4096, 1, stdin) == 1 ? 0 : -1;
}
#ifdef _WIN32
#include <io.h>
#include <fcntl.h>
#define bzero(ptr, bytes) memset(ptr, 0, bytes)
#endif
// Python computes the independent digest of the fixture's 4064-byte prefix.
struct SHA256_CTX { bool updated; };
static void SHA256_Init(SHA256_CTX *ctx) { ctx->updated = false; }
static void SHA256_Update(SHA256_CTX *ctx, const uint8_t *, size_t n) { assert(n == 4064); ctx->updated = true; }
static void SHA256_Final(uint8_t *digest, SHA256_CTX *ctx) { assert(ctx->updated && fread(digest, 32, 1, stdin) == 1); }
#include "RootLayout.h"
#endif

int main()
{
    testCommands();
#ifdef NX_UFS_LAYOUT
    testSmmu();
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
#endif
    RootLayout result;
    const char *why = nullptr;
    bool ok = findRootLayout(&result, &why);
    printf("%u %s %u %u %u\n", reads, ok ? "parsed" : why, result.manifestStatus, result.windows, result.objects);
#endif
}
