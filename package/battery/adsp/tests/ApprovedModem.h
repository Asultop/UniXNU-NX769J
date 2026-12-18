/* Only the sixth entry on a disk matching the captured LUN 4 layout
   may become a child. Require the complete zero-padded name and reject
   aliases before publishing any handles. */
static int
ApprovedModem (const EFI_PARTITION_ENTRY *Entries, UINTN Count)
{
  static const CHAR16 Name[36] = L"modem_a";
  static const EFI_GUID Type = {
    0xebd0a0a2, 0xb9e5, 0x4433, {0x87, 0xc0, 0x68, 0xb6, 0xb7, 0x26, 0x99, 0xc7}
  };
  static const EFI_GUID Id = {
    0xbdb80cf2, 0x0338, 0xd720, {0x00, 0xb9, 0x6b, 0xd3, 0xe7, 0x84, 0x6a, 0xb4}
  };
  UINTN Index;
  const EFI_PARTITION_ENTRY *Entry;

  if (Count != 96) {
    return 0;
  }
  for (Index = 0; Index < Count; ++Index) {
    Entry = &Entries[Index];
    if (Index == 5) {
      if (CompareMem (Entry->PartitionName, Name, sizeof (Name)) != 0 ||
          !CompareGuid (&Entry->PartitionTypeGUID, &Type) ||
          !CompareGuid (&Entry->UniquePartitionGUID, &Id) ||
          Entry->StartingLBA != 4614 || Entry->EndingLBA != 94213) {
        return 0;
      }
    } else if (CompareMem (Entry->PartitionName, Name, sizeof (L"modem_a")) == 0 ||
               CompareGuid (&Entry->UniquePartitionGUID, &Id)) {
      return 0;
    }
  }
  return 1;
}
