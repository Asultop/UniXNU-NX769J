// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jPowerContract.h"
#include "Nx769jDriverManager.h"
#ifndef NX769J_POWER_HOST_TEST
extern "C" int printf(const char *, ...);
#endif

static nx769j_power_state *active;

static bool observe(unsigned owner, nx769j_power_snapshot &sample)
{
    auto &b = active->backend;
    return b.snapshot(b.context, &sample) == 1 && sample.owner == owner &&
        sample.version == 1 && !sample.reserved && sample.rail_count <= 16;
}

static bool refresh()
{
    nx769j_power_snapshot current{};
    if (!observe(NX_POWER_XNU, current) || !nx769j_power_snapshot_valid(&current)) return false;
    const auto &previous = active->snapshot;
    if (previous.rail_count != current.rail_count) return false;
    for (unsigned i = 0; i < current.rail_count; ++i) {
        if (current.rails[i].id != previous.rails[i].id ||
            current.rails[i].requested_mv != previous.rails[i].requested_mv) return false;
    }
    active->snapshot = current;
    return true;
}

static int advance(void *, unsigned stage, uint64_t deadline)
{
    if (!active || active->retired || active->stopping || !deadline ||
        stage != active->next) return 0;
    switch (stage) {
    case NX_DRIVER_PROBE: {
        nx769j_power_snapshot plan{};
        if (!observe(NX_POWER_UNKNOWN, plan) || !plan.rail_count) return 0;
        for (unsigned i = 0; i < plan.rail_count; ++i) {
            if (!plan.rails[i].requested_mv) return 0;
            for (unsigned j = 0; j < i; ++j)
                if (plan.rails[i].id == plan.rails[j].id) return 0;
        }
        active->snapshot = plan;
        active->next = NX_DRIVER_POWER;
        return 1;
    }
    case NX_DRIVER_POWER:
        if (active->attempted) return 0;
        active->attempted = 1;
        if (active->backend.claim(active->backend.context, deadline) != 1 || !refresh()) return 0;
        active->next = NX_DRIVER_PROTOCOL;
        return 1;
    case NX_DRIVER_PROTOCOL:
        if (!refresh()) return 0;
        active->next = NX_DRIVER_SERVICE;
        return 1;
    case NX_DRIVER_SERVICE:
        if (!refresh()) return 0;
        active->next = NX_DRIVER_READY;
        return 1;
    case NX_DRIVER_READY: {
        if (!refresh()) return 0;
        const auto &s = active->snapshot;
        printf("NX769J POWER owner=%u rails=%u battery_valid=%u external_valid=%u charge_state=%u current_ma=%d acceptance=UNVERIFIED\n",
               s.owner,s.rail_count,s.battery_valid,s.external_valid,s.charge_state,s.current_ma);
        active->next = NX_DRIVER_STAGES;
        return 1;
    }
    default:
        return 0;
    }
}

static int quiesce(void *, unsigned, uint64_t deadline)
{
    if (!active || !deadline) return 0;
    if (active->retired) return 1;
    active->stopping = 1;
    if (active->attempted) {
        // A failed or timed out release may already have reached the bus.
        // A later stop can inspect the result without issuing another write.
        const auto &b = active->backend;
        if (!active->release_sent) {
            active->release_sent = 1;
            if (b.release(b.context, deadline) != 1) return 0;
        }
        nx769j_power_snapshot stopped{};
        if (!observe(NX_POWER_RELEASED, stopped) || !nx769j_power_snapshot_valid(&stopped)) return 0;
        active->snapshot = stopped;
    }
    active->retired = 1;
    return 1;
}

extern "C" const struct nx_driver_ops nx769j_driver_ops_power = {advance,quiesce,nullptr};

extern "C" int nx769j_power_adapter_initialize(nx769j_power_state *state,
                                                const nx769j_power_backend *backend)
{
    if (!state || !backend || !backend->snapshot || !backend->claim || !backend->release ||
        (active && !active->retired)) return 0;
    const auto copy = *backend;
    *state = {};
    state->backend = copy;
    state->next = NX_DRIVER_PROBE;
    active = state;
    return 1;
}
