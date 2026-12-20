// SPDX-License-Identifier: BSD-2-Clause-Patent
// Keep CPU presentation as the safe default until the DPU SMMU path completes
// a hardware swap and latch on the handset. The patched GopFramebuffer and
// Nx769jDpuSmmu still share this one value when the mode is selected explicitly.
#include "Nx769jScanoutMode.h"
#include <pexpert/pexpert.h>

extern "C" unsigned nx769j_scanout_mode(void)
{
    unsigned mode = kNx769jScanoutDefault;
    PE_parse_boot_argn("dpu-scanout", &mode, sizeof(mode));
    return mode;
}
