// SPDX-License-Identifier: MIT
// Adapted from Adreno740/NativeAdrenoSha256.cpp in UniXNU-houji-lonzzi
// 99beb109d66d24d3a1780901cb8958ec3fb24b06, houji-ufs-root overlay.
/*
MIT License

Copyright (c) 2026 NativeAdreno contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
*/
// Firmware streaming wrapper for the SHA-256 compression function in
// package/gpu/observer/GmuSha256.h. The board's Mu checkout supplies
// only BaseCryptLibNull. Do not register this as a general crypto provider.
#include <Uefi.h>
#include <Library/BaseMemoryLib.h>
#include <Library/BaseCryptLib.h>

STATIC UINT32 rotateRight(UINT32 x, unsigned n) {
    return (x >> n) | (x << (32 - n));
}

STATIC void sha256Block(UINT32 state[8], const UINT8 block[64]) {
    STATIC CONST UINT32 k[64] = {
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
        0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
        0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
        0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
        0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
        0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
        0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2
    };
    UINT32 w[64];
    for (unsigned i = 0; i < 16; ++i) {
        const UINT8 *p = block + 4 * i;
        w[i] = ((UINT32)(p[0]) << 24) | ((UINT32)(p[1]) << 16) | ((UINT32)(p[2]) << 8) | p[3];
    }
    for (unsigned i = 16; i < 64; ++i) {
        const UINT32 x = w[i - 15], y = w[i - 2];
        const UINT32 s0 = rotateRight(x, 7) ^ rotateRight(x, 18) ^ (x >> 3);
        const UINT32 s1 = rotateRight(y, 17) ^ rotateRight(y, 19) ^ (y >> 10);
        w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    UINT32 a = state[0], b = state[1], c = state[2], d = state[3];
    UINT32 e = state[4], f = state[5], g = state[6], h = state[7];
    for (unsigned i = 0; i < 64; ++i) {
        const UINT32 s1 = rotateRight(e, 6) ^ rotateRight(e, 11) ^ rotateRight(e, 25);
        const UINT32 t1 = h + s1 + ((e & f) ^ (~e & g)) + k[i] + w[i];
        const UINT32 s0 = rotateRight(a, 2) ^ rotateRight(a, 13) ^ rotateRight(a, 22);
        const UINT32 t2 = s0 + ((a & b) ^ (a & c) ^ (b & c));
        h = g; g = f; f = e; e = d + t1;
        d = c; c = b; b = a; a = t1 + t2;
    }
    state[0] += a; state[1] += b; state[2] += c; state[3] += d;
    state[4] += e; state[5] += f; state[6] += g; state[7] += h;
}


typedef struct {
  UINT32 State[8];
  UINT64 Bytes;
  UINT8 Tail[64];
} NX_HASH;

UINTN EFIAPI Sha256GetContextSize (VOID) { return sizeof (NX_HASH); }

BOOLEAN EFIAPI Sha256Init (VOID *Context)
{
  STATIC CONST UINT32 Initial[8] = {
    0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
    0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19
  };
  if (!Context) return FALSE;
  NX_HASH *Hash = Context;
  CopyMem (Hash->State, Initial, sizeof Initial);
  Hash->Bytes = 0;
  return TRUE;
}

BOOLEAN EFIAPI Sha256Update (VOID *Context, CONST VOID *Data, UINTN Size)
{
  NX_HASH *Hash = Context;
  CONST UINT8 *Src = Data;
  if (!Hash || (!Src && Size) || Hash->Bytes > MAX_UINT64 / 8 ||
      Size > MAX_UINT64 / 8 - Hash->Bytes) return FALSE;
  UINTN Used = Hash->Bytes & 63;
  Hash->Bytes += Size;
  if (Used && Size) {
    UINTN Take = MIN (Size, 64 - Used);
    CopyMem (Hash->Tail + Used, Src, Take);
    if (Take < 64 - Used) return TRUE;
    sha256Block (Hash->State, Hash->Tail);
    Size -= Take;
    Src += Take;
  }
  while (Size >= 64) {
    sha256Block (Hash->State, Src);
    Src += 64;
    Size -= 64;
  }
  if (Size) CopyMem (Hash->Tail, Src, Size);
  return TRUE;
}

BOOLEAN EFIAPI Sha256Final (VOID *Context, UINT8 *Digest)
{
  NX_HASH *Hash = Context;
  if (!Hash || !Digest || Hash->Bytes > MAX_UINT64 / 8) return FALSE;
  UINTN Used = Hash->Bytes & 63;
  Hash->Tail[Used++] = 0x80;
  if (Used > 56) {
    ZeroMem (Hash->Tail + Used, 64 - Used);
    sha256Block (Hash->State, Hash->Tail);
    Used = 0;
  }
  ZeroMem (Hash->Tail + Used, 56 - Used);
  for (UINTN I = 0; I < 8; ++I) Hash->Tail[63 - I] = (UINT8)((Hash->Bytes * 8) >> (8 * I));
  sha256Block (Hash->State, Hash->Tail);
  for (UINTN I = 0; I < 32; ++I) Digest[I] = (UINT8)(Hash->State[I / 4] >> (24 - 8 * (I % 4)));
  ZeroMem (Hash, sizeof *Hash);
  Hash->Bytes = MAX_UINT64;
  return TRUE;
}

BOOLEAN EFIAPI Sha256HashAll (CONST VOID *Data, UINTN Size, UINT8 *Digest)
{
  NX_HASH Hash;
  return Sha256Init (&Hash) && Sha256Update (&Hash, Data, Size) && Sha256Final (&Hash, Digest);
}
