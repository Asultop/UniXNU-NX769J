/*
 * Weak bootstrap-only hooks for the resident framework.
 *
 * XNU performs a first bootstrap link before board archives are admitted.  The
 * framework archive is still compiled in that pass, so its adapter references
 * must have a harmless weak target.  The real Goodix/DPU provider archive is
 * force-loaded in the resident link and its strong definitions supersede these
 * symbols.  These definitions never report hardware readiness.
 */
#include <stdint.h>

#define NX769J_WEAK __attribute__((weak))

NX769J_WEAK volatile uint32_t nx769j_display_dpu_state;
NX769J_WEAK void nx769j_display_dpu_start(void) { nx769j_display_dpu_state = 0; }
NX769J_WEAK void nx769j_display_dpu_retire(void) { nx769j_display_dpu_state = 0; }
NX769J_WEAK uint32_t nx769j_dpu_pipe_mask(void) { return 0; }
NX769J_WEAK int nx769j_dpu_qualify_probe(void) { return 0; }

NX769J_WEAK void nx769j_touch_start(void) {}
NX769J_WEAK void nx769j_touch_stop(void) {}
NX769J_WEAK int nx769j_touch_ready(void) { return 0; }
NX769J_WEAK uint32_t nx769j_touch_polls(void) { return 0; }

NX769J_WEAK void nx769j_persona_ensure(void *p) { (void)p; }
