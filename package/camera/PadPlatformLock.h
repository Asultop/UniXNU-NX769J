// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "../usb/AppsSmmuLock.h"

// USB uses the same Sm8650Platform lock for RPMh TCS 2 and Apps SMMU.
// Camera requires the shared implementation for either operation.
enum class PadPlatformResource { AppsSmmu, Rpmh };
class PadPlatformGuard {
    AppsSmmuLock lock;
public:
    explicit PadPlatformGuard(PadPlatformResource) {}
    explicit operator bool() const { return sm8650_apps_smmu_lock && lock.ready(); }
    PadPlatformGuard(const PadPlatformGuard &) = delete;
    PadPlatformGuard &operator=(const PadPlatformGuard &) = delete;
};
