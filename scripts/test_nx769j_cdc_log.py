"""Exercise the selected 24A446 formatter with simulated BSD and CDC sinks."""
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import tempfile
import unittest


LOG = runpy.run_path(str(Path(__file__).with_name('nx769j_cdc_log.py')))
PROFILE = dict(UNIXNU_IPSW_BUILD='24A446', UNIXNU_XNU_ARCH='arm64e',
               UNIXNU_IOS_VERSION='27.0', XNU_RESIDENT_IO='1', NX769J_ORDERLY_EDL='1',
               NX769J_CDC_LOG_PACKET='1')

HOST = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdarg.h>
#include <string.h>
#include <stddef.h>
#define TRUE true
#define DEVELOPMENT 1
#define TOLOGLOCKED 16
#define TOLOG 4
#define TOCONS 1
#define TOTTY 2
#define TOSTR 8
#define putchar nx_test_putchar
static bool enable_dklog_serial_output;
static char console[4096], cdc[4096], msgbuf[4096];
static unsigned cons, wire, stored, writes, max_size;
static int drop;
static char *msgbufp=msgbuf;
static const char *debugger_panic_str=NULL;
struct tty { int opaque; };
static struct tty *copy_constty(void) {return NULL;}
static struct tty *set_constty(struct tty *t) {return t;}
static int tty_islocked(struct tty *t) {(void)t;return 0;}
static void ttyfree_locked(struct tty *t) {(void)t;}
static void ttyfree(struct tty *t) {(void)t;}
static int tputchar(int c,struct tty *t) {(void)t;return c;}
static bool preemption_enabled(void) {return false;}
bool IOSystemStateAOT(void) {return false;}
static void log_putc(char c) {msgbuf[stored++]=c;}
static void log_putc_locked(char *buf,char c) {assert(buf==msgbuf);log_putc(c);}
static void console_write_char(char c) {console[cons++]=c;}
void nx769j_cdc_console(const char *p,unsigned n) {
    assert(n && n<=512 && wire+n<=sizeof(cdc));
    if(n>max_size)max_size=n;
    ++writes;
    if(drop){--drop;return;}
    memcpy(cdc+wire,p,n);wire+=n;
}
static void __doprnt(const char *fmt,va_list args,void (*send)(int,void *),void *state,int base,int log){
    (void)args;assert(base==10 && log);
    while(*fmt)send(*fmt++,state);
}
'''

CASES = r'''
static bool body(bool driverkit,const char *fmt, ...){
    va_list ap;
    va_start(ap,fmt);
    bool rc=vprintf_log_locked(fmt,ap,driverkit);
    va_end(ap);
    assert(nx_cdc_line.used==0);
    return rc;
}
static void reset(void){
    assert(!nx_cdc_line.used);
    wire=cons=stored=writes=max_size=drop=enable_dklog_serial_output=0;
}
int main(void){
    const char stamp[]="[  118.217894]: ";
    const char cost[]="NX769J COST seq=477 us=118217893 q=64 cold=0 compile=0 lock=0 drain=0 scheduled=0 shadow=0 writer=1042 timeout=0\n";
    assert(!printf_log_locked(false,stamp));
    assert(!writes && stored==strlen(stamp));
    assert(body(false,cost));
    assert(writes==1 && !cons && wire==stored && wire==strlen(cost)+strlen(stamp));
    assert(!memcmp(msgbuf,cdc,stored) && !memcmp(cdc+strlen(stamp),cost,strlen(cost)));
    for(unsigned n=0;n<=2048;n++){
        reset();
        char msg[2049];memset(msg,'x',n);msg[n]=0;
        assert(!printf_log_locked(false,stamp) && !body(false,msg));
        assert(!cons && wire==stored && stored==strlen(stamp)+n && !memcmp(msgbuf,cdc,wire));
        assert(writes==(wire+511)/512 && max_size<=512);
    }
    reset();
    assert(body(false,"a\r\177\nb\n"));
    assert(stored==4 && wire==4 && writes==2 && !memcmp(cdc,"a\nb\n",4));
    reset();
    assert(!printf_log_locked(false,stamp));
    drop=1;
    assert(body(false,"dropped\n") && !body(false,"next"));
    assert(wire==4 && !memcmp(cdc,"next",4) && stored==strlen(stamp)+12);
    reset();
    assert(!printf_log_locked(false,stamp));
    enable_dklog_serial_output=true;
    assert(body(true,"driver"));
    assert(wire==strlen(stamp) && cons==7 && !memcmp(console,"driver\n",7));
    assert(stored==wire+cons && !memcmp(cdc,msgbuf,wire));
    reset();
    assert(body(true,"driver") && wire==7 && !cons && writes==1);
    struct putchar_args direct={.flags=TOLOG};
    putchar('!',&direct);
    assert(writes==2 && wire==8 && cdc[7]=='!' && stored==8);
    putchar(0,&direct);
    assert(writes==2 && stored==8);
    return 0;
}
'''


class Packet(unittest.TestCase):
    def test_profile(self):
        self.assertFalse(LOG['enabled']({}))
        self.assertTrue(LOG['enabled'](PROFILE))
        for k in PROFILE:
            with self.assertRaises(ValueError):
                LOG['enabled'](dict(PROFILE, **{k: 'wrong'}))

    def test_reject_other_caller(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / 'bsd/kern/subr_prf.c'
            f.parent.mkdir(parents=True)
            g = Path(d) / 'libkern/os/log.c'
            g.parent.mkdir(parents=True)
            f.write_bytes(b'wrong')
            g.write_bytes(b'wrong')
            with self.assertRaises(ValueError):
                LOG['stage'](f, Path(d))
            self.assertFalse((Path(d) / f.name).exists())

    @unittest.skipUnless(os.getenv('TREE'), 'requires the resolved Resident tree')
    def test_pinned_formatter(self):
        src = Path(os.environ['TREE']) / '.cache/xnu-work/bsd/kern/subr_prf.c'
        cc = os.getenv('CC') or shutil.which('cc')
        with tempfile.TemporaryDirectory() as temp:
            path = LOG['stage'](src, Path(temp))
            with self.assertRaises(FileExistsError):
                LOG['stage'](src, Path(temp))
            source = path.read_text()
            definitions = source[source.index('struct putchar_args {'):source.index('static void snprintf_func(int, void *);')]
            output = source[source.index('void\nputchar(int c, void *arg)'):source.index('#if CONFIG_VSPRINTF')]
            binary = Path(temp) / 'log'
            subprocess.run([cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-UNDEBUG',
                            *shlex.split(os.getenv('CFLAGS', '')), '-x', 'c', '-', '-o', binary],
                           input=HOST+definitions+output+CASES, text=True, check=True)
            subprocess.run([binary], check=True, timeout=5)


if __name__ == '__main__':
    unittest.main()
