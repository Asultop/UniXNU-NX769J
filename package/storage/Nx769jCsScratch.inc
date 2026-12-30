// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included after nx_cs_read in the APFS vnode. Only the owner of the
// one-shot direct read can publish a mount buffer. APFS holds it until
// all helpers have joined. No address in this file is a DMA destination.
#if NX769J_CS_DIRECT_READ != 1 || NX769J_CS_SCRATCH != 1
#error "Verified APFS scratch requires a direct signature read"
#endif
#define NX_CS_SLICE (NX_CS_DIRECT_BYTES / 4u)
struct nx_cs_slice {
    uintptr_t thread;
    uint64_t generation, offset;
    uint8_t *dst, *scratch;
    unsigned item;
    bool taken;
};

static struct {
    uintptr_t owner;
    uint64_t generation, offset;
    uint8_t *dst, *scratch;
    bool dispatched;
    unsigned issued, finished, borrowed;
} nx_cs_window;
static struct nx_cs_slice nx_cs_slice[4];
static unsigned nx_cs_rounds, nx_cs_granted, nx_cs_loans, nx_cs_faults;

uint64_t nx769j_cs_workspace(uint8_t *, uint64_t, uint8_t **);
bool nx769j_cs_enter(uint64_t, unsigned, uint8_t *, uint8_t *, uint64_t);
bool nx769j_cs_leave(uint64_t, unsigned, uint8_t *, uint8_t *, uint64_t);
uint8_t *nx769j_cs_borrow(uint8_t *, uint64_t);

static uint64_t
nx_cs_arm(uint8_t *dst, uint8_t *scratch)
{
    static uint64_t sequence;
    uintptr_t self = (uintptr_t)current_thread(), a = (uintptr_t)dst, b = (uintptr_t)scratch;
    if (!self || __atomic_load_n(&nx_cs_read.thread, __ATOMIC_ACQUIRE) != self ||
        nx_cs_read.nested || nx_cs_read.dst || nx_cs_window.generation || sequence == UINT64_MAX ||
        !a || !b || ((a | b) & 4095) || a > UINTPTR_MAX - NX_CS_DIRECT_BYTES ||
        b > UINTPTR_MAX - NX_CS_DIRECT_BYTES || (a > b ? a - b : b - a) < NX_CS_DIRECT_BYTES) return 0;
    nx_cs_window.owner = self;
    nx_cs_window.dst = dst;
    nx_cs_window.scratch = scratch;
    nx_cs_window.generation = ++sequence;
    return nx_cs_window.generation;
}

// Called only by the original APFS reader after dropping the volume lock.
// The fully contiguous four-way plan supplies the device-relative offset.
uint64_t
nx769j_cs_workspace(uint8_t *dst, uint64_t offset, uint8_t **scratch)
{
    uintptr_t self = (uintptr_t)current_thread();
    if (!self || __atomic_load_n(&nx_cs_read.thread, __ATOMIC_ACQUIRE) != self ||
        nx_cs_read.nested || nx_cs_window.owner != self || !nx_cs_window.generation ||
        nx_cs_window.dispatched || !dst || nx_cs_window.dst != dst || !scratch ||
        (offset & 4095) || offset > UINT64_MAX - NX_CS_DIRECT_BYTES) return 0;
    nx_cs_window.dispatched = true;
    nx_cs_window.offset = offset;
    *scratch = nx_cs_window.scratch;
    return nx_cs_window.generation;
}

// The owner publishes this immutable tuple before pool dispatch. Only
// the owner can inspect its nesting depth. Helpers read no mutable grant.
static bool
nx_cs_matches(uint64_t generation, unsigned item, uint8_t *dst, uint8_t *scratch, uint64_t offset)
{
    uintptr_t self = (uintptr_t)current_thread();
    return self && generation && generation == nx_cs_window.generation &&
        nx_cs_window.dispatched && item < 4 && nx_cs_window.owner &&
        __atomic_load_n(&nx_cs_read.thread, __ATOMIC_ACQUIRE) == nx_cs_window.owner &&
        (self != nx_cs_window.owner || !nx_cs_read.nested) &&
        dst == nx_cs_window.dst + item * NX_CS_SLICE &&
        scratch == nx_cs_window.scratch + item * NX_CS_SLICE &&
        offset == nx_cs_window.offset + item * NX_CS_SLICE;
}

