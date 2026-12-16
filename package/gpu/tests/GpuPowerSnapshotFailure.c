// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../GpuPowerBoard.h"
#include <stdio.h>
#include <stdlib.h>

struct model {
	unsigned reads;
	unsigned fail_read;
	unsigned writes;
};

static int
read32(void *cookie, unsigned window, uint32_t offset, uint32_t *value)
{
	struct model *model = cookie;
	(void) window;
	(void) offset;
	if (++model->reads == model->fail_read) {
		return -1;
	}
	*value = 0;
	return 0;
}

static int
write32(void *cookie, unsigned window, uint32_t offset, uint32_t value)
{
	struct model *model = cookie;
	(void) window;
	(void) offset;
	(void) value;
	model->writes++;
	return 0;
}

static void
check(int condition, const char *message)
{
	if (!condition) {
		fprintf(stderr, "FAIL: %s\n", message);
		exit(1);
	}
}

int
main(void)
{
	static const struct { unsigned window; uint32_t offset; } reads[] = {
		{GPB_WIN_GPUCC, GPB_CC_PLL1 + GPB_PLL_MODE},
		{GPB_WIN_GPUCC, GPB_CC_PLL1 + GPB_PLL_OPMODE},
		{GPB_WIN_GPUCC, GPB_CC_PLL1 + GPB_PLL_L_VAL},
		{GPB_WIN_GPUCC, GPB_CC_PLL1 + GPB_PLL_USER_CTL},
		{GPB_WIN_GPUCC, GPB_CC_GMU_RCGR},
		{GPB_WIN_GPUCC, GPB_CC_GMU_RCGR + 4},
		{GPB_WIN_GPUCC, GPB_CC_HUB_RCGR},
		{GPB_WIN_GPUCC, GPB_CC_HUB_RCGR + 4},
		{GPB_WIN_GPUCC, GPB_CC_CX_GMU_CLK},
		{GPB_WIN_GPUCC, GPB_CC_CXO_CLK},
		{GPB_WIN_GPUCC, GPB_CC_HUB_CX_INT_CLK},
		{GPB_WIN_GPUCC, GPB_CC_DEMET_CLK},
		{GPB_WIN_GCC_GPU, GPB_GCC_DDRSS_GPU_AXI},
		{GPB_WIN_GCC_VOTE, GPB_GCC_PLL_VOTE},
	};
	struct model model = {0};
	struct gpb_io io = {&model, read32, write32, 0};
	struct gpb_result result = {0};
	struct gpb_gmu_clocks clocks;
	struct gpb_gmu_clock_on clocks_on;
	result.cc = GPB_DONE;
	result.cfg_ahb_after = GPB_CBCR_ENABLE;
	result.cx_gdscr = GPB_GDSC_PWR_ON;

	for (unsigned i = 0; i < sizeof reads / sizeof reads[0]; ++i) {
		model = (struct model){.fail_read = i + 1};
		gpb_read_gmu_clocks(&io, &result, &clocks);
		check(!clocks.done && result.io_error, "failed snapshot was accepted");
		check(model.reads == i + 1, "snapshot continued after a failed read");
		gpb_gmu_clocks_on(&io, &result, &clocks, &clocks_on);
		check(model.writes == 0, "clock writes followed a failed snapshot");
	}

	model = (struct model){0};
	result.io_error = 1;
	gpb_read_gmu_clocks(&io, &result, &clocks);
	check(!clocks.done && model.reads == 0, "prior power-stage error did not gate the snapshot");
	gpb_gmu_clocks_on(&io, &result, &clocks, &clocks_on);
	check(model.writes == 0, "clock writes followed a prior power-stage error");

	puts("PASS: 15 failed-snapshot gates, zero clock writes");
	return 0;
}
