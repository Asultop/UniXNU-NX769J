// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../gpu/observer/GmuHfi.h"
#include "../gpu/observer/GmuFeatures.h"
#include <cstring>

using namespace nx_gpu::hfi;
using Ring = uint32_t[Capacity];
extern "C" int hfi_enqueue(Ring *ring, unsigned read, unsigned *write, const uint32_t *cmd,
                           unsigned words, unsigned seq, uint32_t *request) {
    Cursor pos{read, *write};
    const bool ok = enqueuePrivate(*ring, pos, cmd, words, seq, *request);
    *write = pos.write;
    return ok;
}
extern "C" unsigned hfi_ack(const Ring *ring, unsigned *read, unsigned write, uint32_t request) {
    Cursor pos{*read, write};
    const auto reply = acknowledge(*ring, pos, request);
    *read = pos.read;
    return unsigned(reply);
}

extern "C" unsigned gpu_acd(const uint32_t *input, uint32_t *out) {
    using namespace nx_gpu;
    uint32_t rows[dcvs::Count];
    std::memcpy(rows, input ? input : features::Levels, sizeof(rows));
    features::Acd table{};
    if (!features::build(rows, table)) return 0;
    std::memcpy(out, table.words, sizeof(table.words));
    return features::AcdWords;
}

extern "C" int gpu_cp_init(bool secondary, bool lpac, bool dms, uint64_t list, uint32_t *out) {
    using namespace nx_gpu::features;
    CpInit cmd;
    if (!cpInit(secondary ? Engine::Lpac : Engine::Main, lpac, dms, list, cmd)) return 0;
    std::memcpy(out, cmd.words, sizeof(cmd.words));
    return CpWords;
}

extern "C" int gpu_control(unsigned id, uint32_t *out) {
    using namespace nx_gpu::features;
    if (id >= Count) return 0;
    std::memcpy(out, Controls[id], sizeof(Controls[id]));
    return 4;
}
