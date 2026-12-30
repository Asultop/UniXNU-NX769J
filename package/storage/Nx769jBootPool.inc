// SPDX-License-Identifier: BSD-2-Clause-Patent
// Called after vn_rdwr. The owner holds no APFS locks or scratch buffers.
// Use the already running NX789J pool, including its synchronous join.
typedef int (*nx_boot_job_t)(void *, uint32_t, uint32_t);
int nx769j_boot_parallel(uint32_t, nx_boot_job_t, void *);
int
nx769j_boot_parallel(uint32_t items, nx_boot_job_t fn, void *arg)
{
    if (!fn || !arg || !items || items > 8) return EINVAL;
    uint32_t helpers = __atomic_load_n(&apfs_pool_threads, __ATOMIC_RELAXED);
    uint32_t workers = helpers >= 3 ? 4 : helpers + 1;
    if (workers > items) workers = items;
    if (workers == 1) {
        for (uint32_t i = 0; i < items; ++i) {
            int error = fn(arg, i, 0);
            if (error) return error;
        }
        return 0;
    }
    return apfs_parallel(NULL, items, workers, fn, arg);
}
