// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-testable Adreno 750 lifecycle contract for NX769J SM8650.
#ifndef NX769J_GPU_ADAPTER_H
#define NX769J_GPU_ADAPTER_H
#include <stdint.h>
#include "../drivers/Nx769jDriverManager.h"

enum nx769j_gpu_phase { NX_GPU_OFF, NX_GPU_PROBED, NX_GPU_POWERED,
    NX_GPU_FIRMWARE, NX_GPU_ZAP, NX_GPU_SMMU, NX_GPU_FENCE,
    NX_GPU_READY, NX_GPU_RECOVERING, NX_GPU_DIRTY, NX_GPU_RETIRED, NX_GPU_PARKED };
struct nx769j_gpu_contract {
    uint64_t gpucc_base, gpucc_bytes, smmu_base, smmu_bytes, gpu_base, gpu_bytes;
    uint32_t chip_id, fence_timeout_ms;
};
struct nx769j_gpu_backend {
    void *context;
    int (*probe)(void *,const struct nx769j_gpu_contract *);
    int (*power)(void *);
    int (*firmware)(void *,int zap);
    int (*smmu)(void *);
    int (*fence)(void *,uint32_t timeout_ms);
    int (*recover)(void *);
    int (*quiesce)(void *);
};
struct nx769j_gpu_state { enum nx769j_gpu_phase phase; uint32_t fence, recoveries; unsigned owned; };
#ifdef __cplusplus
extern "C" {
#endif
extern const struct nx_driver_ops nx769j_driver_ops_gpu;
extern const struct nx769j_gpu_contract nx769j_gpu_adreno750_contract;
int nx769j_gpu_state_snapshot(struct nx769j_gpu_state *out);
int nx769j_gpu_recover_once(void);
void nx769j_gpu_test_install(const struct nx769j_gpu_backend *);
#ifdef __cplusplus
}
#endif
#endif
