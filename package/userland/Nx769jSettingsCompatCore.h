// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-testable arithmetic used by the NX769J Preferences compatibility layer.
#ifndef NX769J_SETTINGS_COMPAT_CORE_H
#define NX769J_SETTINGS_COMPAT_CORE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

typedef struct {
  uint64_t total_bytes;
  uint64_t free_bytes;
  uint64_t used_bytes;
  uint64_t system_used_bytes;
  uint64_t var_used_bytes;
} Nx769jDiskStats;

static inline bool Nx769jIsWritableDataFS(const char *Name) {
  return Name != NULL && Name[0] != '\0' && strcmp(Name, "ramfs") != 0;
}

static inline uint64_t Nx769jSaturatingAddU64(uint64_t Left, uint64_t Right) {
  return UINT64_MAX - Left < Right ? UINT64_MAX : Left + Right;
}

static inline bool Nx769jVolumeBytes(uint64_t Blocks, uint64_t Available, uint64_t BlockSize,
                                     uint64_t *Total, uint64_t *Free) {
  if (!Total || !Free || !Blocks || !BlockSize || Blocks > INT64_MAX / BlockSize ||
      Available > Blocks) {
    return false;
  }
  *Total = Blocks * BlockSize;
  *Free = Available * BlockSize;
  return true;
}

// Combine the root and writable-volume statfs results without underflow. APFS
// may report overlapping containers, so callers must still treat the result as
// a UI fallback rather than a physical device partition map.
static inline bool Nx769jComputeDiskStats(uint64_t RootTotal,
                                          uint64_t RootFree,
                                          uint64_t VarTotal,
                                          uint64_t VarFree,
                                          Nx769jDiskStats *Out) {
  uint64_t RootAvailable;
  uint64_t VarAvailable;
  uint64_t Total;
  uint64_t Available;

  if (Out == NULL) {
    return false;
  }
  RootAvailable = RootFree > RootTotal ? RootTotal : RootFree;
  VarAvailable = VarFree > VarTotal ? VarTotal : VarFree;
  Total = Nx769jSaturatingAddU64(RootTotal, VarTotal);
  Available = Nx769jSaturatingAddU64(RootAvailable, VarAvailable);
  if (Available > Total) {
    Available = Total;
  }
  Out->total_bytes = Total;
  Out->free_bytes = Available;
  Out->used_bytes = Total - Available;
  Out->system_used_bytes = RootTotal - RootAvailable;
  Out->var_used_bytes = VarTotal - VarAvailable;
  return Total != 0;
}

static inline bool Nx769jAsciiSpace(unsigned char Value) {
  return Value == ' ' || Value == '\t' || Value == '\r' || Value == '\n';
}

// Detect the placeholder strings emitted when DiskUsage cannot read disk0.
// Positive localized strings are intentionally accepted by this conservative
// ASCII check; Objective-C callers additionally reject empty NSString values.
static inline bool Nx769jIsMissingCapacityText(const char *Text) {
  const unsigned char *Cursor;
  bool SawDigit = false;
  bool SawZero = false;
  size_t Length = 0;

  if (Text == NULL) {
    return true;
  }
  while (Text[Length] != '\0') {
    ++Length;
  }
  if (Length >= 4 &&
      (Text[0] == 'Z' || Text[0] == 'z') &&
      (Text[1] == 'e' || Text[1] == 'E') &&
      (Text[2] == 'r' || Text[2] == 'R') &&
      (Text[3] == 'o' || Text[3] == 'O')) {
    return true;
  }
  Cursor = (const unsigned char *)Text;
  while (Nx769jAsciiSpace(*Cursor)) {
    ++Cursor;
  }
  if (*Cursor == '\0') {
    return true;
  }
  if ((Cursor[0] == '-' && Cursor[1] == '-') || Cursor[0] == '-') {
    return true;
  }
  for (; *Cursor != '\0'; ++Cursor) {
    if (*Cursor >= '0' && *Cursor <= '9') {
      SawDigit = true;
      if (*Cursor != '0') {
        return false;
      }
      SawZero = true;
    }
  }
  return SawDigit && SawZero;
}

#endif
