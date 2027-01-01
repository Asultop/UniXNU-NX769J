// SPDX-License-Identifier: BSD-2-Clause-Patent
// Copyright (c) 2026, UniXNU contributors. All rights reserved.
// Copyright (c) 2026 zorn port contributors. All rights reserved.
// Z60U aa70465 ios26/NX721JQseed26.h and native_display28.py with the
// K80 87a1a27 buildQseedK80478 correction. See LICENSE.z60u and LICENSE.k80.
#pragma once
#include <stdint.h>

namespace NxQseed {
constexpr uint32_t Width = 1206, Height = 2622, Pitch = 4864;
constexpr uint32_t PanelWidth = 1116, PanelHeight = 2480, PanelPitch = PanelWidth * 4;
constexpr uint32_t Front = 0xe3940000u, Tile = PanelWidth / 2, Qseed = 0xa00;
constexpr uint32_t PhaseOne = 1u << 21;
constexpr uint32_t Step = (uint64_t(PhaseOne) * Height + PanelHeight / 2) / PanelHeight;
constexpr uint32_t Centre = Width / 2 * PhaseOne, Start = Centre - Tile * Step;
static_assert(Step > PhaseOne && Start / PhaseOne == 13 && Start + Tile * Step == Centre);

// The direct surface may use its own pitch within one 32 MiB scanout slot.
// DPU10 separately validates linear BGRA, dimensions, page ownership and fences.
constexpr bool surface(uint32_t pitch, uint64_t bytes) {
    return pitch >= Width * 4 && !(pitch & 3u) && pitch <= (32u << 20) / Height &&
           bytes >= uint64_t(pitch) * Height;
}
constexpr uint32_t pair(uint32_t width, uint32_t height) { return width | (height << 16); }
constexpr uint32_t Unity = pair(Tile, PanelHeight);
constexpr uint32_t Base[] = {0x5000, 0x7000};
constexpr unsigned PipeRegisters = 24;
struct Register { uint32_t relative, value; };
struct Pipe { Register regs[PipeRegisters]; };

// K80 v477 observed blend_cfg bit 31 reading back clear. The RAM32
// consumer verifies the exact template, clears that bit before writing,
// then compares the full word. No readback bits are masked.
constexpr uint32_t TemplateMode = (1u << 31) | (1u << 29) | (3u << 16) |
                                  (1u << 14) | (1u << 10) | 1u;
static_assert(TemplateMode == 0xa0034401u);
constexpr uint32_t Mode = TemplateMode & ~(1u << 31);

constexpr Pipe scaledPipe(unsigned pipe) {
    const uint32_t first = Start + pipe * Tile * Step;
    const uint32_t left = first / PhaseOne, phase = first % PhaseOne;
    const uint32_t end = (first + (Tile - 1) * Step) / PhaseOne + 2;
    const uint32_t size = pair(end - left, Height);
    // RAM32's 25th field, stride, belongs to the DPU10 buffer switch here.
    return {{
        {0x00, size}, {0x08, left},
        {0x100, 0}, {0x104, 0}, {0x108, size},
        {0x110, 0}, {0x114, 0}, {0x118, size},
        {0x120, 0}, {0x124, 0}, {0x128, size},
        {Qseed + 0x90, phase}, {Qseed + 0x94, 0},
        {Qseed + 0x98, phase}, {Qseed + 0x9c, 0},
        {Qseed + 0x10, Step}, {Qseed + 0x14, Step},
        {Qseed + 0x18, Step}, {Qseed + 0x1c, Step},
        {Qseed + 0x20, 0x02040204}, {Qseed + 0x40, size}, {Qseed + 0x44, size},
        {Qseed + 0x48, Unity}, {Qseed + 0x04, Mode}
    }};
}
constexpr Pipe Scaled[] = {scaledPipe(0), scaledPipe(1)};
static_assert(Scaled[0].regs[0].value == pair(590, Height) &&
              Scaled[1].regs[0].value == pair(590, Height) &&
              Scaled[1].regs[1].value + 590 <= Width);

struct Plan {
    bool valid = false;
    uint32_t original[2][PipeRegisters]{};

    template<class Port>
    static bool route(Port &p, unsigned pipe, bool boot) {
        const auto read = [&](uint32_t reg) { return p.read(Base[pipe] + reg); };
        return read(0x0c) == Unity && read(0x10) == pipe * Tile &&
               read(0x30) == 0x237ff && read(0x34) == 0x03020001 &&
               read(0x38) == 0x80000000u && !read(0x170) && read(Qseed) == 0x3003 &&
               (!boot || (read(0x14) == Front && read(0x24) == PanelPitch));
    }

    // Sample the complete inherited programming twice before allowing a
    // write. Preserve every dormant phase and pixel-extension word for restore.
    template<class Port>
    bool capture(Port &p) {
        valid = false;
        for (unsigned pass = 0; pass != 2; ++pass) {
            for (unsigned i = 0; i != 2; ++i) {
                if (!route(p, i, true)) return false;
                for (unsigned j = 0; j != PipeRegisters; ++j) {
                    const auto value = p.read(Base[i] + Scaled[i].regs[j].relative);
                    if (value == UINT32_MAX || (pass && original[i][j] != value)) return false;
                    original[i][j] = value;
                }
                if (original[i][0] != Unity || original[i][1] != i * Tile ||
                    original[i][PipeRegisters - 1]) return false;
            }
        }
        valid = true;
        return true;
    }

    uint32_t expected(unsigned pipe, uint32_t relative, bool scaled) const {
        if (!valid || pipe >= 2) return UINT32_MAX;
        for (unsigned j = 0; j != PipeRegisters; ++j) {
            const auto &reg = Scaled[pipe].regs[j];
            if (reg.relative == relative) return scaled ? reg.value : original[pipe][j];
        }
        return UINT32_MAX;
    }

    template<class Port>
    bool matches(Port &p, bool scaled) const {
        if (!valid) return false;
        for (unsigned i = 0; i != 2; ++i) {
            if (!route(p, i, false)) return false;
            for (unsigned j = 0; j != PipeRegisters; ++j) {
                const auto &reg = Scaled[i].regs[j];
                if (p.read(Base[i] + reg.relative) != (scaled ? reg.value : original[i][j]))
                    return false;
            }
        }
        return true;
    }

    // Called under the DPU writer lease in a quiet CTL transaction. On
    // partial write or readback failure the owner must retain both buffers
    // and withhold the flush. Never rewrite an unknown intermediate state.
    template<class Port>
    bool program(Port &p, bool scaled) const {
        if (!matches(p, !scaled)) return matches(p, scaled);
        for (unsigned i = 0; i != 2; ++i) {
            for (unsigned j = 0; j != PipeRegisters; ++j) {
                const auto &reg = Scaled[i].regs[j];
                p.write(Base[i] + reg.relative, scaled ? reg.value : original[i][j]);
            }
        }
        return matches(p, scaled);
    }
};
}
