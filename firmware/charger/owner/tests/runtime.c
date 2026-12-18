// SPDX-License-Identifier: BSD-2-Clause-Patent
// Compile NxAdspRuntime.c unmodified. Only platform observations, provider
// starts, PIL submission and EFI services are simulated.
#include <assert.h>
#include <stdio.h>
#include <string.h>
#undef NULL
#include "NxAdspRuntime.c"

enum {
  NormalBoot, Config, Reserved, Source, Inventory, Cold, Watchdog,
  Providers, StartedInventory, RecheckConfig, Rearm, Submit, Close,
  Detached, FinalInventory, FinalReserved, FinalEdge, AfterExit, Done
};
enum {
  Valid, Offset, Word, Generation, Slot, Revision, Magic,
  WrongTag, WrongState, WrongEpoch, Endpoint, Dirty
};

static EFI_BOOT_SERVICES services;
EFI_BOOT_SERVICES *gBS;
static _Alignas(64) NX769J_CHARGER_MAILBOX box;
static NX_ADSP_RUN run;
static UINT8 startup, volume;
static CONST UINT64 epoch = 0x123456789abcdef0ULL;
static CONST NX769J_CHARGER_BASELINE receipt = {
  NX_EDGE_ABSENT, { NX_EDGE_OFFSET, NX_EDGE_SIZE, NX_EDGE_USED, 2u << 16, 32 }
};
static EFI_TPL tpl;
static int step, fail, cases, starts, submits, closed, warning, interfere;
static int corruptCold, corruptPending, indexToChange;
static EFI_STATUS exitResult;

static EFI_STATUS commit (void)
{
  return NxAdspCommit (&run, &startup, &volume, &box, epoch);
}

static void unpublished (void)
{
  NX769J_CHARGER_PROOF out;
  assert (!NxChargerRead (&box, &out));
}

static void preparing (void)
{
  NX769J_CHARGER_PROOF zero = {0};
  assert (run.Committed && run.Box == &box && !NxChargerVacant (&box));
  assert (box.Tag == NX_CHARGE_TAG && box.State == NX_CHARGE_PREPARING);
  assert (box.Epoch == epoch && !box.Endpoint && !memcmp (&box.Proof, &zero, sizeof zero));
  unpublished ();
}

static void noReentry (void)
{
  NX_ADSP_RUN second = {0};
  _Alignas(64) NX769J_CHARGER_MAILBOX fresh = {.Tag = NX_CHARGE_TAG};
  assert (commit () != EFI_SUCCESS);
  assert (NxAdspCommit (&second, &startup, &volume, &box, epoch + 1) != EFI_SUCCESS);
  assert (NxAdspCommit (&second, &startup, &volume, &fresh, epoch + 1) != EFI_SUCCESS);
  assert (NxChargerVacant (&fresh));
  assert (!second.Committed && !second.Sealed);
  assert (!NxAdspFinish (&run, EFI_SUCCESS));
}

static BOOLEAN check (int stage)
{
  assert (stage == step++);
  assert (stage == AfterExit ? !gBS : gBS == &services);
  if (stage <= Watchdog) {
    assert (!run.Committed && !run.Sealed && !run.Box && NxChargerVacant (&box));
  } else if (stage < AfterExit) {
    assert (!run.Sealed);
    preparing ();
  }
  return stage != fail;
}

static void corrupt (NX769J_CHARGER_PROOF *p, int kind)
{
  switch (kind) {
    case Valid: break;
    case Offset: p->Baseline.Offset ^= 1; break;
    case Word: p->Baseline.Words[indexToChange] ^= 1; break;
    case Generation: p->Generation ^= 1; break;
    case Slot: p->Slot = 'b'; break;
    case Revision: p->Revision = 0; break;
    case Magic: p->Magic ^= 1; break;
    case WrongTag: box.Tag ^= 1; break;
    case WrongState: box.State = 0; break;
    case WrongEpoch: box.Epoch ^= 1; break;
    case Endpoint: box.Endpoint = NX_CHARGE_EXCLUSIVE; break;
    case Dirty: ((UINT8 *)&box.Proof)[indexToChange] ^= 1; break;
    default: assert (0);
  }
}

EFI_TPL EfiGetCurrentTpl (VOID)
{
  assert (gBS == &services);
  return tpl;
}

BOOLEAN NxAdspNormalBoot (VOID) { return check (NormalBoot); }
BOOLEAN NxAdspConfiguration (VOID) { return check (starts ? RecheckConfig : Config); }
BOOLEAN NxAdspReserved (VOID) { return check (closed ? FinalReserved : Reserved); }
BOOLEAN NxAdspInventory (BOOLEAN started)
{
  assert (started == (starts != 0));
  return check (closed ? FinalInventory : started ? StartedInventory : Inventory);
}

