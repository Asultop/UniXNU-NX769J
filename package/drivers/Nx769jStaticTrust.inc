// SPDX-License-Identifier: BSD-2-Clause-Patent
// D94AP 24A446 static cache provider for the standalone development kernel.
// No dynamic module or Image4 object can extend the boot set.
#include <libkern/crypto/sha2.h>
#include <libkern/section_keywords.h>
#include <TrustCache/API.h>

struct nx_static_set {
    uint8_t bytes[95012];
    TrustCache_t cache[4];
    uintptr_t source;
    unsigned loaded;
    bool sealed;
};
static SECURITY_READ_ONLY_LATE(struct nx_static_set) nx_set;
static const uint32_t nx_offsets[] = {20, 91748, 94892, 94964, 95012};

void nx769j_static_verify(const void *, size_t);
void nx769j_static_seal(void);
bool nx769j_static_admit(const uint8_t *, uint8_t);
bool nx769j_static_system_code(const uint8_t *, uint8_t);

void nx769j_static_verify(const void *base, size_t size) {
#if defined(NX769J_TB_STACK)
#if NX769J_TB_STACK != 1 || !defined(NX769J_METAL_MAINLINE) || NX769J_METAL_MAINLINE != 1 || defined(NX769J_METAL_R272)
#error "Invalid TB710FU NativeMetal pairing"
#endif
    static const uint8_t pin[32] = {
        0x85,0x1a,0x12,0x2b,0x7a,0x7c,0x92,0x9b,0x48,0x0f,0xa7,0xcb,0xdf,0x2a,0xf8,0xc5,
        0x6a,0x4c,0x0f,0xe6,0x03,0xee,0x78,0xfb,0xb3,0xb2,0xdf,0x88,0x6c,0x56,0xc1,0x96
    };
#else
#if defined(NX769J_METAL_MAINLINE)
#if NX769J_METAL_MAINLINE != 1 || defined(NX769J_METAL_R272)
#error "Conflicting NativeMetal profiles"
#endif
    static const uint8_t pin[32] = {
        0x25,0xac,0xa1,0x69,0x88,0x24,0xfa,0xe2,0x48,0x09,0x3d,0xfe,0xca,0x87,0xae,0xf5,
        0xfa,0xf3,0x80,0x27,0xb1,0x43,0x49,0xf0,0x4c,0xb3,0xa6,0x94,0xd7,0xeb,0xb6,0x0f
    };
#elif !defined(NX769J_METAL_R272)
    static const uint8_t pin[32] = {
        0xc3,0x69,0xae,0x60,0x0d,0xb7,0x25,0xed,0xb3,0x5d,0x65,0x18,0x6c,0xa7,0x7b,0x1f,
        0x6f,0x03,0x8b,0x5b,0x24,0xe1,0x1b,0xf5,0x01,0xec,0xef,0x3b,0x07,0xa7,0xb6,0x31
    };
#elif NX769J_METAL_R272 == 1
    static const uint8_t pin[32] = {
        0xca,0x23,0xda,0x47,0x40,0x91,0x48,0xa3,0xca,0xa4,0x91,0xf4,0xd4,0x37,0x2b,0xd6,
        0x08,0x41,0x0d,0xae,0x34,0xe0,0x2e,0x5b,0x3e,0x06,0xb8,0xe0,0x2e,0x02,0x94,0x64
    };
#else
#error "Invalid NativeMetal profile"
#endif
#endif
    SHA256_CTX ctx;
    uint8_t digest[32];
    if (nx_set.source || !base || size != sizeof(nx_set.bytes))
        panic("NX769J unexpected static cache extent");
    memcpy(nx_set.bytes, base, size);
    SHA256_Init(&ctx);
    SHA256_Update(&ctx, nx_set.bytes, size);
    SHA256_Final(digest, &ctx);
    if (memcmp(digest, pin, sizeof(pin)))
        panic("NX769J static cache digest mismatch");
    nx_set.source = (uintptr_t)base;
}

void nx769j_static_seal(void) {
    if (nx_set.loaded != 4 || nx_set.sealed)
        panic("NX769J incomplete boot caches %u", nx_set.loaded);
    nx_set.sealed = true;
    printf("NX769J 24A446 static trust sealed modules=4 entries=3954\n");
}

