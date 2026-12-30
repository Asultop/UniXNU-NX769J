// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jLoaderUfs.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
using namespace nx769j_loader_ufs;

struct Bus {
    uint64_t base = ControllerBase;
    TransferList uefi{0x1000, 0, 1, 0};
    TransferList loader{0x2000, 0, 31, 0};
    TransferList current{0x1000, 0, 1, 0};
    unsigned captures = 0, programs = 0, restores = 0, submits = 0;
    Status result = Status::Ok;
    bool restoreOk = true, isIdle = true, programOk = true;
    bool idle() const { return isIdle; }

    uint64_t controller() const { return base; }
    bool captureUefiList(TransferList &out) { ++captures; out = uefi; return true; }
    TransferList loaderList() const { return loader; }
    bool programLoaderList(const TransferList &list) { ++programs; current = list; return programOk; }
    bool listIsLoader(const TransferList &list) const { return current.low == list.low && current.high == list.high; }
    bool listIsUefi(const TransferList &list) const { return current.low == list.low && current.high == list.high; }
    bool restoreUefiList(const TransferList &list) { ++restores; if (restoreOk) current = list; return restoreOk; }
    Status submit(const Request &, uint64_t, uint64_t, uint64_t) { ++submits; return result; }
};

static OwnershipProof proof(uint64_t generation = 7) {
    OwnershipProof p{};
    p.generation = generation;
    p.controller = ControllerBase;
    p.allLunsQuiesced = 1;
    p.callbacksRetired = 1;
    p.dmaDrained = 1;
    return p;
}

static Request request(uint32_t seq, uint32_t part, uint64_t lba, uint64_t count, Op op) {
    Request r{};
    r.sequence = seq; r.partition = part; r.lba = lba; r.count = count;
    r.op = static_cast<uint32_t>(op);
    return r;
}

static void populated(Model<Bus> &model) {
    assert(model.addPartition("unixnu", 0, 115613440ULL, 8388608ULL) == Status::Ok);
    assert(model.addPartition("boot_b", 0, 3702480ULL, 196608ULL) == Status::Ok);
    assert(model.addPartition("recovery_a", 0, 2511920ULL, 204800ULL) == Status::Ok);
    assert(model.addPartition("userdata", 0, 3302184ULL, 115611255ULL) == Status::Ok);
    assert(model.addPartition("modem_a", 4, 4614ULL, 89600ULL) == Status::Ok);
    assert(model.addPartition("unit5", 5, 0, 1024ULL) == Status::Ok);
}

static void ownership_and_restore() {
    Bus bus;
    Model<Bus> model(bus);
    populated(model);
    assert(model.prepare(7, proof()) == Status::Ok && model.armed());
    assert(bus.programs == 1 && bus.captures == 1);
    assert(model.submit(request(1, 0, 0, 1, Op::Read), 0, 1000) == Status::Ok);
    assert(model.page().answer.sequence == 1 && model.page().answer.bytes == 4096);
    assert(model.submit(request(2, 0, 1, 1, Op::Read), 0, 1000) == Status::Ok);
    assert(model.quiesce() == Status::Ok && !model.armed() && bus.restores == 1);
    assert(bus.current.low == bus.uefi.low);
    assert(model.submit(request(3, 0, 0, 1, Op::Read), 0, 1000) == Status::Stale);

    Bus badBase; badBase.base = 0x01d85000;
    Model<Bus> rejected(badBase);
    populated(rejected);
    assert(rejected.prepare(7, proof()) == Status::Denied);
}

static void request_validation_and_write_policy() {
    Bus bus;
    Model<Bus> model(bus);
    populated(model);
    assert(model.prepare(7, proof()) == Status::Ok);
    assert(model.submit(request(0, 0, 0, 1, Op::Read), 0, 1000) == Status::Stale);
    assert(model.submit(request(1, 0, 0, 0, Op::Read), 0, 1000) == Status::BadRequest);
    assert(model.submit(request(2, 0, 0, MaxTransferBlocks + 1, Op::Read), 0, 1000) == Status::BadRequest);
    assert(model.submit(request(3, 0, 8388607, 2, Op::Read), 0, 1000) == Status::Denied);
    assert(model.submit(request(4, 5, 0, 1, Op::Write), 0, 1000) == Status::Denied);
    assert(model.submit(request(5, 1, 0, 1, Op::Write), 0, 1000) == Status::Denied);
    assert(model.submit(request(6, 2, 0, 1, Op::Write), 0, 1000) == Status::Denied);
    assert(model.submit(request(7, 3, 0, 1, Op::Write), 0, 1000) == Status::Denied);
    assert(model.submit(request(8, 4, 0, 1, Op::Write), 0, 1000) == Status::Denied);
    assert(model.submit(request(9, 0, 0, 1, Op::Write), 0, 1000) == Status::Denied);
    assert(model.enableWriteWindow("unit5", 0, 1) == Status::Denied);
    assert(model.enableWriteWindow("boot_b", 0, 1) == Status::Denied);
    assert(model.enableWriteWindow("unixnu", 100, 16) == Status::Denied);
    assert(model.submit(request(10, 0, 99, 1, Op::Write), 0, 1000) == Status::Denied);
    assert(model.submit(request(11, 0, 100, 16, Op::Write), 0, 1000) == Status::Denied);
    assert(model.submit(request(12, 0, 116, 1, Op::Write), 0, 1000) == Status::Denied);
    assert(model.submit(request(13, 0, 1, 1, Op::Read), 0, 1000) == Status::Ok);
}

