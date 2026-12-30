// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../gpu/Nx769jGpuAdapter.h"
extern "C" int printf(const char *, ...);

const struct nx769j_gpu_contract nx769j_gpu_adreno750_contract={
    0x03d90000ULL,0xa000ULL,0x03da0000ULL,0x40000ULL,0x03d00000ULL,0x40000ULL,
    0x43051401u,200u};
#ifdef NX769J_RESIDENT_IO
extern "C" {
int nx769j_resident_gpu_probe(void);
int nx769j_resident_gpu_power(void);
int nx769j_resident_gpu_smmu(void);
int nx769j_resident_gpu_firmware(void);
int nx769j_resident_gpu_command(void);
int nx769j_resident_gpu_publish(void);
#if defined(NX769J_ORDERLY_EDL) && NX769J_ORDERLY_EDL
int nx769j_resident_gpu_drain(uint64_t deadline_ms);
#endif
}
static nx769j_gpu_state state={NX_GPU_OFF,0,0,0};
static int advance(void *,unsigned stage,uint64_t) {
    switch (stage) {
    case NX_DRIVER_PROBE:
        if (state.phase!=NX_GPU_OFF || !nx769j_resident_gpu_probe()) return 0;
        state.phase=NX_GPU_PROBED;return 1;
    case NX_DRIVER_POWER:
        if (state.phase!=NX_GPU_PROBED) return 0;
        state.owned=1;
        if (!nx769j_resident_gpu_power()) return 0;
        state.phase=NX_GPU_POWERED;return 1;
    case NX_DRIVER_CONTROLLER:
        if (state.phase!=NX_GPU_POWERED || !nx769j_resident_gpu_smmu()) return 0;
        state.owned|=2;state.phase=NX_GPU_SMMU;return 1;
    case NX_DRIVER_FIRMWARE:
        if (state.phase!=NX_GPU_SMMU || !nx769j_resident_gpu_firmware()) return 0;
        state.phase=NX_GPU_FIRMWARE;return 1;
    case NX_DRIVER_PROTOCOL:
        if (state.phase!=NX_GPU_FIRMWARE || !nx769j_resident_gpu_command()) return 0;
        state.fence=1;state.phase=NX_GPU_ZAP;return 1;
    case NX_DRIVER_SERVICE:
        if (state.phase!=NX_GPU_ZAP || !state.fence || !nx769j_resident_gpu_publish()) return 0;
        state.phase=NX_GPU_FENCE;return 1;
    case NX_DRIVER_READY:
        if (state.phase!=NX_GPU_FENCE) return 0;
        state.phase=NX_GPU_READY;return 1;
    default:return 0;
    }
}
static int quiesce(void *,unsigned stage,uint64_t deadline) {
#if defined(NX769J_ORDERLY_EDL) && NX769J_ORDERLY_EDL
    if (stage==NX_DRIVER_READY && state.phase==NX_GPU_READY && state.owned==3 &&
        state.fence && deadline && nx769j_driver_resetting()==1 &&
        nx769j_resident_gpu_drain(deadline)==1) {
        // A drained CP retains power, mappings and backing until hardware reset.
        state.phase=NX_GPU_PARKED;
        return NX_DRIVER_PARKED;
    }
#else
    (void)stage;(void)deadline;
#endif
    // Once active, this hardware owner lives until reset. Never free DMA
    // mappings while the command processor may still be using them.
    state.phase=state.owned ? NX_GPU_DIRTY : NX_GPU_RETIRED;
    return !state.owned;
}
#ifdef NX769J_PACK_MODULE
extern "C" int nx769j_pack_gpu_advance(void *context,unsigned stage,uint64_t deadline) {
    return advance(context,stage,deadline);
}
extern "C" int nx769j_pack_gpu_quiesce(void *context,unsigned stage,uint64_t deadline) {
    return quiesce(context,stage,deadline);
}
#else
extern "C" const struct nx_driver_ops nx769j_driver_ops_gpu={advance,quiesce,0};
#endif
int nx769j_gpu_state_snapshot(struct nx769j_gpu_state *out) { if(!out)return 0;*out=state;return 1; }
#else
static struct nx769j_gpu_backend backend;
static struct nx769j_gpu_state state={NX_GPU_OFF,0,0,0};
static unsigned retired;
extern "C" void nx769j_gpu_test_install(const struct nx769j_gpu_backend *b) { if (b) backend=*b; }

static int advance(void *context,unsigned stage,uint64_t deadline) {
    (void)context;(void)deadline;
    if (retired) return 0;
    switch(stage) {
    case NX_DRIVER_PROBE:
        if (state.phase!=NX_GPU_OFF || !backend.probe || backend.probe(backend.context,&nx769j_gpu_adreno750_contract)!=1) return 0;
        state.phase=NX_GPU_PROBED;return 1;
    case NX_DRIVER_POWER:
        if (state.phase!=NX_GPU_PROBED || !backend.power || backend.power(backend.context)!=1) return 0;
        state.phase=NX_GPU_POWERED;state.owned|=1u;return 1;
    case NX_DRIVER_CONTROLLER:
        if (state.phase!=NX_GPU_POWERED || !backend.smmu || backend.smmu(backend.context)!=1) return 0;
        state.phase=NX_GPU_SMMU;state.owned|=2u;return 1;
    case NX_DRIVER_FIRMWARE:
        if (state.phase!=NX_GPU_SMMU || !backend.firmware || backend.firmware(backend.context,0)!=1) return 0;
        state.phase=NX_GPU_FIRMWARE;return 1;
    case NX_DRIVER_PROTOCOL:
        if (state.phase!=NX_GPU_FIRMWARE || !backend.firmware || backend.firmware(backend.context,1)!=1) return 0;
        state.phase=NX_GPU_ZAP;return 1;
    case NX_DRIVER_SERVICE:
        if (state.phase!=NX_GPU_ZAP || !backend.fence || backend.fence(backend.context,nx769j_gpu_adreno750_contract.fence_timeout_ms)!=1) return 0;
        state.phase=NX_GPU_FENCE;state.fence++;return 1;
    case NX_DRIVER_READY:
        if (state.phase!=NX_GPU_FENCE) return 0;
        state.phase=NX_GPU_READY;return 1;
    default:return 0;
    }
}
static int quiesce(void *context,unsigned stage,uint64_t deadline) {
    (void)context;(void)stage;(void)deadline;
    if (retired) return 1;
    if (!backend.quiesce || backend.quiesce(backend.context)!=1) {state.phase=NX_GPU_DIRTY;return 0;}
    state.phase=NX_GPU_RETIRED;state.owned=0;retired=1;return 1;
}
#ifdef NX769J_PACK_MODULE
extern "C" int nx769j_pack_gpu_advance(void *context,unsigned stage,uint64_t deadline) {
    return advance(context,stage,deadline);
}
extern "C" int nx769j_pack_gpu_quiesce(void *context,unsigned stage,uint64_t deadline) {
    return quiesce(context,stage,deadline);
}
#else
extern "C" const struct nx_driver_ops nx769j_driver_ops_gpu={advance,quiesce,0};
#endif
int nx769j_gpu_state_snapshot(struct nx769j_gpu_state *out) { if(!out)return 0;*out=state;return 1; }
int nx769j_gpu_recover_once(void) {
    if (!backend.recover || state.phase!=NX_GPU_READY) return 0;
    state.phase=NX_GPU_RECOVERING;
    if (backend.recover(backend.context)!=1) {state.phase=NX_GPU_DIRTY;return 0;}
    state.phase=NX_GPU_READY;++state.recoveries;return 1;
}

#endif
