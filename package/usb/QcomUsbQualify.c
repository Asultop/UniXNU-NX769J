/* SPDX-License-Identifier: MIT */
#include "QcomUsbQualify.h"

static void clear_bytes(void *pointer, unsigned int size)
{
  unsigned char *bytes = (unsigned char *)pointer;
  while (size--) *bytes++ = 0;
}

static int supported_dwc3(QUSB_U32 id)
{
  /* Accept DWC3 (0x5533), DWC31 (0x3331), and DWC32 (0x3332) core layouts. */
  return (id & 0xffff0000U) == 0x55330000U ||
         (id & 0xffff0000U) == 0x33310000U ||
         (id & 0xffff0000U) == 0x33320000U;
}

QUSB_RESULT QcomUsbInspectInherited(QUSB_READ32 read32, void *cookie,
                                   QUSB_INHERITED *state)
{
  static const QUSB_U32 cbcr[] = QUD_GCC_CBCR_OFFSETS;
  unsigned int i;
  if (!read32 || !state) return QusbBadArgument;
  clear_bytes(state, sizeof(*state));
  for (i = 0; i < 5; ++i) {
    if (!QUD_OFFSET_OK(cbcr[i], QUD_GCC_BYTES)) return QusbBadArgument;
    if (!read32(cookie, QUSB_GCC_BASE + cbcr[i], &state->gcc_cbcr[i]))
      return QusbReadFailed;
  }
  if (!read32(cookie, QUSB_GCC_BASE + QUD_GCC_BCR_OFFSET, &state->gcc_bcr))
    return QusbReadFailed;
  if (!read32(cookie, QUSB_GCC_BASE + QUD_GCC_GDSCR_OFFSET, &state->gcc_gdscr))
    return QusbReadFailed;
  if (!read32(cookie, QUSB_GCC_BASE + QUD_GCC_CFG_GDSCR_OFFSET, &state->gcc_cfg_gdscr))
    return QusbReadFailed;
#if QUD_GDSC_LEGACY_PWR_ON
  /* No qcom,support-cfg-gdscr on this block: PWR_ON is GDSCR bit31 and it is
   * stable once SW_COLLAPSE (bit0) has been cleared by the firmware. */
  if (!(state->gcc_gdscr & (1U << 31))) return QusbPowerDomainOff;
#else
  /* Live GDSC has qcom,support-cfg-gdscr. Its driver checks CFG_GDSCR
   * POWER_UP_COMPLETE bit16, not legacy GDSCR.PWR_ON bit31.
   */
  if (!(state->gcc_cfg_gdscr & (1U << 16))) return QusbPowerDomainOff;
#endif
  if (state->gcc_bcr & 1U) return QusbResetAsserted;
  /* CLK_OFF is bit 31 for clk_branch2. A voted clock can be running even
   * when this CPU's enable bit is zero, hence do not require enable bit 0.
   */
  for (i = 0; i < 5; ++i)
    if (state->gcc_cbcr[i] & 0x80000000U) return QusbClockOff;
  if (!read32(cookie, QUSB_DWC3_BASE + 0xc120, &state->gsnpsid))
    return QusbReadFailed;
  if (!supported_dwc3(state->gsnpsid))
    return QusbUnknownDwc3;
  if (!read32(cookie, QUSB_DWC3_BASE + 0xc110, &state->gctl) ||
      !read32(cookie, QUSB_DWC3_BASE + 0xc200, &state->gusb2phycfg) ||
      !read32(cookie, QUSB_DWC3_BASE + 0xc700, &state->dcfg) ||
      !read32(cookie, QUSB_DWC3_BASE + 0xc704, &state->dctl) ||
      !read32(cookie, QUSB_DWC3_BASE + 0xc70c, &state->dsts))
    return QusbReadFailed;
  return QusbQualified;
}

