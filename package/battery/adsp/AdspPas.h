// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J ADSP PAS SCM calls. The caller supplies the SMCCC transport and
// owns the cold-launch generation; this header only validates arguments.
#pragma once
#include "AdspBoot.h"

namespace nx769j_power {
struct AdspScmReply {
    int64_t status;
    uint64_t value;
};

class AdspPas {
public:
    template<class Query>
    static AdspScmReply query(Query &scm, bool available, unsigned id) {
        const uint32_t fn = available ? 0x42000601u : 0x42000207u;
        const uint32_t arg = available ? (0x02000200u | id) : id;
        return scm(fn, 1u, arg, 0, 0);
    }

    template<class Query>
    static bool supported(Query &scm) {
        const auto api = query(scm, true, AdspBoot::Supported);
        if (api.status || api.value != 1) return false;
        const unsigned ids[2] = {unsigned(AdspBoot::Dtb), unsigned(AdspBoot::Dsp)};
        for (unsigned id : ids) {
            const auto r = query(scm, false, id);
            if (r.status || r.value != 1) return false;
        }
        const AdspBoot::Op ops[4] = {AdspBoot::Init, AdspBoot::Setup, AdspBoot::Auth, AdspBoot::Shutdown};
        for (AdspBoot::Op op : ops) {
            const auto r = query(scm, true, op);
            if (r.status || r.value != 1) return false;
        }
        return true;
    }

    template<class Call>
    static AdspBoot::Reply call(Call &scm, AdspBoot::Op op, unsigned id,
                                uint64_t a = 0, uint64_t b = 0) {
        if (id != AdspBoot::Dtb && id != AdspBoot::Dsp) return AdspBoot::Rejected;
        uint32_t types = 1;
        switch (op) {
        case AdspBoot::Init:
            if (b || !a) return AdspBoot::Rejected;
            types = 0x82; // QCOM_SCM_ARGS(2, VAL, RW), metadata physical address
            break;
        case AdspBoot::Setup:
            if (a > UINT32_MAX || b > UINT32_MAX || !a || !b) return AdspBoot::Rejected;
            types = 3; // two value arguments: carveout base and length
            break;
        case AdspBoot::Auth:
        case AdspBoot::Shutdown:
        case AdspBoot::Supported:
            if (a || b) return AdspBoot::Rejected;
            break;
        default:
            return AdspBoot::Rejected;
        }
        const auto r = scm(0x42000200u | unsigned(op), types, id, a, uint32_t(b));
        if (r.status) return AdspBoot::Unknown;
        // The SCM support query returns a Boolean. INIT, SETUP, AUTH
        // and SHUTDOWN return the PAS operation status in result[0].
        const uint64_t success = op == AdspBoot::Supported ? 1u : 0u;
        return r.value == success ? AdspBoot::Accepted : AdspBoot::Rejected;
    }
};
} // namespace nx769j_power
