  // Keep the Data seed packed independently. XNU always sees the exact
  // prelinked Mach-O, including every omitted zero page.
  {
    STATIC CONST UINT8 Expected[32] = { @DIGEST@ };
    UINT8 Digest[32];
    UINTN Expanded;
    BOOLEAN Packed;
    VOID *Raw;

    if (!RamdiskLayout (Image, ImageSize, &Expanded, &Packed) || !Packed ||
        Expanded != @BYTES@ || Expanded > KERNEL_LIMIT || ImageSize >= Expanded) {
      Status = EFI_COMPROMISED_DATA;
      Print (L"NX769J sparse kernel rejected %r\n", Status);
      goto Fail;
    }
    Raw = AllocateZeroPool (Expanded);
    if (Raw == NULL) { Status = EFI_OUT_OF_RESOURCES; goto Fail; }
    CopyRamdisk (Raw, Image, ImageSize, TRUE);
    FreePool (Image);
    Image = Raw;
    ImageSize = Expanded;
    if (!Sha256HashAll (Image, ImageSize, Digest) || CompareMem (Digest, Expected, 32) != 0) {
      Status = EFI_SECURITY_VIOLATION;
      Print (L"NX769J sparse kernel rejected %r\n", Status);
      goto Fail;
    }
    Print (L"NX769J sparse kernel verified bytes=%lu\n", (UINT64)ImageSize);
  }
