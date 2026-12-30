// SPDX-License-Identifier: BSD-2-Clause-Patent
// Bind supervision to the transport selected at build time. The physical
// callback is only exported by the independently validated 16 GiB profile.
#pragma once
#if defined(NX769J_HFS_16G) && NX769J_HFS_16G
#if defined(NX769J_FAN_PULSE) || defined(NX769J_TCS_CONTROL)
#error "Diagnostic PMIC transactions require isolated Data"
#endif
extern "C" int nx769j_hfs_16g_active(void);
static inline bool nx769j_supervised_data() { return nx769j_hfs_16g_active() != 0; }
#else
extern "C" int nx769j_hfs_shadow_active(void);
static inline bool nx769j_supervised_data() { return nx769j_hfs_shadow_active() != 0; }
#endif
