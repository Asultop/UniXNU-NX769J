// SPDX-License-Identifier: BSD-2-Clause-Patent
// Rebase the embedded 24A446 IOHIDFamily and CoreAnalyticsFamily images, then
// run their constructors and kmod start routines. The resident MH_EXECUTE
// kernel has no fileset kext load, so NativeHidInput calls this before it
// waits for IOHIDResource.
#include <stdint.h>
#include <ptrauth.h>

extern int printf(const char *, ...);
extern char _mh_execute_header;

enum { kMagic = 0x31464858 }; /* XHF1 */

struct nx_hid_fixup {
    uint64_t site;
    uint64_t target;
    uint8_t auth;
    uint8_t key;
    uint8_t addrdiv;
    uint8_t reserved;
    uint16_t diversity;
    uint16_t pad;
};

static uint32_t u32(const uint8_t *p) {
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}
static uint64_t u64(const uint8_t *p) {
    return (uint64_t)u32(p) | (uint64_t)u32(p + 4) << 32;
}

static const uint8_t *find_table(uint32_t *bytes) {
    const uint8_t *header = (const uint8_t *)&_mh_execute_header;
    uint32_t ncmds = u32(header + 16);
    uint32_t at = 32;
    for (uint32_t i = 0; i < ncmds; ++i) {
        uint32_t cmd = u32(header + at);
        uint32_t length = u32(header + at + 4);
        if (cmd == 0x19 && header[at + 8] == '_' && header[at + 9] == '_' &&
            header[at + 10] == 'H' && header[at + 11] == 'I' && header[at + 12] == 'D' &&
            header[at + 13] == 'F' && header[at + 14] == 'I' && header[at + 15] == 'X') {
            uint64_t va = u64(header + at + 24);
            uint64_t size = u64(header + at + 48);
            uint64_t low = u64(header + 32 + 24);
            *bytes = (uint32_t)size;
            return header + (va - low);
        }
        if (length < 8) return 0;
        at += length;
    }
    return 0;
}

static uint64_t sign_call(uint64_t target) {
    return (uint64_t)(uintptr_t)ptrauth_sign_unauthenticated(
        (void *)(uintptr_t)target, ptrauth_key_asia, 0);
}

static uint64_t sign_pointer(uint64_t target, uint64_t site, uint8_t key, uint8_t addrdiv, uint16_t diversity) {
    uintptr_t discriminator = diversity;
    if (addrdiv) {
        discriminator = diversity ? (uintptr_t)ptrauth_blend_discriminator((void *)(uintptr_t)site, diversity)
                                  : (uintptr_t)site;
    }
    void *value = (void *)(uintptr_t)target;
    switch (key) {
    case 0: return (uint64_t)(uintptr_t)ptrauth_sign_unauthenticated(value, ptrauth_key_asia, discriminator);
    case 1: return (uint64_t)(uintptr_t)ptrauth_sign_unauthenticated(value, ptrauth_key_asib, discriminator);
    case 2: return (uint64_t)(uintptr_t)ptrauth_sign_unauthenticated(value, ptrauth_key_asda, discriminator);
    default: return (uint64_t)(uintptr_t)ptrauth_sign_unauthenticated(value, ptrauth_key_asdb, discriminator);
    }
}

static int prepared, constructed, started;
static const uint8_t *family_table;
static uint32_t family_bytes, family_fixups, family_inits, family_starts;
static uint64_t family_slide;

static int load_table(void) {
    uint64_t header_va;
    if (family_table) return 1;
    family_table = find_table(&family_bytes);
    if (!family_table || family_bytes < 32 || u32(family_table) != kMagic) {
        printf("NX769J HID family embed absent\n");
        family_table = 0;
        return 0;
    }
    header_va = u64(family_table + 8);
    family_slide = (uint64_t)(uintptr_t)&_mh_execute_header - header_va;
    family_fixups = u32(family_table + 16);
    family_inits = u32(family_table + 20);
    family_starts = u32(family_table + 24);
    if (32 + family_fixups * 24 + (family_inits + family_starts * 2) * 8 > family_bytes) {
        printf("NX769J HID family table truncated\n");
        family_table = 0;
        return 0;
    }
    return 1;
}

void nx769j_hid_family_prepare(void) {
    uint32_t i;
    const uint8_t *cursor;
    if (prepared) return;
    prepared = 1;
    if (!load_table()) return;
    cursor = family_table + 32;
    for (i = 0; i < family_fixups; ++i) {
        const struct nx_hid_fixup *fix = (const struct nx_hid_fixup *)(cursor + i * 24);
        uint64_t site = fix->site + family_slide;
        uint64_t target = fix->target + family_slide;
        uint64_t value = fix->auth ? sign_pointer(target, site, fix->key, fix->addrdiv, fix->diversity) : target;
        *(uint64_t *)(uintptr_t)site = value;
    }
}

void nx769j_hid_family_construct(void) {
    uint32_t i;
    const uint8_t *cursor;
    if (constructed) return;
    constructed = 1;
    if (!load_table()) return;
    nx769j_hid_family_prepare();
    cursor = family_table + 32 + family_fixups * 24;
    for (i = 0; i < family_inits; ++i) {
        uint64_t fn = sign_call(u64(cursor + i * 8) + family_slide);
        ((void (*)(void))(uintptr_t)fn)();
    }
}

void nx769j_hid_family_start(void) {
    uint32_t i;
    const uint8_t *cursor;
    if (started) return;
    started = 1;
    if (!load_table()) return;
    nx769j_hid_family_construct();
    cursor = family_table + 32 + family_fixups * 24 + family_inits * 8;
    for (i = 0; i < family_starts; ++i) {
        uint64_t fn = sign_call(u64(cursor + i * 16) + family_slide);
        uint64_t kmod = u64(cursor + i * 16 + 8) + family_slide;
        int rc = ((int (*)(void *, void *))(uintptr_t)fn)((void *)(uintptr_t)kmod, 0);
        printf("NX769J HID family start=%u rc=%d\n", i, rc);
    }
    printf("NX769J HID family boot fixups=%u inits=%u starts=%u\n",
           family_fixups, family_inits, family_starts);
}

void nx769j_hid_family_boot(void) {
    nx769j_hid_family_prepare();
    nx769j_hid_family_construct();
    nx769j_hid_family_start();
}