static TCReturn_t mini_tc_loadModule(TrustCacheRuntime_t *rt, TCType_t type,
    TrustCache_t *out, uintptr_t addr, size_t len) {
    unsigned i = nx_set.loaded;
    if (!rt || !out || !nx_set.source || nx_set.sealed || i >= 4 ||
        addr != nx_set.source + nx_offsets[i] || len != sizeof(nx_set.bytes) - nx_offsets[i] ||
        type != ((!i || (i == 1 && rt->allowSecondStaticTC)) ? kTCTypeStatic : kTCTypeEngineering) ||
        (type == kTCTypeEngineering && !rt->allowEngineeringTC))
        return buildTCRet(kTCComponentLoadModule, kTCReturnNotPermitted, 0);
    size_t bytes = nx_offsets[i+1] - nx_offsets[i];
    const TrustCacheModule2_t *m = (const void *)(nx_set.bytes + nx_offsets[i]);
    if (m->version != kTCVersion2 || !m->numEntries ||
        sizeof(*m) + (size_t)m->numEntries * sizeof(m->entries[0]) != bytes)
        return buildTCRet(kTCComponentLoadModule, kTCReturnInvalidModule, 0);
    for (unsigned j = 0; j < m->numEntries; ++j) {
        if (m->entries[j].hashType != 2 || m->entries[j].reserved0 ||
            (j && memcmp(m->entries[j-1].CDHash, m->entries[j].CDHash, kTCEntryHashSize) >= 0))
            return buildTCRet(kTCComponentLoadModule, kTCReturnInvalidModule, 1);
    }
    TrustCache_t **head = type == kTCTypeStatic ? &rt->staticTCHead : &rt->engineeringTCHead;
    *out = (TrustCache_t){ .type=type, .moduleSize=bytes, .module=(const void *)m, .next=*head };
    if (*head) (*head)->prev = out;
    *head = out;
    nx_set.cache[i] = *out;
    ++nx_set.loaded;
    return buildTCRet(kTCComponentLoadModule, kTCReturnSuccess, 0);
}

static const TrustCacheEntry2_t *nx_find(const uint8_t *hash, TCQueryType_t type,
    TrustCacheQueryToken_t *token) {
    if (!nx_set.sealed || !hash || type >= kTCQueryTypeLoadable) return NULL;
    for (unsigned i = 0; i < 4; ++i) {
        const TrustCache_t *cache = &nx_set.cache[i];
        if (type == kTCQueryTypeStatic && cache->type != kTCTypeStatic) continue;
        const TrustCacheModule2_t *m = (const void *)cache->module;
        uint32_t lo = 0, hi = m->numEntries;
        while (lo < hi) {
            uint32_t mid = lo + (hi - lo) / 2;
            const TrustCacheEntry2_t *e = &m->entries[mid];
            int order = memcmp(hash, e->CDHash, kTCEntryHashSize);
            if (order < 0) hi = mid;
            else if (order > 0) lo = mid + 1;
            else {
                if (token) *token = (TrustCacheQueryToken_t){cache, e};
                return e;
            }
        }
    }
    return NULL;
}

bool nx769j_static_admit(const uint8_t *hash, uint8_t type) {
    const TrustCacheEntry2_t *e = nx_find(hash, kTCQueryTypeAll, NULL);
    return e && e->hashType == type;
}

bool nx769j_static_system_code(const uint8_t *hash, uint8_t type) {
    const TrustCacheEntry2_t *e = nx_find(hash, kTCQueryTypeStatic, NULL);
    return e && e->hashType == type;
}

static TCReturn_t mini_tc_query(const TrustCacheRuntime_t *rt, TCQueryType_t type,
    const uint8_t *hash, TrustCacheQueryToken_t *token) {
    return buildTCRet(kTCComponentQuery, rt && nx_find(hash, type, token) ?
        kTCReturnSuccess : kTCReturnNotFound, 0);
}