static void timeout_and_restore_failure() {
    Bus bus;
    Model<Bus> model(bus);
    populated(model);
    assert(model.prepare(7, proof()) == Status::Ok);
    bus.result = Status::Timeout;
    assert(model.submit(request(1, 0, 0, 1, Op::Read), 0, 1000) == Status::Timeout);
    assert(bus.restores == 1 && !model.poisoned());
    bus.result = Status::Ok;
    assert(model.submit(request(2, 0, 0, 1, Op::Read), 0, 1000) == Status::Stale);

    Bus fail;
    Model<Bus> failed(fail);
    populated(failed);
    assert(failed.prepare(7, proof()) == Status::Ok);
    fail.restoreOk = false;
    assert(failed.quiesce() == Status::RestoreFailed && failed.poisoned());
    assert(failed.submit(request(3, 0, 0, 1, Op::Read), 0, 1000) == Status::Poisoned);

    Bus lost;
    Model<Bus> lostModel(lost);
    populated(lostModel);
    assert(lostModel.prepare(7, proof()) == Status::Ok);
    lost.current.low = 0x9999;
    assert(lostModel.quiesce() == Status::Poisoned && lostModel.poisoned());
}

static void takeover_failures() {
    Bus busy;
    busy.isIdle = false;
    Model<Bus> waiting(busy);
    populated(waiting);
    assert(waiting.prepare(7, proof()) == Status::Denied && busy.programs == 0);

    Bus partial;
    partial.programOk = false;
    Model<Bus> stopped(partial);
    populated(stopped);
    assert(stopped.prepare(7, proof()) == Status::RestoreFailed);
    assert(stopped.poisoned() && partial.restores == 1 && partial.current.low == partial.uefi.low);

    Bus active;
    Model<Bus> owner(active);
    populated(owner);
    assert(owner.prepare(7, proof()) == Status::Ok);
    active.isIdle = false;
    assert(owner.quiesce() == Status::RestoreFailed && active.restores == 0);
    assert(owner.poisoned());
}

static void rejected_state_changes() {
    Bus bus;
    Model<Bus> model(bus);
    populated(model);
    assert(model.addPartition("overflow", 0, UINT64_MAX, 2) == Status::BadRequest);
    assert(model.addPartition("abcdefghijklmnopqrstuvwxyz123456789012345", 0, 1, 1) == Status::BadRequest);
    assert(model.prepare(7, proof()) == Status::Ok);
    assert(model.addPartition("late", 0, 1, 1) == Status::BadRequest);
    auto bad = request(1, 0, 0, 1, Op::Read);
    bad.reserved = 1;
    assert(model.submit(bad, 0, 1000) == Status::BadRequest);
    assert(model.submit(request(2, 0, 0, 1, Op::Read), 0, 1000) == Status::Ok);
    assert(model.submit(request(1, 0, 0, 1, Op::Read), 0, 1000) == Status::Stale);
    assert(model.submit(request(3, 0, 0, 1, Op::Read), 1000, 1000) == Status::Timeout);
    assert(bus.submits == 1 && bus.restores == 1);
    assert(model.prepare(7, proof()) == Status::Stale);
    assert(model.prepare(8, proof(8)) == Status::Stale);

    Bus changed;
    Model<Bus> another(changed);
    populated(another);
    assert(another.prepare(7, proof()) == Status::Ok);
    changed.current.low = 0x3000;
    assert(another.submit(request(1, 0, 0, 1, Op::Read), 0, 1000) == Status::Poisoned);
    assert(changed.submits == 0);
}

int main() {
    rejected_state_changes();
    takeover_failures();
    ownership_and_restore();
    request_validation_and_write_policy();
    timeout_and_restore_failure();
    puts("NX769J loader UFS shared-page ownership and write-policy tests passed");
    return 0;
}
