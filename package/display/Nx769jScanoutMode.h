// SPDX-License-Identifier: BSD-2-Clause-Patent
// One default for the patched GopFramebuffer and the display SMMU owner.
#ifndef NX769J_SCANOUT_MODE_H
#define NX769J_SCANOUT_MODE_H

enum { kNx769jScanoutDefault = 0 };

#ifdef __cplusplus
extern "C" {
#endif
unsigned nx769j_scanout_mode(void);
#ifdef __cplusplus
}
#endif

#endif
