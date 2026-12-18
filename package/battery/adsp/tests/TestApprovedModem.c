/* Host-only harness for the same selector compiled into PartitionDxe. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef uint16_t CHAR16;
typedef size_t UINTN;
typedef struct {
  uint32_t A;
  uint16_t B, C;
  uint8_t D[8];
} EFI_GUID;
typedef struct {
  EFI_GUID PartitionTypeGUID, UniquePartitionGUID;
  uint64_t StartingLBA, EndingLBA, Attributes;
  CHAR16 PartitionName[36];
} EFI_PARTITION_ENTRY;
#define CompareMem memcmp
#define CompareGuid(a, b) (memcmp((a), (b), sizeof(EFI_GUID)) == 0)
#include "ApprovedModem.h"

int main(int argc, char **argv)
{
  EFI_PARTITION_ENTRY entries[96], original;
  _Static_assert(sizeof(original) == 128, "Unexpected entry layout");
  assert(argc == 2);
  FILE *disk = fopen(argv[1], "rb");
  assert(disk && fseek(disk, 8192, SEEK_SET) == 0);
  assert(fread(entries, sizeof(original), 96, disk) == 96);
  fclose(disk);
  assert(ApprovedModem(entries, 96));
  assert(!ApprovedModem(entries, 95));
  original = entries[5];
  entries[5].PartitionName[6] = 'b';
  assert(!ApprovedModem(entries, 96));
  entries[5] = original;
  entries[5].PartitionName[20] = 'x';
  assert(!ApprovedModem(entries, 96));
  entries[5] = original;
  entries[5].StartingLBA++;
  assert(!ApprovedModem(entries, 96));
  entries[5] = original;
  entries[5].EndingLBA--;
  assert(!ApprovedModem(entries, 96));
  entries[5] = original;
  entries[5].UniquePartitionGUID.A++;
  assert(!ApprovedModem(entries, 96));
  entries[5] = original;
  entries[5].PartitionTypeGUID.A++;
  assert(!ApprovedModem(entries, 96));
  entries[5] = original;
  memcpy(entries[95].PartitionName, original.PartitionName, sizeof(original.PartitionName));
  assert(!ApprovedModem(entries, 96));
  entries[95].PartitionName[0] = 0;
  entries[95].UniquePartitionGUID = original.UniquePartitionGUID;
  assert(!ApprovedModem(entries, 96));
  puts("ApprovedModem passed 1 valid and 9 negative cases");
}
