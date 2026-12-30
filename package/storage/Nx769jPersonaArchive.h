// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdbool.h>
#include <stdint.h>
#ifdef KERNEL
#include <sys/errno.h>
#else
#include <errno.h>
#endif

// Pure policy for one archive on an admitted HFSX volume. No paths, key
// material, vnode operations or persistent flags are stored here. The caller
// supplies stable volume and file IDs from a verified recovery record.
struct nx_pa_policy {
    uint64_t volume, directory, session, original;
    bool recovery_verified, allow_archive;
};

enum nx_pa_kind { NX_PA_NONE, NX_PA_DIRECTORY, NX_PA_REGULAR };
enum nx_pa_identity {
    NX_PA_UNKNOWN,
    NX_PA_ORIGINAL, // Exact original fingerprint verified against the recovery record.
    NX_PA_NATIVE    // Independently validated native replacement with a different fingerprint.
};

struct nx_pa_node {
    int error; // Only ENOENT with no object means an absent leaf.
    enum nx_pa_kind kind;
    enum nx_pa_identity identity;
    uint64_t volume, id, bytes;
    uint32_t uid, mode, links;
};

struct nx_pa_view {
    // A fresh, complete observation. Check mount identity, no-follow lookup,
    // covered directories, ACLs and attribute support before setting these.
    bool writable_journaled_hfsx, trusted_path;
    struct nx_pa_node directory, session, live, saved;
};

enum nx_pa_state { NX_PA_UNSAFE, NX_PA_ORIGINAL_ONLY, NX_PA_SAVED_ONLY, NX_PA_REBUILT };
enum nx_pa_step {
    NX_PA_STOP, NX_PA_FULL_SOURCE, NX_PA_MOVE_AND_CLOSE,
    NX_PA_FULL_DIRECTORY, NX_PA_WAIT_NATIVE, NX_PA_READY
};

struct nx_pa_run {
    struct nx_pa_policy policy;
    enum nx_pa_state observed;
    enum nx_pa_step next;
    int error, check_error;
};

static inline int nx_pa_check_node(const struct nx_pa_node *n, uint64_t volume,
                                   enum nx_pa_kind kind)
{
    if (n->error) return n->error;
    if (n->volume != volume) return EXDEV;
    if (!n->id || n->kind != kind) return EINVAL;
    if (n->uid || (n->mode & 022)) return EACCES;
    if (kind == NX_PA_REGULAR && (n->links != 1 || n->bytes <= 160 || n->bytes > 65536))
        return EINVAL;
    return 0;
}

static inline int nx_pa_classify(const struct nx_pa_policy *p, const struct nx_pa_view *v,
                                 enum nx_pa_state *state)
{
    *state = NX_PA_UNSAFE;
    if (!v || !p->recovery_verified || !p->volume || !p->directory || !p->session ||
        !p->original || p->directory == p->session || p->directory == p->original ||
        p->session == p->original || !v->trusted_path) return EACCES;
    if (!v->writable_journaled_hfsx) return EROFS;
    int error = nx_pa_check_node(&v->directory, p->volume, NX_PA_DIRECTORY);
    if (!error) error = nx_pa_check_node(&v->session, p->volume, NX_PA_REGULAR);
    if (error) return error;
    if (v->directory.id != p->directory || v->session.id != p->session) return EACCES;
    const struct nx_pa_node *leaves[] = { &v->live, &v->saved };
    for (unsigned i = 0; i < 2; ++i) {
        const struct nx_pa_node *n = leaves[i];
        if (n->error == ENOENT) {
            if (n->kind != NX_PA_NONE || n->id || n->identity != NX_PA_UNKNOWN) return EINVAL;
            continue;
        }
        error = nx_pa_check_node(n, p->volume, NX_PA_REGULAR);
        if (error) return error;
        if (n->id == p->session || n->id == p->directory) return EINVAL;
    }
    if (v->saved.error == ENOENT) {
        if (v->live.error == ENOENT) return ENOENT;
        if (v->live.id != p->original || v->live.identity != NX_PA_ORIGINAL) return EACCES;
        *state = NX_PA_ORIGINAL_ONLY;
    } else {
        if (v->saved.id != p->original || v->saved.identity != NX_PA_ORIGINAL) return EEXIST;
        if (v->live.error == ENOENT) {
            *state = NX_PA_SAVED_ONLY;
        } else {
            if (v->live.id == v->saved.id || v->live.identity != NX_PA_NATIVE) return EACCES;
            *state = NX_PA_REBUILT;
        }
    }
    return 0;
}

static inline void nx_pa_record(struct nx_pa_run *r, int error)
{
    if (!r->error) r->error = error;
}

// A failed close or flush is not evidence that the move did not happen.
// Always inspect fresh metadata, even when an earlier error must be returned.
static inline void nx_pa_recheck(struct nx_pa_run *r, const struct nx_pa_view *v)
{
    r->next = NX_PA_STOP;
    r->check_error = nx_pa_classify(&r->policy, v, &r->observed);
    nx_pa_record(r, r->check_error);
}

static inline struct nx_pa_run nx_pa_begin(struct nx_pa_policy policy, const struct nx_pa_view *v)
{
    struct nx_pa_run r = { policy, NX_PA_UNSAFE, NX_PA_STOP, 0, 0 };
    nx_pa_recheck(&r, v);
    if (r.observed == NX_PA_ORIGINAL_ONLY) {
        if (policy.allow_archive) r.next = NX_PA_FULL_SOURCE;
        else nx_pa_record(&r, EACCES);
    } else if (r.observed == NX_PA_SAVED_ONLY) {
        r.next = NX_PA_FULL_DIRECTORY;
    } else if (r.observed == NX_PA_REBUILT) {
        r.next = NX_PA_READY;
    }
    return r;
}

// FULL means F_FULLFSYNC on the indicated vnode. Plain fsync is insufficient.
static inline void nx_pa_after_full(struct nx_pa_run *r, int error, const struct nx_pa_view *fresh)
{
    enum nx_pa_step step = r->next;
    nx_pa_record(r, error);
    nx_pa_recheck(r, fresh);
    if (r->error) return;
    if (step == NX_PA_FULL_SOURCE && r->observed == NX_PA_ORIGINAL_ONLY) {
        r->next = NX_PA_MOVE_AND_CLOSE;
    } else if (step == NX_PA_FULL_DIRECTORY && r->observed == NX_PA_SAVED_ONLY) {
        r->next = NX_PA_WAIT_NATIVE;
    } else {
        nx_pa_record(r, EIO);
    }
}

// The caller reports an exclusive same-directory move and descriptor close.
// If only close failed after a confirmed move, finish the directory flush
// while retaining the error. Never infer permission to retry or overwrite.
static inline void nx_pa_after_close(struct nx_pa_run *r, int move_error, int close_error,
                                    const struct nx_pa_view *fresh)
{
    bool expected = r->next == NX_PA_MOVE_AND_CLOSE && !r->error;
    nx_pa_record(r, move_error);
    nx_pa_record(r, close_error);
    nx_pa_recheck(r, fresh);
    if (expected && !move_error && r->observed == NX_PA_SAVED_ONLY)
        r->next = NX_PA_FULL_DIRECTORY;
    else
        nx_pa_record(r, EIO);
}
