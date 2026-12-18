// SPDX-License-Identifier: BSD-2-Clause-Patent
// No IOKit or firmware runtime. Every mapping is a guarded private allocation.
#include "Nx769jMpssPas.h"
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>
#include <openssl/sha.h>

namespace {
using namespace nx_mpss;
constexpr uint64_t low = NX_MPSS_HEAP_FIRST + 0x20000, epoch = 0x1122334455ull;
constexpr unsigned kIOMapAnywhere = 1, kIOMapInhibitCache = 4;
enum Fault {
    Good, Allocation, Dry, WrongGeneration, Denied, Unsupported,
    DeviceFail, NoMap, WrongPa, NullVa, OddVa, ShortMap, DtbFail, PowerFail,
    ModemFail, Busy, Interrupted, Unknown, Reject, StopFail, ShutdownFail
};
static nx769j_mpss_workspace work;
static const uint8_t *stage;
struct Fixture {
    Fault fault;
    unsigned calls, retries, sleeps, requests, mappings, released, barriers, live, plans;
    uint64_t base, readback;
    const uint8_t *source;
    size_t bytes, used;
    bool failedMap;
    std::vector<uint8_t> buffer;
} f;

struct Call {
    uint64_t fn, info, id, arg, bytes;
    unsigned maps;
};
constexpr Call expected[] = {
    {0x42000601, 1, 0x02000207, 0, 0, 0},
    {0x42000601, 1, 0x02000201, 0, 0, 0},
    {0x42000601, 1, 0x02000202, 0, 0, 0},
    {0x42000601, 1, 0x02000205, 0, 0, 0},
    {0x42000601, 1, 0x02000206, 0, 0, 0},
    {0x42000207, 1, 38, 0, 0, 0},
    {0x42000207, 1, 4, 0, 0, 0},
    {0x42000201, 0x82, 38, low, 0, 2},
    {0x42000202, 3, 38, 0x9b000000, 0x4000, 2},
    {0x42000205, 1, 38, 0, 0, 3},
    {0x42000201, 0x82, 4, low + 8192, 0, 3},
    {0x42000202, 3, 4, 0x8bc00000, 0xe200000, 3},
    {0x42000205, 1, 4, 0, 0, 48},
    {0x42000206, 1, 4, 0, 0, 48},
    {0x42000206, 1, 38, 0, 0, 48}
};

void simulate(uint64_t &x0, uint64_t &x1, uint64_t x2, uint64_t x3, uint64_t x4,
              uint64_t x5, uint64_t &x6, uint64_t x7) {
    assert(f.requests && !f.live && !x5 && !x7);
    unsigned index = f.calls;
    if (f.fault == DtbFail || f.fault == PowerFail) {
        if (index == 9) index = 14;
    } else if (f.fault == ModemFail && index >= 12) ++index;
    assert(index < 15);
    const Call &e = expected[index];
    const bool resume = index == 7 && ((f.fault == Good && f.retries == 1) ||
                                       (f.fault == Interrupted && f.retries));
    assert(x0 == (resume ? 1 : e.fn) && x6 == (resume ? 0x123456789abcdef0ull : 0));
    assert(x1 == e.info && x2 == e.id && x3 == e.arg && x4 == e.bytes);
    if (index < 13 || (f.fault != DtbFail && f.fault != PowerFail && f.fault != ModemFail))
        assert(f.mappings == e.maps);
    if (index >= 9 && index < 13) assert(f.requests == 2);
    if (index >= 13 && (f.fault == Good || f.fault == ShutdownFail)) assert(f.requests == 3);
    if (index == 7 && (f.fault == Interrupted || (f.fault == Good && !f.retries))) {
        ++f.retries;
        x0 = 1;
        x6 = 0x123456789abcdef0ull;
        return;
    }
    if (index == 7 && (f.fault == Busy || (f.fault == Good && f.retries == 1))) {
        ++f.retries;
        x0 = uint64_t(-12);
        return;
    }
    ++f.calls;
    x0 = f.fault == Unknown && index == 8 ? uint64_t(-1) : 0;
    x1 = index < 7;
    if ((f.fault == Unsupported && index == 6) || (f.fault == Reject && index == 12) ||
        (f.fault == ShutdownFail && index == 13)) x1 ^= 1;
}

void IOSleep(unsigned ms) {
    assert(ms == 30 && f.calls == 7);
    ++f.sleeps;
}
void *IOMallocData(size_t size) {
    assert(size == sizeof(Plan) && !f.plans);
    if (f.fault == Allocation) return nullptr;
    ++f.plans;
    return malloc(size);
}
void IOFreeData(void *ptr, size_t n) {
    assert(f.plans == 1 && n == sizeof(Plan));
    --f.plans;
    free(ptr);
}
int owns(void *ctx, uint64_t generation, const nx769j_mpss_rings *rings) {
    assert(ctx == &f && epoch == generation && !rings);
    return 1;
}
bool resource(void *ctx, Request step, const nx769j_baseband_contract *board, uint64_t address) {
    assert(ctx == &f && board == &nx769j_baseband_sm8650 && address == low && !f.live);
    ++f.requests;
    if (step == Request::Reserve) {
        assert(f.requests == 1 && !f.calls && !f.mappings);
        return f.fault != Denied;
    }
    if (step == Request::Power) {
        assert(f.requests == 2 && f.calls == 9 && f.mappings == 3);
        return f.fault != PowerFail;
    }
    assert(step == Request::Stop && f.requests == 3 && f.calls == 13 && f.released == 48);
    return f.fault != StopFail;
}

void hostBarrier() {
    assert(f.live == 1 && !f.failedMap && f.barriers == f.released);
    ++f.barriers;
}

struct IOMemoryMap {
    uint64_t getPhysicalAddress() const { return f.base + (f.failedMap ? 4 : 0); }
    uintptr_t getVirtualAddress() const {
        if (f.fault == NullVa) return 0;
        return reinterpret_cast<uintptr_t>(f.buffer.data() + 8) + (f.fault == OddVa);
    }
    size_t getLength() const { return f.bytes - (f.fault == ShortMap); }
    void release() {
        assert(f.live == 1);
        --f.live;
        if (f.failedMap || f.fault == NullVa || f.fault == OddVa || f.fault == ShortMap) {
            for (uint8_t v : f.buffer) assert(v == 0x5a);
            return;
        }
        assert(f.barriers == ++f.released);
        for (unsigned i = 0; i < 8; ++i)
            assert(f.buffer[i] == 0x5a && f.buffer[f.bytes + 8 + i] == 0x5a);
        assert(!memcmp(f.buffer.data() + 8, f.source, f.used));
        for (size_t i = f.used; i < f.bytes; ++i) assert(!f.buffer[i + 8]);
        f.readback += f.bytes;
    }
};
struct IODeviceMemory {
    static IODeviceMemory *withRange(uint64_t pa, size_t bytes) {
        static IODeviceMemory mem;
        assert(!f.live && f.mappings < 48 && f.released == f.mappings);
        unsigned slot = f.mappings++;
        if (slot < 2) {
            assert(f.calls == 7 && pa == low + 8192 * slot && bytes == 8192);
            f.source = work.mdt[slot ? NxMpssModem : NxMpssDtb];
            f.used = slot ? 8140 : 4620;
        } else {
            const bool tree = slot == 2;
            assert(f.calls == (tree ? 9u : 12u));
            uint32_t fields[8];
            memcpy(fields, work.mdt[tree ? NxMpssDtb : NxMpssModem] +
                   84 + (tree ? 0 : slot - 3) * 32, sizeof(fields));
            assert(fields[0] == 1 && pa == fields[3] && bytes == fields[5]);
            assert(pa >= 0x8bc00000 && pa - 0x8bc00000 + bytes <= NX769J_MPSS_STAGE_BYTES);
            f.source = stage + (pa - 0x8bc00000);
            f.used = bytes;
        }
        f.base = pa;
        f.bytes = bytes;
        f.buffer.assign(bytes + 16, 0x5a);
        f.failedMap = f.fault == WrongPa || (f.fault == DtbFail && slot == 2) ||
                      (f.fault == ModemFail && slot == 3);
        if (f.fault == DeviceFail) return nullptr;
        ++f.live;
        return &mem;
    }
    IOMemoryMap *map(unsigned flags) {
        static IOMemoryMap mapping;
        assert(f.live == 1 && flags == (kIOMapAnywhere | kIOMapInhibitCache));
        if (f.fault == NoMap) return nullptr;
        ++f.live;
        return &mapping;
    }
    void release() { assert(f.live); --f.live; }
};
template<class T> void OSSafeReleaseNULL(T *&p) {
    if (p) p->release();
    p = nullptr;
}
} // namespace

