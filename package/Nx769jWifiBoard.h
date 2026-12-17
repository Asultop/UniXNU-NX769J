// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J board data for the read-only Wi-Fi/Bluetooth survey. These values
// come from the NX769J ABL devicetree and Linux v6.16 gcc-sm8650.c; they are
// not sheng's SM8550 values. No SoC-invariant PHY table lives here.
#pragma once
#include <stdint.h>

namespace nx_wifi {
// NX769J ABL GDSCs and Linux v6.16 gcc-sm8650.c branch halt registers.
constexpr uint64_t Base = 0x16b000;
constexpr unsigned Size = 0x1004;
constexpr unsigned Offsets[] = {0x004, 0x1000, 0x020, 0x02c, 0x038, 0x03c, 0x048, 0x01c, 0x054};
constexpr unsigned Count = sizeof(Offsets) / sizeof(Offsets[0]);
} // namespace nx_wifi

namespace nx_radio {
// Linux v6.16 gcc-sm8650.c: QUP2 SE6, master AHB, slave AHB, core, core 2x.
constexpr uint64_t Gcc = 0x11e000;
constexpr unsigned Branches[] = {0x754, 0x528c, 0x5290, 0x5294, 0x52a4};
constexpr unsigned Length = 0x52a8;

// SM8650 TLMM GPIO16..19 and GPIO94..96. Sample only CFG and IN_OUT.
constexpr uint64_t PinsBase = 0xf100000;
constexpr unsigned PinStride = 0x1000, RadioFirst = 16, PcieFirst = 94;
constexpr unsigned RadioSize = 3 * PinStride + 8, PcieSize = 2 * PinStride + 8;

struct RadioSupply {
    char key[9];
    unsigned microvolts;
};
// Provider order matches nx769j_wifi.RAILS, not the hardware enable order.
constexpr RadioSupply supplies[] = {
    {"ldob15", 1800000}, {"ldoc3", 1200000}, {"ldok6", 1800000}, {"smpc1", 1316000},
    {"smpc3", 916000}, {"smpc6", 1864000}, {"smpc2", 976000}, {"smpi4", 940000},
};

// /reserved-memory/aop_cmd_db_region@81c60000 (qcom,cmd-db, no-map).
constexpr uint64_t CmdDbBase = 0x81c60000;
constexpr unsigned CmdDbSize = 0x20000;
} // namespace nx_radio
