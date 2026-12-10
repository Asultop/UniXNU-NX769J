/* SPDX-License-Identifier: MIT */
#ifndef NX769J_USB_SOC_H
#define NX769J_USB_SOC_H
/* HyperOS4 base DT 2, MTP overlay 15. Branch and GDSC offsets are from
 * Linux v6.12 drivers/clk/qcom/gcc-sm8650.c (POLL_CFG_GDSCR). */
#define QUD_GCC_BASE 0x00100000ULL
#define QUD_GCC_BYTES 0x40000u
#define QUD_DWC3_BASE 0x0a600000ULL
#define QUD_SMMU_BASE 0x15000000ULL
#define QUD_SMMU_BYTES 0x100000u
#define QUD_DMA_IOVA 0x90000000ULL
#define QUD_STREAM_ID 0x40u
#define QUD_GCC_CBCR_OFFSETS {0x39018u, 0x39088u, 0x3908cu, 0x39028u, 0x39024u}
#define QUD_GCC_BCR_OFFSET 0x39000u
#define QUD_GCC_GDSCR_OFFSET 0x39004u
#define QUD_GCC_CFG_GDSCR_OFFSET 0x39008u
#define QUD_GDSC_LEGACY_PWR_ON 0
#define QUD_OFFSET_OK(o, n) (((o) & 3u) == 0 && (o) <= (n) - 4)
#endif
