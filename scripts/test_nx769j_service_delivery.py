"""Run the Resident service probes and replay old and new delivery records."""
import hashlib
import os
from pathlib import Path
import plistlib
import re
import struct
import subprocess
import tempfile
import unittest

if __package__:
    from . import test_nx769j_service_accounting as accounting
    from .nx769j_biomed_footprint import DEST_SERVICES, PEER_IMAGES, analyze
else:
    import test_nx769j_service_accounting as accounting
    from nx769j_biomed_footprint import DEST_SERVICES, PEER_IMAGES, analyze


PATCH = accounting.PATCH.with_name('nx769j-resident-service-delivery.patch')
TASK = accounting.TASK

STUB = r'''
struct tokens {uint32_t tc_pidversion;};
#define os_atomic_load(p,m) __atomic_load_n(p,__ATOMIC_RELAXED)
#define os_atomic_store(p,v,m) __atomic_store_n(p,v,__ATOMIC_RELEASE)
static bool consume(uint64_t *slot, uint64_t old, uint64_t value) {
    return __atomic_compare_exchange_n(slot,&old,value,0,__ATOMIC_ACQUIRE,__ATOMIC_RELAXED);
}
#define os_atomic_cmpxchg(p,o,v,m) consume(p,o,v)
enum { THREAD_UNINT=7, EXC_CORPSE_NOTIFY=13, EXC_RESOURCE=11, EXCEPTION_CODE_MAX=2 };
static unsigned masked, port, attempts, releases, ticks;
static int result;
static int task_pid(task_t t) {return t->pid;}
static int task_is_a_corpse_fork(task_t t) {return t->forked;}
static unsigned convert_corpse_to_port_and_nsrequest(task_t t) {
    assert(t && !port && !masked); return ++port;
}
static unsigned thread_interrupt_level(unsigned level) {
    unsigned was=masked;
    assert(port && ((was==0 && level==THREAD_UNINT) || (was==THREAD_UNINT && !level)));
    masked=level; return was;
}
static uint64_t mach_absolute_time(void) {
    assert(masked==THREAD_UNINT && port);
    return 1000000ULL+19200ULL*ticks++;
}
static int exception_triage_thread(int type,int code,int count,int thread) {
    assert(masked==THREAD_UNINT && port && type==EXC_CORPSE_NOTIFY && code==5 &&
           count==EXCEPTION_CODE_MAX && thread==9);
    ++attempts;return result;
}
static void ipc_port_release_send(int p) {
    assert(p && port && !masked && attempts==releases+1);++releases;--port;
}

/*
 * task_deliver_crash_notification:
 */
static int deliver(task_t corpse,int etype) {
    assert(etype == 1 || etype == EXC_RESOURCE);
	int corpse_port,wsave,kr,code=5,thread=9;
	corpse_port = convert_corpse_to_port_and_nsrequest(corpse);

	wsave = thread_interrupt_level(THREAD_UNINT);
	kr = exception_triage_thread(EXC_CORPSE_NOTIFY, code, EXCEPTION_CODE_MAX, thread);
	if (kr != KERN_SUCCESS) {
		printf("Failed to send exception EXC_CORPSE_NOTIFY. error code: %d for pid %d\n", kr, task_pid(corpse));
	}
	(void)thread_interrupt_level(wsave);
	/* Release the original send right.
	 */
	ipc_port_release_send(corpse_port);
	return kr;
}
'''

MAIN = r'''
static void run(const char *name,int pid,unsigned limit,int status) {
    struct tokens token={17};
    struct task task={{name},data,4096,11,7,0,&token,pid,0};
    selfpid=pid;
    for (unsigned i=0;i<2;i++) {
        data[0]=((long long)limit<<20)+(i ? 2048 : -500000);
        data[4]=data[0]-4096;
        data[2]=4096;
        task.faults+=40;
        for (unsigned n=0;n<3;n++)
            nx769j_biomed_footprint(&task,(long long)limit<<20,i);
    }
    result=0;
    assert(deliver(&task,EXC_RESOURCE)==0);   /* original task */
    task.forked=1;
    assert(deliver(&task,1)==0);              /* unrelated exception */
    ++token.tc_pidversion;
    assert(deliver(&task,EXC_RESOURCE)==0);   /* recycled PID */
    --token.tc_pidversion;
    unsigned before=ticks;
    result=status;
    assert(deliver(&task,EXC_RESOURCE)==status);
    result=0;
    assert(deliver(&task,EXC_RESOURCE)==0);   /* second report */
    assert(ticks==before+(DEVELOPMENT && (pid==47 || pid==284) ? 2u : 0u));
}
int main(void) {
    run("biomed-helper",48,12,0);
    run("linkd-helper",285,14,0);
    run("biomed",47,12,5);
    run("linkd",284,14,0);
    assert(attempts==20 && attempts==releases && !port && !masked);
    return 0;
}
'''


def apply(root, source):
    path = root / TASK
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(source)
    command = ['git', '-c', 'core.autocrlf=false', 'apply', '--whitespace=error-all']
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(root.parent))
    subprocess.run([*command, PATCH], cwd=root, env=env, check=True)
    updated = path.read_text()
    subprocess.run([*command, '-R', PATCH], cwd=root, env=env, check=True)
    if path.read_bytes() != source:
        raise AssertionError('Failed to restore the input')
    return updated


