/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#ifndef NX769J_APPS_SMMU_LOCK_H
#define NX769J_APPS_SMMU_LOCK_H
extern "C" bool sm8650_apps_smmu_lock(void) __attribute__((weak_import));
extern "C" void sm8650_apps_smmu_unlock(void) __attribute__((weak_import));
class AppsSmmuLock {
    bool held;
public:
    AppsSmmuLock():held(sm8650_apps_smmu_lock && sm8650_apps_smmu_unlock && sm8650_apps_smmu_lock()) {}
    ~AppsSmmuLock(){if(held)sm8650_apps_smmu_unlock();}
    bool transfer() {bool owned = held; held = false; return owned;}
    bool ready() const {return held || !sm8650_apps_smmu_lock;}
    AppsSmmuLock(const AppsSmmuLock&)=delete;
    AppsSmmuLock& operator=(const AppsSmmuLock&)=delete;
};
#endif
