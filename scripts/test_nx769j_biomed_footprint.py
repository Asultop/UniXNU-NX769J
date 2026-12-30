"""Replay the XNU ledger hook with real CDC framing and synthetic balances."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

if __package__:
    from .nx769j_biomed_footprint import analyze
    from .nx769j_cdc_boot import BOOT_LEASE
else:
    from nx769j_biomed_footprint import analyze
    from nx769j_cdc_boot import BOOT_LEASE

PATCH = Path(__file__).resolve().parents[1] / 'patches/xnu-12377/nx769j-resident-biomed-footprint.patch'
MESSAGE = b'memorystatus: biomed [47] exceeded mem limit: ActiveSoft 12 MB (non-fatal)\n'
STUB = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#define NX769J_RESIDENT_IO 1
#define MACH_BSD 1
#define __arm64__ 1
#define PAGE_SIZE 4096
#define ARM_PGSHIFT 12
#define PAGE_RATIO 1
#define LEO_NO_SETTLE 1
#define KERN_SUCCESS 0
#define os_atomic_or_orig(ptr, bit, order) __atomic_fetch_or(ptr,bit,__ATOMIC_RELAXED)
enum { LEDGER_WARNING_LEVEL_WARNING, LEDGER_WARNING_LEVEL_CRITICAL, OTHER };
typedef long long ledger_amount_t;
typedef ledger_amount_t *ledger_t;
typedef int ledger_entry_id_t;
static const struct {
    int phys_footprint,phys_mem,page_table,wired_mem,internal,internal_compressed;
    int alternate_accounting,alternate_accounting_compressed,iokit_mapped;
    int purgeable_nonvolatile,purgeable_nonvolatile_compress,tagged_footprint,tagged_footprint_compressed;
    int media_footprint,media_footprint_compressed,graphics_footprint,graphics_footprint_compressed;
    int neural_footprint,neural_footprint_compressed;
} task_ledgers={0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18};
static ledger_amount_t data[19];
struct proc {const char *name;};
struct task {struct proc p; ledger_t ledger; unsigned map;};
typedef struct task *task_t;
static struct proc *get_bsdtask_info(task_t t) {return &t->p;}
static const char *proc_name_address(struct proc *p) {return p->name;}
static int proc_selfpid(void) {return 47;}
static unsigned vm_map_page_size(unsigned bytes) {return bytes;}
static int ledger_get_balance(ledger_t l,int id,int opts,ledger_amount_t *out) {
    assert(opts==LEO_NO_SETTLE && id>=0 && id<19);
    *out=l[id]; return 0;
}
static int ledger_get_lifetime_max(ledger_t l,int id,int opts,ledger_amount_t *out) {
    assert(id==0 && opts==LEO_NO_SETTLE); *out=l[id]+4096; return 0;
}
'''

MAIN = r'''
    struct task task={{"biomed-helper"},data,4096};
    event(&task,true,false,LEDGER_WARNING_LEVEL_WARNING);
    task.p.name="biomed";
    event(&task,false,false,LEDGER_WARNING_LEVEL_CRITICAL);
    event(&task,true,true,LEDGER_WARNING_LEVEL_WARNING);
    event(&task,true,false,OTHER);
    data[1]=25000000;
    data[2]=524288;
    data[3]=16384;
    data[5]=131072;
    data[6]=4096;
    data[7]=8192;
    for (int i=8;i<19;i++) data[i]=4096;
    for (int i=0;i<2;i++) {
        data[4]=(10+2*i)*1048576;
        data[0]=data[4]+524288+131072-4096-8192+11*4096;
        for (int j=0;j<3;j++) event(&task,true,false,i);
    }
    return 0;
}
'''


class BiomedFootprint(unittest.TestCase):
    def test_original_limit_alone_is_not_a_snapshot(self):
        result = analyze(MESSAGE * 2)
        self.assertEqual(result['active_soft'], [{'pid': 47, 'limit_mib': 12}])
        self.assertEqual(result['snapshots'], [])
        with self.assertRaisesRegex(ValueError, 'one boot'):
            analyze(BOOT_LEASE * 2)

    def test_kernel_callback_and_replay(self):
        compiler = os.environ.get('CC') or shutil.which('gcc') or shutil.which('clang')
        if not compiler:
            self.skipTest('C compiler required')
        patch = PATCH.read_text(encoding='utf-8')
        blocks = patch.split('\n@@ ')[1:]
        hook, call = ['\n'.join(s[1:] for s in block.splitlines() if s.startswith('+')) for block in blocks]
        source = STUB + hook + r'''
static void event(task_t task,bool is_active,bool is_fatal,int warning) {
    const ledger_amount_t enforced_limit=12LL<<20;
    const bool is_warning=warning==LEDGER_WARNING_LEVEL_WARNING;
''' + call + '\n}\nint main(void) {\n' + MAIN
        with tempfile.TemporaryDirectory() as tmp:
            src, exe = Path(tmp)/'test.c', Path(tmp)/'test.exe'
            src.write_text(source, encoding='utf-8')
            subprocess.run([compiler, '-std=c11', '-Wall', '-Wextra', '-Werror', src, '-o', exe],
                           check=True, timeout=30)
            data = subprocess.check_output([exe], timeout=10).replace(b'\r', b'')
        self.assertEqual(len(data.splitlines()), 10)
        self.assertLess(max(map(len, data.splitlines())), 160)
        interleaved = data.replace(b'after=', b'af\r\nNX769J WD ACK 12345678\r\nter=')
        result = analyze(interleaved + data + MESSAGE)
        self.assertEqual(result['transport']['echoes'], 10)
        before, after = result['snapshots']
        self.assertFalse(before['crossed'])
        self.assertTrue(after['crossed'] and after['native_4k'] and after['limit_12_mib'])
        self.assertEqual(before['residual_bytes'], 0)
        self.assertEqual(after['residual_bytes'], 0)
        self.assertGreater(after['above_limit_bytes'], 0)
        self.assertLess(before['above_limit_bytes'], 0)
        self.assertEqual(after['components_bytes']['internal'], (12 << 20) - 4096)
        self.assertEqual(after['components_bytes']['compressed'], 131072 - 8192)
        for damaged in [data.replace(b'missing=0', b'missing=1'),
                        data + data.replace(b'ratio=1', b'ratio=4'),
                        data.replace(b'BIOME TAG', b'BIOME dropped'),
                        data.replace(b'after=', b'after=1')]:
            for sample in analyze(damaged)['snapshots']:
                self.assertNotIn('residual_bytes', sample)
        mismatch = analyze(data.replace(b'map=4096', b'map=16384'))['snapshots'][0]
        self.assertFalse(mismatch['native_4k'])
        orphaned = analyze(data.replace(b'INT pid=47', b'INT pid=49'))
        self.assertTrue(all(row['missing_rows'] for row in orphaned['snapshots']))


if __name__ == '__main__':
    unittest.main()