bool
nx769j_cs_enter(uint64_t generation, unsigned item, uint8_t *dst, uint8_t *scratch, uint64_t offset)
{
    if (!nx_cs_matches(generation, item, dst, scratch, offset)) return false;
    uintptr_t self = (uintptr_t)current_thread();
    for (unsigned i = 0; i < 4; ++i)
        if (__atomic_load_n(&nx_cs_slice[i].thread, __ATOMIC_ACQUIRE) == self) return false;
    struct nx_cs_slice *s = &nx_cs_slice[item];
    unsigned bit = 1u << item;
    if (__atomic_load_n(&s->thread, __ATOMIC_ACQUIRE) ||
        (__atomic_fetch_or(&nx_cs_window.issued, bit, __ATOMIC_ACQ_REL) & bit)) return false;
    s->generation = generation;
    s->item = item;
    s->offset = offset;
    s->dst = dst;
    s->scratch = scratch;
    s->taken = false;
    __atomic_store_n(&s->thread, self, __ATOMIC_RELEASE);
    return true;
}

// The strategy on this worker can take the two private halves just once.
// Every other thread examines only the atomic thread ID.
uint8_t *
nx769j_cs_borrow(uint8_t *dst, uint64_t offset)
{
    uintptr_t self = (uintptr_t)current_thread();
    if (!self || !dst) return NULL;
    for (unsigned i = 0; i < 4; ++i) {
        struct nx_cs_slice *s = &nx_cs_slice[i];
        if (__atomic_load_n(&s->thread, __ATOMIC_ACQUIRE) != self) continue;
        if (s->taken || s->item != i || s->dst != dst || s->offset != offset ||
            !nx_cs_matches(s->generation, i, dst, s->scratch, offset)) return NULL;
        s->taken = true;
        return s->scratch;
    }
    return NULL;
}

bool
nx769j_cs_leave(uint64_t generation, unsigned item, uint8_t *dst, uint8_t *scratch, uint64_t offset)
{
    uintptr_t self = (uintptr_t)current_thread();
    if (!self || item >= 4) return false;
    struct nx_cs_slice *s = &nx_cs_slice[item];
    if (__atomic_load_n(&s->thread, __ATOMIC_ACQUIRE) != self ||
        s->generation != generation || s->item != item || s->dst != dst ||
        s->scratch != scratch || s->offset != offset ||
        !nx_cs_matches(generation, item, dst, scratch, offset)) return false;
    unsigned bit = 1u << item;
    if (s->taken) {
        memset(scratch, 0, NX_CS_SLICE);
        __atomic_fetch_or(&nx_cs_window.borrowed, bit, __ATOMIC_RELAXED);
    }
    s->dst = s->scratch = NULL;
    s->taken = false;
    __atomic_store_n(&s->thread, 0, __ATOMIC_RELEASE);
    __atomic_fetch_or(&nx_cs_window.finished, bit, __ATOMIC_RELEASE);
    return true;
}

// The synchronous call has returned, including all workers on errors.
// Never follow a bad worker pointer. The owner knows the original buffer.
static bool
nx_cs_close(uint64_t generation, uint8_t *dst, uint8_t *scratch)
{
    uintptr_t self = (uintptr_t)current_thread();
    if (!self || __atomic_load_n(&nx_cs_read.thread, __ATOMIC_ACQUIRE) != self ||
        nx_cs_read.nested) return false;
    bool ok = true;
    if (generation) {
        if (nx_cs_window.generation != generation || self != nx_cs_window.owner ||
            dst != nx_cs_window.dst || scratch != nx_cs_window.scratch) return false;
        unsigned issued = __atomic_load_n(&nx_cs_window.issued, __ATOMIC_ACQUIRE);
        unsigned finished = __atomic_load_n(&nx_cs_window.finished, __ATOMIC_ACQUIRE);
        unsigned borrowed = __atomic_load_n(&nx_cs_window.borrowed, __ATOMIC_ACQUIRE);
        ok = issued == finished && !(borrowed & ~finished);
        for (unsigned i = 0; i < 4; ++i) {
            struct nx_cs_slice *s = &nx_cs_slice[i];
            if (__atomic_load_n(&s->thread, __ATOMIC_ACQUIRE)) {
                ok = false;
                s->dst = s->scratch = NULL;
                s->taken = false;
                __atomic_store_n(&s->thread, 0, __ATOMIC_RELEASE);
            }
        }
        if (!ok) {
            memset(scratch, 0, NX_CS_DIRECT_BYTES);
            ++nx_cs_faults;
        }
        nx_cs_granted += nx_cs_window.dispatched;
        nx_cs_loans += __builtin_popcount(borrowed);
        memset(&nx_cs_window, 0, sizeof(nx_cs_window));
    }
    ++nx_cs_rounds;
    if (!ok || nx_cs_rounds == 1 || !(nx_cs_rounds % 1024))
        printf("NX769J CSSCRATCH direct=%u offered=%u loans=%u faults=%u\n",
               nx_cs_rounds, nx_cs_granted, nx_cs_loans, nx_cs_faults);
    return ok;
}