#include "Target.inc"

static void run(Fault fault) {
    f = Fixture{};
    f.fault = fault;
    const Owner owner{{&f, epoch, owns, nullptr, nullptr, nullptr, nullptr}, work.family, resource, nullptr};
    Target target(owner);
    mpssRecord.Generation = fault == WrongGeneration ? epoch + 1 : epoch;
    mpssRecord.Metadata = low;
    mpssRecord.Mask = NX_MPSS_REGIONS;
    mpssRecord.Published = 1;
    assert(!target.copy(0x8bc00000, stage, 4));
    const bool started = fault == Good || fault == StopFail || fault == ShutdownFail;
    assert(target.prepare(work, stage, NX769J_MPSS_STAGE_BYTES, fault != Dry) == started);
    assert(!f.plans && !f.live);
    const bool clean = fault != Busy && fault != Interrupted && fault != Unknown &&
                       fault != StopFail && fault != ShutdownFail;
    assert(target.stop() == clean && target.stop() == clean);
    assert(f.released == f.barriers && !f.live);
    const unsigned calls[] = {15,0,0,0,0,7,7,7,7,7,7,7,10,10,14,7,7,9,15,13,14};
    const unsigned maps[] = {48,0,0,0,0,0,1,1,1,1,1,1,3,3,4,2,2,2,48,48,48};
    assert(f.calls == calls[fault] && f.mappings == maps[fault]);
    if (fault == Busy) assert(f.retries == 4 && f.sleeps == 3);
    if (fault == Interrupted) assert(f.retries == 128 && !f.sleeps);
    if (fault == Good) {
        assert(f.sleeps == 1 && f.retries == 2 && f.released == 48);
        assert(f.readback == work.copied + work.bss - 34152u + 16384u);
        printf("target %u cases %u calls %u mappings %u readback %llu\n", work.family,
               unsigned(ShutdownFail) + 1, f.calls, f.mappings, (unsigned long long)f.readback);
    }
}

static int readFile(void *ctx, uint64_t offset, void *p, size_t n) {
    auto *file = static_cast<FILE *>(ctx);
    return fseek(file, long(offset), SEEK_SET) || fread(p, 1, n, file) != n;
}
static bool hash(const void *input, size_t size, uint8_t *out) {
    return SHA384(static_cast<const uint8_t *>(input), size, out) != nullptr;
}
int main(int argc, char **argv) {
    assert(argc == 3);
    std::vector<uint8_t> data(NX769J_MPSS_STAGE_BYTES);
    stage = data.data();
    for (unsigned family = 1; family <= 2; ++family) {
        FILE *file = fopen(argv[family], "rb");
        FatVolume fat{};
        assert(file && !fat_mount(&fat, 89600u * 4096, readFile, file));
        nx769j_mpss_source source{&fat, fat_open, fat_read_run, hash};
        assert(nx769j_mpss_stage(&source, &work, data.data(), data.size()) == NxMpssOk);
        fclose(file);
        assert(work.family == family);
        for (unsigned i = 0; i <= ShutdownFail; ++i) run(Fault(i));
    }
}
