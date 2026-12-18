// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <limits.h>
#include <stdint.h>

#include "../Nx769jBatteryPolicy.h"

#define CHECK(c) do { if (!(c)) return __LINE__; } while (0)

int
main(void)
{
	int fields[5];
    CHECK(nx769j_battery_reading(" 55 3900 -600 0 0", fields));
    CHECK(fields[0] == 55 && fields[2] == -600 && fields[3] == 0);
    CHECK(nx769j_battery_reading(" 99 8890 2280 1 1\n", fields));
    CHECK(fields[1] == 8890 && fields[2] == 2280);
    CHECK(!nx769j_battery_reading(" 2 4000 - 0 2", fields));
    CHECK(!nx769j_battery_reading(" 2 4000 -1 0", fields));
    CHECK(!nx769j_battery_reading(" 100 4000 12345678901234567890 1 1", fields));
    CHECK(!nx769j_battery_reading(" 101 4000 55 1 1", fields));
    CHECK(!nx769j_battery_reading(" 1 4000 -1 1 1extra", fields));
    uint8_t direct[8] = { 0x00, 0x80, 0, 0, 0, 0, 0x00, 0x80 };
	uint8_t sram[8] = { 0x00, 0x40, 0, 0, 0, 0, 0x00, 0x40 };
	uint8_t torn[8] = { 0x00, 0x40, 0, 0, 0, 0, 0x01, 0x40 };
	uint8_t ambiguous[8] = { 0, 0, 0, 0, 0, 0, 0, 0 };
	bool use_sram = false;
	int32_t uv = 0;
	struct nx769j_battery_notify_state notify_state = {0};
	struct nx769j_battery_notify_state validate_state = {0};

	CHECK(!nx769j_battery_boot_publish(0));
	CHECK(!nx769j_battery_boot_publish(1));
	CHECK(nx769j_battery_boot_publish(2));
	CHECK(!nx769j_battery_boot_publish(3));

	CHECK(nx769j_battery_decode_gauge(direct, 7, &use_sram, &uv) ==
	    NX769J_BATTERY_GAUGE_MISSING);
	CHECK(nx769j_battery_decode_gauge(torn, sizeof(torn), &use_sram, &uv) ==
	    NX769J_BATTERY_GAUGE_TORN);
	CHECK(nx769j_battery_decode_gauge(ambiguous, sizeof(ambiguous), &use_sram, &uv) ==
	    NX769J_BATTERY_GAUGE_AMBIGUOUS);
	CHECK(nx769j_battery_decode_gauge(direct, sizeof(direct), &use_sram, &uv) ==
	    NX769J_BATTERY_GAUGE_VALID);
	CHECK(!use_sram && uv >= 3999000 && uv <= 4001000);
	CHECK(nx769j_battery_decode_gauge(sram, sizeof(sram), &use_sram, &uv) ==
	    NX769J_BATTERY_GAUGE_VALID);
	CHECK(use_sram && uv >= 3999000 && uv <= 4001000);

	CHECK(nx769j_battery_percent_from_voltage(4350000) == 100);
	CHECK(nx769j_battery_percent_from_voltage(3800000) == 40);
	CHECK(nx769j_battery_percent_from_voltage(3200000) == 0);
	CHECK(nx769j_battery_temperature_valid(0));
	CHECK(nx769j_battery_temperature_valid(2500));
	CHECK(!nx769j_battery_temperature_valid(NX769J_BATT_TEMP_INVALID));
	CHECK(!nx769j_battery_temperature_valid(12501));

	CHECK(nx769j_battery_should_notify(&notify_state, true, 50, 0, false, false,
	    2, 2500, 3800, 1000));
	CHECK(!nx769j_battery_should_notify(&notify_state, true, 50, 0, false, false,
	    2, 2500, 3800, 3000));
	CHECK(nx769j_battery_should_notify(&notify_state, true, 50, 0, false, false,
	    2, 2600, 3800, 3000));
	CHECK(nx769j_battery_should_notify(&notify_state, true, 51, 0, false, false,
	    2, 2600, 3800, 5000));
	CHECK(nx769j_battery_should_notify(&notify_state, true, 51, 0, false, false,
	    2, 2600, 3800, 65000));
	validate_state = notify_state;
	validate_state.last_notify_ms = 10000;
	CHECK(nx769j_battery_should_notify(&validate_state, true, 51, 0, false, false,
	    2, 2600, 3800, 9999));
	CHECK(nx769j_battery_should_notify(&notify_state, false, 51, 0, false, false,
	    2, 2600, 3800, 65000));
	return 0;
}
