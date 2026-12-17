// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J 24A446 root policy: board GPT geometry, compiled-in owner policies
// and dual-root identity order. Adapted from sheng's SourceRootPolicies.cpp:
// the 24A446 table is linked from build-verified-root.py instead of being
// handed off through /chosen/memory-map.
#pragma once
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include "verified_root.h"
#include "VerifiedBlockPolicy.h"
#include "NxRootIdentity.h"

static constexpr uint64_t kNxFirst = 115613440, kNxLast = 124002047;

extern "C" {
extern const uint8_t verified_root_key[VR_KEY_BYTES];
extern const struct vr_crypto vr_xnu_crypto;
}

// Check the two board policies before registering hardware-facing classes.
// Each is a signed header-only VROOT01 record for one of the two windows,
// in OS/SystemOS order, with the identity compiled into NxRootIdentity.h.
extern "C" bool native_source_root_policies_load(void)
{
    if (verified_root_policy_count != 2) return false;
    for (uint64_t i = 0; i != verified_root_policy_count; ++i) {
        const NativeVerifiedBlockPolicy &policy = verified_root_policies[i];
        if (!policy.manifest || policy.manifestBytes != VR_HEADER_BYTES + VR_SIGNATURE_BYTES) return false;
        struct vr_view view = {};
        if (vr_open_header(policy.manifest, policy.manifestBytes, verified_root_key, 1, &vr_xnu_crypto, &view) != VR_OK)
            return false;
        if (memcmp(view.volume_uuid, nxRootUuid[i], 16)) return false;
    }
    return true;
}
