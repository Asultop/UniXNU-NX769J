// SPDX-License-Identifier: BSD-2-Clause-Patent
// File-backed only in the paired kernel. The final EFI map describes
// reservations, not a PAS session, DSM ownership or a live modem.
#ifndef NX_MPSS_RECORD_H
#define NX_MPSS_RECORD_H
#ifdef NX_MPSS_LEGACY
#define NX_MPSS_TAG 0x315353504d39584eULL /* NX9MPSS1 */
#define NX_MPSS_SCRATCH 0x4000U
#else
#define NX_MPSS_TAG 0x325353504d39584eULL /* NX9MPSS2 */
// Two 8 KiB PAS slots, followed by a separate 4 KiB SCM exchange page.
#define NX_MPSS_SCRATCH 0x5000U
#endif
#define NX_MPSS_HEAP_FIRST 0xb8000000ULL
#define NX_MPSS_HEAP_LIMIT 0xd7cc0000ULL
#define NX_MPSS_REGIONS 0x7fU
typedef struct {
  unsigned long long Tag, Generation, Metadata;
  unsigned int Mask, Published;
} NX_MPSS_RECORD;
typedef char NX_MPSS_RECORD_SIZE[sizeof (NX_MPSS_RECORD) == 32 ? 1 : -1];

static inline int NxMpssVacant (const volatile NX_MPSS_RECORD *Box)
{
  return Box && Box->Tag == NX_MPSS_TAG && !Box->Generation &&
         !Box->Metadata && !Box->Mask && !Box->Published;
}

static inline int NxMpssLowPages (unsigned long long Address)
{
  return !(Address & 4095) && Address >= NX_MPSS_HEAP_FIRST &&
         Address <= NX_MPSS_HEAP_LIMIT - NX_MPSS_SCRATCH;
}

static inline int NxMpssUsable (const volatile NX_MPSS_RECORD *Box)
{
  return Box && __atomic_load_n (&Box->Published, __ATOMIC_ACQUIRE) == 1 &&
         Box->Tag == NX_MPSS_TAG && Box->Generation && Box->Mask == NX_MPSS_REGIONS &&
         NxMpssLowPages (Box->Metadata);
}

static inline int NxMpssPublish (NX_MPSS_RECORD *Box, unsigned long long Generation,
                               unsigned long long Metadata, unsigned int Mask)
{
  if (!NxMpssVacant (Box) || !Generation || (Mask & ~NX_MPSS_REGIONS) ||
      (Metadata && !NxMpssLowPages (Metadata))) return 0;
  Box->Generation = Generation;
  Box->Metadata = Metadata;
  Box->Mask = Mask;
  __atomic_store_n (&Box->Published, 1U, __ATOMIC_RELEASE);
  return 1;
}
#endif