class ServiceDelivery(unittest.TestCase):
    @unittest.skipUnless(accounting.CC, 'host compiler required')
    def test_hooks(self):
        original = accounting.original
        stub = original.STUB.replace('unsigned map;', '''unsigned map;
            unsigned long long faults,pageins,cow_faults;
            struct tokens *task_tokens; int pid; bool forked;''').replace(
                'static int proc_selfpid(void) {return 47;}',
                'static int selfpid; static int proc_selfpid(void) {return selfpid;}')
        block = original.PATCH.read_text().split('\n@@ ')[1]
        hook = '\n'.join(s[1:] for s in block.splitlines() if s.startswith('+')) + '\n'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/TASK).parent.mkdir(parents=True)
            (root/TASK).write_bytes(hook.encode())
            hook, = accounting.apply(root, [TASK])
            updated = apply(root, (STUB + hook).encode())
            fixture = stub + accounting.ACTIVITY + updated + MAIN
            release = accounting.execute(root, fixture, False)
            data = accounting.execute(root, fixture)
        self.assertNotIn(b'NX769J DELIVERY', release)
        self.assertNotIn(b'NX769J LINKD', release)
        self.assertEqual(release.count(b'NX769J BIOME '), 10)
        self.assertEqual(data.count(b'NX769J DELIVERY '), 4)
        self.assertEqual(data.count(b'NX769J BIOME '), 14)
        self.assertEqual(data.count(b'NX769J LINKD '), 14)
        report = analyze(data + data)
        self.assertEqual(report['transport']['echoes'], 28)
        self.assertTrue(report['linkd']['snapshots'][1]['limit_14_mib'])
        self.assertEqual(report['linkd']['warning_to_crossing']['activity']['faults'], 40)
        self.assertEqual(report['warning_to_crossing']['pid'], 47)
        self.assertEqual([(r['status'], r['kr'], r['triage_us']) for r in report['deliveries']],
                         [('failed', 5, 1000.0), ('returned_success', 0, 1000.0)])
        bad = analyze(data.replace(b'LINKD HWM', b'LINKD XX', 1))
        self.assertIsNone(bad['linkd']['warning_to_crossing'])
        self.assertEqual(bad['warning_to_crossing']['pid'], 47)

    @unittest.skipUnless(os.getenv('NX769J_DELIVERY_XNU'), 'set NX769J_DELIVERY_XNU to R337 release-src')
    def test_prepared_xnu(self):
        source = (Path(os.environ['NX769J_DELIVERY_XNU'])/TASK).read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            updated = apply(Path(tmp), source)
        self.assertIn('NX769J DELIVERY begin', updated)
        self.assertEqual(updated.count('kr = exception_triage_thread(EXC_CORPSE_NOTIFY,'), 1)

    def test_old_overlapping_reports(self):
        data = (b'[ 66.249699]: biomed[47] Corpse allowed 1 of 5\n'
                b'[ 66.862608]: Full corpse enqueued for biomed\n'
                b'[ 66.862642]: memorystatus: biomed [47] exceeded mem limit: ActiveSoft 12 MB (non-fatal)\n'
                b'[ 177.022012]: linkd[284] Corpse allowed 2 of 5\n'
                b'[ 177.698258]: Full corpse enqueued for linkd\n'
                b'[ 177.698292]: memorystatus: linkd [284] exceeded mem limit: ActiveSoft 14 MB (non-fatal)\n'
                b'[ 195.374493]: Failed to send exception EXC_CORPSE_NOTIFY. error code: 5 for pid 47\n'
                b'[ 195.379387]: Corpse released, count at 1\n')
        report = analyze(data)
        first, second = report['deliveries']
        self.assertEqual(first['enqueue_to_failure_us'], 128511885)
        self.assertNotIn('triage_ticks', first)
        self.assertEqual(report['linkd']['active_soft'], [{'pid': 284, 'limit_mib': 14}])
        self.assertEqual(report['linkd']['snapshots'], [])
        self.assertEqual(second['status'], 'result_not_observed')
        self.assertNotIn('failure', second['times_us'])

    def test_rejected_corpse_never_implies_a_notify_failure(self):
        limit = b'[  181.827933]: memorystatus: linkd [282] exceeded mem limit: ActiveSoft 14 MB (non-fatal)\n'
        refuse = b'[  181.827905]: linkd[282] Corpse failure, too many 6\n'
        row, = analyze(refuse + refuse.split(b']: ')[1] + limit)['deliveries']
        self.assertEqual((row['status'], row['reason'], row['attempted_count']),
                         ('not_enqueued', 'corpse_limit', 6))
        self.assertEqual(row['times_us']['refused'], 181827905)
        self.assertNotIn('kr', row)
        for other in (b'Full corpse enqueued for linkd\n',
                      b'linkd[282] Corpse allowed 5 of 5\n',
                      b'NX769J DELIVERY begin name=linkd pid=282\n',
                      b'Failed to send exception EXC_CORPSE_NOTIFY. error code: 5 for pid 282\n'):
            self.assertEqual(analyze(refuse + limit + other)['deliveries'][0]['status'], 'conflicting_records')
        for damaged in (refuse.replace(b'6\n', b'faults 6\n'), refuse.replace(b'6\n', b'0\n'),
                        refuse.replace(b'linkd[', b'linkd-helper['), refuse.replace(b'6\n', b'6x\n')):
            self.assertEqual(analyze(damaged + limit)['deliveries'][0]['status'], 'result_not_observed')

    def test_delivery_clocks_and_conflicts(self):
        start = (b'[ 1.000000]: Full corpse enqueued for linkd\n'
                 b'[ 2.000000]: NX769J DELIVERY begin name=linkd pid=2\n')
        end = b'[ 2.001000]: NX769J DELIVERY end name=linkd pid=2 kr=0 ticks=19200\n'
        row = analyze(start + end + end.split(b']: ')[1])['deliveries'][0]
        self.assertEqual(row['enqueue_to_begin_us'], 1000000)
        self.assertEqual(row['triage_us'], 1000)
        for bad in (end.replace(b'kr=0', b'kr=5'), end.replace(b'2.001', b'2.002'),
                    b'Failed to send exception EXC_CORPSE_NOTIFY. error code: 5 for pid 2\n'):
            self.assertEqual(analyze(start + end + bad)['deliveries'][0]['status'], 'conflicting_records')
        for bad in (end.replace(b'pid=2', b'pid=2147483648'), end.replace(b'kr=0', b'kr=2147483648'),
                    end.replace(b'19200', b'18446744073709551616'), end.replace(b'ticks=', b'other=')):
            report = analyze(start + bad)
            self.assertEqual(report['invalid_delivery_rows'], 1)
            self.assertEqual(report['deliveries'][0]['status'], 'result_not_observed')
        duplicate = start + b'NX769J DELIVERY begin name=linkd pid=3\n'
        self.assertTrue(all('enqueue' not in row['times_us'] for row in analyze(duplicate)['deliveries']))



REPORT_PATCH = PATCH.with_name('nx769j-resident-report-lifecycle.patch')

REPORT_STUB = r'''
#include <assert.h>
#include <errno.h>
#include <string.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#define EXECUTABLE_KEY "executable_path="
typedef struct mock_proc { uint8_t p_uuid[16]; int pid, gen; uint64_t unique; bool shadow; } *proc_t;
struct image_params { const char *ip_strings,*ip_startargv; };
static int early=1;
static unsigned long long clock_ticks=19200000;
static int proc_getpid(proc_t p){return p->pid;}
static int proc_pidversion(proc_t p){return p->gen;}
static uint64_t proc_uniqueid(proc_t p){return p->unique;}
static int proc_is_shadow(proc_t p){return p->shadow;}
static unsigned long long mach_absolute_time(void){clock_ticks+=19200;return clock_ticks;}
static int PE_parse_boot_argn(const char *name,int *out,size_t size){
    assert(!strcmp(name,"nx769j-cdc-early") && size==sizeof(early));*out=early;return 1;
}
'''

REPORT_MAIN = r'''
#define AGENT EXECUTABLE_KEY "/System/Library/CoreServices/ReportCrash"
#define XPC "/XPCServices/ReportCrashService.xpc/ReportCrashService"
#define SERVICE EXECUTABLE_KEY "/System/Library/CoreServices" XPC
static void capture(proc_t p,const char *path,size_t size) {
    struct image_params img={path,path?path+size:NULL};
    nx769j_report_capture(p,&img);
}
int main(void) {
    const uint8_t a[16]={0xca,0xbd,0xd6,0xc4,0x21,0xe4,0x35,0x9e,
                         0x9d,0x38,0x1c,0x35,0x41,0xfa,0x43,0xbd};
    const uint8_t s[16]={0x27,0x6c,0x15,0xe9,0x78,0xb9,0x3b,0xe9,
                         0x91,0xcf,0x34,0xfc,0xcc,0xb6,0xc1,0xf7};
    const char *paths[]={AGENT,SERVICE,
        EXECUTABLE_KEY "/System/Library/Frameworks/OSAnalytics.framework" XPC,
        EXECUTABLE_KEY "/System/Library/PrivateFrameworks/OSAnalyticsPrivate.framework" XPC};
    struct mock_proc raw={0};
    proc_t p=&raw;
    p->pid=1402;p->gen=11;p->unique=81;
    capture(p,AGENT,sizeof(AGENT));
    memcpy(p->p_uuid,a,16);
    capture(p,NULL,0);
    capture(p,AGENT,sizeof(AGENT)-1);
    capture(p,AGENT ".copy",sizeof(AGENT ".copy"));
    capture(p,SERVICE,sizeof(SERVICE));
    early=0;capture(p,AGENT,sizeof(AGENT));early=1;
    p->p_uuid[15]^=1;capture(p,AGENT,sizeof(AGENT));
    memcpy(p->p_uuid,s,16);
    capture(p,AGENT,sizeof(AGENT));
    capture(p,SERVICE ".old",sizeof(SERVICE ".old"));
    const char *fake=EXECUTABLE_KEY "/private/var/tmp/ReportCrashService";
    capture(p,fake,strlen(fake)+1);
    char huge[2048];
    memset(huge,'J',sizeof(huge));
    memcpy(huge,SERVICE,sizeof(SERVICE)-1);
    capture(p,huge,sizeof(huge));
    assert(nx769j_report_count==0);
    for (unsigned i=0;i<20;i++) {
        const unsigned path=i<4?i:1;
        memcpy(p->p_uuid,path?s:a,16);
        p->gen=100+(int)i;p->unique=8100+i;
        capture(p,paths[path],strlen(paths[path])+1);
        nx769j_report_process_event(p,true,0);
        nx769j_report_process_event(p,false,0);
        nx769j_report_process_event(p,false,0);
        ++p->gen;nx769j_report_process_event(p,true,1);--p->gen;
        ++p->unique;nx769j_report_process_event(p,true,2);--p->unique;
        ++p->pid;nx769j_report_process_event(p,true,3);--p->pid;
        p->shadow=true;nx769j_report_process_event(p,true,4);p->shadow=false;
        p->p_uuid[7]^=1;nx769j_report_process_event(p,true,5);p->p_uuid[7]^=1;
        nx769j_report_process_event(p,true,i==0?9:i==1?0x4b00:0);
        nx769j_report_process_event(p,true,0);
    }
    assert(nx769j_report_count==16);
    return 0;
}
'''


