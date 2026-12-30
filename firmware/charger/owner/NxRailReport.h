// SPDX-License-Identifier: BSD-2-Clause-Patent
// Boot-local observations only. This structure deliberately has no ownership
// bit, callback, physical pointer or facility for replaying a voltage vote.
#ifndef NX_RAIL_REPORT_H
#define NX_RAIL_REPORT_H

#define NX_RAIL_TAG 0x314c49415239584eULL /* NX9RAIL1 */
#define NX_RAIL_WORDS 22U
/* Diagnostic marker. It authorizes a kernel read, never a cached baseline. */
#define NX_RAIL_PROVIDER_DENIED 6U
#define NX_RAIL_PROVIDER_LOADED_ONLY 7U
#define NX_RAIL_PROVIDER_FV_ERROR 8U
#define NX_RAIL_EFI_ACCESS_DENIED 0x800000000000000fULL
#define NX_RAIL_PROVIDER_COUNT 18U
enum { NxRailAbsent, NxRailNoDrv, NxRailObserved };
enum { NxRailEmpty, NxRailProviderMissing, NxRailDbMissing, NxRailCacheInvalid, NxRailCaptured };
typedef struct {
  unsigned int Address, State, Cached, CachedPresent, Active, ActivePresent, Dirty, InFlight;
} NX_RAIL_SAMPLE;
typedef struct {
  unsigned long long Tag, Epoch, Status;
  unsigned int Result, Count;
  NX_RAIL_SAMPLE Samples[NX_RAIL_WORDS];
} NX_RAIL_REPORT;
typedef char NX_RAIL_REPORT_SIZE_CHECK[sizeof (NX_RAIL_REPORT) == 736 ? 1 : -1];

static inline int
NxRailVacant (const volatile NX_RAIL_REPORT *Box)
{
  if (!Box || Box->Tag != NX_RAIL_TAG) return 0;
  const volatile unsigned char *Raw = (const volatile unsigned char *)Box;
  for (unsigned i = sizeof (Box->Tag); i < sizeof (*Box); ++i)
    if (Raw[i]) return 0;
  return 1;
}

static inline int
NxRailValid (const volatile NX_RAIL_REPORT *Box)
{
  if (!Box || Box->Tag != NX_RAIL_TAG || !Box->Epoch || Box->Result != NxRailCaptured ||
      Box->Status || Box->Count != NX_RAIL_WORDS) return 0;
  for (unsigned i = 0; i < NX_RAIL_WORDS; ++i) {
    const volatile NX_RAIL_SAMPLE *s = &Box->Samples[i];
    if ((s->Address & 0xffff000fU) != 0x40000U + 4U * (i & 1) ||
        ((i & 1) && s->Address != Box->Samples[i - 1].Address + 4) ||
        s->State > NxRailObserved || s->CachedPresent > 1 || s->ActivePresent > 1 ||
        s->InFlight > 1 || (s->Dirty && s->Dirty != 2)) return 0;
    if (s->State != NxRailObserved && (s->CachedPresent || s->ActivePresent ||
        s->InFlight || s->Dirty || s->Cached || s->Active)) return 0;
    for (unsigned j = 0; j < i; ++j)
      if (Box->Samples[j].Address == s->Address) return 0;
  }
  return 1;
}
#endif
