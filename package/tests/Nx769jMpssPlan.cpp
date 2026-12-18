// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../storage/Nx769jMpssPas.h"
#include <cassert>
#include <cstdio>
#include <cstring>
#include <vector>
#include <openssl/sha.h>

static nx769j_mpss_workspace work, original;
static nx_mpss::Plan plan;
static unsigned negatives;

static int readFile(void *ctx, uint64_t at, void *dst, size_t n) {
    auto *file = static_cast<FILE *>(ctx);
    return fseek(file, long(at), SEEK_SET) || fread(dst, 1, n, file) != n;
}

static bool hash(const void *data, size_t n, uint8_t *out) {
    return SHA384(static_cast<const uint8_t *>(data), n, out) != nullptr;
}

static void reject(size_t bytes = NX769J_MPSS_STAGE_BYTES) {
    memset(&plan, 0xab, sizeof(plan));
    assert(!plan.prepare(work, bytes));
    static const nx_mpss::Plan empty{};
    assert(!memcmp(&plan, &empty, sizeof(plan)));
    work = original;
    ++negatives;
}

static void change(unsigned image, unsigned offset, uint32_t value) {
    auto *where = work.mdt[image] + offset;
    assert(memcmp(where, &value, 4));
    memcpy(where, &value, 4);
    reject();
}

namespace {
using namespace nx_mpss;
// A complete session has 60 platform actions. Each failed launch must be
// a prefix of this sequence followed by cleanup of initialized contexts.
enum Step : unsigned {
    Reserve = 1, Support, DtbMetadata, ModemMetadata, DtbInit, DtbSetup, DtbCopy,
    Power, DtbAuth, ModemInit, ModemSetup, FirstCopy, LastCopy = FirstCopy + 44,
    ModemAuth, Stop, ModemDown, DtbDown
};
enum class Invalid { None, Generation, Family, Mask, Low, Published, Capacity, Source, Ownership, Revoked };
constexpr uint64_t low = NX_MPSS_HEAP_FIRST + 0x10000;
constexpr uint64_t generation = 0x123456789ULL;
constexpr uint32_t base = 0x8bc00000u;
constexpr uint8_t marker = 0xa5;

struct Target {
    const uint8_t *source;
    unsigned fault;
    bool unknown;
    Invalid invalid;
    unsigned actions = 0, copies = 0;
    size_t transferred = 0;
    std::vector<uint8_t> destination;
    std::vector<unsigned> cleanup;

    Target(const uint8_t *data, unsigned failure, bool ambiguous, Invalid bad) :
        source(data), fault(failure), unknown(ambiguous), invalid(bad) {
        // Only the successful run needs a full second private buffer.
        if (!fault && invalid == Invalid::None) destination.assign(NX769J_MPSS_STAGE_BYTES, marker);
    }

    uint64_t generation() const { return ::generation; }
    unsigned family() const { return invalid == Invalid::Family ? 3 - work.family : work.family; }
    bool owned() const {
        return invalid != Invalid::Ownership && !(invalid == Invalid::Revoked && actions >= FirstCopy);
    }

    bool action(unsigned step) {
        assert(owned());
        if (step >= Stop) cleanup.push_back(step);
        else {
            assert(cleanup.empty() && step == actions + 1);
            ++actions;
        }
        return step != fault;
    }

    bool request(Request key, uint64_t address) {
        assert(address == low);
        assert(key == Request::Reserve || key == Request::Power || key == Request::Stop);
        return action(key == Request::Reserve ? Reserve : key == Request::Power ? Power : Stop);
    }

    bool supported() { return action(Support); }

    bool metadata(uint64_t address, const uint8_t *p, size_t n) {
        const bool tree = actions == Support;
        assert(address == low + (tree ? 0 : 8192) && n == (tree ? 4620 : 8140));
        assert(p == work.mdt[tree ? NxMpssDtb : NxMpssModem]);
        assert(!memcmp(p, original.mdt[tree ? NxMpssDtb : NxMpssModem], n));
        return action(tree ? DtbMetadata : ModemMetadata);
    }

    Reply call(Command command, uint32_t id, uint64_t address, uint32_t length) {
        assert(id == 38 || id == 4);
        const bool tree = id == 38;
        unsigned step = 0;
        switch (command) {
        case Command::Init:
            assert(address == low + (tree ? 0 : 8192) && !length);
            step = tree ? DtbInit : ModemInit;
            break;
        case Command::Setup:
            assert(address == (tree ? 0x9b000000u : base) && length == (tree ? 0x4000u : 0xe200000u));
            step = tree ? DtbSetup : ModemSetup;
            break;
        case Command::Auth:
            assert(!address && !length);
            step = tree ? DtbAuth : ModemAuth;
            break;
        case Command::Shutdown:
            assert(!address && !length);
            step = tree ? DtbDown : ModemDown;
            break;
        default: assert(false);
        }
        if (action(step)) return Reply::Accepted;
        return unknown ? Reply::Unknown : Reply::Rejected;
    }

