  // Only commit once the XNU entry has passed every normal validation.
  // This call is outside the retry loop for a stale EFI memory map key.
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
    if (Status != EFI_SUCCESS) {
      Print (L"NX769J ADSP handoff failed committed=%u %r\n", (UINT32)AdspRun.Committed, Status);
      goto Fail;
    }
    AdspVolume = NULL;
#ifdef NX_RAIL_DIAGNOSTIC
    NxRailCapture (RailBox, AdspRun.Pending.Generation);
    DarwinFlush ((UINTN)RailBox, sizeof (*RailBox));
    Print (L"NX769J rail cache result=%u count=%u\n", RailBox->Result, RailBox->Count);
#endif
    Print (L"NX769J ADSP FULL_ADSP submitted pending exit\n");
    Status = GetMap (&Map, &Capacity, &MapSize, &Key, &Stride);
    if (Status != EFI_SUCCESS) goto Fail;
  }
