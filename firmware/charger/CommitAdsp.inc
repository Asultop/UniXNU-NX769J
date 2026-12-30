#if defined(NX_PROVIDER_FV) && !defined(NX_PROVIDER_LOAD_ONLY) && !defined(NX_PROVIDER_START_LIMIT)
#error "Unqualified late FV full start is blocked: PILDxe entry triggers ZMDM"
#endif
  // Only commit once the XNU entry has passed every normal validation.
  // This call is outside the retry loop for a stale EFI memory map key.
#ifdef NX_MPSS_BOOT
  NX_MPSS_RECORD *MpssBox = NxFindBox (&Kernel, Address, HeadSize, NX_MPSS_TAG, sizeof (*MpssBox));
  EFI_PHYSICAL_ADDRESS MpssPages = 0;
  UINT32 MpssMask = 0;
  BOOLEAN MpssHeld = FALSE;
  if (!NxMpssVacant (MpssBox)) {
    Status = EFI_COMPROMISED_DATA;
    goto Fail;
  }
#ifdef NX_MPSS_LEGACY
  Print (L"NX769J MPSS record vacant bytes=32\n");
#else
  Print (L"NX769J MPSS record vacant bytes=32 scratch=20480\n");
#endif
#endif
#ifdef NX_RAIL_DIAGNOSTIC
  NX_RAIL_REPORT *RailBox = NxFindBox (&Kernel, Address, HeadSize, NX_RAIL_TAG, sizeof (*RailBox));
  if (!NxRailVacant (RailBox)) {
    Status = EFI_COMPROMISED_DATA;
    goto Fail;
  }
  Print (L"NX769J rail report vacant bytes=736\n");
#endif
  if (DarwinBootArgDisabled (CommandLine, "nx769j-batt=2") && !AdspLoaded) {
    // Exercise the real file-backed mailbox scan on non-target firmware,
    // without writing any proof or accessing the board's device windows.
    if (!NxAdspFindMailbox (&Kernel, Address, HeadSize)) {
      Status = EFI_COMPROMISED_DATA;
      goto Fail;
    }
    Print (L"NX769J ADSP mailbox vacant bytes=392\n");
  }
#ifdef NX_ADSP_INSPECT_ONLY
  // Same verified archives, no provider dispatch. Keep the battery,
  // modem and rail grants vacant. Result 5 is diagnostic and never valid.
  Print (L"NX769J ADSP inspect only started=0\n");
  if (AdspLoaded) {
    if (!NxAdspFindMailbox (&Kernel, Address, HeadSize) ||
        !NxAdspNormalTarget (Request->Volume) || !AdspVolume || !RailBox) {
      Status = EFI_SECURITY_VIOLATION;
      goto Fail;
    }
    RailBox->Epoch = READ_SYSREG (cntvct_el0);
    RailBox->Result = 5;
    RailBox->Status = NxAdspPreflight (Request->Volume, AdspVolume);
    DarwinFlush ((UINTN)RailBox, sizeof (*RailBox));
    Print (L"NX769J ADSP inspect code=%u\n", (UINT32)RailBox->Status);
    Status = NxAdspProvidersDiscard ();
    if (Status != EFI_SUCCESS) goto Fail;
    AdspLoaded = FALSE;
    Status = NxAdspRamClose (AdspVolume);
    if (Status != EFI_SUCCESS) goto Fail;
    AdspVolume = NULL;
    Status = GetMap (&Map, &Capacity, &MapSize, &Key, &Stride);
    if (Status != EFI_SUCCESS) goto Fail;
  }
