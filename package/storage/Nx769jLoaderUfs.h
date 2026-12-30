// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-testable contract for the NX769J resident-loader UFS page.
// This file intentionally contains no NX789J/SM8750 controller offsets.
#pragma once
#include <stddef.h>
#include <stdint.h>
#include <string.h>

namespace nx769j_loader_ufs {

static constexpr uint64_t SharedMagic = 0x4b434f4c42574452ULL; // "RDWBLOCK"
static constexpr uint32_t SharedVersion = 1;
static constexpr uint32_t MaxParts = 128;
static constexpr uint32_t MaxTransferBlocks = 32;
static constexpr uint32_t BlockBytes = 4096;
static constexpr uint64_t ControllerBase = 0x01d84000ULL;

enum class Op : uint32_t { Read = 0, Write = 1 };
enum class Status : int32_t {
    Ok = 0,
    Busy = -1,
    Stale = -2,
    BadRequest = -3,
    Denied = -4,
    Timeout = -5,
    RestoreFailed = -6,
    Poisoned = -7,
};

struct OwnershipProof {
    uint64_t generation;
    uint64_t controller;
    uint8_t allLunsQuiesced;
    uint8_t callbacksRetired;
    uint8_t dmaDrained;
    uint8_t reserved;
    uint32_t openFiles;
    uint32_t pendingRequests;
};

struct TransferList {
    uint32_t low;
    uint32_t high;
    uint32_t slots;
    uint32_t reserved;
};

struct Partition {
    char name[36];
    uint64_t firstLba;
    uint64_t blocks;
    uint8_t lun;
    uint8_t flags;
    uint8_t typeGuid[16];
    uint8_t uniqueGuid[16];
    uint8_t reserved[6];
};

struct Request {
    uint32_t sequence;
    uint32_t partition;
    uint64_t lba;
    uint64_t count;
    uint32_t op;
    uint32_t reserved;
} __attribute__((aligned(128)));

struct Answer {
    uint32_t sequence;
    int32_t status;
    uint64_t bytes;
    uint32_t flags;
    uint32_t reserved;
} __attribute__((aligned(128)));

struct SharedPage {
    uint64_t magic;
    uint32_t version;
    uint32_t size;
    uint32_t parts;
    uint32_t bufferBytes;
    uint64_t bufferPa;
    uint64_t generation;
    uint32_t writePartPlusOne;
    uint32_t writeFirst;
    uint32_t writeEnd;
    uint32_t reserved0;
    Request request;
    Answer answer;
    Partition part[MaxParts];
    TransferList loaderList;
    TransferList uefiList;
    uint32_t poisoned;
    uint32_t reserved1;
};

static_assert(sizeof(SharedPage) < (1u << 20), "loader page must remain bounded");
static_assert(offsetof(SharedPage, request) % 128 == 0, "request cache line");
static_assert(offsetof(SharedPage, answer) % 128 == 0, "answer cache line");

static inline bool equal(const char *a, const char *b) {
    while (*a && *b && *a == *b) { ++a; ++b; }
    return *a == *b;
}

static inline bool protectedWriteName(const char *name) {
    static const char *const denied[] = {
        "boot_a", "boot_b", "vendor_boot_a", "vendor_boot_b", "init_boot_a", "init_boot_b",
        "recovery_a", "recovery_b", "dtbo_a", "dtbo_b", "super", "metadata", "userdata",
        "modem_a", "modem_b", "efs", "fsg", "fsc", "nv", "calibration"
    };
    for (unsigned i = 0; i < sizeof(denied) / sizeof(denied[0]); ++i)
        if (equal(name, denied[i])) return true;
    return false;
}

template<class Bus>
class Model {
public:
    explicit Model(Bus &bus) : bus_(bus) { initialize(); }
    Model(const Model &) = delete;
    Model &operator=(const Model &) = delete;

private:

    void initialize() {
        memset(&page_, 0, sizeof(page_));
        page_.magic = SharedMagic;
        page_.version = SharedVersion;
        page_.size = sizeof(page_);
        armed_ = false;
        poisoned_ = false;
        busy_ = false;
        lastSequence_ = 0;
        page_.poisoned = 0;
    }

public:
    Status addPartition(const char *name, uint8_t lun, uint64_t first, uint64_t blocks) {
        if (attempted_ || !name || !name[0] || page_.parts >= MaxParts || !blocks || lun > 5 ||
            first > UINT64_MAX - (blocks - 1)) return Status::BadRequest;
        size_t length = 0;
        while (length < sizeof(Partition::name) && name[length]) ++length;
        if (length == sizeof(Partition::name)) return Status::BadRequest;
        for (unsigned i = 0; i < page_.parts; ++i)
            if (equal(page_.part[i].name, name)) return Status::BadRequest;
        Partition &p = page_.part[page_.parts++];
        memset(&p, 0, sizeof(p));
        strncpy(p.name, name, sizeof(p.name) - 1);
        p.lun = lun;
        p.firstLba = first;
        p.blocks = blocks;
        return Status::Ok;
    }

