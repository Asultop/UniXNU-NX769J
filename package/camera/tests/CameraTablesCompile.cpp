// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../Nx769jCameraTables.h"

static_assert(sizeof(CamRegWrite) == 16, "unexpected register tuple ABI");
static_assert(sizeof(kSc820csInit) / sizeof(kSc820csInit[0]) == 554, "OV16A1Q init count");
static_assert(sizeof(kSc820csMode1632x1224) / sizeof(kSc820csMode1632x1224[0]) == 650, "OV16A1Q mode count");
static_assert(sizeof(kSc1320csInit) / sizeof(kSc1320csInit[0]) == 1213, "S5KGN5SP03 init count");
static_assert(sizeof(kSc1320csMode1920x1080) / sizeof(kSc1320csMode1920x1080[0]) == 772, "S5KGN5SP03 mode count");

static_assert(NX769J_CAM_OUT_YUY2_BYTES == 1843200u, "UVC frame contract");

int main() {
    return (kSc820csInit[0].addr == 0x0103u && kSc820csInit[0].val == 1u && kSc820csInit[0].dataBytes == 1u &&
            kSc1320csInit[0].addr == 0xfcfcu && kSc1320csInit[0].val == 0x4000u && kSc1320csInit[0].dataBytes == 2u)
               ? 0
               : 1;
}
