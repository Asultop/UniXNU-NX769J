"""Exercise the actual resident MCM result classifier with synthetic messages."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

PATCH = Path(__file__).resolve().parents[1] / 'patches/xnu-12377/nx769j-resident-mcm-result.patch'
HEADER = r'''
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <stdio.h>
#include <assert.h>
typedef struct {
    char *dctx_uhdr, *dctx_udata;
    uint32_t dctx_uhdr_size, dctx_udata_size;
} ikm_deflate_context_t;
static const char *name;
void proc_selfname(char *dst, int n) { snprintf(dst,n,"%s",name); }
'''
CASES = r'''
static void put(char *data, const char *key, int64_t num) {
    unsigned kind = 0x3000;
    strcpy(data,key);
    size_t k = (strlen(key)+4)&~3U;
    memcpy(data+k,&kind,4);
    memcpy(data+k+4,&num,8);
}
int main(void) {
    char buffer[288]={0};
    ikm_deflate_context_t d={buffer,NULL,288,0};
    name="containermanagerd";
    buffer[23]=0x40;
    put(buffer+44,"Command",39);
    put(buffer+80,"ContainerClass",10);
    put(buffer+112,"Explicit",18);
    strcpy(buffer+140,"sensitive_path_not_in_logs");
    put(buffer+180,"PersonaKernelID",203);
    strcpy(buffer+216,"com.apple.containermanager.primary-persona");
    nx_mcm_result(&d);
    name="other";
    nx_mcm_result(&d);
    name="lsd";
    nx_mcm_result(&d);
    buffer[23]=0x20;
    d.dctx_uhdr_size=24;
    d.dctx_udata=buffer+24;
    d.dctx_udata_size=264;
    memset(buffer+24,0,264);
    for(unsigned i=0;i<80;i++) nx_mcm_result(&d);
    strcpy(buffer+28,"ReplyContainerSet");
    nx_mcm_result(&d);
    memset(buffer+24,0,264);
    put(buffer+28,"ReplyError",21);
    put(buffer+80,"ErrorType",17);
    put(buffer+140,"ErrorCode",2);
    nx_mcm_result(&d);
    d.dctx_udata_size=16385;
    nx_mcm_result(&d);
    d.dctx_uhdr_size=23;
    nx_mcm_result(&d);
    for (int i=0;i<265;i++) {
        int out=-1;
        bool ok=nx_mcm_field(buffer+24,i,"ReplyError",11,&out);
        assert(ok == (i>=15));
        assert(out == (i>=28?21:-1));
    }
    put(buffer+28,"ReplyError",65536);
    int val=-1;
    assert(nx_mcm_field(buffer+24,264,"ReplyError",11,&val) && val==-1);
    d.dctx_uhdr_size=24;
    d.dctx_udata_size=264;
    for(unsigned i=0;i<100;i++) nx_mcm_result(&d);
}
'''


class McmResult(unittest.TestCase):
    def test_delivery(self):
        added = '\n'.join(row[1:] for row in PATCH.read_text().splitlines()
                          if row.startswith('+') and not row.startswith('+++'))
        self.assertIn('msgr->msgr_recv_name != MSGR_PSEUDO_RECEIVE', added)
        self.assertNotIn('copyin(', added)
        self.assertNotIn('%s', added)
        self.assertEqual((PATCH.parent/'series').read_text().splitlines().count(PATCH.name), 1)
        cc = os.environ.get('CC') or shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('C compiler unavailable')
        source = added.split('extern void proc_selfname', 1)[1].split('#endif', 1)[0]
        with tempfile.TemporaryDirectory() as td:
            src = Path(td)/'check.c'
            exe = Path(td)/'check.exe'
            src.write_text(HEADER+'extern void proc_selfname'+source+CASES)
            subprocess.run([cc, '-std=c11', '-Wall', '-Wextra', '-Werror', str(src), '-o', str(exe)], check=True)
            lines = subprocess.check_output([exe], text=True).splitlines()
        self.assertEqual(len(lines), 41)
        self.assertIn('rx=1 n=264 cmd=39 cls=10', lines[0])
        self.assertIn('session=203 explicit=18 primary=1', lines[0])
        self.assertIn('rx=0 n=264 cmd=-1 cls=-1 set=1 err=0', lines[1])
        self.assertIn('set=0 err=1 status=21 type=17 code=2', lines[2])
        self.assertNotIn('sensitive', ''.join(lines))


if __name__ == '__main__':
    unittest.main()
