// The frontend surface the plugin and the rotation bridge share.
//
// Each declaration below is copied from a sibling patch line, not invented: the setters
// from adrenometal-cc0a4e8-nx789j.patch and g1-adrenometal-nx789j.patch, and open from a
// context line in the same file where the plugin calls it. Symbols the patches mention but
// never declare are left out on purpose - a guessed signature is the kind of silence this
// bundle already produces once.
#ifndef NATIVE_BRIDGE_METAL_FRONTEND_H
#define NATIVE_BRIDGE_METAL_FRONTEND_H

#import <Foundation/Foundation.h>

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

// Opens the process's one device: loader exports vkGetInstanceProcAddr (Turnip), cache is a
// writable shader-cache directory, registryID is the accelerator service's registry entry.
// missing (may be null) is told the class and selector of every unimplemented call.
id native_bridge_metal_open(const char *loader, const char *cache, uint64_t registryID,
                            void (*missing)(const char *, const char *));

// Turnip surface ID table (tu_darwin_note_surface) and device-lost reason.
void native_bridge_metal_set_surface_note(void (*note)(uint32_t, const void *, uint64_t));
void native_bridge_metal_set_lost_reason(const char *(*reason)(void));

// G2 selective RW_HOST flush (tu_darwin_touch_host).
void native_bridge_metal_set_host_touch(void (*touch)(const void *, uint64_t));

#ifdef __cplusplus
}
#endif

#endif