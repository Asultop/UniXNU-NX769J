// SPDX-License-Identifier: BSD-2-Clause-Patent
// Resident XPC listeners verify the service that issued a connection.
// Use one reference-counted identity per service, even for identical names.
#include <sys/param.h>
#include <sys/systm.h>
#include <kern/kalloc.h>
#include <kern/task.h>
#include <kern/mach_filter.h>
#include <os/refcnt.h>

struct nx_service_identity {
    os_refcnt_t refs;
};

static kern_return_t
nx_service_new(mach_service_port_info_t info, void **out)
{
    if (!info || !out) return KERN_INVALID_ARGUMENT;
    struct nx_service_identity *identity =
        kalloc_type(struct nx_service_identity, Z_WAITOK | Z_ZERO);
    if (!identity) return KERN_RESOURCE_SHORTAGE;
    os_ref_init(&identity->refs, NULL);
    *out = identity;
    return KERN_SUCCESS;
}

static void
nx_service_retain(void *label)
{
    struct nx_service_identity *identity = label;
    os_ref_retain(&identity->refs);
}

static void
nx_service_release(void *label)
{
    struct nx_service_identity *identity = label;
    if (identity && os_ref_release(&identity->refs) == 0)
        kfree_type(struct nx_service_identity, identity);
}

static void *
nx_service_derive(void *service, boolean_t *filter)
{
    // ipc_service_port_derive_sblabel transfers a retained reference.
    *filter = FALSE;
    return service;
}

static kern_return_t
nx_service_check(void *service, void *connection, uint64_t *policy)
{
    bool match = service && service == connection;
    // XNU transfers two references even when both point to the same label.
    nx_service_release(connection);
    nx_service_release(service);
    if (!match) return KERN_INVALID_CAPABILITY;
    *policy = MACH_MSG_FILTER_POLICY_ALLOW;
    return KERN_SUCCESS;
}

static boolean_t
nx_service_message(struct task *sender, void *label, mach_msg_id_t msg,
    mach_msg_filter_id *policy)
{
    // The resident board has no per-message rule table. Keep XNU's default
    // for a labelled port. The receive-side identity check is independent.
    (void)msg;
    nx_service_release(label);
    if (!sender || !label) return FALSE;
    *policy = MACH_MSG_FILTER_POLICY_ALLOW;
    return TRUE;
}

void nx769j_service_ports_register(void);
void
nx769j_service_ports_register(void)
{
    static const struct mach_msg_filter_callbacks callbacks = {
        .version = MACH_MSG_FILTER_CALLBACKS_VERSION_1,
        .fetch_filter_policy = nx_service_message,
        .alloc_service_port_sblabel = nx_service_new,
        .dealloc_service_port_sblabel = nx_service_release,
        .derive_sblabel_from_service_port = nx_service_derive,
        .get_connection_port_filter_policy = nx_service_check,
        .retain_sblabel = nx_service_retain,
    };
    int error = mach_msg_filter_register_callback(&callbacks);
    if (error) panic("NX769J service port registration failed %d", error);
    printf("NX769J service port identities ready\n");
}
