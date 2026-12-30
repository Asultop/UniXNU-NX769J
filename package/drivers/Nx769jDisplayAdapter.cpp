// SPDX-License-Identifier: BSD-2-Clause-Patent
// Read-only DPU qualification and mediated display service lifecycle.
#include "Nx769jDriverManager.h"
#include <stdint.h>
extern "C" bool nx769j_dpu_qualify_probe(void);
extern "C" unsigned nx769j_dpu_pipe_mask(void);
extern "C" void nx769j_display_dpu_start(void);
extern "C" void nx769j_display_dpu_retire(void);
extern "C" volatile uint32_t nx769j_display_dpu_state;
#ifdef NX769J_RESIDENT_IO
extern "C" bool nx769j_resident_presenter_start(void);
extern "C" bool nx769j_sweet_display_start(void);
extern "C" bool nx769j_paired_refresh_start(void);
extern "C" bool nx769j_panel_refresh_start(void);
#endif
static unsigned probed,qualified,published,retired;
static int contract(void) { return 1116u==1116u && 2480u==2480u && 4464u==1116u*4u; }
static int advance(void *context,unsigned stage,uint64_t deadline) {
    (void)context;(void)deadline;
    if (retired) return 0;
    if (stage==NX_DRIVER_PROBE) {
        if (probed || !contract()) return 0;
        probed=1;return 1;
    }
    if (!probed) return 0;
    if (stage==NX_DRIVER_CONTROLLER) {
        qualified=nx769j_dpu_qualify_probe() && (nx769j_dpu_pipe_mask()==1 || nx769j_dpu_pipe_mask()==3);
        return qualified;
    }
    if (stage==NX_DRIVER_PROTOCOL) return qualified;
    if (stage==NX_DRIVER_SERVICE) {
#ifdef NX769J_RESIDENT_IO
        if (nx769j_dpu_pipe_mask()==3) {
            // The paired Magic9 mode uses the existing splash mapping.
            if (!nx769j_paired_refresh_start()) return 0;
        } else {
            if (!nx769j_panel_refresh_start()) return 0;
#endif
        nx769j_display_dpu_start();
        if (!( __atomic_load_n(&nx769j_display_dpu_state,__ATOMIC_ACQUIRE) & (1u<<31))) return 0;
#ifdef NX769J_RESIDENT_IO
        }
        if (!nx769j_resident_presenter_start()) return 0;
        if (!nx769j_sweet_display_start()) return 0;
#endif
        __atomic_store_n(&published,1,__ATOMIC_RELEASE);return 1;
    }
    if (stage==NX_DRIVER_READY) return __atomic_load_n(&published,__ATOMIC_ACQUIRE);
    return 0;
}
static int quiesce(void *context,unsigned stage,uint64_t deadline) {
    (void)context;(void)stage;(void)deadline;
    nx769j_display_dpu_retire();
    __atomic_store_n(&published,0,__ATOMIC_RELEASE);retired=1;
    return 1;
}
#ifdef NX769J_PACK_MODULE
extern "C" int nx769j_pack_display_advance(void *context,unsigned stage,uint64_t deadline) {
    return advance(context,stage,deadline);
}
extern "C" int nx769j_pack_display_quiesce(void *context,unsigned stage,uint64_t deadline) {
    return quiesce(context,stage,deadline);
}
#else
extern "C" const struct nx_driver_ops nx769j_driver_ops_display={advance,quiesce,0};
#endif
