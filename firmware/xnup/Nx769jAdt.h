// SPDX-License-Identifier: BSD-2-Clause-Patent
// Bounded reader for the Apple flattened device-tree encoding.
#ifndef NX769J_ADT_H
#define NX769J_ADT_H
#include "Nx769jXnup.h"

struct nx_adt_property { const uint8_t *value; uint32_t bytes; };
struct nx_adt_view {
    uint32_t nodes, properties, cpu_mask, chosen_count, cpus_count;
    struct nx_adt_property model, compatible, target, subtype, excluded, outside;
    struct nx_adt_property trust_cache, packed_ramdisk, gpu_addon, driver_pack, adsp;
    struct nx_adt_property clock, remote_map;
    uint32_t memory_map_count;
};
struct nx_adt_cursor {
    const uint8_t *blob;
    size_t bytes, at;
    struct nx_adt_view view;
};
static inline int nx_adt_string(struct nx_adt_property property, const char *value) {
    size_t i = 0;
    while (value[i]) {
        if (i >= property.bytes || property.value[i] != (uint8_t)value[i]) return 0;
        ++i;
    }
    return property.bytes == i + 1 && !property.value[i];
}
static inline int nx_adt_key(const uint8_t *key, const char *name) {
    unsigned i;
    for (i = 0; i < 32; ++i) {
        if (key[i] != (uint8_t)name[i]) return 0;
        if (!key[i]) return 1;
    }
    return 0;
}
static inline int nx_adt_node(struct nx_adt_cursor *cursor, unsigned depth, unsigned parent) {
    uint32_t props, children, i, j;
    size_t keys[64];
    struct nx_adt_property name = {0}, reg = {0}, type = {0};
    unsigned kind = 0;
    if (depth > 24 || cursor->view.nodes == 256 || cursor->bytes - cursor->at < 8) return 0;
    ++cursor->view.nodes;
    props = nx_xnup_u32(cursor->blob + cursor->at);
    children = nx_xnup_u32(cursor->blob + cursor->at + 4);
    if (!props || props > 64 || children > 128) return 0;
    cursor->at += 8;
    for (i = 0; i < props; ++i) {
        uint32_t raw, bytes;
        size_t padded;
        struct nx_adt_property property;
        const uint8_t *key;
        unsigned nul = 32;
        if (cursor->bytes - cursor->at < 36) return 0;
        keys[i] = cursor->at;
        key = cursor->blob + cursor->at;
        for (j = 0; j < 32; ++j) {
            if (!key[j] && nul == 32) nul = j;
            if (nul != 32 && key[j]) return 0;
        }
        if (!nul || nul == 32) return 0;
        for (j = 0; j < i; ++j) {
            unsigned k, equal = 1;
            for (k = 0; k < 32; ++k)
                if (key[k] != cursor->blob[keys[j] + k]) equal = 0;
            if (equal) return 0;
        }
        raw = nx_xnup_u32(key + 32);
        bytes = raw & 0x7fffffffu;
        cursor->at += 36;
        padded = (size_t)bytes + ((4 - (bytes & 3)) & 3);
        if (padded < bytes || padded > cursor->bytes - cursor->at) return 0;
        property.value = cursor->blob + cursor->at; property.bytes = bytes;
        cursor->at += padded;
        ++cursor->view.properties;
        if (nx_adt_key(key, "name")) name = property;
        if (nx_adt_key(key, "reg")) reg = property;
        if (nx_adt_key(key, "device_type")) type = property;
        if (!depth) {
            if (nx_adt_key(key, "model")) cursor->view.model = property;
            if (nx_adt_key(key, "compatible")) cursor->view.compatible = property;
            if (nx_adt_key(key, "target-type")) cursor->view.target = property;
            if (nx_adt_key(key, "target-sub-type")) cursor->view.subtype = property;
        }
    }
    if (!name.value || !name.bytes || name.bytes > 128 || name.value[name.bytes - 1]) return 0;
    for (i = 0; i + 1 < name.bytes; ++i) if (!name.value[i]) return 0;
    if (!depth && !nx_adt_string(name, "device-tree")) return 0;
    if (depth == 1 && nx_adt_string(name, "chosen")) {
        if (++cursor->view.chosen_count != 1) return 0;
        kind = 1;
        for (i = 0; i < props; ++i) {
            const uint8_t *key = cursor->blob + keys[i];
            struct nx_adt_property property = {key + 36, nx_xnup_u32(key + 32) & 0x7fffffffu};
            if (nx_adt_key(key, "darwinboot-memory-excluded")) cursor->view.excluded = property;
            if (nx_adt_key(key, "darwinboot-memory-outside")) cursor->view.outside = property;
            if (nx_adt_key(key, "nx769j-clock")) cursor->view.clock = property;
            if (nx_adt_key(key, "nx769j-remote-map")) cursor->view.remote_map = property;
        }
    }
    if (depth == 1 && nx_adt_string(name, "cpus")) {
        if (++cursor->view.cpus_count != 1) return 0;
        kind = 2;
    }
    if (depth == 2 && parent == 1 && nx_adt_string(name, "memory-map")) {
        if (++cursor->view.memory_map_count != 1) return 0;
        for (i = 0; i < props; ++i) {
            const uint8_t *key = cursor->blob + keys[i];
            struct nx_adt_property property = {key + 36, nx_xnup_u32(key + 32) & 0x7fffffffu};
            if (nx_adt_key(key, "TrustCache")) cursor->view.trust_cache = property;
            if (nx_adt_key(key, "PackedRAMDisk")) cursor->view.packed_ramdisk = property;
            if (nx_adt_key(key, "GpuAddon")) cursor->view.gpu_addon = property;
            if (nx_adt_key(key, "DriverPack")) cursor->view.driver_pack = property;
            if (nx_adt_key(key, "AdspFirmware")) cursor->view.adsp = property;
        }
    }
    if (parent == 2) {
        uint32_t affinity, bit;
        if (reg.bytes != 4 || !nx_adt_string(type, "cpu")) return 0;
        affinity = nx_xnup_u32(reg.value);
        if ((affinity & 255) || affinity > 0x700) return 0;
        bit = 1u << (affinity >> 8);
        if (cursor->view.cpu_mask & bit) return 0;
        cursor->view.cpu_mask |= bit;
    }
    for (i = 0; i < children; ++i) if (!nx_adt_node(cursor, depth + 1, kind)) return 0;
    return 1;
}
static inline int nx_adt_inspect(const uint8_t *blob, size_t bytes, struct nx_adt_view *out) {
    struct nx_adt_cursor cursor = {0};
    if (!out) return 0;
    *out = (struct nx_adt_view){0};
    if (!blob || bytes < 8 || bytes > 1048576) return 0;
    cursor.blob = blob; cursor.bytes = bytes;
    if (!nx_adt_node(&cursor, 0, 0) || cursor.at != bytes) return 0;
    *out = cursor.view;
    return 1;
}
static inline int nx_adt_nx769j(const struct nx_adt_view *view) {
    struct nx_adt_property list;
    size_t at = 0;
    unsigned board = 0, identity = 0;
    if (!view || !nx_adt_string(view->model, "iPhone17,2") ||
        !nx_adt_string(view->target, "D94") || !nx_adt_string(view->subtype, "D94AP") ||
        view->cpu_mask != 255 || view->chosen_count != 1 || view->cpus_count != 1 ||
        view->excluded.bytes != 1024 || view->outside.bytes != 1024) return 0;
    list = view->compatible;
    while (at < list.bytes) {
        size_t first = at;
        while (at < list.bytes && list.value[at]) ++at;
        if (at == list.bytes) return 0;
        struct nx_adt_property word = {list.value + first, (uint32_t)(at - first + 1)};
        board |= nx_adt_string(word, "nubia,nx769j");
        identity |= nx_adt_string(word, "D94AP");
        ++at;
    }
    return board && identity;
}
#endif