static TCReturn_t mini_tc_getCapabilities(const TrustCache_t *cache, TCCapabilities_t *out) {
    if (!cache || !out || !cache->module || cache->module->version != kTCVersion2)
        return buildTCRet(kTCComponentModuleCapabilities, kTCReturnInvalidArguments, 0);
    *out = kTCCapabilityHashType | kTCCapabilityFlags | kTCCapabilityConstraintsCategory;
    return buildTCRet(kTCComponentModuleCapabilities, kTCReturnSuccess, 0);
}

static TCReturn_t mini_tc_getUUID(const TrustCache_t *cache, uint8_t *uuid) {
    if (!cache || !uuid || !cache->module || cache->module->version != kTCVersion2)
        return buildTCRet(kTCComponentGetUUID, kTCReturnInvalidArguments, 0);
    memcpy(uuid, ((const TrustCacheModule2_t *)cache->module)->uuid, kUUIDSize);
    return buildTCRet(kTCComponentGetUUID, kTCReturnSuccess, 0);
}

static TCReturn_t mini_tc_checkRuntimeForUUID(const TrustCacheRuntime_t *rt,
    const uint8_t *uuid, const TrustCache_t **out) {
    if (rt && uuid && nx_set.sealed) for (unsigned i = 0; i < 4; ++i) {
        const TrustCacheModule2_t *m = (const void *)nx_set.cache[i].module;
        if (!memcmp(m->uuid, uuid, kUUIDSize)) {
            if (out) *out = &nx_set.cache[i];
            return buildTCRet(kTCComponentCheckRuntimeForUUID, kTCReturnSuccess, 0);
        }
    }
    return buildTCRet(kTCComponentCheckRuntimeForUUID, kTCReturnNotFound, 0);
}

static TCReturn_t mini_tc_getModule(const TrustCache_t *cache, const uint8_t **buf, size_t *len) {
    if (!cache || !buf || !len || !cache->module)
        return buildTCRet(kTCComponentGetModule, kTCReturnInvalidArguments, 0);
    *buf = (const uint8_t *)cache->module;
    *len = cache->moduleSize;
    return buildTCRet(kTCComponentGetModule, kTCReturnSuccess, 0);
}

#define NX_TC_FIELD(name, type, value) \
static TCReturn_t mini_tc_queryGet##name(const TrustCacheQueryToken_t *t, type *out) { \
    if (!t || !t->trustCache || !t->trustCacheEntry || !out) \
        return buildTCRet(kTCComponentQuery, kTCReturnInvalidArguments, 0); \
    *out = (value); \
    return buildTCRet(kTCComponentQuery, kTCReturnSuccess, 0); \
}
NX_TC_FIELD(TCType, TCType_t, t->trustCache->type)
NX_TC_FIELD(HashType, uint8_t, ((const TrustCacheEntry2_t *)t->trustCacheEntry)->hashType)
NX_TC_FIELD(Flags, uint64_t, ((const TrustCacheEntry2_t *)t->trustCacheEntry)->flags)
NX_TC_FIELD(ConstraintCategory, uint8_t, ((const TrustCacheEntry2_t *)t->trustCacheEntry)->constraintCategory)
#undef NX_TC_FIELD
static TCReturn_t mini_tc_queryGetCapabilities(const TrustCacheQueryToken_t *t, TCCapabilities_t *out) {
    return mini_tc_getCapabilities(t ? t->trustCache : NULL, out);
}
static TCReturn_t mini_tc_queryGetUUID(const TrustCacheQueryToken_t *t, uint8_t *out) {
    return mini_tc_getUUID(t ? t->trustCache : NULL, out);
}
static TCReturn_t mini_tc_load(TrustCacheRuntime_t *rt, TCType_t type, TrustCache_t *cache,
    uintptr_t payload, size_t bytes, uintptr_t manifest, size_t length) {
    return buildTCRet(kTCComponentLoad, kTCReturnNotPermitted, 0);
}
static TCReturn_t mini_tc_constructInvalid(TrustCache_t *cache, const uint8_t *data, size_t size) {
    return buildTCRet(kTCComponentConstructInvalid, kTCReturnUnsupported, 0);
}
static TCReturn_t mini_tc_extractModule(TrustCache_t *cache, const uint8_t *data, size_t size) {
    return buildTCRet(kTCComponentExtractModule, kTCReturnUnsupported, 0);
}
