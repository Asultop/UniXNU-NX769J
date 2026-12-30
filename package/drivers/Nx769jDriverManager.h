// SPDX-License-Identifier: BSD-2-Clause-Patent
// Single-owner staged initialization and reverse-order quiescence.
#ifndef NX769J_DRIVER_MANAGER_H
#define NX769J_DRIVER_MANAGER_H
#include <stdint.h>
#include <stddef.h>

#define NX_DRIVER_MAX 32u
#define NX_PACK_TEXT_BYTES (64u * 1024u)
#define NX_PACK_DATA_BYTES (16u * 1024u)
/* The first 512 bytes of the data slot hold one 32-byte ops table per module;
 * module data windows start after this area. */
#define NX_PACK_OPS_STRIDE 32u
#define NX_PACK_OPS_BYTES (16u * NX_PACK_OPS_STRIDE)
struct nx769j_pack_slot {
    uint32_t text_offset, text_bytes;
    uint32_t data_offset, data_bytes;
};
enum nx_driver_stage { NX_DRIVER_PROBE, NX_DRIVER_POWER, NX_DRIVER_CONTROLLER,
    NX_DRIVER_FIRMWARE, NX_DRIVER_PROTOCOL, NX_DRIVER_SERVICE, NX_DRIVER_READY,
    NX_DRIVER_STAGES };
enum nx_driver_result { NX_DRIVER_OK, NX_DRIVER_INVALID, NX_DRIVER_UNBOUND,
    NX_DRIVER_DEPENDENCY, NX_DRIVER_FAILED, NX_DRIVER_TIMEOUT, NX_DRIVER_DIRTY, NX_DRIVER_SKIPPED,
    NX_DRIVER_PARKED = 8 };