BOOLEAN NxAdspRamSource (EFI_HANDLE root, EFI_HANDLE disk)
{
  assert (root == &startup && disk == (closed ? NULL : &volume));
  return check (closed ? Detached : Source);
}

BOOLEAN NxAdspEdgeRead (NX769J_CHARGER_BASELINE *cold)
{
  if (cold) {
    *cold = receipt;
    if (corruptCold) cold->Words[indexToChange] ^= 1;
    return check (Cold);
  }
  assert (closed && submits && starts);
  return check (gBS ? FinalEdge : AfterExit);
}

static EFI_STATUS watchdog (UINTN timeout, UINT64 code, UINTN size, CHAR16 *data)
{
  assert (timeout == 120 && !code && !size && !data);
  if (!check (starts ? Rearm : Watchdog)) return EFI_UNSUPPORTED;
  if (!starts && interfere) box.Endpoint = 1;
  return EFI_SUCCESS;
}

EFI_STATUS NxAdspProvidersStart (VOID)
{
  assert (++starts == 1 && !submits);
  noReentry ();
  if (!check (Providers)) return warning ? EFI_WARN_UNKNOWN_GLYPH : EFI_DEVICE_ERROR;
  return EFI_SUCCESS;
}

EFI_STATUS NxAdspSubmitRam (EFI_HANDLE root, EFI_HANDLE disk, UINT64 generation, NX769J_CHARGER_PROOF *p)
{
  assert (++submits == 1 && starts == 1 && root == &startup && disk == &volume);
  assert (generation == epoch && p == &run.Pending);
  noReentry ();
  *p = (NX769J_CHARGER_PROOF){epoch, 0x10001, NX769J_CHARGER_MAGIC, 'a', receipt};
  corrupt (p, corruptPending);
  // A failed call may leave even a structurally valid pending proof.
  if (!check (Submit)) return warning ? EFI_WARN_UNKNOWN_GLYPH : EFI_ABORTED;
  return EFI_SUCCESS;
}

EFI_STATUS NxAdspRamClose (EFI_HANDLE disk)
{
  assert (++closed == 1 && disk == &volume && starts && submits);
  noReentry ();
  return check (Close) ? EFI_SUCCESS : EFI_DEVICE_ERROR;
}

static void reset (void)
{
  // Simulate a fresh boot. Firmware has no path to clear these latches.
  mCommittedRun = NULL;
  mDestination = NULL;
  mEpoch = 0;
  ++cases;
  gBS = &services;
  tpl = TPL_APPLICATION;
  fail = Done;
  step = starts = submits = closed = warning = interfere = 0;
  corruptCold = corruptPending = indexToChange = 0;
  exitResult = EFI_SUCCESS;
  box = (NX769J_CHARGER_MAILBOX){.Tag = NX_CHARGE_TAG};
  run = (NX_ADSP_RUN){0};
}

static void rejected (int last)
{
  assert (commit () != EFI_SUCCESS && step == last + 1);
  assert (starts == (last >= Providers) && submits == (last >= Submit) && closed == (last >= Close));
  assert (!run.Sealed);
  if (last >= Providers) {
    preparing ();
    noReentry ();
  } else {
    assert (!run.Committed && !run.Box);
    if (!interfere) assert (NxChargerVacant (&box));
  }
  gBS = NULL;
  assert (!NxAdspFinish (&run, EFI_SUCCESS));
  unpublished ();
}

static void sealed (void)
{
  assert (commit () == EFI_SUCCESS && step == AfterExit);
  assert (run.Sealed && starts == 1 && submits == 1 && closed == 1);
  preparing ();
  assert (commit () != EFI_SUCCESS && run.Sealed);
  gBS = NULL;
}

static void blocked (void)
{
  NX769J_CHARGER_MAILBOX snapshot = box;
  NX_ADSP_RUN copy = run;
  assert (!NxAdspFinish (&run, exitResult));
  assert (!NxAdspFinish (&run, EFI_SUCCESS) && !NxAdspFinish (&copy, EFI_SUCCESS));
  run.Sealed = TRUE;
  assert (!NxAdspFinish (&run, EFI_SUCCESS));
  assert (!memcmp (&box, &snapshot, sizeof box));
  unpublished ();
}

static void replay (void)
{
  reset ();
  sealed ();
  NX_ADSP_RUN copy = run;
  assert (!NxAdspFinish (&copy, EFI_SUCCESS));
  unpublished ();

  reset ();
  sealed ();
  _Alignas(64) NX769J_CHARGER_MAILBOX redirected = box;
  run.Box = &redirected;
  assert (!NxAdspFinish (&run, EFI_SUCCESS));
  assert (!memcmp (&box, &redirected, sizeof box));
  run.Box = &box;
  assert (!NxAdspFinish (&run, EFI_SUCCESS));
  unpublished ();

  reset ();
  sealed ();
  box.Epoch = ++run.Pending.Generation;
  blocked ();
  box.Epoch = run.Pending.Generation = epoch;
  run.Sealed = TRUE;
  assert (!NxAdspFinish (&run, EFI_SUCCESS));
  unpublished ();

  reset ();
  fail = FinalEdge;
  rejected (FinalEdge);
  // The pending proof itself is sound. A failed final ownership check
  // must never be recoverable by setting the caller's seal bit.
  run.Sealed = TRUE;
  assert (!NxAdspFinish (&run, EFI_SUCCESS));
  unpublished ();
}