SYMBOL_STUB = r'''
typedef struct uthread {uint64_t uu_arg[8];} *uthread_t;
enum { SYS_open=5, SYS_mkdir=136, SYS_mmap=197, SYS_ftruncate=201, SYS_open_nocancel=398,
       SYS_openat=463, SYS_openat_nocancel=464, SYS_mkdirat=475, O_ACCMODE=3, O_RDWR=2, O_CREAT=512,
       PROT_READ=1, PROT_WRITE=2, MAP_SHARED=1, MAP_PRIVATE=2, MAP_ANON=4096 };
'''

SYMBOL_MAIN = r'''
#define TARGET EXECUTABLE_KEY "/System/Library/PrivateFrameworks/CoreSymbolication.framework/coresymbolicationd"
int main(void) {
    const uint8_t uuid[]={0x12,0xbc,0x3d,0xbd,0x20,0xaa,0x32,0xf1,0xa3,0xc6,0xef,0xf8,0x1f,0x61,0xf2,0xb9};
    struct mock_proc raw={.pid=341,.unique=0x3131,.gen=851};
    proc_t p=&raw;
    struct uthread ut={{0}};
    memcpy(p->p_uuid,uuid,16);
    capture(p,TARGET ".old",sizeof(TARGET ".old"));
    capture(p,TARGET,sizeof(TARGET)-1);
    early=0;capture(p,TARGET,sizeof(TARGET));early=1;
    p->p_uuid[15]^=1;capture(p,TARGET,sizeof(TARGET));p->p_uuid[15]^=1;
    assert(!nx769j_symbol_count);
    for(unsigned n=0;n<34;n++) {
        ++p->gen;++p->unique;
        capture(p,TARGET,sizeof(TARGET));
        ut.uu_arg[1]=0700;
        nx769j_symbol_observe(p,&ut,SYS_mkdir,3);
        nx769j_report_process_event(p,false,0);
        nx769j_report_process_event(p,false,0);
        if(!n) {
            ut.uu_arg[1]=2;nx769j_symbol_observe(p,&ut,SYS_open,1);
            ut.uu_arg[1]=0755;nx769j_symbol_observe(p,&ut,SYS_mkdir,4);
            ut.uu_arg[1]=0700;
            ++p->gen;nx769j_symbol_observe(p,&ut,SYS_mkdir,1);--p->gen;
            ++p->unique;nx769j_symbol_observe(p,&ut,SYS_mkdir,2);--p->unique;
            p->p_uuid[15]^=1;nx769j_symbol_observe(p,&ut,SYS_mkdir,3);p->p_uuid[15]^=1;
            p->shadow=true;nx769j_symbol_observe(p,&ut,SYS_mkdir,5);p->shadow=false;
            nx769j_symbol_observe(p,&ut,SYS_mkdir,-1);
            for(unsigned i=0;i<5;i++)nx769j_symbol_observe(p,&ut,SYS_mkdir,EEXIST);
            ut.uu_arg[2]=0700;nx769j_symbol_observe(p,&ut,SYS_mkdirat,0);
            ut.uu_arg[1]=0;nx769j_symbol_observe(p,&ut,SYS_open,22);
            ut.uu_arg[1]=0x1000002;nx769j_symbol_observe(p,&ut,SYS_open_nocancel,2);
            ut.uu_arg[1]=0x602;nx769j_symbol_observe(p,&ut,SYS_open,0);
            nx769j_symbol_observe(p,&ut,SYS_ftruncate,0);
            ut.uu_arg[2]=3;
            ut.uu_arg[3]=MAP_PRIVATE;nx769j_symbol_observe(p,&ut,SYS_mmap,7);
            ut.uu_arg[3]=MAP_ANON|MAP_SHARED;nx769j_symbol_observe(p,&ut,SYS_mmap,8);
            ut.uu_arg[3]=MAP_SHARED;nx769j_symbol_observe(p,&ut,SYS_mmap,0);
        } else if(n==1) {
            nx769j_symbol_observe(p,&ut,SYS_mkdir,13);
            ut.uu_arg[2]=0x602;nx769j_symbol_observe(p,&ut,SYS_openat_nocancel,2);
            nx769j_symbol_observe(p,&ut,SYS_openat,30);
        } else if(n==2) {
            for(unsigned j=0;j<260;j++)nx769j_symbol_observe(p,&ut,SYS_mkdir,EEXIST);
        }
        nx769j_report_process_event(p,true,n==1?0x100:0);
        nx769j_symbol_observe(p,&ut,SYS_mkdir,7);
        nx769j_report_process_event(p,true,9);
    }
    assert(nx769j_symbol_count==32 && nx769j_report_count==0);
    return 0;
}
'''


class Symbolication(unittest.TestCase):
    @unittest.skipUnless(accounting.CC, 'host compiler required')
    def test_exact_lifecycle_and_bounded_returns(self):
        patch = REPORT_PATCH.read_text()
        words = patch.split('+++ b/bsd/dev/arm/systemcalls.c\n')[1]
        self.assertEqual(words.count('nx769j_symbol_observe(proc, uthread, code, error);'), 2)
        self.assertNotIn('printf(', words)
        self.assertNotIn('copyin', words)
        classifier = '\n'.join(s[1:] for s in words.split('\n@@ ')[0].splitlines()
                               if s.startswith('+') and not s.startswith('+#'))
        lifecycle = '\n'.join(s[1:] for s in patch.split('\n@@ ')[1].splitlines() if s.startswith('+'))
        code = REPORT_STUB + SYMBOL_STUB + lifecycle + '\n' + classifier + '\n' + REPORT_MAIN.split(
            'int main(')[0] + SYMBOL_MAIN
        with tempfile.TemporaryDirectory() as tmp:
            data = accounting.execute(Path(tmp), code)
        self.assertEqual(len(data.splitlines()), 32*3)
        self.assertNotIn(b'coresymbolicationd', data)
        self.assertNotIn(b'/', data)
        self.assertLess(max(map(len, data.splitlines())), 160)
        result = analyze(data + data)
        self.assertEqual(result['invalid_symbol_rows'], 0)
        self.assertNotIn('report_processes', result)
        rows = result['coresymbolicationd']
        self.assertEqual(len(rows), 32)
        self.assertEqual((rows[0]['elapsed_us'], rows[1]['exit_code']), (1000, 1))
        op = rows[0]['cache_io']['operations']
        self.assertEqual(op['mkdir'], dict(success=1, failed=0, first_errno=None, already_exists=5))
        self.assertEqual(op['open_rw'], dict(success=0, failed=1, first_errno=2))
        for kind in ('create_rw', 'ftruncate', 'mmap_shared_rw'):
            self.assertEqual(op[kind], dict(success=1, failed=0, first_errno=None))
        op = rows[1]['cache_io']['operations']
        self.assertEqual(op['mkdir']['first_errno'], 13)
        self.assertEqual(op['create_rw'], dict(success=0, failed=2, first_errno=2))
        self.assertTrue(rows[2]['cache_io']['lost'])
        self.assertEqual(rows[2]['cache_io']['operations']['mkdir']['already_exists'], 255)
        self.assertEqual(rows[3]['cache_io']['operations']['mkdir']['failed'], 0)

    def test_partial_conflicting_or_invalid(self):
        start = b'NX769J CSYM exec n=2 pid=340 gen=7 status=0x0 ticks=110\n'
        stop = b'NX769J CSYM exit n=2 pid=340 gen=7 status=0x9 ticks=209\n'
        io = b'NX769J CSYM io n=2 pid=340 gen=7 d=1000000 o=0 c=1 t=1 m=1 lost=0\n'
        def single(data):
            return analyze(data)['coresymbolicationd'][0]
        self.assertEqual(single(io + stop + start)['signal'], 9)
        self.assertNotIn('cache_io', single(io + stop))
        self.assertNotIn('cache_io', single(start + io))
        self.assertNotIn('cache_io', single(start + stop))
        for conflict in (io.replace(b'gen=7', b'gen=8'), io + io.replace(b'm=1', b'm=0'),
                         stop.replace(b'209', b'208'), start.replace(b'pid=340', b'pid=341')):
            self.assertEqual(single(start + stop + conflict)['status'], 'conflicting_records')
        for bad in (io.replace(b'n=2', b'n=33'), io.replace(b'd=1000000', b'd=0'),
                    io.replace(b'o=0', b'o=100'), io.replace(b'm=1', b'm=1000000'),
                    start.replace(b'0x0', b'0x1'), stop.replace(b'209', b'18446744073709551616')):
            self.assertEqual(analyze(bad)['invalid_symbol_rows'], 1)