    // No runtime write extent has been authorized for the migration trial.
    // Install a verified GPT-bound policy before implementing this method.
    Status enableWriteWindow(const char *, uint64_t, uint64_t) {
        return Status::Denied;
    }

    Status prepare(uint64_t generation, const OwnershipProof &proof) {
        if (poisoned_) return Status::Poisoned;
        if (attempted_ || !generation) return Status::Stale;
        attempted_ = true;
        if (proof.generation != generation || proof.controller != ControllerBase ||
            !proof.allLunsQuiesced || !proof.callbacksRetired || !proof.dmaDrained ||
            proof.openFiles || proof.pendingRequests) return Status::Denied;
        if (bus_.controller() != ControllerBase || !bus_.idle()) return Status::Denied;
        if (!bus_.captureUefiList(page_.uefiList) || !validList(page_.uefiList))
            return Status::Denied;
        page_.loaderList = bus_.loaderList();
        if (!validList(page_.loaderList) ||
            (page_.loaderList.low == page_.uefiList.low && page_.loaderList.high == page_.uefiList.high)) return Status::Denied;
        if (!bus_.listIsUefi(page_.uefiList)) return Status::Denied;
        if (!bus_.programLoaderList(page_.loaderList) || !bus_.listIsLoader(page_.loaderList)) {
            poisoned_ = true; page_.poisoned = 1;
            // Programming may have partially changed the controller. Always try
            // restoring the captured list and retain a poisoned state.
            if (bus_.idle()) bus_.restoreUefiList(page_.uefiList);
            return Status::RestoreFailed;
        }
        page_.generation = generation;
        armed_ = true;
        return Status::Ok;
    }

    Status submit(const Request &request, uint64_t nowMs, uint64_t deadlineMs) {
        if (poisoned_) return Status::Poisoned;
        if (!armed_ || request.sequence == 0 || request.sequence <= lastSequence_) return Status::Stale;
        if (busy_) return Status::Busy;
        if (request.reserved) return Status::BadRequest;
        if (bus_.controller() != ControllerBase || !bus_.listIsLoader(page_.loaderList)) {
            poisoned_ = true; page_.poisoned = 1;
            return Status::Poisoned;
        }
        if (nowMs >= deadlineMs) {
            const Status recovered = restore();
            return recovered == Status::Ok ? Status::Timeout : recovered;
        }
        if (request.partition >= page_.parts) return Status::BadRequest;
        if (request.op != static_cast<uint32_t>(Op::Read) && request.op != static_cast<uint32_t>(Op::Write))
            return Status::BadRequest;
        if (!request.count || request.count > MaxTransferBlocks || request.lba > UINT64_MAX - request.count)
            return Status::BadRequest;
        Partition &part = page_.part[request.partition];
        if (request.lba >= part.blocks || request.count > part.blocks - request.lba) return Status::Denied;
        if (request.op == static_cast<uint32_t>(Op::Write) && !writeAllowed(request, part)) return Status::Denied;
        busy_ = true;
        page_.request = request;
        const uint64_t bytes = request.count * BlockBytes;
        const Status status = bus_.submit(request, bytes, nowMs, deadlineMs);
        page_.answer.sequence = request.sequence;
        page_.answer.status = static_cast<int32_t>(status);
        page_.answer.bytes = status == Status::Ok ? bytes : 0;
        lastSequence_ = request.sequence;
        busy_ = false;
        if (status != Status::Ok) {
            const Status recovered = restore();
            if (recovered != Status::Ok) {
                page_.answer.status = static_cast<int32_t>(recovered);
                return recovered;
            }
        }
        return status;
    }

    // Panic and reset paths must call this without allocating or sleeping.
    Status quiesce() {
        if (!armed_ && !poisoned_) return Status::Ok;
        return restore();
    }

    Status restore() {
        if (!armed_) return poisoned_ ? Status::Poisoned : Status::Ok;
        if (!bus_.listIsLoader(page_.loaderList)) { poisoned_ = true; page_.poisoned = 1; return Status::Poisoned; }
        if (!bus_.idle()) {
            poisoned_ = true; page_.poisoned = 1;
            return Status::RestoreFailed;
        }
        const bool restored = bus_.restoreUefiList(page_.uefiList);
        const bool verified = bus_.listIsUefi(page_.uefiList);
        armed_ = false;
        if (!restored || !verified) { poisoned_ = true; page_.poisoned = 1; return Status::RestoreFailed; }
        return Status::Ok;
    }

    bool armed() const { return armed_; }
    bool poisoned() const { return poisoned_; }
    const SharedPage &page() const { return page_; }

private:
    static bool validList(const TransferList &list) {
        return (list.low || list.high) && !(list.low & 1023) &&
               list.slots && list.slots <= 32 && !list.reserved;
    }
    bool writeAllowed(const Request &, const Partition &) const { return false; }

    Bus &bus_;
    SharedPage page_{};
    bool attempted_{false};
    bool armed_{false};
    bool poisoned_{false};
    bool busy_{false};
    uint32_t lastSequence_{0};
};

} // namespace nx769j_loader_ufs
