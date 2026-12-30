"""Exercise the fixed-size CPU records with synthetic thread and lock identities."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'patches/xnu-12377/nx769j-resident-pset-observer.patch'
MODEL = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
typedef struct { uint32_t lck_ticket_owner; } lck_ticket_t;
typedef struct { int owner_cpu; uintptr_t owner_thread_cur, owner_thread_orig; } info;
typedef info *lck_spinlock_to_info_t;
static struct { lck_ticket_t sched_lock; } sets[2];
static struct { unsigned ctid; } thread;
static int cpu;
static uint64_t now;
#define current_thread() (&thread)
static int cpu_number(void) { return cpu; }
#define pset_for_id(i) (&sets[i])
static uint64_t lock_get_timebase(void) { return now; }
#define os_atomic_load(ptr,ord) __atomic_load_n(ptr,__ATOMIC_RELAXED)
static void lck_ticket_lock(void) {}
unsigned nx769j_wfi_seen_mask(void) { return 0x7f; }
#include "Nx769jPset.inc"
int main(void) {
    const uintptr_t base=(uintptr_t)&lck_ticket_lock;
    lck_ticket_t *a=&sets[0].sched_lock,*b=&sets[1].sched_lock;
    info owner={1,(uintptr_t)&thread,(uintptr_t)&thread};
    a->lck_ticket_owner=b->lck_ticket_owner=thread.ctid=54;
    now=500;
    cpu=1;
    nx_pset_enter(b,base+24);
    assert(!nx_pset_timeout(b,&owner,now+1));
    assert(!nx_pset_timeout(a,&owner,now+1));
    nx_pset_enter(a,base+24);
    assert(!nx_pset_timeout(a,&owner,now));
    assert(!nx_pset_timeout(a,&owner,now-1));
    assert(!nx_pset_timeout(a,&owner,now+(1ull<<32)));
    assert(nx_pset_timeout(a,&owner,now+12003)==((12003ull<<32)|20));
    owner.owner_cpu=2;
    assert(!nx_pset_timeout(a,&owner,now+1));
    owner.owner_cpu=-1;
    assert(!nx_pset_timeout(a,&owner,now+1));
    owner.owner_cpu=1;owner.owner_thread_cur++;
    assert(!nx_pset_timeout(a,&owner,now+1));
    owner.owner_thread_cur--;a->lck_ticket_owner++;
    assert(!nx_pset_timeout(a,&owner,now+1));a->lck_ticket_owner--;
    now+=123; nx_pset_leave(a);
    assert(!nx_pset_timeout(a,&owner,now+1));
    nx_pset_enter(a,base+12); now++; nx_pset_leave(a);
    nx769j_pset_report();
    cpu=8; nx_pset_enter(a,base+32); now+=1500; nx_pset_leave(a);
    cpu=7; nx_pset_enter(a,base-12); now+=900; nx_pset_leave(a);
    nx769j_pset_report();
}
'''


class Pset(unittest.TestCase):
    def test_no_policy_or_lock_changes(self):
        patch = PATCH.read_text()
        self.assertEqual(patch.count('+	NX_PSET_ACQUIRED(tlock);'), 2)
        self.assertEqual(patch.count('+	if (held) NX_PSET_ACQUIRED(tlock);'), 2)
        self.assertEqual(patch.count('+	NX_PSET_RELEASE(tlock);'), 2)
        edited = '\n'.join(v for v in patch.splitlines() if v.startswith(('+','-')))
        for item in ('TICKET_LOCK_PANIC_TIMEOUT','hwsp_timeout','lck_ticket_owner, 0',
                     'snoop','delay(', 'ml_set_interrupts_enabled'):
            self.assertNotIn(item,edited)
        fast = (ROOT/'package/cpu/Nx769jPset.inc').read_text().split('void nx769j_pset_report')[0]
        for item in ('printf(', 'delay(', 'lck_mtx', 'kalloc', 'current_proc('):
            self.assertNotIn(item,fast)

    @unittest.skipUnless(shutil.which('cc'), 'C compiler required')
    def test_hold_snapshots(self):
        with tempfile.TemporaryDirectory() as folder:
            for enabled in (0,1):
                exe = Path(folder)/str(enabled)
                subprocess.run(['cc','-std=gnu11','-Wall','-Werror','-O2',*shlex.split(os.getenv('CFLAGS','')),
                                f'-DNX769J_RETAIN_WFI={enabled}','-I', ROOT/'package/cpu',
                                '-x','c','-','-o',exe],input=MODEL,text=True,check=True)
                result = subprocess.check_output([exe], text=True).splitlines()
                mask = '7f' if enabled else '0'
                self.assertEqual(result,[f'NX769J PSET cpu=1 ticks=123 site=14 wfi={mask}',
                                         f'NX769J PSET cpu=7 ticks=900 site=fffffff0 wfi={mask}'])


if __name__ == '__main__':
    unittest.main()