class ReportLifecycle(unittest.TestCase):
    @unittest.skipUnless(accounting.CC, 'host compiler required')
    def test_duplicate_slots_and_paths(self):
        patch = REPORT_PATCH.read_text()
        block = patch.split('\n@@ ')[1]
        probe = '\n'.join(s[1:] for s in block.splitlines() if s.startswith('+'))
        self.assertEqual(patch.count('nx769j_report_process_event(p, false, 0);'), 2)
        self.assertEqual(patch.count('nx769j_report_process_event(p, true, rv);'), 1)
        with tempfile.TemporaryDirectory() as tmp:
            data = accounting.execute(Path(tmp), REPORT_STUB + probe + REPORT_MAIN)
        self.assertEqual(len(data.splitlines()), 32)
        rows = analyze(data + data)['report_processes']
        self.assertEqual([r['n'] for r in rows], list(range(1, 17)))
        self.assertEqual([r['route'] for r in rows[:4]], [1, 2, 3, 4])
        self.assertTrue(all(r['pid'] == 1402 and r['elapsed_us'] == 1000 for r in rows))
        self.assertEqual([r['generation'] for r in rows], list(range(100, 116)))
        self.assertEqual(rows[0]['service'], 'ReportCrash')
        self.assertEqual(rows[0]['signal'], 9)
        self.assertNotIn('exit_code', rows[0])
        self.assertEqual(rows[1]['service'], 'ReportCrashService')
        self.assertEqual(rows[1]['exit_code'], 75)
        self.assertTrue(all(r['exit_code'] == 0 for r in rows[2:]))

    @unittest.skipUnless(os.getenv('NX769J_REPORT_XNU'), 'set NX769J_REPORT_XNU to R338 release-src')
    def test_receiver_patch(self):
        xnu = Path(os.environ['NX769J_REPORT_XNU'])
        paths = ['bsd/kern/kern_exec.c', 'bsd/kern/kern_exit.c', 'bsd/dev/arm/systemcalls.c']
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'bsd/kern').mkdir(parents=True)
            (root/'bsd/dev/arm').mkdir(parents=True)
            for path in paths:
                (root/path).write_bytes((xnu/path).read_bytes())
            cmd = ['git', '-c', 'core.autocrlf=false', 'apply', '--whitespace=error-all']
            env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(root.parent))
            subprocess.run([*cmd, REPORT_PATCH], cwd=root, env=env, check=True)
            activation = (root/paths[0]).read_text()
            self.assertLess(activation.index('proc_setexecutableuuid(p,'),
                            activation.index('nx769j_report_capture(p, imgp);'))
            self.assertLess(activation.index('nx769j_report_capture(p, imgp);'),
                            activation.index('execargs_free(imgp);'))
            subprocess.run([*cmd, '-R', REPORT_PATCH], cwd=root, env=env, check=True)
            for path in paths:
                self.assertEqual((root/path).read_bytes(), (xnu/path).read_bytes())

    def test_no_cross_generation_join(self):
        start = b'NX769J REPORT exec n=1 route=4 pid=284 gen=33 status=0x0 ticks=100000\n'
        end = b'NX769J REPORT exit n=1 route=4 pid=284 gen=33 status=0x4b00 ticks=119200\n'
        report = analyze(b'[  0.005208]: ' + start + start + end)
        row, = report['report_processes']
        self.assertEqual((row['exit_code'], row['elapsed_us']), (75, 1000))
        for bad in (end.replace(b'gen=33', b'gen=34'), end.replace(b'pid=284', b'pid=482'),
                    end.replace(b'route=4', b'route=3'), end.replace(b'119200', b'1'),
                    end + end.replace(b'4b00', b'0')):
            self.assertEqual(analyze(start + bad)['report_processes'],
                             [dict(n=1, status='conflicting_records')])
        for bad in (end.replace(b'gen=33', b'gen=4294967296'), end.replace(b'pid=284', b'pid=1'),
                    end.replace(b'n=1 ', b'n=17 '), end.replace(b'119200', b'18446744073709551616')):
            observed = analyze(start + bad)
            self.assertEqual(observed['invalid_report_rows'], 1)
            self.assertEqual(observed['report_processes'][0]['status'], 'exit_not_observed')
        self.assertEqual(analyze(end)['report_processes'][0]['status'], 'exec_not_observed')
        self.assertNotIn('report_processes', analyze(b'NX769J DELIVERY begin name=biomed pid=47\n'))


WAITS_PATCH = PATCH.with_name('nx769j-resident-report-waits.patch')
WAIT_STUB = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define CONFIG_SERVICE_PORT_INFO 1
#define IP_NULL NULL
enum { PORT_SYNC_LINK_ANY, PORT_SYNC_LINK_PORT, PORT_SYNC_LINK_WORKLOOP_KNOTE,
    PORT_SYNC_LINK_WORKLOOP_STASH, PORT_SYNC_LINK_NO_LINKAGE, MACH_RCV_IN_PROGRESS=42 };
typedef struct port *ipc_port_t;
enum { TH_WAIT=1, TH_RUN=4, TH_TERMINATE=16, TH_TERMINATE2=32, TH_WAKING=256,
    MACH_RCV_TIMEOUT=0x100, MACH_RCV_SYNC_WAIT=0x4000 };
enum { kThreadWaitPortReceive=2, kThreadWaitPortSetReceive=3, kThreadWaitPortSend=4,
    kThreadWaitPortSendInTransit=5, kThreadWaitSemaphore=6, kThreadWaitUserLock=10,
    kThreadWaitPThreadCondVar=14, kThreadWaitParkedWorkQueue=15, kThreadWaitCompressor=20,
    kThreadWaitParkedBoundWorkQueue=21, kThreadWaitPageBusy=22, kThreadWaitPageInThrottle=29,
    kThreadWaitVMEntryExclEvent=32, kThreadWaitVMEntryKUnwireEvent=34 };
