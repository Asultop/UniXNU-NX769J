"""Run the resident clutch maintenance helper against moving, finite run queues."""
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest


PATCH = Path(__file__).resolve().parents[1] / 'patches/xnu-12377/nx769j-resident-clutch-scan.patch'
CC = os.getenv('CC') or shutil.which('gcc') or shutil.which('clang')


def guarded_helper():
    """Compile the implementation between the two markers in the XNU diff."""
    text = PATCH.read_text(encoding='utf-8')
    start, end = '/* NX769J scan begin */', '/* NX769J scan end */'
    if text.count(start) != 1 or text.count(end) != 1:
        raise ValueError('missing or duplicate resident scan marker')
    body = text.split(start, 1)[1].split(end, 1)[0]
    return '\n'.join(s[1:] for s in body.splitlines() if s.startswith('+')) + '\n'


MODEL = r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#define NX769J_RESIDENT_IO 1
#define SCHED_PSET_TLOCK 1
#define NX_CLUTCH_TIMING 0

typedef int boolean_t;
typedef unsigned spl_t;
typedef unsigned sched_bucket_t;
enum { FALSE, TRUE };
enum { TH_BUCKET_FIXPRI, TH_BUCKET_SHARE_FG, TH_BUCKET_SHARE_IN,
       TH_BUCKET_SHARE_DF, TH_BUCKET_SHARE_UT, TH_BUCKET_SHARE_BG, TH_BUCKET_SCHED_MAX };
typedef struct sched_update_scan_context {
    uint64_t earliest_normal_make_runnable_time, earliest_bg_make_runnable_time;
    uint64_t sched_tick_last_abstime;
} *sched_update_scan_context_t;
typedef struct queue_entry {
    struct queue_entry *next, *prev;
} queue_head_t, queue_chain_t, *queue_t;
typedef struct run_queue {
    unsigned bucket, count, visited, retired;
} *run_queue_t;
typedef struct sched_clutch_bucket {
    unsigned scb_bucket, scb_thr_count, generation, index;
    struct run_queue *scb_group;
    queue_chain_t scb_listlink;
    queue_head_t scb_thread_timeshare_queue;
} *sched_clutch_bucket_t;
typedef struct sched_clutch_root {
    unsigned scr_thr_count;
    struct { struct run_queue scrb_bound_thread_runq; } scr_bound_buckets[TH_BUCKET_SCHED_MAX];
    queue_head_t scr_clutch_buckets;
} *sched_clutch_root_t;
typedef unsigned lck_ticket_t;
typedef unsigned lck_grp_t;
typedef struct processor_set {
    lck_ticket_t sched_lock;
    struct sched_clutch_root pset_clutch_root;
} *processor_set_t;
static lck_grp_t pset_lck_grp;
static struct processor_set set;
static struct sched_update_scan_context context;
static const unsigned order[] = {5, 1, 3, 2, 1, 4, 3};
enum { GROUPS = sizeof(order)/sizeof(order[0]), MAX_WINDOWS = 128, MAX_PENDING = 128 };
static struct run_queue groups[GROUPS], *pending[MAX_PENDING];
static struct sched_clutch_bucket nodes[MAX_WINDOWS][GROUPS];
static unsigned masked, held, attempts, collisions, misses, windows, releases, restores;
static unsigned retries, drains, candidates, capacity, priority, current_group, need_drain;
static unsigned initial_mask, pauses, consecutive, blocking, bound_retries, churn;
static unsigned next_bucket;

// Rebuild the list at a new address on every unlock. Each retired node
// becomes invalid even if the same logical group is still runnable.
static void republish(unsigned generation) {
    queue_t head = &set.pset_clutch_root.scr_clutch_buckets;
    head->next = head->prev = head;
    assert(generation < MAX_WINDOWS);
    for (unsigned j=0; j<GROUPS; ++j) {
        unsigned i = (j+generation)%GROUPS;
        if (!groups[i].count) continue;
        struct sched_clutch_bucket *b = &nodes[generation][i];
        b->generation = generation;
        b->index = i;
        b->scb_bucket = groups[i].bucket;
        b->scb_thr_count = groups[i].count;
        b->scb_group = &groups[i];
        b->scb_listlink.prev = head->prev;
        b->scb_listlink.next = head;
        head->prev->next = &b->scb_listlink;
        head->prev = &b->scb_listlink;
    }
}
static sched_clutch_bucket_t bucket_at(queue_t link) {
    assert(masked && held && !need_drain && link);
    sched_clutch_bucket_t b=(void *)((char *)link - offsetof(struct sched_clutch_bucket,scb_listlink));
    assert(b->generation==releases && b->index<GROUPS && b==&nodes[releases][b->index]);
    return b;
}
#define qe_foreach_element(b,head,field) \
    for (queue_t it=(head)->next; it!=(head) && ((b)=bucket_at(it)); it=it->next)