    // Read the original program headers independently of the plan under test.
    bool copy(uint64_t address, const uint8_t *p, size_t size) {
        assert(copies < 46);
        const bool tree = !copies;
        const unsigned index = tree ? 0 : copies - 1;
        uint32_t fields[8];
        memcpy(fields, original.mdt[tree ? NxMpssDtb : NxMpssModem] + 84 + 32 * index, sizeof(fields));
        assert(fields[0] == 1 && address == fields[3] && size == fields[5]);
        assert(address >= base && address - base + size <= NX769J_MPSS_STAGE_BYTES);
        const size_t offset = address - base;
        assert(p == source + offset);
        if (!action(tree ? DtbCopy : FirstCopy + index)) return false;
        if (!destination.empty()) memcpy(destination.data() + offset, p, size);
        transferred += size;
        ++copies;
        return true;
    }

    void verify() const {
        assert(copies == 46 && transferred == (work.family == 1 ? 235085484u : 235392684u));
        if (destination.empty()) return;
        size_t cursor = 0;
        // Check every gap, both end paddings and the entire IPA reservation.
        for (unsigned image : {NxMpssModem, NxMpssDtb}) {
            unsigned count = image == NxMpssModem ? 45 : 1;
            for (unsigned i = 0; i < count; ++i) {
                uint32_t fields[8];
                memcpy(fields, original.mdt[image] + 84 + i * 32, sizeof(fields));
                size_t offset = fields[3] - base;
                assert(offset >= cursor && offset + fields[5] <= destination.size());
                while (cursor < offset) assert(destination[cursor++] == marker);
                assert(!memcmp(destination.data() + offset, source + offset, fields[5]));
                cursor = offset + fields[4];
                while (cursor < offset + fields[5]) assert(!destination[cursor++]);
            }
        }
        while (cursor < destination.size()) assert(destination[cursor++] == marker);
    }
};

static void exercise(const uint8_t *data, unsigned fault, bool unknown, Invalid invalid) {
    NX_MPSS_RECORD record{NX_MPSS_TAG, 0, 0, 0, 0};
    assert(NxMpssPublish(&record, generation, low, NX_MPSS_REGIONS));
    if (invalid == Invalid::Generation) record.Generation ^= 1ull << 32;
    if (invalid == Invalid::Mask) record.Mask ^= 1;
    if (invalid == Invalid::Low) record.Metadata = 0x8a200000;
    if (invalid == Invalid::Published) record.Published = 0;
    Target target(data, fault, unknown, invalid);
    Session session;
    const bool valid = invalid == Invalid::None;
    const bool launched = valid && (!fault || fault >= Stop);
    const bool revoked = invalid == Invalid::Revoked;
    const bool ambiguous = unknown && fault < Stop;
    const bool dtb = revoked || (valid && (!fault || fault > DtbInit));
    const bool modem = revoked || (valid && (!fault || fault > ModemInit));
    const size_t bytes = NX769J_MPSS_STAGE_BYTES - (invalid == Invalid::Capacity);
    const auto *source = invalid == Invalid::Source ? nullptr : data;
    assert(!session.pinned());
    assert(session.launch(target, record, work, source, bytes, plan) == launched);
    assert(session.pinned() == (dtb || ambiguous));
    assert(!session.launch(target, record, work, data, NX769J_MPSS_STAGE_BYTES, plan));
    const unsigned expected = launched ? unsigned(ModemAuth) : valid ? fault : revoked ? unsigned(FirstCopy) : 0;
    assert(target.actions == expected && target.cleanup.empty());
    if (launched) target.verify();
    std::vector<unsigned> cleanup;
    if (launched) cleanup.push_back(Stop);
    if (!ambiguous && !revoked && fault != Stop) {
        if (modem) cleanup.push_back(ModemDown);
        if (dtb && fault != ModemDown) cleanup.push_back(DtbDown);
    }
    const bool clean = !ambiguous && !revoked && fault < Stop;
    assert(session.stop(target) == clean && session.pinned() == !clean);
    assert(session.stop(target) == clean && session.pinned() == !clean);
    assert(!session.launch(target, record, work, data, NX769J_MPSS_STAGE_BYTES, plan));
    assert(target.actions == expected && target.cleanup == cleanup && !memcmp(&work, &original, sizeof(work)));
}

static void sessions(const uint8_t *data) {
    unsigned cases = 0;
    for (unsigned fault = 0; fault <= DtbDown; ++fault) {
        exercise(data, fault, false, Invalid::None);
        ++cases;
    }
    for (unsigned step : {DtbInit, DtbSetup, DtbAuth, ModemInit, ModemSetup, ModemAuth, ModemDown, DtbDown}) {
        exercise(data, step, true, Invalid::None);
        ++cases;
    }
    for (Invalid bad : {Invalid::Generation, Invalid::Family, Invalid::Mask, Invalid::Low, Invalid::Published,
                        Invalid::Capacity, Invalid::Source, Invalid::Ownership, Invalid::Revoked}) {
        exercise(data, 0, false, bad);
        ++cases;
    }
    printf("PAS %u cases %u spans 46 bytes %u\n", work.family, cases, work.copied + work.bss - 34152);
}
} // namespace

