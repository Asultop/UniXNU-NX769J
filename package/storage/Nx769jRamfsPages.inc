// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included once in the pinned Resident ramfs.c.
#include <kern/startup.h>
#include <mach/vm_prot.h>

// R254 exhausted private allocation slots while /var was growing. Give
// file data a dedicated VA range, without reserving physical pages. XNU
// owns the individual mappings, page zeroing, wire accounting and reuse.
#define NX_RAMFS_BYTES (320ull << 20)
static SECURITY_READ_ONLY_LATE(struct mach_vm_range) nx_ramfs_range;
static SECURITY_READ_ONLY_LATE(vm_map_t) nx_ramfs_map;
static _Atomic uint32_t nx_ramfs_overflow, nx_ramfs_failures;

KMEM_RANGE_REGISTER_DYNAMIC(nx_ramfs, &nx_ramfs_range, ^() {
	return max_mem >= (8ull << 30) ? NX_RAMFS_BYTES : 0;
});

static void
nx_ramfs_map_init(void)
{
	mach_vm_offset_t start = nx_ramfs_range.min_address;
	if (!start || nx_ramfs_range.max_address - start != NX_RAMFS_BYTES) {
		return;
	}
	kmem_return_t result = kmem_suballoc(kernel_map, &start, NX_RAMFS_BYTES,
	    VM_MAP_CREATE_NEVER_FAULTS, VM_FLAGS_FIXED | VM_FLAGS_OVERWRITE,
	    KMS_NONE, VM_KERN_MEMORY_FILE);
	if (result.kmr_return == KERN_SUCCESS) {
		nx_ramfs_map = result.kmr_submap;
	}
	printf("NX769J RAMFS submap bytes=%llu kr=%d\n", NX_RAMFS_BYTES, result.kmr_return);
}
STARTUP(EARLY_BOOT, STARTUP_RANK_MIDDLE, nx_ramfs_map_init);

static void *
ramfs_page_alloc(bool wait)
{
	vm_offset_t addr = 0;
	kma_flags_t flags = KMA_KOBJECT | KMA_DATA | KMA_ZERO | (wait ? KMA_NONE : KMA_NOPAGEWAIT);
	if (nx_ramfs_map) {
		kern_return_t kr = kmem_alloc(nx_ramfs_map, &addr, PAGE_SIZE, flags, VM_KERN_MEMORY_FILE);
		if (kr == KERN_SUCCESS) {
			return (void *)addr;
		}
		if (kr != KERN_NO_SPACE) {
			if (os_atomic_inc(&nx_ramfs_failures, relaxed) <= 8) {
				printf("NX769J RAMFS allocation map=file wait=%d kr=%d\n", wait, kr);
			}
			return NULL;
		}
		if (os_atomic_inc(&nx_ramfs_overflow, relaxed) == 1) {
			printf("NX769J RAMFS submap full pages=%llu\n",
			    (unsigned long long)os_atomic_load(&ramfs_pages_in_use, relaxed));
		}
		addr = 0;
	}
	// Preserve the previous allocator on smaller machines and on overflow.
	kern_return_t kr = kmem_alloc(kernel_map, &addr, PAGE_SIZE, flags, VM_KERN_MEMORY_FILE);
	if (kr != KERN_SUCCESS) {
		if (os_atomic_inc(&nx_ramfs_failures, relaxed) <= 8) {
			printf("NX769J RAMFS allocation map=private wait=%d kr=%d\n", wait, kr);
		}
		return NULL;
	}
	return (void *)addr;
}

static void
ramfs_page_free(void *page)
{
	vm_offset_t addr = (vm_offset_t)page;
	bool local = nx_ramfs_map && addr >= nx_ramfs_range.min_address &&
	    addr < nx_ramfs_range.max_address;
	kmem_free(local ? nx_ramfs_map : kernel_map, addr, PAGE_SIZE);
}

// Log the first writes to the widget database and a bounded sample of
// failures. Never export an arbitrary filename or file contents. The
// caller holds the vnode, and has released the mount mutex.
static void
nx_ramfs_write_event(vnode_t vp, uint64_t off, size_t len, uint64_t used,
    uint64_t limit, unsigned cause, int error)
{
	static _Atomic uint32_t errors, samples;
	static const char db[] = "_ATXInfoSuggestionStore.db";
	if (error) {
		if (os_atomic_inc(&errors, relaxed) > 24) {
			return;
		}
	} else if (off != 0 || os_atomic_load(&samples, relaxed) >= 12) {
		return;
	}
	const char *name = vnode_getname(vp);
	unsigned file = 0;
	if (name && !strncmp(name, db, sizeof(db) - 1)) {
		const char *suffix = name + sizeof(db) - 1;
		file = !*suffix ? 1 : !strcmp(suffix, "-wal") ? 2 :
		    !strcmp(suffix, "-shm") ? 3 : !strcmp(suffix, "-journal") ? 4 : 0;
	}
	if (name) {
		vnode_putname(name);
	}
	if (!error && (!file || os_atomic_inc(&samples, relaxed) > 12)) {
		return;
	}
	printf("NX769J RAMFS write pid=%d db=%u off=%llu len=%zu pages=%llu limit=%llu cause=%u error=%d\n",
	    proc_selfpid(), file, (unsigned long long)off, len, (unsigned long long)used,
	    (unsigned long long)limit, cause, error);
}
