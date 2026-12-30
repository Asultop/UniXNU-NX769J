"""Exercise the 24A446 ticket wait loop with a release on its final clock read."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CC = os.getenv('CC', 'cc')
XNU = os.getenv('NX769J_XNU_WORK', '')


def body(source, signature):
    first = source.index('\n' + signature + '(') + 1
    start = source.rindex('\n', 0, first - 1) + 1
    return source[start:source.index('\n}', first)+2] + '\n'


PREFIX = r'''
#include <assert.h>
#include <setjmp.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define __unused __attribute__((unused))
#define __result_use_check
#define __improbable(x) (x)
#define __probable(x) (x)
#define __header_always_inline static inline
#define LCK_GRP_ARG(x)
#define CONFIG_PV_TICKET 0
#define CONFIG_DTRACE 0
#define LOCK_STATS 0
#define SCHED_HYGIENE_DEBUG 0
#undef __x86_64__
#define __x86_64__ 0
#define MAX_CPUS 8
#define HW_LCK_TICKET_LOCK_PVWAITFLAG 0
#define LCK_TYPE_TICKET 0x44
#define TICKET_LOCK_SNOOP_LOOPS 3
#define os_atomic_load(p,ord) __atomic_load_n(p,__ATOMIC_##ord)
#define __ATOMIC_acquire __ATOMIC_ACQUIRE
#define __ATOMIC_relaxed __ATOMIC_RELAXED
#define os_atomic_store(p,v,ord) __atomic_store_n(p,v,__ATOMIC_##ord)
#define os_atomic_thread_fence(ord) do{ __atomic_thread_fence(__ATOMIC_##ord); fences++; }while(0)
#define assert3u(x,op,y) assert((x) op (y))
#define PERCPU_GET(x) (&info)
typedef int hw_lock_status_t;
enum { HW_LOCK_CONTENDED, HW_LOCK_ACQUIRED, HW_LOCK_INVALID };
typedef enum {HW_LOCK_TIMEOUT_RETURN,HW_LOCK_TIMEOUT_CONTINUE} hw_spin_timeout_status_t;
typedef struct { uint64_t hwst_timeout; } hw_spin_timeout_t;
typedef struct { uint64_t hwss_start, hwss_deadline, hwss_now; } hw_spin_state_t;
typedef struct { uint32_t ctid; } *thread_t;
static struct { unsigned extra; } info;
static uint64_t TICKET_LOCK_PANIC_TIMEOUT=12000;
struct hw_spin_policy {
    const char *hwsp_name;
    uint64_t *hwsp_timeout;
    uint16_t hwsp_timeout_shift,hwsp_lock_offset;
    hw_spin_timeout_status_t (*hwsp_op_timeout)(void *,hw_spin_timeout_t,hw_spin_state_t);
};
typedef const struct hw_spin_policy *hw_spin_policy_t;
'''

HARNESS = r'''
static struct {lck_ticket_t sched_lock;} sets[2];
#define pset_for_id(i) (&sets[i])
static uint64_t nx_pset_deadline_handoffs;
static lck_ticket_t *lock;
static int samples, reads, fences, updated, invalid, panic_count, in_ppl;
static uint32_t orig;
static uint8_t latest, next;
static unsigned owner,release_at;
static jmp_buf panic_env;
static void lck_spinlock_timeout_set_orig_ctid(uint32_t tid){orig=tid;}
static void __lck_ticket_owned_panic(lck_ticket_t *t){(void)t;assert(0);}
static void hw_lck_ticket_unlock_internal(hw_lck_ticket_t *l){assert(l==&lock->tu);invalid++;}
static void handle_pending_TLB_flushes(void) __attribute__((unused));
static void handle_pending_TLB_flushes(void){}
static bool hw_spin_in_ppl(hw_spin_timeout_t t){(void)t;return in_ppl;}
static hw_spin_timeout_t hw_spin_compute_timeout(hw_spin_policy_t policy){
    assert(policy->hwsp_timeout==&TICKET_LOCK_PANIC_TIMEOUT);
    return (hw_spin_timeout_t){*policy->hwsp_timeout};
}
static uint64_t lock_get_timebase(void) {
    assert(++reads<=2);
    if(reads==2 && release_at==2) {
        lock->lck_ticket_owner=owner;
        lock->tu.cticket=latest;
        lock->tu.nticket=next;
        updated++;
    }
    return reads==1 ? 2155015812ULL : 2155028605ULL;
}
static hw_spin_timeout_status_t lck_ticket_timeout_panic(void *p,hw_spin_timeout_t t,hw_spin_state_t st){
    assert(p==lock && t.hwst_timeout==12000 && st.hwss_start==2155015812ULL);
    assert(st.hwss_deadline==2155027812ULL && st.hwss_now==2155028605ULL);
    panic_count++;
    longjmp(panic_env,1);
}
static hw_spin_timeout_status_t timed_return(void *p,hw_spin_timeout_t t,hw_spin_state_t st){
    assert(p==lock && t.hwst_timeout==12000 && st.hwss_start==2155015812ULL);
    return HW_LOCK_TIMEOUT_RETURN;
}
static const struct hw_spin_policy caller_policy={
   .hwsp_timeout=&TICKET_LOCK_PANIC_TIMEOUT, .hwsp_lock_offset=offsetof(lck_ticket_t,tu),
   .hwsp_op_timeout=timed_return};
#define hw_spin_wait_until_n(n,addr,val,cond) ({ \
    bool got=false; \
    for(int i=0;i<n;i++){ \
        ++samples; \
        if(release_at==1 && samples==4){lock->lck_ticket_owner=0;lock->tu.cticket=latest;updated++;} \
        (val)=*(addr);if(cond){got=true;break;} \
    } got;})
'''

CASES = r'''
static void setup(unsigned idx, unsigned mt) {
    lock=&sets[idx].sched_lock;
    *lock=(lck_ticket_t){.lck_ticket_type=LCK_TYPE_TICKET,.lck_ticket_owner=51,
        .tu={.lck_type=LCK_TYPE_TICKET,.lck_valid=1,.cticket=(uint8_t)(mt-1),.nticket=(uint8_t)(mt+3)}};
    samples=reads=fences=updated=invalid=panic_count=in_ppl=0;
    orig=info.extra=0;
    latest=mt;next=mt+3;owner=0;release_at=2;
    nx_pset_deadline_handoffs=0;
}
static void call(unsigned mt, int should_panic){
    struct {uint32_t ctid;} thread={73};
    if(!setjmp(panic_env)){
        lck_ticket_contended(lock,mt,(thread_t)(void *)&thread);
        assert(!should_panic && !panic_count && lock->lck_ticket_owner==73 && !orig && fences==1);
    }else{
        assert(should_panic && panic_count==1 && !fences && !nx_pset_deadline_handoffs);
        assert(lock->lck_ticket_owner!=73);
    }
    assert(!invalid);
}
int main(void) {
    // R345 released between the last failed batch and the timeout action.
    setup(0,0x76);call(0x76,!NX769J_PSET_TRACE);
    assert(info.extra==0x76 && updated==1 && reads==2 && samples==6);
    assert(nx_pset_deadline_handoffs==NX769J_PSET_TRACE);
    // R336 still had a live owner and the preceding ticket.
    setup(0,0x4e);release_at=0;call(0x4e,1);
    setup(0,7);owner=51;call(7,1);
    setup(0,7);latest=6;call(7,1);
    setup(0,7);latest=8;call(7,1);
    setup(0,7);next=7;call(7,1);
    setup(0,7);next=16;call(7,1);
    setup(0,7);lock->tu.lck_valid=0;call(7,1);
    setup(0,7);lock->tu.lck_type=0;call(7,1);
    setup(0,7);lock->lck_ticket_type=0;call(7,1);
    setup(0,7);lock->tu.lck_is_pv=1;call(7,1);
    setup(0,7);in_ppl=1;call(7,1);
    setup(1,7);call(7,1);
    setup(0,7);release_at=1;call(7,0);
    assert(!nx_pset_deadline_handoffs && samples==4 && reads==1);
    setup(0,7);lock->tu.cticket=7;lock->lck_ticket_owner=0;call(7,0);
    assert(samples==1 && !reads && !nx_pset_deadline_handoffs);
    setup(0,7);
    struct hw_lck_ticket_reserve_arg arg={.mt=7};
    assert(hw_lck_ticket_contended(&lock->tu,arg,&caller_policy)==HW_LOCK_CONTENDED);
    assert(samples==6 && reads==2 && !fences);
    setup(0,7);lock->tu.lck_valid=0;release_at=1;arg.validate=true;
    assert(hw_lck_ticket_contended(&lock->tu,arg,&caller_policy)==HW_LOCK_INVALID && invalid==1);
    for(unsigned mt=0;mt<=255;mt++){
        for (unsigned depth=1;depth<=MAX_CPUS;depth++) {
            setup(0,mt); next=mt+depth;call(mt,!NX769J_PSET_TRACE);
            assert(lock->tu.cticket==mt && lock->tu.nticket==next && reads==2);
        }
    }
    printf("PASS trace=%u FIFO tickets=2048 release, stuck, invalid, ordinary policy\n",NX769J_PSET_TRACE);
}
'''


@unittest.skipUnless(XNU and shutil.which(CC), 'set NX769J_XNU_WORK to the R347 release tree')
class Handoff(unittest.TestCase):
    def test_terminal_check(self):
        src = Path(XNU) / 'osfmk/kern'
        ticket = (src / 'lock_ticket.c').read_text()
        locks = (src / 'locks.c').read_text()
        header = (src / 'ticket_lock.h').read_text()
        self.assertIn('#include "Nx769jPsetHandoff.inc"', ticket)
        types = header[header.index('typedef union hw_lck_ticket_s'):header.index('} lck_ticket_t;')+len('} lck_ticket_t;')]
        policy = ticket[ticket.index('static const struct hw_spin_policy lck_ticket_spin_policy ='):]
        policy = policy[:policy.index('};')+2]
        loop = ticket[ticket.index('struct hw_lck_ticket_reserve_arg {'):
                      ticket.index('static inline uint32_t\nhw_lck_ticket_reserve_orig')]
        code = '\n'.join((PREFIX, types, HARNESS, policy, body(ticket, 'equal_tickets'),
                          body(ticket, 'tlock_mark_owned'), body(locks, 'hw_spin_should_keep_spinning'),
                          loop, CASES))
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / 'replay'
            for trace in (0, 1):
                with self.subTest(trace=trace):
                    subprocess.run([CC, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-O2', '-UNDEBUG',
                                    *shlex.split(os.getenv('CFLAGS', '')), '-I', ROOT/'package/cpu',
                                    f'-DNX769J_PSET_TRACE={trace}', '-x', 'c', '-', '-o', exe],
                                   text=True, input=code, check=True)
                    subprocess.run([exe], timeout=10, check=True)


if __name__ == '__main__':
    unittest.main()
