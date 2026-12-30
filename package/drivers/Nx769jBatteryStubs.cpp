// SPDX-License-Identifier: BSD-2-Clause-Patent
// Resident desktop bring-up does not own the battery/ADSP transport yet.
// Keep the side-key monitor linkable with an explicit inactive answer.
extern "C" void Nx769jBatteryReport(const void *, unsigned) {}
extern "C" bool nx769j_adsp_battery_active(void) { return false; }
