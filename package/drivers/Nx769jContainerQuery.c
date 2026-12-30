// SPDX-License-Identifier: BSD-2-Clause-Patent
// D94AP libsystem_sandbox asks whether the caller expects an app container.
// Early system programs on the authenticated root have no app container.
#include <sys/param.h>
#include <sys/errno.h>
#include <sys/proc_internal.h>
#include <sys/proc_private.h>
#include <sys/systm.h>
#include <sys/codesign.h>
#include <sys/priv.h>
#include <sys/mount.h>
#include <sys/vnode.h>
#include <libkern/section_keywords.h>
#include <kern/kalloc.h>
#include <kern/task.h>
#include <vm/vm_kern.h>
#include <vm/vm_kern_xnu.h>
#include <vm/vm_map.h>
#include <vm/vm_map_xnu.h>
#include <security/mac_framework.h>
#include <security/mac_policy.h>

struct nx_container_query {
    user_addr_t expected;
    user_addr_t secondary;
};
_Static_assert(sizeof(struct nx_container_query)==16,"24A446 query ABI");

struct nx_sandbox_check {
    user_addr_t out_result;
    int64_t pid;
    user_addr_t operation;
};

struct nx_sandbox_issue {
    user_addr_t class_name;
    uint64_t type;
    user_addr_t name;
    uint64_t flags;
    user_addr_t token;
    int64_t pid;
    uint64_t extra;
};

struct nx_sandbox_consume {
    user_addr_t token;
    uint64_t length;
    user_addr_t handle;
};

#define NX_SANDBOX_SYSCALL_CHECK             2
#define NX_SANDBOX_SYSCALL_CONTAINER_PATH    4
#define NX_SANDBOX_SYSCALL_EXTENSION_ISSUE   5
#define NX_SANDBOX_SYSCALL_EXTENSION_CONSUME 6
#define NX_SANDBOX_SYSCALL_CONTAINER_EXPECT  0x43
#define NX_SANDBOX_CONTAINER_VARIABLE        "CFFIXED_USER_HOME="
#define NX_SANDBOX_TOKEN_MAX                 0x800

static uint64_t nx_sandbox_ext_serial;

static int nx_sandbox_extension_issue(user_addr_t arg)
{
    struct nx_sandbox_issue a;
    char cls[128];
    size_t len = 0;
    int error = copyin(arg, &a, sizeof(a));
    if (!error) error = copyinstr(a.class_name, cls, sizeof(cls), &len);
    if (error) return error;
    if (a.token == 0) return EFAULT;
    char *name = kalloc_data(MAXPATHLEN, Z_WAITOK | Z_ZERO);
    char *token = kalloc_data(NX_SANDBOX_TOKEN_MAX, Z_WAITOK | Z_ZERO);
    if (name == NULL || token == NULL) {
        if (name) kfree_data(name, MAXPATHLEN);
        if (token) kfree_data(token, NX_SANDBOX_TOKEN_MAX);
        return ENOMEM;
    }
    if (a.name != 0 && copyinstr(a.name, name, MAXPATHLEN, &len) != 0)
        name[0] = '\0';
    const uint64_t serial = __atomic_add_fetch(&nx_sandbox_ext_serial, 1, __ATOMIC_RELAXED);
    uint64_t h = serial * 0x9e3779b97f4a7c15ULL ^ ((uint64_t)strlen(cls) << 48);
    uint64_t w[4];
    for (unsigned i = 0; i < 4; ++i) {
        h ^= h >> 31;
        h *= 0xbf58476d1ce4e5b9ULL;
        w[i] = h ^ (h >> 29);
    }
    int n = snprintf(token, NX_SANDBOX_TOKEN_MAX,
        "%016llx%016llx%016llx%016llx;00;00000000;00000000;00000000;%016llx;%s;01;%08llx;%016llx;%s",
        (unsigned long long)w[0], (unsigned long long)w[1],
        (unsigned long long)w[2], (unsigned long long)w[3],
        (unsigned long long)strlen(cls), cls,
        (unsigned long long)a.type, (unsigned long long)serial, name);
    error = (n <= 0 || n >= NX_SANDBOX_TOKEN_MAX) ? ENAMETOOLONG :
        copyout(token, a.token, (size_t)n + 1);
    kfree_data(name, MAXPATHLEN);
    kfree_data(token, NX_SANDBOX_TOKEN_MAX);
    return error;
}