static void check(unsigned family, const char *path) {
    auto *file = fopen(path, "rb");
    FatVolume fat{};
    assert(file && !fat_mount(&fat, 89600u * 4096, readFile, file));
    nx769j_mpss_source source{&fat, fat_open, fat_read_run, hash};
    std::vector<uint8_t> data(NX769J_MPSS_STAGE_BYTES);
    assert(nx769j_mpss_stage(&source, &work, data.data(), data.size()) == NxMpssOk);
    fclose(file);
    original = work;
    assert(work.family == family && plan.prepare(work, data.size()));
    const auto &d = plan.dtb;
    const auto &m = plan.modem;
    assert(d.id == 38 && d.base == 0x9b000000 && d.reserved == 0x80000 && d.count == 1 &&
           d.metadataBytes == 4620 && d.span == 0x4000 && !d.loads[0].offset && d.loads[0].size == 15652);
    assert(m.id == 4 && m.base == 0x8bc00000 && m.reserved == 0xf400000 && m.count == 45 &&
           m.metadataBytes == 8140 && m.span == 0xe200000 && !m.loads[0].offset);
    for (unsigned i = 0; i < m.count; ++i) {
        uint32_t words[8];
        memcpy(words, work.mdt[NxMpssModem] + 84 + i * 32, sizeof(words));
        assert(m.loads[i].offset == words[3] - 0x8bc00000 && m.loads[i].size == words[5]);
        if (i) assert(m.loads[i-1].offset + m.loads[i-1].size <= m.loads[i].offset);
    }
    assert(m.loads[44].offset + m.loads[44].size == m.span && m.loads[44].size == 27750400);
    reject(data.size() - 1);
    reject(data.size() + 1);
    work.family = 0; reject();
    work.family = 3 - family; reject();
    --work.loads; reject();
    --work.program; reject();
    --work.image; reject();
    --work.copied; reject();
    --work.bss; reject();
    --work.mdt_bytes[0]; reject();
    for (unsigned image : {1u, 2u}) {
        const unsigned prefix = image == 1 ? 148 : 1556;
        const unsigned sig = prefix + 288 + (image == 1 ? 3 : 47) * 48;
        --work.mdt_bytes[image]; reject();
        for (unsigned pos : {0u, 24u, 28u, 40u, 44u, 68u, 76u, 84u, 104u, 108u, prefix - 8,
                             prefix + 4, prefix + 20, prefix + 32, sig, sig + 104})
            change(image, pos, 0);
        change(image, sig - 4, 1);
        change(image, work.mdt_bytes[image] - 576, 0);
    }
    change(2, 24, 0x8a200000);
    change(2, 96, 0x8a200000);
    change(2, 128, 0x8bc00000); // physical alias
    change(2, 124, 0xfb000000); // virtual alias
    change(2, 120, 0x3000); // file alias
    change(2, 160, 0x8bc00000); // unsorted
    change(2, 100, 4097);
    change(2, 104, 0xffffffff);
    change(2, 96 + 44 * 32, 0x9b000000);
    change(2, 104 + 44 * 32, 4096);
    assert(!memcmp(&work, &original, sizeof(work)));
    assert(plan.prepare(work, data.size()));
    printf("family %u DTB %u/%x MPSS %u/%x\n", family, d.count, d.span, m.count, m.span);
    sessions(data.data());
}

int main(int argc, char **argv) {
    assert(argc == 3);
    check(1, argv[1]);
    check(2, argv[2]);
    printf("rejected %u\n", negatives);
}
