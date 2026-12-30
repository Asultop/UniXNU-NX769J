"""Exercise the board's actual notification and close paths with mock ports."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

DISPLAY = Path(__file__).resolve().parents[1] / 'package/display'

STUBS = r"""
#include <cassert>
#include <cstdint>
#include <cstring>
#define bzero(p,n) memset(p,0,n)
#define __unused __attribute__((unused))
#define NX769J_RESIDENT_IO 1
#define SWEET_FB_NOTIFY_TYPES 8
#define MACH_PORT_NULL 0
using mach_port_t=unsigned;
using UInt32=unsigned;
using IOReturn=int;
using io_user_reference_t=uint64_t;
using mach_vm_address_t=uint64_t;
using OSAsyncReference64=uint64_t[8];
enum { kIOReturnSuccess, kIOReturnBadArgument, kIOReturnNotOpen,
       kIOUserNotifyOptionCanDrop };
static bool locked;
static unsigned rejects;
static const char *caller="backboardd";
static void IOLog(const char *s,unsigned type) {
    assert(!locked && !strcmp(s,"NX769J NOTIFY72 backboardd rejected=%u\n"));
    assert(type>=8 && type<32 && !(rejects & (1u<<type)));
    rejects|=1u<<type;
}
static void IOLog(const char *,const char *,unsigned,const char *) {}
static unsigned released[8], removes, closes, calls, dest;
static void IOLockLock(void *) { assert(!locked); locked=true; }
static void IOLockUnlock(void *) { assert(locked); locked=false; }
static void releaseNotificationPort(unsigned p) {
    assert(p && p<8 && !locked);
    ++released[p];
}
static void setAsyncReference64(uint64_t *r,unsigned port,uint64_t callback,
                                uint64_t context,void *) {
    assert(locked && callback==55 && context==99);
    r[0]=port;
}
static void sendAsyncResult64WithOptions(uint64_t *r,int,uint64_t *v,unsigned n,int) {
    assert(locked && n==6 && v[0]==4 && v[1]==3 && v[2]==2 && v[3]==1);
    assert(v[4]==160000 && !v[5]);
    dest=r[0]; ++calls;
}
struct Panel {
    void *fLock=nullptr;
    uint64_t fVsyncPeriod=160000;
    void removeClient(void *) { assert(!locked); ++removes; }
};
struct IOMobileFramebufferUserClient {
    Panel *fFB=nullptr;
    void *fTask=nullptr;
    mach_port_t fPorts[8]{};
    bool fNotificationsClosed=false;
    uint64_t fFunc[8]{},fRefcon[8]{};
    void terminate() { assert(!locked); ++closes; }
    IOReturn clientClose();
    IOReturn registerNotificationPort(mach_port_t,UInt32,io_user_reference_t);
    void notify(uint32_t,const uint64_t *,uint32_t);
    IOReturn subscribe(uint64_t type, uint64_t fn,unsigned count=4,bool missing=false) {
        const uint64_t in[]={fn,99,type,0};
        struct Args { unsigned scalarInputCount; const uint64_t *scalarInput; } a{count,missing?nullptr:in};
        auto *args=&a;
        IOReturn ret=kIOReturnSuccess;
        enum { kSweetFBNotifications=72 };
        switch(72) {
"""

CASES = r"""
int main() {
    Panel panel;
    Panel *fb=&panel;
    uint64_t count=0x300000004ULL,now=0x100000002ULL;
    // VALUES
    IOMobileFramebufferUserClient c;
    assert(c.registerNotificationPort(7,5,0)==kIOReturnNotOpen);
    c.fFB=fb;
    auto send=[&](unsigned type) {
        IOLockLock(nullptr); c.notify(type,values,6); IOLockUnlock(nullptr);
    };
    assert(c.subscribe(8,55)==kIOReturnBadArgument);
    caller="other";
    assert(c.subscribe(9,55)==kIOReturnBadArgument);
    caller="backboardd";
    assert(c.subscribe(9,55,2)==kIOReturnBadArgument);
    assert(c.subscribe(9,55,4,true)==kIOReturnBadArgument);
    assert(c.subscribe(UINT64_MAX,55)==kIOReturnBadArgument);
    assert(c.subscribe(32,55)==kIOReturnBadArgument && rejects==(1u<<8));
    assert(c.subscribe(9,55)==kIOReturnBadArgument);
    assert(c.subscribe(9,55)==kIOReturnBadArgument);
    assert(c.subscribe(31,55)==kIOReturnBadArgument);
    assert(rejects==((1u<<8)|(1u<<9)|(1u<<31)));
    assert(c.registerNotificationPort(7,8,0)==kIOReturnBadArgument);
    assert(c.registerNotificationPort(1,0,0)==0 && c.subscribe(0,55)==0);
    send(5); assert(!calls);
    assert(c.registerNotificationPort(2,5,0)==0 && c.subscribe(5,55)==0);
    send(5); assert(calls==1 && dest==2);
    send(0); assert(calls==2 && dest==1);
    assert(c.registerNotificationPort(2,5,0)==0 && released[2]==1);
    assert(c.registerNotificationPort(3,5,0)==0 && released[2]==2);
    assert(!released[1] && !released[3]);
    assert(c.subscribe(5,0)==0);
    send(5); send(8); assert(calls==2);
    assert(c.registerNotificationPort(0,5,0)==0 && released[3]==1);
    assert(c.subscribe(5,55)==0);
    send(5); assert(calls==2);
    assert(c.registerNotificationPort(1,5,0)==0);
    assert(c.clientClose()==0 && c.clientClose()==0);
    assert(released[1]==2 && released[2]==2 && released[3]==1 && !released[7]);
    assert(closes==1 && removes==1 && !locked);
    assert(c.registerNotificationPort(7,5,0)==kIOReturnNotOpen);
    assert(c.subscribe(5,55)==kIOReturnNotOpen);
    send(5); assert(calls==2 && !locked && !released[7]);
}
"""


class DisplayNotification(unittest.TestCase):
    def test_independent_ports_and_close(self):
        fb = (DISPLAY / 'SweetFramebuffer.cpp').read_text()
        methods = fb[fb.index('IOReturn\nIOMobileFramebufferUserClient::clientClose'):
                     fb.index('static Nx769jSelectorLog sweet_fb_logged')]
        subscribe = fb[fb.index('case kSweetFBNotifications:'):fb.index('case kSweetFBSwapWait:')]
        values = fb[fb.index('uint64_t values[6] = {'):]
        values = values[:values.index('};') + 2]
        program = STUBS + subscribe + '}return ret;} };\n' + methods + CASES.replace('// VALUES', values)
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'notifications.cpp'
            binary = source.with_suffix('.exe')
            source.write_text('#define proc_selfname(p,n) ((void)strncpy(p,caller,(n)-1))\n'
                              + program)
            cxx = os.getenv('CXX') or shutil.which('clang++') or shutil.which('g++')
            subprocess.run([cxx, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                            str(source), '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True)


if __name__ == '__main__':
    unittest.main()