static int nx_sandbox_extension_consume(user_addr_t arg)
{
    struct nx_sandbox_consume a;
    int error = copyin(arg, &a, sizeof(a));
    if (error) return error;
    if (a.handle == 0) return EFAULT;
    const int64_t handle = (int64_t)__atomic_add_fetch(&nx_sandbox_ext_serial, 1, __ATOMIC_RELAXED);
    return copyout(&handle, a.handle, sizeof(handle));
}

static int nx_container_path(user_addr_t arg)
{
    struct {
        int64_t     pid;
        uint64_t    pidversion;
        user_addr_t buffer;
        user_size_t size;
        uint64_t    check_pidversion;
    } args;
    const size_t prefix_len = sizeof(NX_SANDBOX_CONTAINER_VARIABLE) - 1;
    proc_t p;
    task_t task;
    vm_map_t map;
    vm_map_copy_t copy = NULL;
    vm_offset_t strings = 0;
    vm_size_t strings_size;
    user_addr_t user_stack;
    size_t argslen, len;
    const char *s, *end;
    int error;

    error = copyin(arg, &args, sizeof(args));
    if (error) return error;
    p = proc_find((int)args.pid);
    if (p == PROC_NULL) return ESRCH;
    if (args.check_pidversion && (uint64_t)proc_pidversion(p) != args.pidversion) {
        proc_rele(p);
        return ESRCH;
    }
    user_stack = p->user_stack;
    argslen = p->p_argslen;
    task = proc_task(p);
    if (user_stack == 0 || argslen == 0 || task == TASK_NULL) {
        proc_rele(p);
        return ENOENT;
    }
    task_reference(task);
    proc_rele(p);
    map = get_task_map_reference(task);
    task_deallocate(task);
    if (map == VM_MAP_NULL) return ENOENT;
    strings_size = vm_map_round_page(argslen, vm_map_page_mask(map));
    if (kmem_alloc(kernel_map, &strings, strings_size, KMA_DATA | KMA_ZERO, VM_KERN_MEMORY_BSD) != KERN_SUCCESS) {
        vm_map_deallocate(map);
        return ENOMEM;
    }
    if (vm_map_copyin(map, (vm_map_address_t)(user_stack - strings_size), strings_size, FALSE, &copy) != KERN_SUCCESS)
        copy = NULL;
    vm_map_deallocate(map);
    if (copy == NULL || vm_map_copy_overwrite(kernel_map, strings, copy, strings_size, FALSE) != KERN_SUCCESS) {
        if (copy != NULL) vm_map_copy_discard(copy);
        kmem_free(kernel_map, strings, strings_size);
        return ENOENT;
    }
    bool found = false;
    end = (const char *)(strings + strings_size);
    for (s = end - argslen; s < end; s += len + 1) {
        len = strnlen(s, end - s);
        if (len > prefix_len && s + len < end &&
            strncmp(s, NX_SANDBOX_CONTAINER_VARIABLE, prefix_len) == 0) {
            found = true;
            s += prefix_len;
            len -= prefix_len;
            error = len < args.size ? copyout(s, args.buffer, len + 1) : ENAMETOOLONG;
            break;
        }
    }
    kmem_free(kernel_map, strings, strings_size);
    return found ? error : ENOENT;
}

