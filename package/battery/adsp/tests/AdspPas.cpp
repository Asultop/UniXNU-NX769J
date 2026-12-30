// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <cassert>
#include <cstdio>
#include "../AdspPas.h"
using namespace nx769j_power;

struct Call {
    uint32_t fn, types, id, length;
    uint64_t arg;
};
struct FakeScm {
    Call calls[16] = {};
    unsigned count = 0, statusAt = 0;
    int64_t status = 0;
    uint64_t value = 1;
    AdspScmReply operator()(uint32_t fn, uint32_t types, uint32_t id, uint64_t arg, uint32_t length) {
        assert(count < 16);
        calls[count++] = {fn, types, id, length, arg};
        return {statusAt == count ? status : 0, value};
    }
};

int main() {
    FakeScm scm;
    assert(AdspPas::supported(scm));
    assert(scm.count == 7);
    const uint32_t fns[] = {0x42000601, 0x42000207, 0x42000207,
                            0x42000601, 0x42000601, 0x42000601, 0x42000601};
    const uint32_t args[] = {0x02000207, 36, 1, 0x02000201, 0x02000202, 0x02000205, 0x02000206};
    for (unsigned i = 0; i < 7; ++i) {
        assert(scm.calls[i].fn == fns[i] && scm.calls[i].types == 1 &&
               scm.calls[i].id == args[i] && !scm.calls[i].arg && !scm.calls[i].length);
    }
    FakeScm call;
    call.value = 0;
    assert(AdspPas::call(call, AdspBoot::Init, AdspBoot::Dtb, 0x12345000) == AdspBoot::Accepted);
    assert(call.calls[0].fn == 0x42000201 && call.calls[0].types == 0x82 &&
           call.calls[0].id == 36 && call.calls[0].arg == 0x12345000 && !call.calls[0].length);
    assert(AdspPas::call(call, AdspBoot::Setup, AdspBoot::Dsp, NX_ADSP_BASE, NX_ADSP_SIZE) == AdspBoot::Accepted);
    assert(call.calls[1].fn == 0x42000202 && call.calls[1].types == 3 &&
           call.calls[1].id == 1 && call.calls[1].arg == NX_ADSP_BASE &&
           call.calls[1].length == NX_ADSP_SIZE);
    assert(AdspPas::call(call, AdspBoot::Auth, AdspBoot::Dtb) == AdspBoot::Accepted);
    assert(call.calls[2].fn == 0x42000205 && call.calls[2].types == 1 && call.calls[2].id == 36);
    assert(AdspPas::call(call, AdspBoot::Shutdown, AdspBoot::Dsp) == AdspBoot::Accepted);
    assert(call.calls[3].fn == 0x42000206 && call.calls[3].types == 1 && call.calls[3].id == 1);
    FakeScm bad;
    assert(AdspPas::call(bad, AdspBoot::Init, 7, 0x1000) == AdspBoot::Rejected && !bad.count);
    assert(AdspPas::call(bad, AdspBoot::Init, AdspBoot::Dsp, 0x1000, 1) == AdspBoot::Rejected && !bad.count);
    assert(AdspPas::call(bad, AdspBoot::Auth, AdspBoot::Dsp, 1) == AdspBoot::Rejected && !bad.count);
    FakeScm status; status.statusAt = 1; status.status = -5;
    assert(AdspPas::call(status, AdspBoot::Auth, AdspBoot::Dsp) == AdspBoot::Unknown);
    constexpr uint64_t results[] = {0, 1, 2, UINT64_MAX};
    constexpr AdspBoot::Op ops[] = {AdspBoot::Init, AdspBoot::Setup, AdspBoot::Auth,
                                   AdspBoot::Shutdown, AdspBoot::Supported};
    for (auto op : ops) for (auto value : results) {
        const bool expect = op == AdspBoot::Supported ? value == 1 : value == 0;
        const uint64_t address = op == AdspBoot::Setup ? NX_ADSP_BASE :
            op == AdspBoot::Init ? 0x980001000ULL : 0;
        const uint64_t size = op == AdspBoot::Setup ? NX_ADSP_SIZE : 0;
        FakeScm reply;
        reply.value = value;
        assert(AdspPas::call(reply,op,AdspBoot::Dsp,address,size) ==
               (expect ? AdspBoot::Accepted : AdspBoot::Rejected));
        reply.statusAt=2; reply.status=-12;
        assert(AdspPas::call(reply,op,AdspBoot::Dsp,address,size) == AdspBoot::Unknown);
    }
    std::puts("PASS: ADSP PAS 36/1 SCM encoding, support query and failures");
    return 0;
}
