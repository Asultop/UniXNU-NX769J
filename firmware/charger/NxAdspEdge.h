// SPDX-License-Identifier: BSD-2-Clause-Patent
// AP/ADSP item allocation boundary measured on NX769J RAM35. Call only
// while holding TCSR mutex 3. No FIFO stores or synthetic slave values.
#ifndef NX_ADSP_EDGE_H
#define NX_ADSP_EDGE_H
#include "Nx769jChargerProof.h"

#define NX_EDGE_BASE 0x81d00000U
#define NX_EDGE_BYTES 0x200000U
#define NX_EDGE_OFFSET 0x19f000U
#define NX_EDGE_SIZE 0x60000U
#define NX_EDGE_USED 0x4060U
#define NX_EDGE_ABSENT 0xffffffffU

static inline int
NxEdgeReceipt (const NX769J_CHARGER_BASELINE *Sample)
{
  if (!Sample || Sample->Offset != NX_EDGE_ABSENT ||
      Sample->Words[0] != NX_EDGE_OFFSET || Sample->Words[1] != NX_EDGE_SIZE ||
      Sample->Words[2] != NX_EDGE_USED || Sample->Words[3] != (2u << 16) ||
      Sample->Words[4] != 32) return 0;
  for (unsigned i = 5; i < 85; ++i) if (Sample->Words[i]) return 0;
  return 1;
}

static inline int
NxEdgeSnapshot (const volatile unsigned *Smem, unsigned Bytes, int BeforePil)
{
  if (!Smem || Bytes != NX_EDGE_BYTES) return 0;
  const volatile unsigned *toc = Smem + (NX_EDGE_BYTES - 4096) / 4;
  const volatile unsigned *p = Smem + NX_EDGE_OFFSET / 4;
  unsigned count = toc[2], found = 0;
  if (toc[0] != 0x434f5424 || toc[1] != 1 || !count || count > (4096 - 32) / 48) return 0;
  for (unsigned i = 0; i < count; ++i) {
    const volatile unsigned *e = toc + 8 + 12 * i;
    unsigned at = e[0], size = e[1], hosts = e[3];
    if (hosts == 2 || hosts == (2u << 16)) {
      if (++found != 1 || hosts != (2u << 16) || at != NX_EDGE_OFFSET ||
          size != NX_EDGE_SIZE || e[4] != 32) return 0;
    } else if (size && at < NX_EDGE_OFFSET + NX_EDGE_SIZE &&
               (unsigned long long)at + size > NX_EDGE_OFFSET) return 0;
  }
  const unsigned used = p[3], cached = p[4];
  if (found != 1 || p[0] != 0x54525024 || p[1] != (2u << 16) || p[2] != NX_EDGE_SIZE ||
      used < NX_EDGE_USED || (used & 7) || used > cached || cached > NX_EDGE_SIZE ||
      (BeforePil && (used != NX_EDGE_USED || cached != NX_EDGE_SIZE)) ||
      p[8] != ((478u << 16) | 0xa5a5) || p[9] != 32 || p[10] ||
      p[20] != ((479u << 16) | 0xa5a5) || p[21] != 0x4000 || p[22] ||
      p[12] || p[13] || p[14] || (BeforePil ? p[15] != 0 : (p[15] != 0 && p[15] != 8)))
    return 0;
  // The AP endpoint must still be unallocated at handoff. XNU owns
  // creation of item 429, including when the DSP has already published RX.
  unsigned seen = 0;
  for (unsigned at = NX_EDGE_USED; at < used;) {
    if (used - at < 16) return 0;
    const volatile unsigned *entry = p + at / 4;
    unsigned tag = entry[0], bytes = entry[1], pad = entry[2], id = tag >> 16;
    unsigned prefix = 16 + (pad >> 16);
    if ((tag & 0xffff) != 0xa5a5 || (pad & 0xffff) >= bytes ||
        prefix > used - at || bytes > used - at - prefix || ((prefix + bytes) & 7) ||
        id == 429 || id == 478 || id == 479) return 0;
    if (id == 443) {
      if ((seen & 1) || bytes != 344 || pad != 4) return 0;
      seen |= 1;
    } else if (id == 480) {
      if ((seen & 2) || bytes < 64 || pad) return 0;
      seen |= 2;
    }
    at += prefix + bytes;
  }
  return toc[2] == count && p[3] == used && p[4] == cached && !p[12] && !p[13] && !p[14];
}

static inline int
NxCaptureColdEdge (const volatile unsigned *Smem, unsigned Bytes, NX769J_CHARGER_BASELINE *Sample)
{
  if (!Sample) return 0;
  NX769J_CHARGER_BASELINE empty = {0, {0}};
  *Sample = empty;
  if (!NxEdgeSnapshot (Smem, Bytes, 1) || !NxEdgeSnapshot (Smem, Bytes, 1)) return 0;
  Sample->Offset = NX_EDGE_ABSENT;
  Sample->Words[0] = NX_EDGE_OFFSET;
  Sample->Words[1] = NX_EDGE_SIZE;
  Sample->Words[2] = NX_EDGE_USED;
  Sample->Words[3] = 2u << 16;
  Sample->Words[4] = 32;
  return 1;
}
#endif
