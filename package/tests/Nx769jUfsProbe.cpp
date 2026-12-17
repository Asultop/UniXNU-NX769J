// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host checks for the kept NX769J UFS link sampler and, with NX_UFS_LAYOUT,
// for the staged ShengUfs GPT/manifest parser. The verified NativeUfs driver
// and root binding remain kernel-side code in the ShengUfs snapshot.
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <cassert>
#include <initializer_list>
#include "Nx769jUfsLink.h"

static void testLink()
{
    struct Bus {
        unsigned wakes = 0, commands = 0, phase = 0, block = 0;
        uint32_t irq = 0x401;
        bool wake() { ++wakes; return block != 1; }
        uint32_t read(unsigned reg) {
            if (reg == 0x20) return irq;
            if (reg == 0x98) return block == 6 && commands == 3 ? 0x105 : 0x100;
            if (reg == 0x9c) return commands;
            assert(reg == 0x24 || reg == 0x58 || reg == 0x78);
            return block == reg;
        }
        bool wait(unsigned reg, uint32_t mask) {
            if (reg == 0x30) { assert(mask == 8); return block != 2; }
            assert(reg == 0x20 && mask == 1024);
            if (block == 3) return false;
            irq |= block == 4 ? 0x480 : 0x400;
            return true;
        }
        void write(unsigned reg, uint32_t v) {
            static constexpr unsigned sequence[] = {0x20,0x94,0x98,0x9c,0x90,0x20};
            static constexpr unsigned attrs[] = {0x1560,0x1580,0x1568,0x1583,0x156a,0x1571};
            assert(reg == sequence[phase++ % 6]);
            if (reg == 0x20) { assert(v == 1024); if (block != 5) irq &= ~v; }
            else if (reg == 0x94) { assert(commands < 6 && v == attrs[commands] << 16); }
            else if (reg == 0x90) { assert(v == 1); ++commands; }
            else assert(!v);
        }
    } bus;
    NxUfsLink link{};
    assert(link.sample(bus, 0x71880) == NxUfsLink::Complete);
    assert(link.count == 6 && !link.code && bus.wakes == 6 && bus.phase == 36 && bus.irq == 1);
    for (unsigned i = 0; i < 6; ++i) assert(link.values[i] == i + 1);
    for (unsigned block : {1, 2, 3, 4, 5, 6, 0x24, 0x58, 0x78}) {
        bus = {}; bus.block = block;
        auto result = link.sample(bus, 0x71880);
        assert(bus.irq & 1);
        if (block == 6) {
            assert(result == NxUfsLink::Refused && link.code == 5 && link.count == 2);
            assert(!link.values[2] && bus.commands == 3 && bus.irq == 1);
        } else {
            assert(!link.count && !link.code && !link.values[0]);
            assert(bus.wakes == 1 && bus.commands == (block == 3 || block == 4));
            assert(result == (block == 1 ? NxUfsLink::ReadFailed : block == 3 ? NxUfsLink::Timeout :
                              block == 4 || block == 5 ? NxUfsLink::Fault : NxUfsLink::Busy));
        }
    }
}

#ifdef NX_UFS_LAYOUT
#include "RootDiagnostics.h"
static UfsRootDiagnostics gRootDiagnostic;
constexpr unsigned kDataMax = 131072, kIOReturnSuccess = 0;
static unsigned reads;
static int hostRead4k(uint8_t lun, uint64_t lba, uint32_t blocks, void *dst)
{
    constexpr uint32_t wanted[] = {1, 2, 115613440};
    assert(!lun && blocks == 1 && reads < 3 && wanted[reads] == lba);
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
    testLink();
#ifdef NX_UFS_LAYOUT
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
#endif
    RootLayout result;
    const char *why = nullptr;
    bool ok = findRootLayout(&result, &why);
    printf("%u %s %u %u %u\n", reads, ok ? "parsed" : why, result.manifestStatus, result.windows, result.objects);
#endif
}
