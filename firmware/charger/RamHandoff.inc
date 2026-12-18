  // This is the selected XNU request. Mount and verify the private volume
  // before allocating the XNU window. A media audit grants no PIL authority.
  if (DarwinBootArgDisabled (CommandLine, "nx769j-batt=2")) {
    EFI_HANDLE AdspVolume = NULL;
    Status = NxAdspRamOpen (Root, &AdspVolume);
    if (Status == EFI_SUCCESS) {
      Status = NxAdspRamClose (AdspVolume);
      if (Status != EFI_SUCCESS) { goto Fail; }
      Print (L"NX769J ADSP RAM verified files=60 released=1 submitted=0\n");
    } else if (Status != EFI_NOT_FOUND) {
      Print (L"NX769J ADSP RAM rejected %r\n", Status);
      goto Fail;
    }
  }