static int nx_container_call(proc_t p, int call, user_addr_t addr)
{
    static unsigned reports;
    const int pid = proc_getpid(p);
    if (call == NX_SANDBOX_SYSCALL_CHECK) {
        struct nx_sandbox_check args;
        if (copyin(addr, &args, sizeof(args)) == 0 && args.out_result &&
            args.operation == 0 && args.pid > 0 && args.pid <= INT_MAX) {
            uint64_t confined = 0;
            proc_t target = proc_find((int)args.pid);
            if (target != PROC_NULL) {
                if (strnstr(target->p_name, "BlastDoor", sizeof(target->p_name)) != NULL ||
                    strnstr(target->p_comm, "BlastDoo", sizeof(target->p_comm)) != NULL)
                    confined = 1;
                proc_rele(target);
            }
            (void)copyout(&confined, args.out_result, sizeof(confined));
        }
        return 0;
    }
    if (call == NX_SANDBOX_SYSCALL_CONTAINER_PATH)
        return nx_container_path(addr);
    if (call == NX_SANDBOX_SYSCALL_EXTENSION_ISSUE)
        return nx_sandbox_extension_issue(addr);
    if (call == NX_SANDBOX_SYSCALL_EXTENSION_CONSUME)
        return nx_sandbox_extension_consume(addr);
    if (call == NX_SANDBOX_SYSCALL_CONTAINER_EXPECT) {
        struct nx_container_query args;
        if (copyin(addr, &args, sizeof(args)) == 0 && args.expected && args.secondary) {
            const uint64_t absent = 0;
            int error = copyout(&absent, args.expected, sizeof(absent));
            if (!error) (void)copyout(&absent, args.secondary, sizeof(absent));
        }
        return 0;
    }
    // NX789J minisandbox allows every query without a dedicated answer.
    if (__atomic_fetch_add(&reports, 1, __ATOMIC_RELAXED) < 12)
        printf("NX769J Sandbox query allowed pid=%d call=%d\n", pid, call);
    return 0;
}

extern bool nx769j_static_admit(const uint8_t *, uint8_t);
extern bool nx769j_static_system_code(const uint8_t *, uint8_t);
extern int native_verified_block_root_authorized(dev_t);
extern vnode_t nx769j_apfs_device(mount_t);

// Admitted code comes from the four SHA-256-pinned boot trust caches (OS,
// Cryptex, and board GPU addon). Verified read-only APFS, boot bindfs overlays
// (/System/Cryptexes/OS, /System/Library/Extensions), and ramfs addon binaries
// all require CS_SIGNED | CS_PLATFORM_BINARY and PLATFORM validation category
// so dyld library validation, Metal plugin loading, and csops queries succeed.
static int nx_system_signature(struct vnode *vp, struct label *label, cpu_type_t cpu,
    struct cs_blob *blob, unsigned int *flags, unsigned int *signer, int options,
    unsigned int platform, char **desc, size_t *desc_len)
{
    (void)label; (void)cpu; (void)signer; (void)options; (void)platform;
    (void)desc; (void)desc_len;
    if (!vp || !blob || !flags || !(*flags & CS_VALID)) return EAUTH;
    mount_t mp = vnode_mount(vp);
    if (!mp) return 0;
    const char *fstype = vfs_statfs(mp)->f_fstypename;
    bool allowed_fs = false;
    if (vfs_flags(mp) & MNT_RDONLY) {
        vnode_t disk = nx769j_apfs_device(mp);
        if (disk && native_verified_block_root_authorized(vnode_specrdev(disk)))
            allowed_fs = true;
        else if (strcmp(fstype, "bindfs") == 0)
            allowed_fs = true;
    } else if (strcmp(fstype, "ramfs") == 0) {
        allowed_fs = true;
    }
    if (!allowed_fs) return 0;
    if (nx769j_static_admit(csblob_get_cdhash(blob), csblob_get_hashtype(blob))) {
        *flags |= CS_SIGNED | CS_PLATFORM_BINARY;
        (void)csblob_set_validation_category(blob, CS_VALIDATION_CATEGORY_PLATFORM);
    }
    return 0;
}

