// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host XNU and PAS fixtures. Worker.inc is the production worker.
// All SMEM reads, stores and doorbells are confined to this process.
#include <cassert>
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <new>
#include "../../firmware/charger/owner/NxMpssRecord.h"
#include "../battery/transport/SmemArbiter.h"
#include "../battery/adsp/Drv2.h"
#include "Nx769jMpssHandoff.h"
#include "Nx769jModemPolicy.h"

extern "C" {
volatile uint32_t native_ufs_blocks_published;
volatile int native_gpu_addon_stage;
}
unsigned nx769j_smem::localOwner;
nx769j_power::Drv2 nx769j_power::appsDrv2{};

namespace {
enum Fault {
    NoOwner, Spawn, ReaderAlloc, Mount, MetadataAlloc, ImageAlloc, InvalidStage,
    MissingLoad, Seal, Family, Denied, Revoked, AlreadyHigh, Launch, ReadyTimeout,
    ChannelTimeout, DmsTimeout, LinkLost, Shutdown, ColdPeer, ReusedItem, ReplacedPart, AddonTimeout, ReadTimeout,
    BoardMap, BoardAlias, BoardStolen, BoardBusy, BoardRevoked, BoardFamily, BoardPass
};
struct Fixture {
    Fault fault;
    uint32_t property;
    bool present, sealed, cold, active;
    unsigned starts, terminated, released, waits, mapped, mapsLive, commands, grants;
    unsigned launches, shutdowns, writes, kicks, fast, slow, hashes, yields;
    void *reader, *metadata;
    uintptr_t memory;
    uint64_t now, begin;
} f;

constexpr uint32_t RingBytes = 512;
uint32_t smem[0x200000 / 4], slave, desc, tx, rx;
uint32_t ipcc[1024], tcsr[1024];
constexpr uint32_t Master = 4096 + 32 + 16;
uint8_t image[(4u << 20) + 1]; // Stub Reader only addresses the first chunk and one byte.
uint32_t &word(uint32_t at) {
    assert(at < sizeof(smem) && !(at & 3));
    return smem[at / 4];
}
uint32_t item(uint32_t id, uint32_t bytes) {
    const uint32_t at = 4096 + word(4108);
    word(at) = (id << 16) | 0xa5a5;
    word(at + 4) = (bytes + 7) & ~7u;
    word(at + 8) = word(at + 4) - bytes;
    word(4108) += 16 + word(at + 4);
    return at + 16;
}
void initSmem() {
    memset(smem, 0, sizeof(smem));
    const uint32_t toc = sizeof(smem) - 4096;
    word(toc) = 0x434f5424;
    word(toc + 4) = word(toc + 8) = 1;
    word(toc + 32) = 4096;
    word(toc + 36) = word(4104) = word(4112) = 8192;
    word(toc + 44) = word(4100) = 1 << 16;
    word(toc + 48) = 64;
    word(4096) = 0x54525024;
    word(4108) = 32;
    if (f.fault >= BoardMap) {
        word(toc + 36) = word(4104) = word(4112) = 0x20000;
        memset(ipcc, 0, sizeof(ipcc));
        tcsr[0] = f.fault == BoardBusy;
        return;
    }
    const auto input = item(f.fault == ColdPeer || f.fault == ReusedItem || f.fault == ReplacedPart ? 436 : 435, 340);
    word(input) = 0x504d5324;
    word(input + 4) = 0x101;
    word(input + 8) = 1;
    word(input + 12) = (1u << 16) | 16;
    memcpy(&word(input + 20), "slave-kernel", 13);
    slave = input + 36;
    desc = item(478, 32);
    tx = item(479, RingBytes);
    rx = item(480, RingBytes);
    if (f.fault == AlreadyHigh) word(slave) = 2;
}

int owns(void *ctx, uint64_t generation, const nx769j_mpss_rings *rings) {
    assert(ctx == &f && generation == 42 && f.sealed && !f.shutdowns);
    if (rings) {
        assert(rings->descriptor == desc && rings->rx == rx && rings->tx == tx);
        assert(rings->rx_size == RingBytes && rings->tx_size == RingBytes);
    } else if (!f.launches) {
        ++f.grants;
        if (f.fault == Denied || (f.fault == Revoked && f.cold)) return -EACCES;
    }
    return 1;
}
int read32(void *ctx, uint32_t at, uint32_t *v) {
    assert(ctx == &f && f.grants && !f.shutdowns);
    *v = word(at);
    if (at == 4108 && (f.fault == ColdPeer || f.fault == ReusedItem || f.fault == ReplacedPart))
        f.cold = true;
    if (at == slave && !f.launches && !*v) f.cold = true;
    return 1;
}
int write32(void *ctx, uint32_t at, uint32_t value) {
    assert(ctx == &f && f.active && word(slave) == 2);
    assert((at >= tx && at < tx + RingBytes) || at == desc + 4 || at == desc + 8);
    ++f.writes;
    word(at) = value;
    return 1;
}
int kick(void *ctx, uint32_t client, uint32_t signal) {
    assert(ctx == &f && f.active && f.writes && client == 2 && !signal);
    ++f.kicks;
    return 1;
}
bool launch(void *ctx, const nx769j_mpss_workspace *work, const uint8_t *data, size_t bytes) {
    assert(ctx == &f && f.sealed && f.cold && f.grants >= 3 && !word(slave));
    assert(work == f.metadata && work->loads == 49 && work->family == 1 && !f.reader);
    assert(data == image && bytes == NX769J_MPSS_STAGE_BYTES && f.memory);
    assert(!f.launches++ && !f.shutdowns && !f.writes);
    f.begin = f.now;
    if (f.fault == Launch) return false;
    f.active = true;
    if (f.fault == ReadyTimeout) return true;
    if (f.fault == ReusedItem) {
        word(slave - 36 - 16) = (435u << 16) | 0xa5a5;
    } else if (f.fault == ColdPeer || f.fault == ReplacedPart) {
        const auto fresh = item(435, 340);
        memcpy(&word(fresh), &word(slave - 36), 340);
        slave = fresh + 36;
        if (f.fault == ReplacedPart) word(sizeof(smem) - 4096 + 48) = 128;
    }
    word(slave) = 2;
    if (f.fault == ChannelTimeout) return true;
    // Independent modem bytes for VERSION, IPCRTR OPEN, OPEN_ACK, INTENT
    // and QRTR NEW_SERVER. Omitting NEW_SERVER leaves the DMS timer running.
    constexpr uint32_t peer = 37u << 16;
    const uint32_t frames[] = {
        1u << 16, 1, peer | 2, 7, 0x52435049, 0x5254, (1u << 16) | 4, 0,
        peer | 5, 3, 52, 19, 64, 21, 64, 23,
        peer | 9, 1, 52, 0, 1, 4, 0, 0xfffffffeu, 0, 20, 1, 0xfffffffeu,
        4, 2, 1, 0, 0x22, 0
    };
    word(desc + 12) = f.fault == DmsTimeout ? 16 * 4 : sizeof(frames);
    memcpy(&word(rx), frames, word(desc + 12));
    return true;
}
bool shutdownOwner(void *ctx) {
    assert(ctx == &f && !f.shutdowns++ && !f.memory && !f.reader && !f.metadata);
    nx769j_mpss_status s{};
    assert(nx769j_mpss_link_poll(f.now, &s) == ENOTCONN);
    f.active = false;
    return f.fault != Shutdown;
}
bool resource(void *, nx_mpss::Request, const nx769j_baseband_contract *, uint64_t) {
    assert(f.fault == BoardPass && f.sealed && !preempt);
    ++f.grants;
    return true;
}
bool live(void *ctx, uint64_t generation) {
    assert(ctx == &f && generation == 42 && !f.shutdowns);
    return f.fault != BoardRevoked || !f.sealed;
}
const nx_mpss::Owner ownerFixture{{&f, 42, owns, read32, write32, kick, nullptr}, 1, resource, shutdownOwner};

using vm_offset_t = uintptr_t;
using kma_flags_t = unsigned;
using thread_t = Fixture *;
using wait_result_t = int;
constexpr int KERN_SUCCESS = 0, KMA_KOBJECT = 1, KMA_DATA = 2, KMA_NOPAGEWAIT = 4,
              VM_KERN_MEMORY_IOKIT = 8, VM_PROT_READ = 1, TRUE = 1, kernel_map = 5,
              kIOMapAnywhere = 1, kIOMapReadOnly = 2, kIOMapInhibitCache = 4;

bool PE_get_default(const char *key, void *out, size_t bytes) {
    assert(!strcmp(key, "nx769j-mpss-stage") && bytes == sizeof(f.property));
    if (f.present) memcpy(out, &f.property, bytes);
    return f.present;
}
uint64_t mach_absolute_time() { return f.now * 1000000; }
void absolutetime_to_nanoseconds(uint64_t t, uint64_t *ns) { *ns = t; }
void IOSleep(unsigned ms) {
    f.now += ms;
    assert(f.now <= 185000);
    if (ms == 500) {
        assert(!f.reader && !f.active && f.waits < 240);
        if (++f.waits == 2 && f.fault != AddonTimeout) native_gpu_addon_stage = 1;
    } else if (ms == 100) {
        assert(f.fault == NoOwner && f.mapsLive == 1);
    } else if (ms == 1) {
        if (f.fault == BoardPass && f.active) {
            assert(!preempt && word(Master + 36) == 1 && ipcc[3] == 0x20002);
            word(slave) = 8;
            return;
        }
        assert(f.reader && !f.active);
        ++f.yields;
    } else {
        if (f.fault == BoardPass) {
            assert(ms == 5 && f.active && !f.memory && !preempt);
            ++f.fast;
            word(slave) = 0;
            return;
        }
        assert(f.active && !f.memory && !f.metadata && !f.reader);
        if (ms == 5) ++f.fast;
        else {
            assert(ms == 20 && f.slow++ == 0 && f.kicks);
            word(slave) = 0; // Drop Ready after DMS discovery.
        }
    }
}
thread_t current_thread() { return &f; }
void thread_terminate(thread_t t) {
    assert(t == &f && !f.terminated++ && (f.shutdowns || f.fault == NoOwner));
}
void thread_deallocate(thread_t t) { assert(t == &f && !f.released++); }
int kernel_thread_start(void (*fn)(void *, wait_result_t), void *arg, thread_t *out) {
    assert(!arg && !*out && !f.starts++);
    if (f.fault == Spawn) return EAGAIN;
    *out = &f;
    fn(nullptr, 0);
    return KERN_SUCCESS;
}

struct IOMemoryMap {
    uint64_t pa;
    uintptr_t getVirtualAddress() const {
        return reinterpret_cast<uintptr_t>(pa == 0x81d00000 ? smem : pa == 0x406000 ? ipcc : tcsr);
    }
    uint64_t getPhysicalAddress() const { return pa + (f.fault == BoardAlias && pa == 0x406000 ? 4096 : 0); }
    size_t getLength() const { return pa == 0x81d00000 ? sizeof(smem) : 4096; }
};
struct IODeviceMemory {
    uint64_t pa;
    static IODeviceMemory *withRange(uint64_t base, size_t n) {
        static IODeviceMemory memory;
        if (base == 0x81c60000) {
            assert(n == 0x20000 && f.fault == NoOwner);
            return nullptr; // No command database in the passive fixture.
        }
        if (f.fault != NoOwner) assert(f.fault >= BoardMap && f.sealed && !preempt);
        if (base == 0x81d00000) assert(n == sizeof(smem));
        else assert((base == 0x406000 || base == 0x1f43000) && n == 4096 && f.fault >= BoardMap);
        memory.pa = base;
        ++f.mapsLive;
        return &memory;
    }
    IOMemoryMap *map(int flags) {
        static IOMemoryMap mappings[3];
        auto &mapping = mappings[f.mapped];
        assert(flags == (kIOMapAnywhere | (f.fault == NoOwner ? kIOMapReadOnly : 0) | kIOMapInhibitCache));
        if (f.fault == BoardMap && pa == 0x1f43000) return nullptr;
        mapping.pa = pa;
        ++f.mapped;
        ++f.mapsLive;
        return &mapping;
    }
};
template<class T> void OSSafeReleaseNULL(T *&v) { assert(v && f.mapsLive); --f.mapsLive; v = nullptr; }

void *IOMallocData(size_t n) {
    assert(n == sizeof(nx769j_mpss_workspace) && !f.metadata);
    if (f.fault == MetadataAlloc) return nullptr;
    return f.metadata = new nx769j_mpss_workspace{};
}
void IOFreeData(void *p, size_t n) {
    assert(n == sizeof(nx769j_mpss_workspace) && p && p == f.metadata && !f.memory);
    delete static_cast<nx769j_mpss_workspace *>(p);
    f.metadata = nullptr;
}
int kmem_alloc(int map, vm_offset_t *memory, size_t n, kma_flags_t flags, int tag) {
    assert(f.fault != NoOwner);
    assert(map == kernel_map && !*memory && n == NX769J_MPSS_STAGE_BYTES && f.metadata);
    assert(flags == (KMA_KOBJECT | KMA_DATA | KMA_NOPAGEWAIT) && tag == VM_KERN_MEMORY_IOKIT);
    if (f.fault == ImageAlloc) return ENOMEM;
    *memory = f.memory = reinterpret_cast<uintptr_t>(image);
    return KERN_SUCCESS;
}
int mach_vm_protect(int map, vm_offset_t at, size_t n, int maximum, int protection) {
    assert(map == kernel_map && at == f.memory && n == NX769J_MPSS_STAGE_BYTES);
    assert(maximum == TRUE && protection == VM_PROT_READ && f.hashes == 2);
    assert(f.fault != MissingLoad && f.fault != InvalidStage);
    if (f.fault == Seal) return EACCES;
    f.sealed = true;
    return KERN_SUCCESS;
}
void kmem_free(int map, vm_offset_t at, size_t n) {
    assert(map == kernel_map && at && at == f.memory && n == NX769J_MPSS_STAGE_BYTES);
    f.memory = 0;
}
struct SHA384_CTX { size_t seen; };
void SHA384_Init(SHA384_CTX *sha) { sha->seen = 0; }
void SHA384_Update(SHA384_CTX *sha, const uint8_t *p, size_t count) {
    assert(p == image + sha->seen && count == (sha->seen ? 1 : 4u << 20));
    sha->seen += count;
    ++f.hashes;
}
void SHA384_Final(uint8_t *out, SHA384_CTX *sha) {
    assert(sha->seen == sizeof(image));
    memset(out, 0, 48);
}
} // namespace

