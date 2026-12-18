// SPDX-License-Identifier: BSD-2-Clause-Patent
// Replay only. OpenSSL is a host dependency, never linked into XNU.
#include "Nx769jMpss.h"
#include <assert.h>
#include <openssl/sha.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static struct nx769j_mpss_workspace work;
static FatVolume first, second;
static uint8_t *memory;
static const char *fault;
static bool alternate;

static int
read_file(void *ctx, uint64_t offset, void *dst, size_t length)
{
    FILE *fp = ctx;
    return fseek(fp, (long)offset, SEEK_SET) || fread(dst, 1, length, fp) != length;
}

static void
mount_file(FatVolume *v, const char *path)
{
    FILE *fp = fopen(path, "rb");
    assert(fp && !fseek(fp, 0, SEEK_END));
    long size = ftell(fp);
    // Official omits trailing free clusters. Never synthesize missing bytes.
    const uint32_t partition = 89600u * 4096u;
    assert(size > 0 && (uint64_t)size <= partition && !fat_mount(v, partition, read_file, fp));
}

static int
open_file(FatVolume *v, const char *name, FatFile *file)
{
    alternate = !strcmp(fault, "mixed") && !strcmp(name, "image/modem.mdt");
    int rc = fat_open(alternate ? &second : v, name, file);
    if (!strcmp(fault, "bss") && !strcmp(name, "image/modem.b22")) return FatOk;
    return rc;
}

static int
read_run(FatVolume *v, FatFile *cursor, void *dst, size_t capacity, size_t *used)
{
    int rc = fat_read_run(alternate ? &second : v, cursor, dst, capacity, used);
    if (rc || work.image != NxMpssModem) return rc;
    if (!strcmp(fault, "corrupt") && work.program == 4) ((uint8_t *)dst)[0] ^= 1;
    if (!strcmp(fault, "tail") && work.program == 46) ((uint8_t *)dst)[0] ^= 1;
    if (!strcmp(fault, "io") && work.program == 2) return FatReadError;
    return rc;
}

static bool
hash_bytes(const void *data, size_t bytes, uint8_t digest[48])
{
    return SHA384(data, bytes, digest) != NULL;
}

static void
check(const char *name, enum nx769j_mpss_result expected, unsigned program)
{
    const struct nx769j_mpss_source ops = {&first, open_file, read_run, hash_bytes};
    fault = name;
    enum nx769j_mpss_result rc = nx769j_mpss_stage(&ops, &work, memory, NX769J_MPSS_STAGE_BYTES);
    if (rc != expected) {
        fprintf(stderr, "%s status=%u image=%u program=%u runs=%u\n",
            name, rc, work.image, work.program, work.runs);
        abort();
    }
    if (expected) {
        assert(!work.family && work.image == NxMpssModem && work.program == program);
        if (expected != NxMpssFamily) {
            for (size_t i = 0; i < NX769J_MPSS_STAGE_BYTES; ++i) assert(!memory[i]);
        }
        return;
    }

    uint8_t digest[32];
    assert(SHA256(memory, NX769J_MPSS_STAGE_BYTES, digest));
    assert(work.mdt_bytes[0] == 4204 && work.mdt_bytes[1] == 4620 && work.mdt_bytes[2] == 8140);
    printf("%u %u %u %u %u ", work.family, work.loads, work.copied, work.bss, work.runs);
    for (unsigned i = 0; i < sizeof(digest); ++i) printf("%02x", digest[i]);
    puts("");
}

static void
locator_digest(const char *name)
{
    FatFile file;
    uint8_t bytes[1024], digest[32];
    assert(!fat_open(&first, name, &file) && file.size <= sizeof(bytes));
    assert(!fat_read(&first, &file, 0, bytes, file.size));
    assert(SHA256(bytes, file.size, digest));
    for (unsigned i = 0; i < sizeof(digest); ++i) printf("%02x", digest[i]);
    puts("");
}

int
main(int argc, char **argv)
{
    assert(argc == 2 || argc == 3);
    mount_file(&first, argv[1]);
    memory = malloc(NX769J_MPSS_STAGE_BYTES);
    assert(memory);
    memset(memory, 0xcc, NX769J_MPSS_STAGE_BYTES);
    check("good", NxMpssOk, 0);
    locator_digest("image/modemr.jsn");
    locator_digest("image/modem_oem/modemuo.jsn");
    if (argc == 3) {
        mount_file(&second, argv[2]);
        check("mixed", NxMpssFamily, 0);
        check("corrupt", NxMpssDigest, 4);
        check("io", NxMpssRead, 2);
        check("bss", NxMpssDirectory, 22);
        check("tail", NxMpssMetadata, 46);
        fclose(second.context);
    }
    free(memory);
    fclose(first.context);
    return 0;
}
