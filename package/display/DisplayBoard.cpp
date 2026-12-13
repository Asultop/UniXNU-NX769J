// SPDX-License-Identifier: BSD-2-Clause-Patent
// Board glue for the display taken from the houji port (SweetFramebuffer.cpp, SweetSurface.cpp).
//
// The legacy framebuffer still copies to the panel on the CPU. Provide its
// fence hooks for builds that do not use the GPU for presentation.
#include <stdint.h>

extern "C" {
// No GPU: no fence to wait for and no frame to bracket.
uint32_t native_adreno_present_capture_fence(void) { return 0; }
int native_adreno_present_begin_frame(uint32_t) { return 0; }
void native_adreno_present_end(void) {}
}