struct nx_driver_ops {
    // The caller supplies verified hardware adapters. Starting a worker or
    // loading a module alone must not report later protocol/functional stages.
    // Exactly 1 means success. Only the final reset accepts NX_DRIVER_PARKED
    // from the designated GPU stop, with its backing memory still owned.
    int (*advance)(void *, unsigned stage, uint64_t deadline);
    int (*quiesce)(void *, unsigned last_attempted_stage, uint64_t deadline);
    void *context;
};
struct nx_driver_definition { const char *name; uint32_t dependencies; uint32_t stages; };
struct nx_driver_event { unsigned module, stage, result; };
struct nx_driver_environment {
    uint64_t (*now)(void *);
    void (*report)(void *, struct nx_driver_event);
    void *context;
};
struct nx_driver_manager {
    const struct nx_driver_definition *definitions;
    const struct nx_driver_ops *ops;
    struct nx_driver_environment environment;
    unsigned count, order[NX_DRIVER_MAX], started_count;
    uint32_t selected, ready, active, dirty, parked;
    unsigned attempted[NX_DRIVER_MAX];
    unsigned used;
};
static inline void nx_driver_report(struct nx_driver_manager *m, unsigned module,
                                   unsigned stage, unsigned result) {
    if (m->environment.report)
        m->environment.report(m->environment.context, (struct nx_driver_event){module, stage, result});
}
static inline int nx_driver_expired(struct nx_driver_manager *m, uint64_t deadline) {
    return m->environment.now(m->environment.context) >= deadline;
}
// The manager must initially be zero-initialized. Definitions and adapters
// remain alive for its lifetime. Reinitialization is intentionally forbidden.
// Definitions are generated in topological order. Require dependencies to
// point backward, preventing cycles before any adapter can touch hardware.
static inline enum nx_driver_result nx_driver_manager_init(struct nx_driver_manager *m,
    const struct nx_driver_definition *definitions, const struct nx_driver_ops *ops,
    unsigned count, struct nx_driver_environment environment) {
    unsigned i, j;
    if (!m || m->definitions || !definitions || !ops || !count || count > NX_DRIVER_MAX || !environment.now)
        return NX_DRIVER_INVALID;
    for (i = 0; i < count; ++i) {
        uint32_t earlier = i ? (uint32_t)((1ULL << i) - 1) : 0;
        if (!definitions[i].name || !definitions[i].name[0] ||
            (definitions[i].dependencies & ~earlier) ||
            (definitions[i].stages & ~((1u << NX_DRIVER_STAGES)-1))) return NX_DRIVER_INVALID;
        if (definitions[i].stages &&
            (definitions[i].stages & ((1u<<NX_DRIVER_PROBE)|(1u<<NX_DRIVER_READY))) !=
            ((1u<<NX_DRIVER_PROBE)|(1u<<NX_DRIVER_READY))) return NX_DRIVER_INVALID;
        for (j = 0; j < i; ++j) {
            const char *a = definitions[i].name, *b = definitions[j].name;
            while (*a && *a == *b) { ++a; ++b; }
            if (*a == *b) return NX_DRIVER_INVALID;
        }
    }
    *m = (struct nx_driver_manager){0};
    m->definitions = definitions; m->ops = ops; m->count = count; m->environment = environment;
    return NX_DRIVER_OK;
}
static inline enum nx_driver_result nx_driver_unwind_mode(struct nx_driver_manager *m, unsigned retained,
                                                         uint64_t deadline, uint32_t reset_gpu) {
    if (!m || !m->used || retained > m->started_count) return NX_DRIVER_INVALID;
    if (reset_gpu && (retained || (reset_gpu & (reset_gpu-1)) || !(m->selected & reset_gpu)))
        return NX_DRIVER_INVALID;
    while (m->started_count > retained) {
        unsigned index = m->order[m->started_count - 1];
        const uint32_t bit = 1u << index;
        // Keep dependencies held on a failed stop. The owner must recover or
        // reset hardware before any reservation or DMA buffer can be released.
        const int rc = nx_driver_expired(m, deadline) ? 0 :
            m->ops[index].quiesce(m->ops[index].context, m->attempted[index], deadline);
        const int parked = rc == NX_DRIVER_PARKED && reset_gpu == bit &&
            (m->ready & bit) && !(m->dirty & bit) && m->attempted[index] == NX_DRIVER_READY;
        if ((rc != 1 && !parked) || nx_driver_expired(m, deadline)) {
            m->dirty |= 1u << index;
            nx_driver_report(m, index, m->attempted[index], NX_DRIVER_DIRTY);
            return NX_DRIVER_DIRTY;
        }
        // Only a sealed, idle engine can keep its private mappings through
        // the final hardware reset. It cannot participate in a later start.
        if (parked) m->parked |= bit;
        m->ready &= ~(1u << index); m->active &= ~(1u << index); m->dirty &= ~(1u << index);
        --m->started_count;
    }
    return NX_DRIVER_OK;
}
static inline enum nx_driver_result nx_driver_unwind(struct nx_driver_manager *m, unsigned retained,
                                                     uint64_t deadline) {
    if (m && m->parked) return NX_DRIVER_DIRTY;
    return nx_driver_unwind_mode(m, retained, deadline, 0);
}
static inline enum nx_driver_result nx_driver_stop(struct nx_driver_manager *m, uint64_t deadline) {
    return nx_driver_unwind(m, 0, deadline);
}

static inline enum nx_driver_result nx_driver_enter(struct nx_driver_manager *m, unsigned i,
                                                    uint64_t deadline) {
    if (m->parked || i >= m->count || m->started_count >= m->count || (m->active & (1u << i)))
        return NX_DRIVER_INVALID;
    if (nx_driver_expired(m, deadline)) return NX_DRIVER_TIMEOUT;
    if ((m->ready & m->definitions[i].dependencies) != m->definitions[i].dependencies)
        return NX_DRIVER_DEPENDENCY;
    if (!m->ops[i].advance || !m->ops[i].quiesce) return NX_DRIVER_UNBOUND;
    m->order[m->started_count++] = i;
    m->active |= 1u << i;
    for (unsigned stage = 0; stage < NX_DRIVER_STAGES; ++stage) {
        if (m->definitions[i].stages && !(m->definitions[i].stages & (1u << stage))) {
            nx_driver_report(m, i, stage, NX_DRIVER_SKIPPED);
            continue;
        }
        m->attempted[i] = stage;
        enum nx_driver_result rc = NX_DRIVER_OK;
        if (nx_driver_expired(m, deadline)) rc = NX_DRIVER_TIMEOUT;
        else if (m->ops[i].advance(m->ops[i].context, stage, deadline) != 1) rc = NX_DRIVER_FAILED;
        else if (nx_driver_expired(m, deadline)) rc = NX_DRIVER_TIMEOUT;
        nx_driver_report(m, i, stage, rc);
        if (rc != NX_DRIVER_OK) return rc;
    }
    m->ready |= 1u << i;
    return NX_DRIVER_OK;
}

