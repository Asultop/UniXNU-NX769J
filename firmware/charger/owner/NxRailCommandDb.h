// SPDX-License-Identifier: BSD-2-Clause-Patent
#ifndef NX_RAIL_COMMAND_DB_H
#define NX_RAIL_COMMAND_DB_H

#include <Uefi.h>

// The caller supplies a stable copy of the no-map AOP CmdDB reservation at
// 0x81c60000. Decode little-endian fields without assuming copy alignment.
STATIC UINT32
NxRailDb16 (CONST UINT8 *P)
{
  return P[0] | ((UINT32)P[1] << 8);
}

STATIC UINT32
NxRailDb32 (CONST UINT8 *P)
{
  return NxRailDb16 (P) | (NxRailDb16 (P + 2) << 16);
}

// Linux drivers/soc/qcom/cmd-db.c defines eight slave headers and 24-byte
// entries relative to byte 144. Only keys and command addresses are needed.
// A complete result identifies resources. It conveys no vote or ownership.
STATIC BOOLEAN
NxRailCommandDb (CONST UINT8 *Data, UINTN Size, UINT32 *Addresses, UINTN Count)
{
  // Keep nx_radio::supplies order followed by PadCamera's kLdoNames.
  STATIC CONST UINT8 Keys[][8] = {
    "ldob15", "ldoc3", "ldok6", "smpc1", "smpc3", "smpc6", "smpc2", "smpi4",
    "ldom5", "ldom1", "ldoi2"
  };
  enum { Rails = sizeof (Keys) / sizeof (Keys[0]), Slots = 8, EntryBytes = 24 };
  UINT32 Bases[Rails] = {0};
  UINTN Start[Slots], End[Slots];
  BOOLEAN Terminated = FALSE;

  if (!Data || Size != 0x20000 || !Addresses || Count != 2 * Rails ||
      NxRailDb32 (Data + 4) != 0x0c0330dbU) return FALSE;

  for (UINTN I = 0; I < Slots; ++I) {
    CONST UINT8 *Header = Data + 8 + 16 * I;
    UINT32 Slave = NxRailDb16 (Header);
    if (!Slave) {
      Terminated = TRUE;
      continue;
    }
    UINTN Entries = NxRailDb16 (Header + 6);
    Start[I] = 144 + NxRailDb16 (Header + 2);
    if (Terminated || (Start[I] & 3) || Entries > (Size - Start[I]) / EntryBytes)
      return FALSE;
    End[I] = Start[I] + Entries * EntryBytes;
    for (UINTN J = 0; J < I; ++J)
      if (Start[I] < End[J] && Start[J] < End[I]) return FALSE;

    for (UINTN At = Start[I]; At < End[I]; At += EntryBytes) {
      CONST UINT8 *Entry = Data + At;
      for (UINTN K = 0; K < Rails; ++K) {
        UINTN Byte = 0;
        while (Byte < 8 && Entry[Byte] == Keys[K][Byte]) ++Byte;
        if (Byte != 8) continue;
        UINT32 Address = NxRailDb32 (Entry + 16);
        // A VRM resource occupies one 16-byte block. Its voltage and
        // enable commands are at offsets 0 and 4 (rpmh-regulator.c).
        if (Slave != 4 || (Address & 0xffff000fU) != 0x40000U || Bases[K])
          return FALSE;
        for (UINTN J = 0; J < Rails; ++J)
          if (Bases[J] == Address) return FALSE;
        Bases[K] = Address;
        break;
      }
    }
  }

  for (UINTN I = 0; I < Rails; ++I)
    if (!Bases[I]) return FALSE;
  for (UINTN I = 0; I < Rails; ++I) {
    Addresses[2 * I] = Bases[I];
    Addresses[2 * I + 1] = Bases[I] + 4;
  }
  return TRUE;
}

#endif
