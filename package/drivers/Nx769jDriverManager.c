// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jDriverManager.h"
extern const struct nx_driver_definition nx769j_driver_definitions[];
extern const unsigned nx769j_driver_count;
extern const struct nx_driver_ops *const nx769j_native_driver_adapters[];
__attribute__((weak)) int nx769j_resident_driver_pack_definitions(const void **out, unsigned *count) {
    (void)out; (void)count; return 0;
}

enum nx_driver_result nx769j_drivers_initialize(struct nx_driver_manager *manager,
    const struct nx_driver_ops *adapters, struct nx_driver_environment environment) {
    return nx_driver_manager_init(manager, nx769j_driver_definitions, adapters,
                                  nx769j_driver_count, environment);
}
enum nx_driver_result nx769j_drivers_start(struct nx_driver_manager *manager,
                                         uint32_t selected, uint64_t deadline) {
    return nx_driver_start(manager, selected, deadline);
}
enum nx_driver_result nx769j_drivers_quiesce(struct nx_driver_manager *manager, uint64_t deadline) {
    return nx_driver_stop(manager, deadline);
}

enum nx_driver_result nx769j_drivers_initialize_native(struct nx_driver_manager *manager,
    struct nx_driver_ops *storage, struct nx_driver_environment environment) {
    unsigned i;
    if (!manager || manager->definitions || !storage || !nx769j_driver_count || nx769j_driver_count > NX_DRIVER_MAX)
        return NX_DRIVER_INVALID;
    const struct nx_driver_definition *definitions=nx769j_driver_definitions;
    unsigned count=nx769j_driver_count;
    const void *pack_definitions=0; unsigned pack_count=0;
    // A vendor_boot pack installs each externalized ops table into its fixed
    // data slot here, before the manager copies adapter tables out of them.
    if (nx769j_resident_driver_pack_definitions(&pack_definitions,&pack_count) &&
        pack_definitions && pack_count==count)
        definitions=(const struct nx_driver_definition *)pack_definitions;
    for (i=0; i<nx769j_driver_count; ++i)
        storage[i] = nx769j_native_driver_adapters[i] ? *nx769j_native_driver_adapters[i] : (struct nx_driver_ops){0};
    return nx_driver_manager_init(manager,definitions,storage,count,environment);
}
static int equal(const char *a, const char *b) {
    while (*a && *a==*b) { ++a; ++b; }
    return *a==*b;
}
uint32_t nx769j_drivers_profile(const char *profile) {
    unsigned i;
    if (!profile || !nx769j_driver_count || nx769j_driver_count>32) return 0;
    if (equal(profile,"all")) return nx769j_driver_count==32 ? UINT32_MAX : (1u<<nx769j_driver_count)-1;
    if (equal(profile,"ufs")) profile="storage";
    if (equal(profile,"input")) profile="touch";
    for (i=0;i<nx769j_driver_count;++i)
        if (equal(profile,nx769j_driver_definitions[i].name)) return 1u<<i;
    return 0;
}
