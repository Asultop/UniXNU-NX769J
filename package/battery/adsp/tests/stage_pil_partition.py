"""Prepare the isolated EDK build in an empty workspace under out/. No access to any devices."""

from pathlib import Path
import re, shutil, sys, hashlib, json

root = Path(sys.argv[1])
edk = root / "Mu_Basecore"
src = edk / "MdeModulePkg"


def replace(txt, old, new):
    if txt.count(old) != 1:
        raise ValueError(old)
    return txt.replace(old, new)


def body(txt, name, code):
    pattern = r"(\n" + name + r" \([^{}]+?\n\{)\n.*?\n\}"
    txt, n = re.subn(pattern, lambda m: m[1] + "\n" + code + "\n}", txt, flags=re.S)
    if n != 1:
        raise ValueError(name)
    return txt


for path, digest in {
    "Universal/Disk/PartitionDxe/Partition.c": "abb4248bb9d3b4dbdc4d543af7d0e60301b5e9124c128dc420a1e2f1ee42f085",
    "Universal/Disk/PartitionDxe/Gpt.c": "b9da66c8995c2e4036f35ca1d539e32db44a38b7f15c0d295344976d8a99c429",
    "Universal/Disk/PartitionDxe/PartitionDxe.inf": "91fb1a154796ccaac93aa761c88c5ee0b5d2073dd729d54e9afa410a289f3603",
    "Library/GptLib/Gpt.c": "ed4f62a4ce03ba80815ad55397c1c90481aac5c3200f191b0f91468d3a60fb56",
}.items():
    if hashlib.sha256((src / path).read_bytes()).hexdigest() != digest:
        raise ValueError(f"Unexpected Mu_Basecore source {path}")

for directory in ("Universal/Disk/PartitionDxe", "Library/GptLib"):
    shutil.copytree(src / directory, Path(directory).name)
dsc = (root / "stage/package/UniXNUPkg/UniXNUPkg.dsc").read_text().split("[Components]")[0]
dsc = replace(dsc, "  UniXNULib|UniXNUPkg/Library/UniXNULib/UniXNULib.inf", "  GptLib|GptLib/GptLib.inf")
Path("Offline.dsc").write_text(dsc + "[Components]\n  PartitionDxe/PartitionDxe.inf\n")
p = Path("GptLib/Gpt.c")
s = body(p.read_text(), "PartitionRestoreGptTable", "  return FALSE;")
s, count = re.subn(
    r"\nSTATIC\nVOID\nPartitionSetCrc(?:AltSize)? \([^()]*?\)(?:;|\n\{.*?\n\})", "", s, flags=re.S
)
if count != 4:
    raise ValueError("Unexpected GPT CRC helper structure")
s = replace(s, "(PartHdr->NumberOfPartitionEntries == 0)", "(PartHdr->NumberOfPartitionEntries != 96)")
s = replace(
    s,
    "(PartHdr->SizeOfPartitionEntry < sizeof (EFI_PARTITION_ENTRY))",
    "(PartHdr->SizeOfPartitionEntry != sizeof (EFI_PARTITION_ENTRY))",
)
p.write_text(s)
p = Path("PartitionDxe/Partition.c")
s = replace(
    p.read_text(), "  PartitionInstallUdfChildHandles,\n  PartitionInstallMbrChildHandles,\n", ""
)
for name in ("PartitionWriteBlocks", "PartitionWriteBlocksEx"):
    s = body(s, name, "  return EFI_WRITE_PROTECTED;")