// Attach one source-linked service after the required pack has reached
// ready. Never replay prerequisites or release them on optional failure.
static inline enum nx_driver_result nx_driver_attach(struct nx_driver_manager *m,
                                                     uint32_t bit, uint64_t deadline) {
    if (!m || !m->used || !m->ready || m->active != m->ready || m->selected != m->ready ||
        m->dirty || !bit || (bit & (bit-1)) || (m->selected & bit)) return NX_DRIVER_INVALID;
    unsigned index = 0;
    while (index < m->count && bit != (1u << index)) ++index;
    if (index == m->count) return NX_DRIVER_INVALID;
    const unsigned prior = m->started_count;
    const enum nx_driver_result rc = nx_driver_enter(m, index, deadline);
    if (rc != NX_DRIVER_OK && nx_driver_unwind(m, prior, deadline) != NX_DRIVER_OK)
        return NX_DRIVER_DIRTY;
    if (rc == NX_DRIVER_OK) m->selected |= bit;
    return rc;
}
static inline enum nx_driver_result nx_driver_start(struct nx_driver_manager *m,
    uint32_t requested, uint64_t deadline) {
    uint32_t valid, closure;
    unsigned i;
    enum nx_driver_result failure = NX_DRIVER_OK;
    if (!m || !m->count || m->used) return NX_DRIVER_INVALID;
    valid = m->count == 32 ? UINT32_MAX : (1u << m->count) - 1;
    if (!requested || (requested & ~valid)) return NX_DRIVER_INVALID;
    m->used = 1;
    closure = requested;
    for (i = m->count; i; --i)
        if (closure & (1u << (i - 1))) closure |= m->definitions[i - 1].dependencies;
    m->selected = closure;
    // Validate every required adapter before the first driver is entered.
    for (i = 0; i < m->count; ++i)
        if ((closure & (1u << i)) && (!m->ops[i].advance || !m->ops[i].quiesce)) {
            nx_driver_report(m, i, NX_DRIVER_PROBE, NX_DRIVER_UNBOUND);
            return NX_DRIVER_UNBOUND;
        }
    for (i = 0; i < m->count; ++i) {
        if (!(closure & (1u << i))) continue;
        failure = nx_driver_enter(m, i, deadline);
        if (failure != NX_DRIVER_OK) break;
    }
    if (failure != NX_DRIVER_OK) {
        if (nx_driver_stop(m, deadline) != NX_DRIVER_OK) return NX_DRIVER_DIRTY;
        return failure;
    }
    return NX_DRIVER_OK;
}
#ifdef __cplusplus
extern "C" {
#endif
enum nx_driver_result nx769j_drivers_initialize(struct nx_driver_manager *,
    const struct nx_driver_ops *, struct nx_driver_environment);
enum nx_driver_result nx769j_drivers_start(struct nx_driver_manager *, uint32_t, uint64_t);
enum nx_driver_result nx769j_drivers_quiesce(struct nx_driver_manager *, uint64_t);
enum nx_driver_result nx769j_drivers_initialize_native(struct nx_driver_manager *,
    struct nx_driver_ops *, struct nx_driver_environment);
uint32_t nx769j_drivers_profile(const char *);
int nx769j_native_driver_startup(void);
int nx769j_native_driver_quiesce(void);
#if defined(NX769J_ORDERLY_EDL) && NX769J_ORDERLY_EDL
int nx769j_native_driver_final_stop(void);
int nx769j_driver_resetting(void);
int nx769j_driver_parked(void);
#endif
#ifdef __cplusplus
}
#endif
#endif
