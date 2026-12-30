// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once

// A worker may hold one outstanding read. Only the primary display work
// loop can admit or end it. A producer sees the key until both work-loop
// and companion checks have completed, even across a competing flip.
struct DpuPreview {
    uint64_t serial=0, owner=0, generation=0, ticket=0;
};

extern "C" bool houji_dpu10_preview_check(const native_dpu::SurfaceKey *,
                                            const IOMemoryDescriptor *, DpuPreview *, bool);
extern "C" bool houji_dpu10_preview_current(const DpuPreview *);
extern "C" bool houji_dpu10_preview_end(const DpuPreview *);
