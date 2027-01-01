// SPDX-License-Identifier: MIT
// Included in NativeAdrenoPublish.cpp after the private driver state.
// Both recording and sampling use the existing submit lock. A fence is
// attributed to the connection that received it, never to the last opener.
namespace {
struct NxCompositor {
    uint32_t opens, accepted, errors, last, completed, epoch, status;
    void submitted(IOReturn result, const void *reply, size_t size, uint32_t generation) {
        NativeAdrenoAbiSubmitReply value{};
        if (!result && reply && size == sizeof(value)) memcpy(&value, reply, sizeof(value));
        status = uint32_t(result);
        if (result || !value.fence || value.fence > UINT32_MAX) {
            ++errors;
            return;
        }
        if (generation != epoch) {
            completed = 0;
            epoch = generation;
        }
        last = uint32_t(value.fence);
        ++accepted;
    }
    void sample(bool known, uint32_t generation, uint32_t tail, uint32_t retired) {
        if (known && epoch == generation && last && last <= retired && retired <= tail)
            completed = last;
    }
};
constexpr const char *nxRoleNames[] = {"backboardd", "SpringBoard", "MercuryPosterExtension"};
constexpr unsigned nxRoleCount = sizeof(nxRoleNames) / sizeof(nxRoleNames[0]);
NxCompositor nxRender[nxRoleCount]{};
static NxCompositor *nxCompositor(const char *name) {
    if (name) for (unsigned i = 0; i < nxRoleCount; ++i)
        if (!strcmp(name, nxRoleNames[i])) return &nxRender[i];
    return nullptr;
}
// The platform's named provider list compares at most 16 characters.
// Reject partial Mercury matches before allocating a device context.
static bool nxRoleAllowed(const char *name) {
    const char *poster = nxRoleNames[2];
    return name && (strncmp(name, poster, 16) != 0 || strcmp(name, poster) == 0);
}
}

extern "C" void nx769j_compositor_status(void)
{
    if (!__atomic_load_n(&g.published, __ATOMIC_ACQUIRE) || !g.lock || !g.submit ||
        !IOLockTryLock(g.lock)) return;
    uint32_t tail = 0, retired = 0, rings[2] = {};
    const auto generation = g.submit->recoveryEpoch();
    const bool known = !g.retire_in_flight && !g.submit->poisoned() && !g.submit->preemptDead() &&
        g.submit->fenceProgress(&tail, &retired, rings);
    NxCompositor samples[nxRoleCount];
    for (unsigned i = 0; i < nxRoleCount; ++i) {
        nxRender[i].sample(known, generation, tail, retired);
        samples[i] = nxRender[i];
    }
    IOLockUnlock(g.lock);
    for (unsigned i = 0; i < nxRoleCount; ++i) {
        const auto &s = samples[i];
        IOLog("NX769J compositor role=%s opens=%u accepted=%u errors=%u last=%u completed=%u epoch=%u status=%u known=%u tail=%u retired=%u gen=%u\n",
              nxRoleNames[i], s.opens, s.accepted, s.errors, s.last, s.completed,
              s.epoch, s.status, unsigned(known), tail, retired, generation);
    }
}