#else
  if (AdspLoaded) {
    if (!Observer || !Excluded || OutsideOffset == MAX_UINTN ||
        ReleaseOutsidePayload || ReleaseOutsideSplashTail || ReleaseOutsideUnusedPil ||
        OutsideBootServices || !NxAdspNormalTarget (Request->Volume) ||
        DarwinBootArgDisabled (CommandLine, "nx769j-adsp-proxy=1") ||
        !DarwinBootArgDisabled (CommandLine, "nx769j-adsp-stage=1")) {
      Status = EFI_ACCESS_DENIED;
      goto Fail;
    }
    NX769J_CHARGER_MAILBOX *Box = NxAdspFindMailbox (&Kernel, Address, HeadSize);
    if (!Box) {
      Status = EFI_COMPROMISED_DATA;
      goto Fail;
    }
    Status = NxAdspCommit (&AdspRun, Request->Volume, AdspVolume, Box, READ_SYSREG (cntvct_el0));
#ifdef NX_RAIL_DIAGNOSTIC
    // Only an inert, fully unloaded prefix may relinquish the RAM volume.
    // Keep PREPARING so XNU cannot claim a second ADSP launch.
    EFI_STATUS LoadStatus = Status;
    UINTN StartedProviders = NxAdspProvidersStarted ();
    if (Status != EFI_SUCCESS && StartedProviders == 0 && AdspRun.Committed && !AdspRun.Sealed &&
        AdspRun.Box == Box && Box->State == NX_CHARGE_PREPARING && !Box->Endpoint &&
        NxAdspDiscardDenied ()) {
      AdspLoaded = FALSE;
      Status = NxAdspRamClose (AdspVolume);
      if (Status != EFI_SUCCESS) goto Fail;
      AdspVolume = NULL;
      if (!NxAdspRamSource (Request->Volume, NULL) || !NxAdspInventory (FALSE)) {
        Status = EFI_SECURITY_VIOLATION;
        goto Fail;
      }
      AdspRun.Committed = FALSE;
      RailBox->Epoch = Box->Epoch;
      RailBox->Result = LoadStatus == EFI_ACCESS_DENIED ? NX_RAIL_PROVIDER_DENIED :
                        LoadStatus == EFI_NOT_STARTED ? NX_RAIL_PROVIDER_LOADED_ONLY :
                        NX_RAIL_PROVIDER_FV_ERROR;
      RailBox->Status = LoadStatus;
      RailBox->Count = (UINT32)MIN (NxAdspProvidersDeniedAt (), NX_RAIL_WORDS);
      DarwinFlush ((UINTN)RailBox, sizeof (*RailBox));
      DarwinFlush ((UINTN)Box, sizeof (*Box));
      Print (L"NX769J ADSP unloaded before entry count=%u %r\n", RailBox->Count, LoadStatus);
    } else
#endif
    {
    if (Status != EFI_SUCCESS) {
      Print (L"NX769J ADSP handoff failed committed=%u %r\n", (UINT32)AdspRun.Committed, Status);
#if defined(NX_PROVIDER_FV) && !defined(NX_PROVIDER_LOAD_ONLY)
      // Only before the first exit attempt, on the validated normal handset.
      // A partially started provider set cannot safely return to the menu.
      if (StartedProviders != 0 && AdspRun.Committed && !AdspRun.Sealed &&
          EfiGetCurrentTpl () == TPL_APPLICATION && NxAdspNormalTarget (Request->Volume)) {
        Print (L"NX769J ADSP EDL started=%u reason=%r\n", (UINT32)StartedProviders, Status);
        // Never dispatch queued provider callbacks during the reset attempt.
        gBS->RaiseTPL (TPL_HIGH_LEVEL);
        gBS->Stall (2000000);
        CONST CHAR8 *Failure = nx_edl_reset (edl_smc_quiet);
        Print (L"NX769J ADSP EDL failed: %a\n", Failure);
      } else if (StartedProviders != 0) {
        Print (L"NX769J ADSP EDL refused started=%u tpl=%u\n",
               (UINT32)StartedProviders, (UINT32)EfiGetCurrentTpl ());
      }
#endif
      goto Fail;
    }
    AdspVolume = NULL;
#ifdef NX_MPSS_BOOT
    MpssPages = NxMpssReservePages ();
#endif
#ifdef NX_RAIL_DIAGNOSTIC
    NxRailCapture (RailBox, AdspRun.Pending.Generation);
    DarwinFlush ((UINTN)RailBox, sizeof (*RailBox));
    Print (L"NX769J rail cache result=%u count=%u\n", RailBox->Result, RailBox->Count);
#endif
    Print (L"NX769J ADSP FULL_ADSP submitted pending exit\n");
    }
    Status = GetMap (&Map, &Capacity, &MapSize, &Key, &Stride);
    if (Status != EFI_SUCCESS) goto Fail;
  }
#endif
