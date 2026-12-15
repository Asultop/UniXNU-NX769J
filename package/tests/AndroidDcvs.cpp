// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../gpu/observer/GmuDcvs.h"
#include <cstring>

using namespace nx_gpu::dcvs;
extern "C" int gpu_level(unsigned index, unsigned *out) {
    if (index >= Count) return 0;
    const auto &l = Levels[index];
    const unsigned row[] = {l.mhz, l.gfx, l.bus, l.minimum, l.maximum};
    std::memcpy(out, row, sizeof(row));
    return 1;
}
extern "C" unsigned gpu_ddr(unsigned index) {
    return index < Buses ? Ddr[index] : 0;
}
extern "C" int gpu_dcvs(unsigned level, unsigned bus, unsigned ab, unsigned average, unsigned *out) {
    Command cmd{};
    const Result result = prepare(level, bus, ab != 0, average, cmd);
    std::memcpy(out, &cmd, sizeof(cmd));
    return int(result);
}
