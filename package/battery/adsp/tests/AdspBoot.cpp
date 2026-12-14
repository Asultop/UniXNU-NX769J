// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../AdspBoot.h"
#include "../Drv2.h"
#include <cassert>
using namespace nx769j_power;
int main() {
    BootGrant early, late;
    assert(!early.grant() && !early.cancel());
    assert(early.offer() && !early.offer() && early.grant() && !early.cancel());
    assert(early.take() && !early.take() && !early.grant());
    assert(late.offer() && late.cancel() && !late.grant() && !late.take());
    Drv2 lock{};
    assert(lock.acquire(Drv2::Touch) && !lock.acquire(Drv2::Adsp));
    assert(!lock.release(Drv2::Adsp) && lock.owned(Drv2::Touch));
    assert(lock.release(Drv2::Touch) && lock.acquire(Drv2::Adsp));
    assert(!lock.acquire(Drv2::Touch) && !lock.acquire(Drv2::Adsp) && lock.release(Drv2::Adsp));
    const uint8_t cfgl[] = {'C', 'F', 'G', 'L'};
    constexpr uint64_t base = 0x8c0004000ULL, size = 0x80000000;
    FirmwarePair pair{{cfgl, base, 4096}, {cfgl, base + 4096, 12288}, cfgl,
                      NX_ADSP_DTB_SIZE + NX_ADSP_SIZE, 2};
    assert(pair.valid(base, size));
    assert(!pair.valid(0x80000000, size) && !pair.valid(base, UINT64_MAX));
    pair.dsp.physical = base;
    assert(!pair.valid(base, size));
    pair.dsp.physical = base + size - 8192;
    assert(!pair.valid(base, size));
    pair.dsp.physical = base + 4097;
    assert(!pair.valid(base, size));
    pair.dsp.physical = uint32_t(base + 4096);
    assert(!pair.valid(base, size));
    pair.dsp.physical = base + 4096;
    pair.dsp.extent = 8192;
    assert(!pair.valid(base, size));
}