static unsigned sched_clutch_root_count(sched_clutch_root_t root) {
    assert(masked && held && root==&set.pset_clutch_root);
    return set.pset_clutch_root.scr_thr_count;
}
static spl_t splsched(void) {
    assert(masked==initial_mask && !held && !need_drain && ++windows < 512);
    masked=1; priority=0; current_group=GROUPS;
    return !initial_mask;
}
static void splx(spl_t old) {
    assert(old==!initial_mask && masked && !held);
    masked=initial_mask; ++restores;
}
static bool lck_ticket_lock_try(lck_ticket_t *lock,lck_grp_t *group) {
    assert(masked && !initial_mask && !held && lock==&set.sched_lock && group==&pset_lck_grp);
    assert(consecutive<32);
    ++attempts;
    if (collisions) { --collisions; ++misses; ++consecutive; return false; }
    consecutive=0;
    held=1;
    return true;
}
static void delay(unsigned us) {
    assert(!initial_mask && !masked && !held && us==1 && pauses<misses);
    ++pauses;
}
static void pset_lock(processor_set_t p) {
    assert(masked && !held && p==&set && (initial_mask || consecutive==32));
    consecutive=0; ++blocking; held=1;
}
static void pset_unlock(processor_set_t p) {
    assert(masked && held && p==&set && current_group==GROUPS);
    memset(nodes[releases],0xff,sizeof(nodes[releases]));
    if (churn && !releases) {
        // The first pass is complete. Remove an unvisited background
        // group and add a utility group before the next lock acquisition.
        assert(priority==TH_BUCKET_SHARE_FG && groups[0].count==1 && !groups[5].count);
        groups[0].count=0; groups[5].count=2;
        ++p->pset_clutch_root.scr_thr_count;
    }
    republish(++releases);
    held=0;
}
static void check_priority(unsigned bucket) {
    assert(masked && held && !need_drain && bucket>=TH_BUCKET_SHARE_FG && bucket<TH_BUCKET_SCHED_MAX);
    if (!priority) priority=bucket;
    assert(priority==bucket);
}
// Only the second pass may update a candidate. A full array must restart
// the current unit of work after dropping the pset lock and restoring IRQs.
static boolean_t collect(run_queue_t queue,sched_update_scan_context_t scan) {
    assert(scan==&context);
    check_priority(queue->bucket);
    ++queue->visited;
    for (unsigned i=queue->retired;i<queue->count;++i) {
        if (candidates==capacity) {
            ++retries; need_drain=1; return TRUE;
        }
        pending[candidates++]=queue;
        uint64_t *earliest = queue->bucket==TH_BUCKET_SHARE_BG ?
            &scan->earliest_bg_make_runnable_time : &scan->earliest_normal_make_runnable_time;
        if (*earliest>queue->bucket) *earliest=queue->bucket;
    }
    return FALSE;
}
static boolean_t runq_scan(run_queue_t queue,sched_update_scan_context_t scan) {
    assert(queue->bucket==next_bucket && !priority);
    assert(queue==&set.pset_clutch_root.scr_bound_buckets[queue->bucket].scrb_bound_thread_runq);
    boolean_t restart=collect(queue,scan);
    if (restart) ++bound_retries;
    return restart;
}
static void sched_clutch_bucket_group_timeshare_update(run_queue_t group,
    sched_clutch_bucket_t b,uint64_t now) {
    assert(b->generation==releases && b->index<GROUPS && group==&groups[b->index]);
    assert(now==context.sched_tick_last_abstime && current_group==GROUPS);
    check_priority(b->scb_bucket);
    current_group=b->index;
}
static boolean_t sched_clutch_timeshare_scan(queue_t queue,uint16_t count,sched_update_scan_context_t scan) {
    assert(current_group<GROUPS);
    sched_clutch_bucket_t b=&nodes[releases][current_group];
    assert(queue==&b->scb_thread_timeshare_queue && count==groups[current_group].count);
    current_group=GROUPS;
    return collect(b->scb_group,scan);
}
static void thread_update_process_threads(void) {
    assert(!held && masked==initial_mask);
    assert(priority==next_bucket);
    if (!need_drain) ++next_bucket;
    ++drains;
    for (unsigned i=0;i<candidates;i++) {
        assert(pending[i] && pending[i]->retired < pending[i]->count);
        ++pending[i]->retired;
        pending[i]=NULL;
    }
    need_drain=candidates=0;
}
static void reset(unsigned limit) {
    memset(&set,0,sizeof(set));
    memset(groups,0,sizeof(groups));
    memset(nodes,0,sizeof(nodes));
    context=(struct sched_update_scan_context){UINT64_MAX,UINT64_MAX,123456};
    for (unsigned i=0;i<TH_BUCKET_SCHED_MAX;++i)
        set.pset_clutch_root.scr_bound_buckets[i].scrb_bound_thread_runq.bucket=i;
    for (unsigned i=0;i<GROUPS;++i) groups[i].bucket=order[i];
    masked=held=attempts=collisions=misses=windows=releases=restores=0;
    initial_mask=pauses=consecutive=blocking=bound_retries=churn=0;
    retries=drains=candidates=priority=need_drain=0;
    current_group=GROUPS;
    next_bucket=TH_BUCKET_SHARE_FG;
    capacity=limit;
}
static void seed(unsigned bucket,unsigned count) {
    set.pset_clutch_root.scr_bound_buckets[bucket].scrb_bound_thread_runq.count=count;
    set.pset_clutch_root.scr_thr_count+=count;
}
static void seed_groups(unsigned count) {
    for(unsigned i=0;i<GROUPS;++i) groups[i].count=count;
    set.pset_clutch_root.scr_thr_count+=count*GROUPS;
}
'''

CASES = r'''
static void exercise(void) {
    republish(0);
    masked=initial_mask;
    nx769j_clutch_scan(&set,&context);
    assert(masked==initial_mask && !held && !need_drain && !candidates && !consecutive);
    assert(next_bucket==TH_BUCKET_SCHED_MAX);
    assert(windows==restores && restores==releases+misses && pauses==misses);
    assert(releases==attempts-misses+blocking && drains==releases);
    assert(!set.pset_clutch_root.scr_bound_buckets[TH_BUCKET_FIXPRI].scrb_bound_thread_runq.visited);
    for (unsigned i=1;i<TH_BUCKET_SCHED_MAX;++i) {
        run_queue_t q=&set.pset_clutch_root.scr_bound_buckets[i].scrb_bound_thread_runq;
        assert(q->retired==q->count && (!q->count || q->visited));
    }
    for (unsigned i=0;i<GROUPS;++i) {
        assert(groups[i].retired==groups[i].count);
        assert(groups[i].count ? groups[i].visited>0 : groups[i].visited==0);
    }
    assert(context.sched_tick_last_abstime==123456);
}
int main(int argc,char **argv) {
    assert(argc==2);
    reset(MAX_PENDING);
    if (!strcmp(argv[1],"empty")) {
        exercise();
        assert(context.earliest_normal_make_runnable_time==UINT64_MAX);
        assert(context.earliest_bg_make_runnable_time==UINT64_MAX);
    } else if (!strcmp(argv[1],"mixed")) {
        seed(TH_BUCKET_FIXPRI,7);
        for (unsigned i=1;i<TH_BUCKET_SCHED_MAX;++i) seed(i,1);
        seed_groups(2);
        exercise();
        assert(releases==5 && !retries && !blocking);
        for(unsigned i=0;i<GROUPS;++i) assert(groups[i].visited==1);
        assert(context.earliest_normal_make_runnable_time==TH_BUCKET_SHARE_FG);
        assert(context.earliest_bg_make_runnable_time==TH_BUCKET_SHARE_BG);
    } else if (!strcmp(argv[1],"restart")) {
        seed(TH_BUCKET_SHARE_FG,129);
        seed_groups(65);
        exercise();
        assert(bound_retries==1 && retries>bound_retries && releases==5+retries);
    } else if (!strcmp(argv[1],"bound-only")) {
        seed(TH_BUCKET_SHARE_FG,128);
        seed(TH_BUCKET_SHARE_BG,256);
        exercise();
        assert(bound_retries==1 && retries==1 && releases==6);
    } else if (!strcmp(argv[1],"full-before-unbound")) {
        seed(TH_BUCKET_SHARE_IN,128);
        seed_groups(1);
        exercise();
        assert(!bound_retries && retries==1 && releases==6);
        assert(groups[3].visited==2 && groups[1].visited==1);
    } else if (!strcmp(argv[1],"churn")) {
        seed_groups(1);
        groups[5].count=0; --set.pset_clutch_root.scr_thr_count;
        churn=1;
        exercise();
        assert(!groups[0].visited && groups[5].retired==2);
    } else if (!strcmp(argv[1],"contention")) {
        seed_groups(1);
        collisions=31;
        exercise();
        assert(misses==31 && !blocking && attempts==36);
    } else if (!strcmp(argv[1],"bounded")) {
        seed_groups(1);
        collisions=1000;
        exercise();
        assert(blocking==5 && misses==160 && attempts==160);
    } else if (!strcmp(argv[1],"retry-reset")) {
        seed_groups(1);
        collisions=33;
        exercise();
        assert(blocking==1 && misses==33 && attempts==37);
    } else if (!strcmp(argv[1],"nested")) {
        seed_groups(1);
        initial_mask=1;
        exercise();
        assert(!attempts && !pauses && blocking==5 && masked);
    } else {
        return 2;
    }
    return 0;
}
'''


class ClutchScan(unittest.TestCase):
    def test_scope(self):
        patch = PATCH.read_text(encoding='utf-8')
        self.assertIn('--- a/osfmk/kern/sched_clutch.c', patch)
        self.assertRegex(patch, r'defined\(NX769J_RESIDENT_IO\)\s*&&\s*NX769J_RESIDENT_IO\s*&&\s*defined\(SCHED_PSET_TLOCK\)')
        helper = guarded_helper()
        self.assertIn('nx769j_clutch_scan(', helper)
        for token in ('kern_timeout_override', 'ml_irq_debug_abandon', 'interrupt_masked_timeout',
                      'ml_set_interrupts_enabled', 'kalloc', 'thread_lock('):
            self.assertNotIn(token, helper)

    @unittest.skipUnless(CC, 'host C compiler required')
    def test_nonresident_and_other_locks(self):
        # Keep the real outer preprocessor conditions and the dispatch site.
        # Missing context in the unified diff is harmless for preprocessing.
        patch = PATCH.read_text(encoding='utf-8').split('--- a/osfmk/kern/waitq.c', 1)[0]
        additions = '\n'.join(line[1:] for line in patch.splitlines()
                              if line.startswith('+') and not line.startswith(('+++', '+#include')))
        for defines, active in (([], False), (['-DSCHED_PSET_TLOCK'], False),
                                (['-DNX769J_RESIDENT_IO=1'], False),
                                (['-DNX769J_RESIDENT_IO=0','-DSCHED_PSET_TLOCK'], False),
                                (['-DNX769J_RESIDENT_IO=1','-DSCHED_PSET_TLOCK'], True)):
            with self.subTest(defines=defines):
                result = subprocess.run([CC, '-E', '-P', '-x', 'c', *defines, '-'], input=additions+'\n',
                                        capture_output=True, text=True, check=True, timeout=10)
                self.assertEqual(result.stdout.count('nx769j_clutch_scan('), 2 if active else 0)

    @unittest.skipUnless(CC, 'host C compiler required')
    def test_resident_scan(self):
        with tempfile.TemporaryDirectory() as directory:
            src, exe = Path(directory)/'scan.c', Path(directory)/'scan.exe'
            src.write_text(MODEL + guarded_helper() + CASES, encoding='utf-8')
            subprocess.run([CC, '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
                            *shlex.split(os.environ.get('CFLAGS', '')), '-UNDEBUG', src, '-o', exe],
                           check=True, timeout=30)
            for case in ('empty', 'mixed', 'restart', 'bound-only', 'full-before-unbound',
                         'churn', 'contention', 'bounded', 'retry-reset', 'nested'):
                with self.subTest(case=case):
                    subprocess.run([exe, case], check=True, timeout=5)


if __name__ == '__main__':
    unittest.main()
