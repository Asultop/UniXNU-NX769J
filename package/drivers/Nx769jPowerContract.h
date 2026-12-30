// SPDX-License-Identifier: BSD-2-Clause-Patent
#ifndef NX769J_POWER_CONTRACT_H
#define NX769J_POWER_CONTRACT_H
#include <stdint.h>
enum nx769j_power_owner { NX_POWER_UNKNOWN=0, NX_POWER_XNU=1, NX_POWER_ADSP=2, NX_POWER_CHARGER=3, NX_POWER_RELEASED=4 };
enum nx769j_charge_state { NX_CHARGE_UNKNOWN=0, NX_CHARGE_NOT_CHARGING=1, NX_CHARGE_CHARGING=2, NX_CHARGE_FULL=3 };
struct nx769j_rail_readback { uint32_t id, requested_mv, readback_mv, enabled, valid; };
struct nx769j_power_snapshot { uint32_t version, rail_count, owner, charge_state, battery_valid, external_valid, reserved; int32_t current_ma, temperature_deci_c; struct nx769j_rail_readback rails[16]; };
static inline int nx769j_power_snapshot_valid(const struct nx769j_power_snapshot *s) {
    if (!s || s->version != 1 || s->reserved || s->rail_count > 16 ||
        s->charge_state > NX_CHARGE_FULL) return 0;
    if (s->owner == NX_POWER_RELEASED)
        return !s->rail_count && s->charge_state == NX_CHARGE_UNKNOWN &&
            !s->battery_valid && !s->external_valid && !s->current_ma;
    if (s->owner != NX_POWER_XNU || !s->rail_count ||
        s->battery_valid != 1 || s->external_valid != 1) return 0;
    for (unsigned i = 0; i < s->rail_count; ++i) {
        const struct nx769j_rail_readback *r = &s->rails[i];
        if (r->valid != 1 || r->enabled != 1 || !r->requested_mv ||
            r->requested_mv != r->readback_mv) return 0;
        for (unsigned j = 0; j < i; ++j) if (s->rails[j].id == r->id) return 0;
    }
    if (s->charge_state == NX_CHARGE_CHARGING && !s->current_ma) return 0;
    return 1;
}

// Snapshot transitions are local copies. The adapter requires a separate
// backend acknowledgement and a new read before it reports ownership.
static inline int nx769j_power_acquire(struct nx769j_power_snapshot *s) {
    if (!s || s->owner != NX_POWER_UNKNOWN) return 0;
    struct nx769j_power_snapshot candidate = *s;
    candidate.owner = NX_POWER_XNU;
    if (!nx769j_power_snapshot_valid(&candidate)) return 0;
    *s = candidate;
    return 1;
}
static inline int nx769j_power_quiesce(struct nx769j_power_snapshot *s) {
    if (!s || s->version != 1 || s->reserved || s->owner != NX_POWER_XNU) return 0;
#ifdef __cplusplus
    nx769j_power_snapshot empty{};
#else
    struct nx769j_power_snapshot empty = {0};
#endif
    empty.version = 1;
    empty.owner = NX_POWER_RELEASED;
    *s = empty;
    return 1;
}

// The manager serializes calls. A failed claim can have partial effects.
// release must handle those effects. A failed release retains dependencies.
struct nx769j_power_backend {
    void *context;
    int (*snapshot)(void *, struct nx769j_power_snapshot *);
    int (*claim)(void *, uint64_t deadline);
    int (*release)(void *, uint64_t deadline);
};
struct nx769j_power_state {
    struct nx769j_power_backend backend;
    struct nx769j_power_snapshot snapshot;
    unsigned next, attempted, stopping, release_sent, retired;
};
#ifdef __cplusplus
extern "C"
#endif
int nx769j_power_adapter_initialize(struct nx769j_power_state *, const struct nx769j_power_backend *);
#endif