extern "C" int native_ufs_part_read(uint32_t lun, uint64_t at, uint32_t n, void *out) {
    assert(lun == 4 && n == 16 && at == nx_modem::First && out && !f.active);
    ++f.commands;
    return f.fault != Mount;
}

namespace nx_mpss {
static volatile NX_MPSS_RECORD mpssRecord{NX_MPSS_TAG, 42, NX_MPSS_HEAP_FIRST, NX_MPSS_REGIONS, 1};
struct Target {
    const Owner &owner;
    explicit Target(const Owner &p) : owner(p) {}
    bool prepare(const nx769j_mpss_workspace &w, const uint8_t *data, size_t bytes, bool submit) {
        if (f.fault >= BoardMap) {
            assert(submit == (f.fault == BoardPass));
            if (!submit) return false;
            assert(!preempt && !tcsr[0] && word(Master) == 0x504d5324 && ipcc[3] == 0x20002);
            assert(owner.request(owner.edge.context, Request::Reserve, &nx769j_baseband_sm8650, mpssRecord.Metadata));
            assert(owner.request(owner.edge.context, Request::Power, &nx769j_baseband_sm8650, mpssRecord.Metadata));
            const auto remote = item(435, 340);
            word(remote) = 0x504d5324;
            word(remote + 4) = 0x101;
            word(remote + 8) = 1;
            word(remote + 12) = 0x10010;
            memcpy(&word(remote + 20), "slave-kernel", 13);
            slave = remote + 36;
            word(slave) = 2;
            rx = item(480, RingBytes);
            f.active = true;
            ++f.launches;
            return true;
        }
        return submit && launch(owner.edge.context, &w, data, bytes);
    }
    bool stop() {
        if (f.fault != BoardPass) return true;
        assert(owner.request(owner.edge.context, Request::Stop, &nx769j_baseband_sm8650, mpssRecord.Metadata));
        return !word(Master + 36) && word(slave) == 8;
    }
};
struct Reader {
    unsigned phase, commands, blocks;
    bool mount(void *ctx, bool (*read)(void *, uint32_t, uint32_t, uint32_t, void *)) {
        assert(!phase && f.reader == this);
        assert(!read(ctx, 0, 1, 1, image) && !read(ctx, 4, 1, 17, image));
        if (f.fault == ReadTimeout) f.now += 60001;
        for (unsigned i = 0; i < 17; i++) {
            if (!read(ctx, 4, nx_modem::First, 16, image)) return false;
            ++commands;
            blocks += 16;
        }
        assert(f.yields == 1);
        phase = 1;
        return true;
    }
    nx769j_mpss_result inventory(nx769j_mpss_workspace *w, bool (*hash)(const void *, size_t, uint8_t *)) {
        assert(f.fault == NoOwner && phase && w == f.metadata && hash && !f.memory);
        w->family = 1;
        return NxMpssOk;
    }
    nx769j_mpss_result stage(nx769j_mpss_workspace *w, uint8_t *memory, size_t n,
                             bool (*hash)(const void *, size_t, uint8_t *)) {
        assert(phase && n == NX769J_MPSS_STAGE_BYTES && memory == image && w == f.metadata);
        uint8_t digest[48];
        assert(hash(memory, sizeof(image), digest) && f.yields == 2);
        w->loads = f.fault == MissingLoad ? 48 : 49;
        w->family = f.fault == Family ? 2 : 1;
        return f.fault == InvalidStage ? NxMpssDigest : NxMpssOk;
    }
};
} // namespace nx_mpss