struct arm_saved_state {unsigned valid; uint64_t lr;};
static struct arm_saved_state regs;
struct tokens {unsigned tc_pidversion;};
static struct tokens tokens={79};
typedef struct sibling {
    struct sibling *next;
    unsigned sched_lock,state,block_hint,ith_option;
    uint64_t last_run_time;
    bool wait_timer_armed;
    ipc_port_t ith_special_reply_port,ith_object;
    int ith_state;
} *thread_t;
static struct sibling pool[20];
typedef struct owner {
    struct tokens *task_tokens;
    uint64_t mach_header_vm_address;
    thread_t threads;
} *task_t;
static struct owner owner={&tokens,0x102200000ULL,pool};
static unsigned held,masked,peer_locked,failed,attempts,tries;
typedef struct mock_proc { int pid; unsigned gen; bool shadow; uint8_t p_uuid[16]; } *proc_t;
static struct mock_proc server={.pid=82,.gen=407};
struct kqueue { proc_t kq_p; };
struct knote { struct kqueue *kq; };
typedef struct space { task_t is_task; bool active; } *ipc_space_t;
struct service_label { const char *ispl_service_name; bool ispl_throttled; };
enum { IO_STATE_IN_TRANSIT_PD=7 };
typedef struct { struct service_label *iol_service; unsigned io_type,io_state; } ipc_object_label_t;
struct port {
    bool busy, locked, alive, special;
    bool limbo, transit, service, label_locked, bootstrap, returned;
    unsigned ip_sync_link_state;
    struct { thread_t imq_srp_owner_thread; uint16_t imq_msgcount; } ip_messages;
    ipc_port_t ip_sync_inheritor_port;
    ipc_port_t destination;
    struct service_label *label;
    struct knote *ip_sync_inheritor_knote;
    ipc_space_t receiver;
    int stashed;
};
static unsigned attempts_ipc,lookups,smr,ipc_locks,hops;
#define IP_VALID(p) ((p)!=NULL)
#define ip_to_object(p) (p)
static bool ip_mq_lock_try(ipc_port_t p){
    assert(masked && peer_locked && held && !p->locked && ipc_locks<3); ++attempts_ipc;
    if(p->busy) return false;
    p->locked=true; ++ipc_locks; return true;
}
static void ip_mq_unlock(ipc_port_t p){assert(p->locked && !p->label_locked && ipc_locks);p->locked=false;--ipc_locks;}
static bool ip_active(ipc_port_t p){assert(p->locked);return p->alive;}
static bool ip_is_any_service_port_type(unsigned type){return type==3;}
static bool ip_is_bootstrap_port_type(unsigned type){return type==2;}
static ipc_object_label_t ip_label_get(ipc_port_t p){
    assert(p->locked && p->alive && !p->label_locked);p->label_locked=true;
    return (ipc_object_label_t){p->label,p->service?3u:p->bootstrap?2u:1u,p->returned?IO_STATE_IN_TRANSIT_PD:0};
}
static void ip_label_put(ipc_port_t p,ipc_object_label_t *label){
    assert(p->locked && p->label_locked && label->iol_service==p->label);p->label_locked=false;
}
static bool ip_in_limbo(ipc_port_t p){assert(p->locked && p->alive);return p->limbo;}
static bool ip_in_transit(ipc_port_t p){assert(p->locked && p->alive);return p->transit;}
static ipc_port_t ip_get_destination(ipc_port_t p){
    assert(p->locked && p->transit && ipc_locks==2); ++hops;return p->destination;
}
static bool ip_is_special_reply_port(ipc_port_t p){assert(p->locked);return p->special;}
static int ipc_special_reply_get_pid_locked(ipc_port_t p){
    assert(p->locked && p->special && p->ip_sync_link_state==PORT_SYNC_LINK_NO_LINKAGE);
    return p->stashed;
}
static ipc_space_t ip_get_receiver(ipc_port_t p){
    assert(p->locked && ipc_locks>=2 && !p->limbo && !p->transit);return p->receiver;
}
static bool is_active(ipc_space_t space){return space->active;}
static struct kqueue *knote_get_kq(struct knote *kn){assert(ipc_locks==1);return kn->kq;}
static void smr_proc_task_enter(void){
    assert(!masked && !peer_locked && !held && !ipc_locks && !smr);smr=1;
}
static void smr_proc_task_leave(void){assert(smr);smr=0;}
static proc_t proc_find_noref_smr(int pid){assert(smr);++lookups;return pid==server.pid?&server:NULL;}
static bool proc_is_shadow(proc_t p){assert(smr);return p->shadow;}
static int proc_getpid(proc_t p){assert(smr || ipc_locks==1);return p->pid;}
static unsigned proc_pidversion(proc_t p){assert(smr);return p->gen;}
typedef unsigned spl_t;
#define os_atomic_load(p,m) (*(p))
#define queue_iterate(q,x,t,k) for ((x)=*(q); (x); (x)=(x)->next)
#define simple_lock_try(p,grp) try_once(p)
static task_t current_task(void){ return &owner; }
static thread_t current_thread(void){ return pool; }
static int task_pid(task_t t){ return t==&owner?81:t?server.pid:-1; }
static struct arm_saved_state *get_user_regs(thread_t th){assert(th==pool);return &regs;}
static int is_saved_state64(struct arm_saved_state *s){return s->valid;}
static uint64_t get_saved_state_lr(struct arm_saved_state *s){return s->lr;}
static uint64_t mach_absolute_time(void){return 19200001;}
static bool task_lock_try(task_t t) {
    assert(t==&owner && !held && !masked); ++attempts;
    if (failed) return false;
    held=1; return true;
}
static void task_unlock(task_t t){assert(t==&owner && held && !peer_locked && !masked);held=0;}
static spl_t splsched(void){assert(held && !masked && !peer_locked);masked=1;return 9;}
static void splx(spl_t s){assert(held && masked && !peer_locked && s==9);masked=0;}
static bool try_once(unsigned *p) {
    assert(held && masked && !peer_locked);++tries;
    if (*p) return false;
    peer_locked=1;return true;
}
static void thread_unlock(thread_t th){assert(held && masked && peer_locked && th!=pool && !ipc_locks);peer_locked=0;}
#define printf(...) (assert(!held && !masked && !peer_locked && !ipc_locks && !smr),printf(__VA_ARGS__))
'''

WAIT_MAIN = r'''
static void run(unsigned slot) {
    printf("NX769J REPORT exec n=%u route=4 pid=81 gen=79 status=0x0 ticks=50000\n",slot);
    printf("NX769J REPORT exit n=%u route=4 pid=81 gen=79 status=0x4b00 ticks=2450000000\n",slot);
    tries=0;
    nx769j_report_waits(slot,81,79);
    assert(!held && !masked && !peer_locked);
}
int main(void) {
    nx769j_report_waits(1,81,78);
    nx769j_report_waits(1,82,79);
    assert(!attempts);
    assert(!nx769j_report_source(0,0x3b50));
    assert(!nx769j_report_source(0x5000,0x4fff));
    assert(!nx769j_report_source(0x5000,0x8b4c));
    const unsigned hints[]={0,3,2,4,6,10,15,21,34,1,2,0,0,0};
    for (unsigned i=1;i<=13;i++) {
        pool[i-1].next=&pool[i];
        pool[i].state=TH_WAIT;pool[i].block_hint=hints[i];pool[i].last_run_time=100001;
    }
    pool[2].ith_option=MACH_RCV_SYNC_WAIT;
    pool[2].last_run_time=19201;
    pool[6].last_run_time=1; /* parked */
    pool[10].sched_lock=1;
    pool[11].state=TH_WAIT|TH_RUN;
    pool[12].state=TH_WAIT|TH_TERMINATE;
    pool[13].state=TH_RUN;
    regs.valid=1;regs.lr=owner.mach_header_vm_address+0x3b50;
    run(1);assert(tries==13);
    regs.lr=owner.mach_header_vm_address+0x2c10;
    run(2);assert(tries==13);
    failed=1;run(3);assert(!tries);
    failed=0;regs.valid=0;pool[10].sched_lock=0;
    for(unsigned i=14;i<20;i++) pool[i-1].next=&pool[i];
    run(4);assert(tries==16 && attempts==4);
    pool[13].next=NULL;
    pool[9].block_hint=0;pool[9].last_run_time=1;
    pool[2].ith_option|=MACH_RCV_TIMEOUT;pool[2].wait_timer_armed=true;
    run(5);
    pool[2].wait_timer_armed=false;
    run(6);
    pool[2].ith_option=MACH_RCV_SYNC_WAIT;
    pool[1].ith_option=MACH_RCV_TIMEOUT;pool[1].wait_timer_armed=true;
    run(7);
    pool[10].ith_option=MACH_RCV_SYNC_WAIT;
    run(8);
    pool[10].ith_option=0;pool[2].state|=TH_WAKING;
    run(9);
    pool[2].state=TH_WAIT;pool[2].last_run_time=0;
    run(10);
    pool[2].last_run_time=mach_absolute_time()+1;
    run(11);
    return 0;
}
'''


WAIT_PEERS = r'''
int main(void) {
    struct owner destination={0};
    struct space space={&destination,true};
    struct kqueue kq={&server};
    struct knote kn={&kq};
    struct port dest={.receiver=&space,.alive=true};
    struct port reply={.special=true,.alive=true,.ip_messages={pool+1},
        .ip_sync_inheritor_port=&dest,.ip_sync_inheritor_knote=&kn,.stashed=82};
    memcpy(server.p_uuid,"\x24\xfe\x02\x4c\xd1\x81\x36\xc8\x99\x2f\xe6\x4e\x9a\x61\xd0\x40",16);
    regs.valid=1;regs.lr=owner.mach_header_vm_address+0x3b50;
    pool[0].next=&pool[1];
    pool[1]=(struct sibling){.state=TH_WAIT,.block_hint=kThreadWaitPortReceive,.last_run_time=19201,
        .ith_option=MACH_RCV_SYNC_WAIT,.ith_state=MACH_RCV_IN_PROGRESS,
        .ith_special_reply_port=&reply,.ith_object=&reply};
    reply.ip_sync_link_state=PORT_SYNC_LINK_PORT; run(1);
    assert(attempts_ipc==2 && lookups==1);
    reply.ip_sync_link_state=PORT_SYNC_LINK_WORKLOOP_KNOTE; run(2);
    reply.ip_sync_link_state=PORT_SYNC_LINK_NO_LINKAGE; run(3);
    reply.ip_sync_link_state=PORT_SYNC_LINK_WORKLOOP_STASH; run(4);
    reply.ip_sync_link_state=PORT_SYNC_LINK_ANY; run(5);
    assert(attempts_ipc==6 && lookups==3);
    reply.ip_sync_link_state=PORT_SYNC_LINK_PORT;
    reply.busy=true; run(6);reply.busy=false;
    dest.busy=true; run(7);dest.busy=false;
    space.active=false; run(8);space.active=true;
    pool[1].ith_object=&dest; run(9);pool[1].ith_object=&reply;
    reply.ip_messages.imq_srp_owner_thread=pool; run(10);reply.ip_messages.imq_srp_owner_thread=pool+1;
    pool[1].ith_state=0; run(11);pool[1].ith_state=MACH_RCV_IN_PROGRESS;
    assert(lookups==3 && attempts_ipc==13);
    reply.ip_sync_link_state=PORT_SYNC_LINK_NO_LINKAGE;
    reply.stashed=83;run(12);reply.stashed=82;
    server.shadow=true;run(13);server.shadow=false;
    server.p_uuid[15]^=1;run(14);
    pool[1].next=&pool[2];pool[2]=pool[1];pool[2].next=NULL;run(15);
    pool[1].next=NULL;
    regs.lr=owner.mach_header_vm_address+0x2c10;run(16);
    assert(lookups==6 && attempts_ipc==17);
    return 0;
}
'''


WAIT_DESTINATIONS = r'''
int main(void) {
    struct owner destination={0};
    struct space space={&destination,true};
    struct service_label helper={"com.apple.osanalytics.osanalyticshelper",false};
    struct service_label unknown={"com.apple.osanalytics.osanalyticshelper.extra",true};
    struct port via={.alive=true,.service=true,.receiver=&space,.label=&helper,.ip_messages={NULL,3}};
    struct port dest={.receiver=&space,.ip_messages={NULL,65535},.destination=&via};
    struct port reply={.special=true,.alive=true,.ip_messages={pool+1,0},
        .ip_sync_link_state=PORT_SYNC_LINK_PORT,.ip_sync_inheritor_port=&dest};
    memcpy(server.p_uuid,"\x24\xfe\x02\x4c\xd1\x81\x36\xc8\x99\x2f\xe6\x4e\x9a\x61\xd0\x40",16);
    regs.valid=1;regs.lr=owner.mach_header_vm_address+0x3b50;
    pool[0].next=&pool[1];
    pool[1]=(struct sibling){.state=TH_WAIT,.block_hint=kThreadWaitPortReceive,.last_run_time=19201,
        .ith_option=MACH_RCV_SYNC_WAIT,.ith_state=MACH_RCV_IN_PROGRESS,
        .ith_special_reply_port=&reply,.ith_object=&reply};
    reply.ip_sync_inheritor_port=&reply;run(1);reply.ip_sync_inheritor_port=&dest;
    dest.busy=true;run(2);dest.busy=false;
    run(3);dest.alive=true;
    dest.limbo=true;run(4);dest.limbo=false;
    dest.transit=true;run(5);
    via.busy=true;run(6);via.busy=false;
    via.transit=true;via.returned=true;via.destination=&reply;run(7);via.transit=false;via.returned=false;
    dest.destination=&dest;run(8);
    dest.destination=&reply;run(9);
    dest.destination=NULL;run(10);
    assert(hops==6 && lookups==1);
    dest.transit=false;space.active=false;run(11);
    space.active=true;space.is_task=NULL;dest.bootstrap=true;dest.label=&helper;run(12);dest.bootstrap=false;
    space.is_task=&destination;dest.service=true;dest.label=&unknown;run(13);
    dest.label=&helper;run(14);
    dest.label=NULL;run(15);
    pool[1].next=&pool[2];pool[2].sched_lock=1;run(16);
    assert(!smr && !ipc_locks && hops==6 && lookups==4);
    return 0;
}
'''


def wait_source(patch):
    bsd = patch.split('\n@@ ')[1]
    task = patch.split('+++ b/osfmk/kern/task.c\n')[1]
    probe = '\n'.join(s[1:] for s in bsd.splitlines() if s.startswith('+') and not s.startswith('+#'))
    probe += '\n' + '\n'.join(s[1:] for s in task.splitlines() if s.startswith('+') and not s.startswith('+#include'))
    return WAIT_STUB + probe + '\n'


class ReportWaits(unittest.TestCase):
    @unittest.skipUnless(accounting.CC, 'host compiler required')
    def test_one_shot(self):
        patch = WAITS_PATCH.read_text()
        self.assertIn('exiting && image == 2 && status == 0x4b00 && proc_task(p) == current_task()', patch)
        with tempfile.TemporaryDirectory() as tmp:
            data = accounting.execute(Path(tmp), wait_source(patch) + WAIT_MAIN)
        self.assertEqual(data.count(b'NX769J RWAIT '), 11)
        self.assertLess(max(map(len, data.splitlines())), 160)
        decoded = analyze(data + data)
        self.assertEqual((decoded['invalid_wait_rows'], decoded['unmatched_wait_records']), (0, 0))
        snapshots = [row['exit_snapshot'] for row in decoded['report_processes']]
        a, b, c, d = snapshots[:4]
        self.assertEqual([a['source'], b['source']], ['watchdog', 'client_cancel'])
        self.assertEqual((a['examined'], a['missed'], a['oldest_hint'], a['off_cpu_ms']), (13, 1, 2, 999))
        self.assertEqual(a['waiting'], dict(receive=1, sync_receive=1, send=1, semaphore=1,
                                            user_lock=1, parked=2, vm=1, other=1))
        self.assertFalse(c['task_locked'])
        self.assertEqual((d['source'], d['examined'], d['truncated']), ('unknown', 16, True))
        for sample in snapshots[:4] + snapshots[7:]:
            self.assertNotIn('sync_receive', sample)
        for sample, flags in zip(snapshots[4:7], [(True, True), (True, False), (False, False)]):
            self.assertEqual((sample['oldest_hint'], sample['off_cpu_ms']), (0, 1000))
            sync = sample['sync_receive']
            self.assertEqual((sync['off_cpu_ms'], sync['timeout_requested'], sync['timer_armed']),
                             (999, *flags))

    @unittest.skipUnless(accounting.CC, 'host compiler required')
    def test_nonblocking_reply_snapshot(self):
        code = wait_source(WAITS_PATCH.read_text()) + WAIT_MAIN.split('int main(')[0] + WAIT_PEERS
        with tempfile.TemporaryDirectory() as tmp:
            data = accounting.execute(Path(tmp), code)
        self.assertNotIn(b'osanalyticshelper', data)
        result = analyze(data + data)
        self.assertEqual((result['invalid_wait_rows'], result['unmatched_wait_records']), (0, 0))
        waits = [row['exit_snapshot'] for row in result['report_processes']]
        links = [wait['sync_receive']['reply_link'] for wait in waits[:14]]
        self.assertEqual(links[0].pop('destination')['state'], 'active_receiver')
        for sample, state in zip(links[:3], ('destination_port', 'workloop_knote', 'no_linkage')):
            self.assertEqual(sample, dict(state=state, candidate_pid=82, current_generation=407,
                                          current_image='osanalyticshelper'))
        self.assertEqual([link['state'] for link in links[3:11]],
                         ['workloop_stash', 'unlinked', 'unavailable', 'destination_port',
                          'destination_port', 'unavailable', 'unavailable', 'unavailable'])
        self.assertTrue(all(link['candidate_pid'] is None for link in links[3:11]))
        self.assertEqual([link['candidate_pid'] for link in links[11:]], [83, 82, 82])
        self.assertEqual([link['current_generation'] for link in links[11:]], [None, None, 407])
        self.assertTrue(all(link['current_image'] is None for link in links[11:]))
        self.assertNotIn('sync_receive', waits[14])
        self.assertNotIn('reply_link', waits[15]['sync_receive'])

    @unittest.skipUnless(accounting.CC, 'host compiler required')
    def test_one_hop_and_port_state(self):
        code = wait_source(WAITS_PATCH.read_text()) + WAIT_MAIN.split('int main(')[0] + WAIT_DESTINATIONS
        with tempfile.TemporaryDirectory() as tmp:
            data = accounting.execute(Path(tmp), code)
        self.assertLess(max(map(len, data.splitlines())), 160)
        self.assertNotIn(b'com.apple', data)
        self.assertEqual(data.count(b'NX769J RDEST '), 15)
        result = analyze(data + data)
        self.assertEqual((result['invalid_destination_rows'], result['unmatched_destination_records']), (0, 0))
        links = [r['exit_snapshot']['sync_receive']['reply_link'] for r in result['report_processes'][:15]]
        dest = [r['destination'] for r in links]
        self.assertEqual([r['state'] for r in dest], ['invalid_or_cycle', 'lock_busy', 'inactive', 'limbo']
                         + ['in_transit']*6 + ['no_active_space', 'no_positive_pid'] + ['active_receiver']*3)
        self.assertEqual([r['queued'] for r in dest], [None]*3 + [65535]*12)
        self.assertIsNone(links[4]['candidate_pid'])
        self.assertEqual(dest[4]['via'], dict(state='active_receiver', queued=3, service_category='analytics_helper',
                                              port_kind='service', service_throttled=False,
                                              candidate_pid=82, current_generation=407, current_image='osanalyticshelper'))
        self.assertEqual([r['via']['state'] for r in dest[5:10]],
                         ['lock_busy', 'in_transit'] + ['invalid_or_cycle']*3)
        self.assertNotIn('via', dest[6]['via'])
        self.assertEqual([r['service_category'] for r in dest[-3:]], [None, 'analytics_helper', None])
        self.assertEqual(dest[4]['transfer'], 'ordinary')
        self.assertEqual(dest[6]['via']['transfer'], 'port_destroyed')
        self.assertEqual(dest[11]['port_kind'], 'bootstrap')
        self.assertIsNone(dest[11]['service_category'])
        self.assertEqual([r['service_throttled'] for r in dest[11:]], [None, True, False, None])
        self.assertNotIn('sync_receive', result['report_processes'][15]['exit_snapshot'])

    @unittest.skipUnless(accounting.CC, 'host compiler required')
    def test_launchd_transition_variants(self):
        prefix = WAIT_DESTINATIONS.split('    reply.ip_sync_inheritor_port=&reply;')[0]
        code = wait_source(WAITS_PATCH.read_text()) + WAIT_MAIN.split('int main(')[0] + prefix + r'''
    server.pid=1;server.gen=1;
    memcpy(server.p_uuid,"\xca\x54\x23\x0d\x40\x05\x31\x31\x8d\xc3\xcc\xb7\xe7\xef\x18\xe6",16);
    struct service_label symbol={"com.apple.coresymbolicationd",true};
    dest.alive=true;dest.transit=true;dest.ip_messages.imq_msgcount=1;
    via.ip_messages.imq_msgcount=1;via.service=false;via.bootstrap=true;
    via.label=(struct service_label *)(uintptr_t)1;
    run(1);
    via.service=true;via.bootstrap=false;via.label=&symbol;run(2);
    dest.service=true;dest.label=&helper;dest.returned=true;
    via.service=false;via.label=&unknown;run(3);
    assert(attempts_ipc==9 && hops==3 && lookups==3 && !smr && !ipc_locks);
    return 0;
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            data = accounting.execute(Path(tmp), code)
            minimal = accounting.execute(Path(tmp), code.replace('#define CONFIG_SERVICE_PORT_INFO 1',
                                                                  '#define CONFIG_SERVICE_PORT_INFO 0'))
        self.assertLess(max(map(len, data.splitlines())), 160)
        self.assertNotIn(b'com.apple', data)
        self.assertIn(b'd=5/1/0 h=8/1/0 r=1/1/1 x=1/2', data)
        self.assertIn(b'd=5/1/0 h=8/1/14 r=1/1/1 x=1/27', data)
        self.assertIn(b'd=5/1/1 h=8/1/0 r=1/1/1 x=15/1', data)
        self.assertIn(b'd=5/1/0 h=8/1/0 r=1/1/1 x=1/27', minimal)
        result = analyze(data + data)
        self.assertEqual((result['invalid_destination_rows'], result['unmatched_destination_records']), (0, 0))
        d = [r['exit_snapshot']['sync_receive']['reply_link']['destination'] for r in result['report_processes']]
        self.assertEqual([item['transfer'] for item in d], ['ordinary', 'ordinary', 'port_destroyed'])
        self.assertEqual([item['via']['port_kind'] for item in d], ['bootstrap', 'service', 'other'])
        self.assertTrue(d[1]['via']['service_throttled'])
        self.assertEqual(d[1]['via']['service_category'], 'core_symbolication')
        self.assertFalse(d[2]['service_throttled'])

    def test_destination_flags_are_optional_and_consistent(self):
        row = b'NX769J RDEST n=2 pid=289 gen=817 d=5/1/0 h=8/1/0 r=1/1/1'
        for suffix in (b'', b' x=1/2', b' x=15/1', b' x=31/27'):
            decoded = analyze(row + suffix + b'\n')
            self.assertEqual((decoded['invalid_destination_rows'], decoded['unmatched_destination_records']),
                             (0, 1))
        for suffix in (b' x=0/2', b' x=32/1', b' x=1/0', b' x=1/6', b' x=9/11', b' x=1/19',
                       b' x=1/10', b' x=1/2/3'):
            with self.subTest(suffix=suffix):
                self.assertEqual(analyze(row + suffix + b'\n')['invalid_destination_rows'], 1)
        for code in range(14, 23):
            extended = row.replace(b'h=8/1/0', b'h=8/1/%d' % code)
            self.assertEqual(analyze(extended + b' x=1/11\n')['invalid_destination_rows'], 0)
            for suffix in (b'', b' x=1/3', b' x=1/2'):
                self.assertEqual(analyze(extended + suffix + b'\n')['invalid_destination_rows'], 1)

    def test_destination_requires_one_consistent_wait(self):
        rows = (b'NX769J REPORT exec n=2 route=4 pid=250 gen=718 status=0x0 ticks=1627436383\n'
                b'NX769J REPORT exit n=2 route=4 pid=250 gen=718 status=0x4b00 ticks=4094246314\n'
                b'NX769J RWAIT n=2 pid=250 gen=718 src=2 ok=1 seen=5 miss=0 more=0 '
                b'wait=1/1/0/0/0/2/0/1 oldest=0/2466155565 s=2450816136/0 p=1/0/0/0\n')
        row = b'NX769J RDEST n=2 pid=250 gen=718 d=5/1/0 h=8/2/3 r=82/407/3\n'
        self.assertNotIn('invalid_destination_rows', analyze(rows))
        for bad in (row.replace(b'd=5', b'd=4'), row.replace(b'5/1', b'5/65536'),
                    row.replace(b'h=8', b'h=2'), row.replace(b'8/2/3', b'8/2/14'),
                    row.replace(b'82/', b'0/'), row.replace(b'407/', b'4294967296/'),
                    row.replace(b'82/', b'2147483648/'), row.replace(b'407/3', b'407/14')):
            with self.subTest(bad=bad):
                self.assertEqual(analyze(rows + bad)['invalid_destination_rows'], 1)
        for main, extra in ((rows, row.replace(b'gen=718', b'gen=719')), (rows.replace(b'p=1', b'p=2'), row),
                            (rows.replace(b'p=1/0/0/0', b'p=1/82/407/3'), row),
                            (rows, row + row.replace(b'5/1', b'5/2'))):
            result = analyze(extra + main)
            self.assertEqual(result['unmatched_destination_records'], 1)
            link = result['report_processes'][0]['exit_snapshot']['sync_receive']['reply_link']
            self.assertNotIn('destination', link)

    def test_peer_requires_watchdog_and_consistent_fields(self):
        wait = (b'NX769J RWAIT n=2 pid=81 gen=79 src=2 ok=1 seen=1 miss=0 more=0 '
                b'wait=0/1/0/0/0/0/0/0 oldest=2/19200 s=19200/0')
        valid = wait + b' p=4/43/9/2'
        self.assertEqual(analyze(valid + b'\n')['unmatched_wait_records'], 1)
        for bad in (valid.replace(b'src=2', b'src=1'), valid.replace(b's=19200', b's=0'),
                    valid.replace(b' s=19200/0', b''), wait + b' p=3/43/9/2', wait + b' p=4/0/9/2',
                    wait + b' p=4/43/9/14', wait + b' p=5/0/0/0', wait + b' p=6/43/0/0',
                    wait + b' p=4/43/4294967296/2', wait + b' p=4/2147483648/9/2'):
            with self.subTest(row=bad):
                self.assertEqual(analyze(bad + b'\n')['invalid_wait_rows'], 1)

    @unittest.skipUnless(os.getenv('NX769J_REPORT_ROOT'), 'set NX769J_REPORT_ROOT to 24A446 OS APFS')
    def test_peer_uuids(self):
        launchd = 'System/Library/xpc/launchd.plist'
        symbol = 'System/Library/PrivateFrameworks/CoreSymbolication.framework/coresymbolicationd'
        paths = ['sbin/launchd', 'usr/sbin/cfprefsd', 'System/Library/CoreServices/osanalyticshelper',
                 'System/Library/CoreServices/ReportCrash', 'usr/libexec/ReportMemoryException',
                 'System/Library/PrivateFrameworks/CoreAnalytics.framework/Support/analyticsd',
                 'usr/libexec/diagnosticd', 'usr/libexec/logd', 'usr/libexec/containermanagerd',
                 'usr/libexec/lsd', 'usr/libexec/runningboardd', 'usr/libexec/securityd', 'usr/sbin/notifyd']
        rows = re.findall(r'memcmp\(id, "([^"]+)", 16\)\) return (\d+); /\* (\w+) \*/', WAITS_PATCH.read_text())
        self.assertEqual(len(rows), len(paths))
        self.assertEqual([Path(p).name for p in paths], list(PEER_IMAGES[1:]))
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(['7z', 'x', '-bb0', '-o' + tmp, os.environ['NX769J_REPORT_ROOT'], launchd, symbol, *paths],
                           stdout=subprocess.DEVNULL, check=True, timeout=90)
            registry = (Path(tmp) / launchd).read_bytes()
            self.assertEqual(hashlib.sha256(registry).hexdigest(),
                             '81561bec7c7caa78c9bb1764085786e298dd49d549ec465a3af39ec97f24880b')
            jobs = plistlib.loads(registry)['LaunchDaemons']
            daemon = jobs['/System/Library/LaunchDaemons/com.apple.coresymbolicationd.plist']
            self.assertEqual(daemon['ProgramArguments'], ['/' + symbol])
            self.assertIn('NX_REPORT_PATH("/' + symbol + '")', REPORT_PATCH.read_text())
            binary = (Path(tmp)/symbol).read_bytes()
            self.assertEqual(hashlib.sha256(binary).hexdigest(),
                             '48a63ff528da6f46d8f652846d33e9cbb921973d28683beb232a61258753038d')
            block = REPORT_PATCH.read_text().split('const uint8_t symbol[16] = {', 1)[1].split('};', 1)[0]
            uuid = bytes(int(n, 16) for n in re.findall(r'0x[0-9a-f]{2}', block))
            self.assertEqual(len(uuid), 16)
            self.assertIn(struct.pack('<II', 0x1b, 24) + uuid, binary[:16384])
            services = re.findall(r'NX_REPORT_SERVICE\("([^"]+)"\) \? (\d+)', WAITS_PATCH.read_text())
            owners = ['osanalytics.osanalyticshelper']*3 + [
                'ReportCrash', 'ReportMemoryException', 'cfprefsd.xpc.daemon', 'cfprefsd.xpc.daemon.system',
                'analyticsd', 'diagnosticd', 'tailspind', 'powerd', 'powerd', 'usernotificationsd',
                'coresymbolicationd', 'ReportSystemMemory', 'diagnosticservicesd', 'metrickitd',
                'metrickitd', 'crash_mover', 'OTATaskingAgent', 'photos.ImageConversionService',
                'photos.VideoConversionService']
            self.assertEqual(len(services), len(owners))
            self.assertEqual(len({key for key, _ in services}), len(DEST_SERVICES) - 1)
            for i, ((key, index), owner) in enumerate(zip(services, owners), 1):
                self.assertEqual(int(index), i)
                matches = [job for job in jobs.values() if 'com.apple.' + key in job.get('MachServices', {})]
                self.assertEqual([j['Label'] for j in matches], ['com.apple.' + owner])
                self.assertFalse(matches[0].get('Disabled'))
                self.assertNotIn('_LimitLoadToDeviceTree', matches[0])
            for i, (path, (literal, index, label)) in enumerate(zip(paths, rows), 1):
                self.assertEqual((int(index), label), (i, PEER_IMAGES[i]))
                binary = (Path(tmp) / path).read_bytes()
                self.assertEqual(binary[:4], b'\xcf\xfa\xed\xfe')
                pos = 32
                for _ in range(struct.unpack_from('<I', binary, 16)[0]):
                    command, size = struct.unpack_from('<II', binary, pos)
                    if command == 0x1b:
                        self.assertEqual(binary[pos+8:pos+24], bytes.fromhex(literal.replace('\\x', '')))
                        break
                    pos += size
                else:
                    self.fail('No LC_UUID in ' + path)

    def test_sync_age_requires_one_complete_waiter(self):
        lifecycle = (b'NX769J REPORT exec n=2 route=4 pid=81 gen=79 status=0x0 ticks=19200\n'
                     b'NX769J REPORT exit n=2 route=4 pid=81 gen=79 status=0x4b00 ticks=19219200\n')
        old = (b'NX769J RWAIT n=2 pid=81 gen=79 src=2 ok=1 seen=3 miss=0 more=0 '
               b'wait=0/1/0/0/0/0/0/1 oldest=0/19200000')
        wait = old + b' s=9600000/3'
        def snapshot(line):
            return analyze(lifecycle + line + b'\n')['report_processes'][0].get('exit_snapshot')

        self.assertNotIn('sync_receive', snapshot(old))
        self.assertNotIn('sync_receive', snapshot(old + b' s=0/0'))
        self.assertEqual(snapshot(wait)['sync_receive'],
                         dict(off_cpu_ticks=9600000, off_cpu_ms=500, timeout_requested=True,
                              timer_armed=True, off_cpu_percent_of_lifetime=50))
        skew = old.replace(b'19200000', b'19200100') + b' s=19200001/0'
        self.assertNotIn('off_cpu_percent_of_lifetime', snapshot(skew)['sync_receive'])
        self.assertIsNone(snapshot(wait + b'\n' + wait.replace(b'/3', b'/1')))
        for bad in (wait.replace(b'0/1/0', b'0/0/0'), wait.replace(b'0/1/0', b'0/2/0'),
                    wait.replace(b'miss=0', b'miss=1'), wait.replace(b'seen=3 miss=0 more=0', b'seen=16 miss=0 more=1'),
                    old + b' s=0/2', old + b' s=1/4', old + b' s=19200001/0',
                    old + b' s=18446744073709551616/1'):
            with self.subTest(bad=bad):
                self.assertIsNone(snapshot(bad))

    def test_waits_require_matching_receiver(self):
        pair = (b'NX769J REPORT exec n=2 route=2 pid=81 gen=79 status=0x0 ticks=50000\n'
                b'NX769J REPORT exit n=2 route=2 pid=81 gen=79 status=0x4b00 ticks=2450000000\n')
        wait = (b'NX769J RWAIT n=2 pid=81 gen=79 src=2 ok=1 seen=1 miss=0 more=0 '
                b'wait=0/1/0/0/0/0/0/0 oldest=2/19200\n')
        for before, after in ((pair.replace(b'route=2', b'route=1'), wait),
                              (pair.replace(b'0x4b00', b'0x9'), wait),
                              (pair, wait.replace(b'pid=81', b'pid=80')),
                              (pair, wait.replace(b'gen=79', b'gen=78')),
                              (pair, wait + wait.replace(b'src=2', b'src=1'))):
            report = analyze(before + after)
            self.assertEqual(report['unmatched_wait_records'], 1)
            self.assertNotIn('exit_snapshot', report['report_processes'][0])
        for first, second in [(b'src=2', b'src=3'), (b'ok=1', b'ok=0'), (b'seen=1', b'seen=17'),
                              (b'miss=0', b'miss=1'), (b'more=0', b'more=1'),
                              (b'oldest=2', b'oldest=15'), (b'19200', b'18446744073709551616')]:
            report = analyze(pair + wait.replace(first, second))
            self.assertEqual(report['invalid_wait_rows'], 1)
            self.assertEqual(report['report_processes'][0]['exit_code'], 75)

    @unittest.skipUnless(os.getenv('NX769J_WAITS_XNU'), 'set NX769J_WAITS_XNU to R339 release-src')
    def test_applies_after_lifecycle(self):
        xnu = Path(os.environ['NX769J_WAITS_XNU'])
        paths = ['bsd/kern/kern_exec.c', TASK]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for path in paths:
                (root/path).parent.mkdir(parents=True)
                (root/path).write_bytes((xnu/path).read_bytes())
            cmd = ['git', '-c', 'core.autocrlf=false', 'apply', '--whitespace=error-all']
            env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(root.parent))
            subprocess.run([*cmd, WAITS_PATCH], cwd=root, env=env, check=True)
            self.assertIn('NX769J RWAIT n=', (root/TASK).read_text())
            self.assertIn('NX769J REPORT %s n=', (root/paths[0]).read_text())
            subprocess.run([*cmd, '-R', WAITS_PATCH], cwd=root, env=env, check=True)
            for path in paths:
                self.assertEqual((root/path).read_bytes(), (xnu/path).read_bytes())


if __name__ == '__main__':
    unittest.main()