static void guards (void)
{
  reset ();
  assert (!NxAdspFinish (NULL, EFI_SUCCESS));
  assert (!NxAdspFinish (&run, EFI_SUCCESS));
  assert (NxAdspCommit (NULL, &startup, &volume, &box, epoch) != EFI_SUCCESS);
  assert (NxAdspCommit (&run, NULL, &volume, &box, epoch) != EFI_SUCCESS);
  assert (NxAdspCommit (&run, &startup, NULL, &box, epoch) != EFI_SUCCESS);
  assert (NxAdspCommit (&run, &startup, &startup, &box, epoch) != EFI_SUCCESS);
  assert (NxAdspCommit (&run, &startup, &volume, NULL, epoch) != EFI_SUCCESS);
  assert (NxAdspCommit (&run, &startup, &volume, (VOID *)((UINT8 *)&box + 1), epoch) != EFI_SUCCESS);
  assert (NxAdspCommit (&run, &startup, &volume, &box, 0) != EFI_SUCCESS);
  run.Committed = TRUE;
  assert (commit () != EFI_SUCCESS);
  run.Sealed = TRUE;
  assert (!NxAdspFinish (&run, EFI_SUCCESS));
  run.Committed = FALSE;
  assert (commit () != EFI_SUCCESS);
  run.Sealed = FALSE;
  run.Box = &box;
  assert (commit () != EFI_SUCCESS);
  run.Box = NULL;
  tpl = TPL_CALLBACK;
  assert (commit () != EFI_SUCCESS && !step && NxChargerVacant (&box));
  for (UINTN i = 0; i < sizeof box; ++i) {
    reset ();
    ((UINT8 *)&box)[i] ^= 1;
    NX769J_CHARGER_MAILBOX before = box;
    assert (commit () != EFI_SUCCESS && !step && !memcmp (&before, &box, sizeof box));
  }
}

int main (void)
{
  services.SetWatchdogTimer = watchdog;
  for (int i = NormalBoot; i <= Cold; ++i) {
    reset ();
    fail = i;
    assert (NxAdspPreflight (&startup, &volume) == (i == Cold ? 0U : (UINT32)i + 1));
    assert (!starts && !submits && !closed && !run.Committed && NxChargerVacant (&box));
    assert (step == (i == Cold ? Cold : i + 1));
  }
  guards ();
  replay ();
  for (int i = NormalBoot; i <= FinalEdge; ++i) {
    reset ();
    fail = i;
    rejected (i);
  }
  reset ();
  interfere = 1;
  rejected (Watchdog);
  reset ();
  fail = Providers;
  warning = 1;
  rejected (Providers);
  reset ();
  fail = Submit;
  warning = 1;
  rejected (Submit);
  for (int i = 0; i < 85; ++i) {
    reset ();
    corruptCold = 1;
    indexToChange = i;
    rejected (Cold);
  }
  for (int k = Offset; k <= Dirty; ++k) {
    int count = k == Word ? 85 : k == Dirty ? sizeof box.Proof : 1;
    for (int i = 0; i < count; ++i) {
      if (k <= Magic) {
        reset ();
        indexToChange = i;
        corruptPending = k;
        rejected (Submit);
      }
      reset ();
      sealed ();
      indexToChange = i;
      corrupt (&run.Pending, k);
      blocked ();
    }
  }
  reset ();
  sealed ();
  fail = AfterExit;
  blocked ();
  assert (step == Done);
  reset ();
  sealed ();
  exitResult = EFI_INVALID_PARAMETER;
  blocked ();
  assert (step == AfterExit);
  reset ();
  sealed ();
  exitResult = EFI_WARN_UNKNOWN_GLYPH;
  blocked ();
  assert (step == AfterExit);
  reset ();
  sealed ();
  assert (NxAdspFinish (&run, EFI_SUCCESS) && step == Done);
  NX769J_CHARGER_PROOF out, snapshot = run.Pending;
  memset (&run.Pending, 0, sizeof run.Pending);
  assert (NxChargerRead (&box, &out) && !memcmp (&out, &snapshot, sizeof out));
  assert (box.Endpoint == NX_CHARGE_EXCLUSIVE && box.Epoch == epoch);
  noReentry ();
  assert (step == Done && NxChargerRead (&box, &out) && !memcmp (&out, &snapshot, sizeof out));
  printf ("NX769J runtime: %d scenarios, 18 ordered stages, post-exit gBS=NULL\n", cases);
  return 0;
}
