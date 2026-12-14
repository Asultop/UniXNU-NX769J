// SPDX-License-Identifier: BSD-2-Clause-Patent
// The two NX769J reservations are adjacent. Only PT_LOAD bytes have a
// destination. Keep the staging buffer private until both MDTs pass.
#pragma once
#include "../battery/adsp/Nx769jAdspPlan.h"

namespace nx_modem {
struct AdspStage {
    static_assert(NX_ADSP_DTB_BASE + NX_ADSP_DTB_SIZE == NX_ADSP_BASE, "ADSP reservation order");
    static constexpr size_t Capacity = NX_ADSP_DTB_SIZE + NX_ADSP_SIZE;
    uint8_t *memory;
    size_t capacity;
    uint32_t loads, copied, zeroed;
    bool ready;

    bool begin() {
        loads = copied = zeroed = 0;
        ready = false;
        return memory && capacity == Capacity;
    }
    // The parser has already checked segment ordering. Check the destination
    // independently before forming a pointer. Never use ELF file offsets here.
    uint8_t *segment(bool dtb, const NxAdspItem &item) {
        const uint32_t base = dtb ? NX_ADSP_DTB_BASE : NX_ADSP_BASE;
        const uint32_t bytes = dtb ? NX_ADSP_DTB_SIZE : NX_ADSP_SIZE;
        if (ready || !memory || capacity != Capacity || !item.program ||
            (dtb ? item.program != 1 || loads != 0 : item.program != loads || loads > 55) ||
            item.address < base || item.address - base >= bytes || !item.memory_size ||
            item.memory_size > bytes - (item.address - base) || item.file_size > item.memory_size)
            return nullptr;
        uint8_t *dst = memory + (item.address - NX_ADSP_DTB_BASE);
        const uint32_t fill = item.memory_size - item.file_size;
        if (fill) memset(dst + item.file_size, 0, fill);
        ++loads;
        copied += item.file_size;
        zeroed += fill;
        return dst;
    }
    bool finish(uint32_t files, uint32_t bss) {
        ready = loads == 56 && copied == files && zeroed == bss &&
                nx_adsp_le32(memory) == 0x4c474643; // CFGL
        return ready;
    }
};
} // namespace nx_modem