s = body(s, "PartitionFlushBlocks", "  return EFI_SUCCESS;")
s = body(
    s,
    "PartitionFlushBlocksEx",
    """  if ((Token != NULL) && (Token->Event != NULL)) {
    Token->TransactionStatus = EFI_SUCCESS;
    return gBS->SignalEvent (Token->Event);
  }
  return EFI_SUCCESS;""",
)
s = replace(
    s,
    "  Private->Media.IoAlign ",
    "  Private->Media.ReadOnly  = TRUE;\n  Private->Media2.ReadOnly = TRUE;\n  Private->Media.IoAlign ",
)
p.write_text(s)
p = Path("PartitionDxe/Gpt.c")
s = replace(
    p.read_text(), '#include "Partition.h"', '#include "Partition.h"\n#include "ApprovedModem.h"'
)
shutil.copyfile(Path(__file__).with_name("ApprovedModem.h"), p.with_name("ApprovedModem.h"))
s = replace(
    s, "  UINT32                       MediaId;", "  UINT32                       MediaId, EntriesCrc;"
)
s = replace(s, "BlockSize < sizeof (MASTER_BOOT_RECORD)", "BlockSize != 4096 || LastBlock != 917503")
start = s.index("  if (!PartitionValidGptTable (BlockIo, DiskIo, PRIMARY_PART_HEADER_LBA")
end = s.index("  // Read the EFI Partition Entries", start)
s = (
    s[:start]
    + """  // Offline PIL candidate. Require matching, valid primary and backup tables.
  if (!PartitionValidGptTable (BlockIo, DiskIo, PRIMARY_PART_HEADER_LBA, PrimaryHeader) ||
      PrimaryHeader->AlternateLBA != LastBlock ||
      PrimaryHeader->PartitionEntryLBA != 2 ||
      PrimaryHeader->FirstUsableLBA != 6 || PrimaryHeader->LastUsableLBA != LastBlock - 5 ||
      PrimaryHeader->NumberOfPartitionEntries != 96 ||
      PrimaryHeader->SizeOfPartitionEntry != sizeof (EFI_PARTITION_ENTRY) ||
      !PartitionValidGptTable (BlockIo, DiskIo, LastBlock, BackupHeader) ||
      BackupHeader->AlternateLBA != PRIMARY_PART_HEADER_LBA ||
      BackupHeader->PartitionEntryLBA != LastBlock - 4 ||
      !CompareGuid (&PrimaryHeader->DiskGUID, &BackupHeader->DiskGUID) ||
      PrimaryHeader->PartitionEntryArrayCRC32 != BackupHeader->PartitionEntryArrayCRC32 ||
      PrimaryHeader->NumberOfPartitionEntries != BackupHeader->NumberOfPartitionEntries ||
      PrimaryHeader->SizeOfPartitionEntry != BackupHeader->SizeOfPartitionEntry ||
      PrimaryHeader->FirstUsableLBA != BackupHeader->FirstUsableLBA ||
      PrimaryHeader->LastUsableLBA != BackupHeader->LastUsableLBA) {
    goto Done;
  }

"""
    + s[end:]
)
s = replace(
    s,
    "  PartitionCheckGptEntry (PrimaryHeader, PartEntry, PEntryStatus);",
    """
  if (EFI_ERROR (gBS->CalculateCrc32 (PartEntry, 96 * sizeof (*PartEntry), &EntriesCrc)) ||
      EntriesCrc != PrimaryHeader->PartitionEntryArrayCRC32 ||
      !ApprovedModem (PartEntry, PrimaryHeader->NumberOfPartitionEntries)) {
    goto Done;
  }
  PartitionCheckGptEntry (PrimaryHeader, PartEntry, PEntryStatus);""",
)
s = replace(
    s,
    "  for (Index = 0; Index < PrimaryHeader->NumberOfPartitionEntries; Index++) {",
    "  Index = 5;\n  {",
)
s = replace(s, "      continue;", "      GptValidStatus = EFI_NOT_FOUND;\n      goto Done;")
s = replace(
    s, "    Status = PartitionInstallChildHandle (", "    GptValidStatus = PartitionInstallChildHandle ("
)
p.write_text(s)
p = Path("PartitionDxe/PartitionDxe.inf")
s = p.read_text()
for file in ("ElTorito.c", "Mbr.c", "Udf.c"):
    s = replace(s, "  " + file + "\n", "")
p.write_text(s)
files = [Path("PartitionDxe") / (name + ".c") for name in ("ComponentName", "Partition", "Gpt")] + [
    Path("GptLib/Gpt.c")
]
files.append(Path("PartitionDxe/ApprovedModem.h"))
for file in files:
    if re.search(r"->(WriteDisk|WriteBlocks|FlushDisk)\w*\s*\(", file.read_text()):
        raise ValueError(file)
Path("sources.json").write_text(
    json.dumps({str(f): hashlib.sha256(f.read_bytes()).hexdigest() for f in files}, indent=2)
)
