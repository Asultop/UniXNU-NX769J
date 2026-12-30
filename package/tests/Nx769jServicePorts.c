// SPDX-License-Identifier: BSD-2-Clause-Patent
// Exercise the resident callbacks with XNU's retain and transfer semantics.
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef unsigned os_refcnt_t;
typedef int kern_return_t, mach_msg_id_t, boolean_t;
typedef uint64_t mach_msg_filter_id;
typedef const char *mach_service_port_info_t;
struct task { int pid; };
enum { FALSE, TRUE };
enum { KERN_SUCCESS, KERN_INVALID_CAPABILITY, KERN_INVALID_ARGUMENT, KERN_RESOURCE_SHORTAGE };
enum { MACH_MSG_FILTER_CALLBACKS_VERSION_1 = 1, MACH_MSG_FILTER_POLICY_ALLOW = 0 };
#define os_ref_init(p, g) (*(p) = 1)
#define os_ref_retain(p) (++*(p))
#define os_ref_release(p) (--*(p))
#define kalloc_type(t, f) (live++, calloc(1, sizeof(t)))
#define kfree_type(t, p) (live--, free(p))
#define panic(...) abort()
static int live;
static const struct mach_msg_filter_callbacks {
    unsigned version;
    boolean_t (*fetch_filter_policy)(struct task *, void *, mach_msg_id_t, mach_msg_filter_id *);
    int (*alloc_service_port_sblabel)(mach_service_port_info_t, void **);
    void (*dealloc_service_port_sblabel)(void *);
    void *(*derive_sblabel_from_service_port)(void *, boolean_t *);
    int (*get_connection_port_filter_policy)(void *, void *, uint64_t *);
    void (*retain_sblabel)(void *);
} *ops;

static int mach_msg_filter_register_callback(const struct mach_msg_filter_callbacks *cb)
{
    ops = cb;
    return 0;
}

#include <Nx769jServicePorts.c>

static int check_peer(void *service, void *connection)
{
    uint64_t policy = 42;
    ops->retain_sblabel(service);
    if (connection) ops->retain_sblabel(connection);
    int result = ops->get_connection_port_filter_policy(service, connection, &policy);
    assert(policy == (result ? 42 : MACH_MSG_FILTER_POLICY_ALLOW));
    return result;
}

int main(void)
{
    nx769j_service_ports_register();
    assert(ops && ops->version == 1);
    void *a, *b;
    assert(!ops->alloc_service_port_sblabel("service", &a));
    assert(!ops->alloc_service_port_sblabel("service", &b));
    boolean_t filter = TRUE;
    ops->retain_sblabel(a);
    void *channel = ops->derive_sblabel_from_service_port(a, &filter);
    assert(channel && !filter);
    assert(check_peer(a, channel) == KERN_SUCCESS);
    assert(check_peer(b, channel) == KERN_INVALID_CAPABILITY);
    assert(check_peer(a, NULL) == KERN_INVALID_CAPABILITY);
    struct task sender = { 1 };
    mach_msg_filter_id fid = 42;
    ops->retain_sblabel(a);
    assert(ops->fetch_filter_policy(&sender, a, 1, &fid));
    assert(fid == MACH_MSG_FILTER_POLICY_ALLOW);
    ops->dealloc_service_port_sblabel(a);
    assert(live == 2);
    assert(check_peer(b, channel) == KERN_INVALID_CAPABILITY);
    ops->dealloc_service_port_sblabel(channel);
    ops->dealloc_service_port_sblabel(b);
    assert(!live);
}