// NX789J's successful userland path grants the common scheduler/process
// privileges unconditionally and admits the rest only when the signed system
// client carries the matching entitlement. lsd, terminusd and the LaunchServices
// VFS helpers use this table before SpringBoard is spawned; returning EPERM for
// every non-core privilege makes those clients abort even though their files
// and Cryptex view are present.
extern kern_return_t miniamfi_entitlement_boolean(struct proc *proc, const char *name);

static const struct {
    int priv;
    const char *entitlement;
} nx_container_privileges[] = {
    { PRIV_PROC_UUID_POLICY, "com.apple.private.kernel.uuid-policy" },
    { PRIV_GLOBAL_PROC_INFO, "com.apple.private.kernel.global-proc-info" },
    { PRIV_SYSTEM_OVERRIDE, "com.apple.private.kernel.system-override" },
    { PRIV_HW_DEBUG_DATA, "com.apple.private.kernel.hw-debug-data" },
    { PRIV_SELECTIVE_FORCED_IDLE, "com.apple.private.kernel.selective-forced-idle" },
    { PRIV_DARKBOOT, "com.apple.private.kernel.darkboot" },
    { PRIV_AUDIO_LATENCY, "com.apple.private.kernel.audio_latency" },
    { PRIV_KTRACE_BACKGROUND, "com.apple.private.kernel.ktrace-background" },
    { PRIV_SETPRIORITY_DARWIN_ROLE, "com.apple.private.kernel.setpriority-darwin-role" },
    { PRIV_PACKAGE_EXTENSIONS, "com.apple.private.kernel.set-package-extensions" },
    { PRIV_TRIM_ACTIVE_FILE, "com.apple.private.apfs.trim-active-file" },
    { PRIV_PROC_CPUMON_OVERRIDE, "com.apple.private.kernel.override-cpumon" },
    { PRIV_VM_PRESSURE, "vm-pressure-level" },
    { PRIV_VM_JETSAM, "com.apple.private.kernel.jetsam" },
    { PRIV_NET_PRIVILEGED_TRAFFIC_CLASS, "com.apple.private.network.privileged-traffic-class" },
    { PRIV_NET_PRIVILEGED_SOCKET_DELEGATE, "com.apple.private.network.socket-delegate" },
    { PRIV_NET_INTERFACE_CONTROL, "com.apple.private.network.interface-control" },
    { PRIV_NET_PRIVILEGED_NETWORK_STATISTICS, "com.apple.private.network.statistics" },
    { PRIV_NET_PRIVILEGED_NECP_POLICIES, "com.apple.private.necp.policies" },
    { PRIV_NET_RESTRICTED_AWDL, "com.apple.private.network.awdl.restricted" },
    { PRIV_NET_QOSMARKING_POLICY_OVERRIDE, "com.apple.private.network.qos-marking-policy-override" },
    { PRIV_NET_RESTRICTED_MULTIPATH_EXTENDED, "com.apple.developer.networking.multipath_extended" },
    { PRIV_NET_RESTRICTED_ROUTE_NC_READ, "com.apple.developer.networking.route_nc_read" },
    { PRIV_NET_VALIDATED_RESOLVER, "com.apple.private.validated-resolver" },
    { PRIV_NET_CUSTOM_PROTOCOL, "com.apple.developer.networking.custom-protocol" },
    { PRIV_NET_PRIVILEGED_NECP_DROP_ALL_BYPASS, "com.apple.private.necp.drop_all_bypass" },
    { PRIV_NET_PRIVILEGED_IPSEC_WAKE_PACKET, "com.apple.private.network.ipsec-wake-packet" },
    { PRIV_NETINET_RESERVEDPORT, "com.apple.private.network.reserved-port" },
    { PRIV_NETINET_TCP_KA_OFFLOAD, "com.apple.developer.networking.tcp_ka_offload" },
    { PRIV_SKYWALK_REGISTER_USER_PIPE, "com.apple.private.skywalk.register-user-pipe" },
    { PRIV_SKYWALK_REGISTER_KERNEL_PIPE, "com.apple.private.skywalk.register-kernel-pipe" },
    { PRIV_SKYWALK_REGISTER_NET_IF, "com.apple.private.skywalk.register-net-if" },
    { PRIV_SKYWALK_REGISTER_FLOW_SWITCH, "com.apple.private.skywalk.register-flow-switch" },
    { PRIV_SKYWALK_OBSERVE_ALL, "com.apple.private.skywalk.observe-all" },
    { PRIV_SKYWALK_OBSERVE_STATS, "com.apple.private.skywalk.observe-stats" },
    { PRIV_VFS_OPEN_BY_ID, "com.apple.private.vfs.open-by-id" },
    { PRIV_VFS_MOVE_DATA_EXTENTS, "com.apple.private.vfs.move-data-extents" },
    { PRIV_VFS_SNAPSHOT, "com.apple.private.vfs.snapshot" },
    { PRIV_VFS_DATALESS_RESOLVER, "com.apple.private.vfs.dataless-resolver" },
    { PRIV_VFS_SETSIZE, "com.apple.private.vfs.setsize" },
};

