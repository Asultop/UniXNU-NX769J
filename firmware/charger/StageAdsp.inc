  // This is the selected XNU request. On QEMU the exact archives are
  // read and checked but the vendor code must never execute.
  if (DarwinBootArgDisabled (CommandLine, "nx769j-batt=2")) {
    Status = NxAdspRamOpen (Root, &AdspVolume);
    if (Status != EFI_SUCCESS) {
      Print (L"NX769J ADSP RAM rejected %r\n", Status);
      goto Fail;
    }
    Status = NxAdspProvidersLoad (Root);
    if (Status != EFI_SUCCESS) {
      Print (L"NX769J ADSP providers rejected %r\n", Status);
      goto Fail;
    }
    AdspLoaded = TRUE;
    if (!NxAdspNormalTarget (Request->Volume)) {
      Status = NxAdspProvidersDiscard ();
      if (Status != EFI_SUCCESS) goto Fail;
      AdspLoaded = FALSE;
      Status = NxAdspRamClose (AdspVolume);
      if (Status != EFI_SUCCESS) goto Fail;
      AdspVolume = NULL;
      Print (L"NX769J ADSP providers verified count=18 started=0\n");
      Print (L"NX769J ADSP RAM verified files=60 released=1 submitted=0\n");
    }
  }