QUSB_RESULT QcomUsbQualifyIdentityDma(QUSB_READ32 read32, void *cookie,
                                    QUSB_SMMU_STATE *state)
{
  QUSB_U32 i, smr, s2cr, mask, id, type, extended;
  if (!read32 || !state) return QusbBadArgument;
  clear_bytes(state, sizeof(*state));
  state->index = 0xffffffffU;
  if (!read32(cookie, QUSB_SMMU_BASE + 0x20, &state->id0) ||
      !read32(cookie, QUSB_SMMU_BASE + 0x24, &state->id1) ||
      !read32(cookie, QUSB_SMMU_BASE + 0x3c, &state->id7) ||
      !read32(cookie, QUSB_SMMU_BASE, &state->scr0))
    return QusbReadFailed;
  /* This backend implements SMMUv2 stream matching, not indexing. No ID
   * probing by temporary register writes.
   */
  /* ID7.MAJOR is the implementation revision (e.g. MMU-500 r2), not the
   * architecture version. The known qcom,qsmmu-v500 platform supplies the
   * SMMUv2 layout. Reject inaccessible/implausible ID registers rather than
   * falsely requiring implementation revision 2.
   */
  if (!(state->id0 & 0x60000000U) || !(state->id1 & 255U) ||
      (state->id1 & 255U) > 256U || (state->id0 & 255U) > 256U)
    return QusbUnknownSmmu;
  state->extended_stream_ids = (state->scr0 >> 3) & 1U;
  /* Arm IHI0062D.c 2.3.5: CLIENTPD bypasses the Stream mapping table and
   * address translation for the corresponding Security state. USFCFG only
   * affects unmatched streams when CLIENTPD=0. Reading the non-secure CR0
   * view for non-secure USB DMA is an explicit platform precondition.
   */
  if (state->scr0 & 1U) {
    state->mode = QusbDmaInheritedGlobalBypass;
    return QusbQualified;
  }
  if (!(state->id0 & (1U << 27))) return QusbUnknownSmmu;
  extended = state->extended_stream_ids;
  if (extended && !(state->id0 & (1U << 8))) return QusbExtendedStreamIds;
  state->extended_stream_ids = extended;
  state->stream_count = state->id0 & 255U;
  if (!state->stream_count) return QusbUnknownSmmu;
  for (i = 0; i < state->stream_count; ++i) {
    if (!read32(cookie, QUSB_SMMU_BASE + 0x800 + 4U * i, &smr))
      return QusbReadFailed;
    if (extended) {
      /* EXIDENABLE moves validity out of SMR[31] into S2CR[10]. The SMR
       * then has a full 16-bit mask and ID. In particular SMR[31] is mask
       * bit15, and cannot be interpreted as a legacy validity bit.
       */
      if (!read32(cookie, QUSB_SMMU_BASE + 0xc00 + 4U * i, &s2cr))
        return QusbReadFailed;
      if (!(s2cr & (1U << 10))) continue;
      mask = smr >> 16;
      id = smr & 0xffffU;
    } else {
      if (!(smr & 0x80000000U)) continue;
      mask = (smr >> 16) & 0x7fffU;
      id = smr & 0x7fffU;
    }
    ++state->valid_count;
    if ((QUSB_STREAM_ID & ~mask) != (id & ~mask)) continue;
    if (!extended && !read32(cookie, QUSB_SMMU_BASE + 0xc00 + 4U * i, &s2cr))
      return QusbReadFailed;
    ++state->match_count;
    state->index = i;
    state->smr = smr;
    state->s2cr = s2cr;
    state->stream_id = id;
    state->stream_mask = mask;
  }
  if (!state->match_count) {
    /* IHI0062D.c 2.3.5/2.3.6: a proven unmatched non-secure stream bypasses
     * when NS CR0.USFCFG=0. No stream/global mutation or lease is needed.
     */
    if (!(state->scr0 & (1U << 10))) {
      state->mode = QusbDmaInheritedUnmatchedBypass;
      return QusbQualified;
    }
    return QusbNoExplicitStream;
  }
  if (state->match_count != 1U) return QusbMultipleStreams;
  type = (state->s2cr >> 16) & 3U;
  if (type == 1U) {
    state->mode = state->stream_mask ? QusbDmaInheritedSharedStreamBypass :
                                      QusbDmaExactStreamBypass;
    return QusbQualified;
  }
  if (type == 2U) return QusbStreamFaulting;
  if (type != 0U) return QusbUnsupportedStreamType;
  if (state->stream_mask) return QusbSharedStream;

  return QusbStreamTranslated;
}