static int nx_container_priv_grant(kauth_cred_t cred, int priv)
{
    proc_t proc = current_proc();
    if (priv == PRIV_WORK_INTERVAL || priv == PRIV_GLOBAL_PROC_INFO ||
        priv == PRIV_PROC_CPUMON_OVERRIDE)
        return 0;
    // mac_policy_register and early IOKit startup can ask for a privilege
    // before a user process/credential exists. Never walk the entitlement
    // reader for kernproc or a null credential in that phase.
    if (proc == PROC_NULL || proc == kernproc || proc->p_pid <= 0 || cred == NULL)
        return EPERM;
    kauth_cred_t current = kauth_cred_get();
    if (current == NULL || cred != current)
        return EPERM;
    for (unsigned i = 0; i < sizeof(nx_container_privileges) / sizeof(nx_container_privileges[0]); i++) {
        if (nx_container_privileges[i].priv == priv &&
            miniamfi_entitlement_boolean(proc, nx_container_privileges[i].entitlement) == KERN_SUCCESS)
            return 0;
    }
    static int refused_privs[16];
    static unsigned refused_count;
    unsigned seen = __atomic_load_n(&refused_count, __ATOMIC_ACQUIRE);
    bool logged = false;
    for (unsigned i = 0; i < seen && i < 16; ++i) {
        if (refused_privs[i] == priv) { logged = true; break; }
    }
    if (!logged && seen < 16) {
        unsigned slot = __atomic_fetch_add(&refused_count, 1, __ATOMIC_RELAXED);
        if (slot < 16) {
            refused_privs[slot] = priv;
            printf("NX769J Sandbox priv refused pid=%d comm=%.16s priv=%d\n",
                proc_getpid(proc), proc->p_comm, priv);
        }
    }
    return EPERM;
}

static const struct mac_policy_ops nx_container_ops = {
    .mpo_policy_syscall = nx_container_call,
    .mpo_vnode_check_signature = nx_system_signature,
    .mpo_priv_grant = nx_container_priv_grant,
};
SECURITY_READ_ONLY_LATE(static struct mac_policy_conf) nx_container_conf = {
    .mpc_name = "Sandbox",
    .mpc_fullname = "NX769J system tool container query",
    .mpc_ops = &nx_container_ops,
};
SECURITY_READ_ONLY_LATE(static mac_policy_handle_t) nx_container_handle;

void nx769j_container_register(void);
void nx769j_container_register(void)
{
    int error = mac_policy_register(&nx_container_conf,&nx_container_handle,NULL);
    if (error) panic("NX769J init container registration failed %d", error);
}