void *IOMallocZero(size_t n) {
    assert(n == sizeof(nx_mpss::Reader) && !f.reader);
    if (f.fault == ReaderAlloc) return nullptr;
    return f.reader = new nx_mpss::Reader{};
}
void IOFree(void *p, size_t n) {
    assert(n == sizeof(nx_mpss::Reader) && p && p == f.reader);
    delete static_cast<nx_mpss::Reader *>(p);
    f.reader = nullptr;
}

#include "Worker.inc"

static void run(Fault fault) {
    // Reset the translation unit only between independent simulated boots.
    nx_mpss::state = nx_mpss::Empty;
    nx_mpss::owner = {};
    new (&nx_mpss::board) nx_mpss::Board{};
    f = {};
    f.fault = fault;
    initSmem();
    native_ufs_blocks_published = 2;
    native_gpu_addon_stage = 0;
    auto invalid = ownerFixture;
    invalid.edge.generation = 0;
    assert(!nx_mpss::install(invalid));
    invalid = ownerFixture;
    invalid.shutdown = nullptr;
    assert(!nx_mpss::install(invalid));
    if (fault >= BoardMap) {
        nx_mpss::Platform p{&f, 42, fault == BoardFamily ? 2u : 1u, live, resource, shutdownOwner};
        nx_mpss::mpssRecord.Generation = 41;
        assert(!nx_mpss::install(p));
        nx_mpss::mpssRecord.Generation = 42;
        assert(nx_mpss::install(p) && !nx_mpss::install(p));
        if (fault == BoardStolen) nx_mpss::mpssRecord.Generation = 43;
    } else if (fault != NoOwner) {
        assert(nx_mpss::install(ownerFixture));
        assert(!nx_mpss::install(ownerFixture));
    }
    nx_mpss::start(); // missing property
    f.present = true;
    f.property = 2;
    nx_mpss::start();
    f.property = 1;
    native_ufs_blocks_published = 1;
    nx_mpss::start();
    assert(!f.starts && !f.shutdowns);
    native_ufs_blocks_published = 2;
    nx_mpss::start();
    nx_mpss::start();
    assert(f.starts == 1 && !nx_mpss::install(ownerFixture));
    assert(f.shutdowns == unsigned(fault != NoOwner) && !f.active);
    assert(f.terminated == unsigned(fault != Spawn) && f.released == f.terminated);
    assert(!f.reader && !f.metadata && !f.memory && !f.mapsLive);
    if (fault >= BoardMap) {
        assert(!preempt && !nx769j_smem::localOwner && tcsr[0] == unsigned(fault == BoardBusy));
        if (fault == BoardPass) {
            assert(f.launches == 1 && f.grants == 3 && f.fast == 1 && ipcc[3] == 0x20002);
        } else {
            assert(!f.launches && !f.grants && !ipcc[3] && word(4108) == 32);
            if (fault == BoardRevoked || fault == BoardFamily || fault == BoardStolen) assert(!f.mapped);
        }
        return;
    }
    assert(f.waits == (fault == Spawn ? 0u : fault == AddonTimeout ? 240u : 2u));
    assert(f.launches == unsigned(fault >= Launch && fault <= AddonTimeout));
    if (!f.launches || fault == Launch) assert(!f.writes && !f.kicks);
    if (fault == NoOwner) assert(f.mapped == 1 && !f.sealed && !f.grants);
    if (fault == Denied) assert(f.grants == 1 && !f.cold);
    if (fault == Revoked) assert(f.cold && f.grants == 3);
    if (fault == ReadTimeout) assert(!f.commands);
    if (fault == ReadyTimeout) assert(f.now - f.begin == 30005 && !f.kicks);
    if (fault == ChannelTimeout) assert(f.now - f.begin == 45005 && f.kicks == 1);
    if (fault == DmsTimeout) assert(f.now - f.begin == 60005 && f.kicks > 1);
    if (fault == ReusedItem || fault == ReplacedPart)
        assert(!f.writes && !f.kicks && !f.fast && !f.slow);
    if (fault == LinkLost || fault == Shutdown || fault == AddonTimeout || fault == ColdPeer)
        assert(f.now - f.begin == 20 && f.slow == 1 && !f.fast);
}

int main() {
    for (int i = NoOwner; i <= BoardPass; ++i) run(Fault(i));
    printf("PASS: MPSS worker lifecycle, %u cases\n", unsigned(BoardPass) + 1);
}
