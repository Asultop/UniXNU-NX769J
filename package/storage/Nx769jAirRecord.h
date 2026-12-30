// SPDX-License-Identifier: MIT
// Fixed layout used by the R272 AIR cache for the A750.
#pragma once

enum { NX_AIR_FILES = 32, NX_AIR_BYTES = 512 * 1024, NX_AIR_MAX = 65536,
       NX_AIR_SPAN = 96, NX_AIR_SCALARS = 285, NX_AIR_BINARY = 757 };

static const char nx_air_revision[] =
    "air-to-nir-v121-tpcap0-w128r20mw6w4i2750-a750r3-up67-aliasrt-preimm-ldga-ldgk-"
    "ubo19-earlypre-t2clamp-ibf32-mipw+mesa-85fda3b36405bcaea8bffc64aa4f2651dc90770d";
_Static_assert(sizeof(nx_air_revision) - 1 == NX_AIR_SCALARS - 128, "R272 revision");

static unsigned
nx_air_u32(const uint8_t *p)
{
    return (unsigned)p[0] | (unsigned)p[1] << 8 | (unsigned)p[2] << 16 | (unsigned)p[3] << 24;
}

static bool
nx_air_record(const uint8_t *data, unsigned n, const uint8_t key[32])
{
    if (n <= NX_AIR_BINARY || n > NX_AIR_MAX ||
        nx_air_u32(data) != 0x43414d4e || nx_air_u32(data + 4) != 12 ||
        nx_air_u32(data + 8) != 6 || nx_air_u32(data + 12) != 0x43051401 ||
        nx_air_u32(data + 16) != n - 128 || nx_air_u32(data + 20) != NX_AIR_SCALARS - 128 ||
        nx_air_u32(data + 56) || nx_air_u32(data + 60) || memcmp(data + 64, key, 32) ||
        memcmp(data + 128, nx_air_revision, NX_AIR_SCALARS - 128)) return false;
    unsigned binary = nx_air_u32(data + 24);
    const uint8_t *s = data + NX_AIR_SCALARS;
    if (!binary || binary > n - NX_AIR_BINARY || nx_air_u32(s) != 0x43051401 ||
        nx_air_u32(s + 12) != binary || nx_air_u32(s + 320) > 4 || nx_air_u32(s + 404) > 8)
        return false;
    static const unsigned width[] = {104, 108, 108, 80, 24, 136, 4};
    static const unsigned limit[] = {4096, 1024, 1024, 4096, 4096, 256, 65536};
    unsigned left = n - NX_AIR_BINARY - binary;
    for (unsigned i = 0; i < 7; ++i) {
        const unsigned count = nx_air_u32(data + 28 + i * 4);
        if (count > limit[i] || count > left / width[i]) return false;
        left -= count * width[i];
    }
    if (left) return false;
    uint8_t digest[32];
    SHA256_CTX hash;
    SHA256_Init(&hash);
    SHA256_Update(&hash, data, 96);
    SHA256_Update(&hash, data + 128, n - 128);
    SHA256_Final(digest, &hash);
    if (memcmp(digest, data + 96, 32)) return false;
    SHA256_Init(&hash);
    SHA256_Update(&hash, data + NX_AIR_BINARY, binary);
    SHA256_Final(digest, &hash);
    return !memcmp(digest, s + 76, 32);
}

#if !defined(NX769J_AIR_SEED)
// nx_persist uses .<first 16 key digits>.<pid>.<serial>.tmp in the same
// directory as the final entry. Never accept the warm index or other files.
static bool
nx_air_name(const char *from, unsigned flen, const char *to, unsigned tlen,
    const char *directory, unsigned pid, uint8_t key[32])
{
    static const char base[] = "/private/var/mobile/Library/Caches/com.apple.backboardd/air-v3/";
    unsigned k = sizeof(base) - 1;
    if (!pid || tlen != 70 || flen < 25 || flen > 52 ||
        memcmp(to + 64, ".nmir3", 6) || from[0] != '.' || memcmp(from + 1, to, 16) ||
        from[17] != '.' || memcmp(from + flen - 4, ".tmp", 4) ||
        strlen(directory) != k + 5 || memcmp(directory, base, k) ||
        memcmp(directory + k, to, 2) || directory[k + 2] != '/' ||
        memcmp(directory + k + 3, to + 2, 2)) return false;
    unsigned v = 0, pos = 18;
    while (pos < flen - 4 && from[pos] != '.') {
        unsigned d = (unsigned)(from[pos++] - '0');
        if (d > 9 || v > (UINT32_MAX - d) / 10) return false;
        v = v * 10 + d;
    }
    if (v != pid || pos + 1 >= flen - 4) return false;
    while (++pos < flen - 4) if ((unsigned)(from[pos] - '0') > 9) return false;
    for (unsigned i = 0; i < 64; i++) {
        const unsigned ch = (unsigned char)to[i];
        unsigned d;
        if (ch >= '0' && ch <= '9') d = ch - '0';
        else if (ch >= 'a' && ch <= 'f') d = ch - 'a' + 10;
        else return false;
        if (!(i & 1)) key[i / 2] = (uint8_t)(d << 4);
        else key[i / 2] |= (uint8_t)d;
    }
    return true;
}
#endif
