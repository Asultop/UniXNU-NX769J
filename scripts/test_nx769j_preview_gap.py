"""Check the exact CPU1 report path against DWC3's partial queue behavior."""
from pathlib import Path
import os
import shlex
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
USB = Path(os.getenv("NX769J_USB_SOURCE", ROOT / "package/usb"))


def fixture():
    text = (ROOT / "firmware/early-cdc/Observer.c").read_text()
    return r"""
#include <assert.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include "Nx769jEarlyConsole.h"
#include "Dwc3.c"
#include "Nx769jEdl.c"
static struct dwc3 controller;
static struct dwc3 *const dev = &controller;
static uint32_t seen,tail;
static const char *checkpoint(unsigned i){(void)i;return "check";}
static void barrier(void *ignored){(void)ignored;}
""" + text[text.index("static void emit("):text.index("static void edl_trace_call(")] + text[
        text.index("static void text_block("):text.index("/* Single poll owner.")] + r"""
static struct nx_early_console m;
static const char marker[]="\r\nNX769J EARLY dropped=0x0000000000000137\r\n";
enum {N=sizeof(marker)-1};
static void begin(unsigned room,unsigned head,uint32_t cursor){
    memset(dev,0,sizeof(*dev));
    dev->initialized=1;
    dev->tx_head=head;
    dev->tx_tail=(head+room)%TX_BYTES;
    dev->tx_used=TX_BYTES-room;
    tail=cursor;
    m.head=tail+NX_EARLY_BYTES+0x137;
}
static void expect(unsigned start, const char *text,unsigned n){
    for(unsigned i=0;i<n;++i)assert(dev->tx[(start+i)%TX_BYTES]==(unsigned char)text[i]);
}
int main(int argc,char **argv){
    _Static_assert(N==43,"fixed gap marker");
    memset(m.text,'x',sizeof(m.text));
    if(argc==2 && !strcmp(argv[1],"measure")){
        const unsigned slots[]={0,16,17,18,39,42,43};
        for(unsigned i=0;i<sizeof(slots)/sizeof(slots[0]);++i){
            begin(slots[i],0,0);report(&m);
            printf("room=%u written=%u discarded=%llu cursor_advance=%u\n",
                   slots[i],dev->tx_head,(unsigned long long)dev->dropped,tail);
        }
        return 0;
    }
    for(unsigned pass=0;pass<2;++pass){
        const unsigned start=pass?TX_BYTES-7:0;
        const uint32_t initial=pass?UINT32_MAX-12:7;
        for(unsigned room=0;room<=N+1024;++room){
            begin(room,start,initial);
            report(&m);
            if(room<N){
                assert(tail==initial && dev->tx_head==start && dev->tx_used==TX_BYTES-room);
                assert(!dev->dropped);
                // Additional overwrite is included once, only after room returns.
                ++m.head;
                dev->tx_tail=dev->tx_head;dev->tx_used=0;
                report(&m);
                expect(start,"\r\nNX769J EARLY dropped=0x0000000000000138\r\n",N);
                assert(tail==initial+0x138+512 && dev->tx_used==N+512 && !dev->dropped);
                continue;
            }
            expect(start,marker,N);
            unsigned bytes=room>=N+1024?512:0;
            assert(tail==initial+0x137+bytes && !dev->dropped);
            assert(dev->tx_used==TX_BYTES-room+N+bytes);
            assert(dev->tx_head==(start+N+bytes)%TX_BYTES);
        }
        begin(TX_BYTES,start,initial);
        m.head=tail+NX_EARLY_BYTES;
        report(&m);
        assert(tail==initial+512 && dev->tx_used==512 && !dev->dropped);
        for(unsigned i=0;i<512;++i)assert(dev->tx[(start+i)%TX_BYTES]=='x');
        for(unsigned n=0;n<=4097;++n){
            const unsigned room=((n+511u)&~511u)+512;
            begin(room-1,start,initial);
            m.head=initial+n;
            orderly_tail(&m);
            assert(tail==initial && !dev->dropped && dev->tx_head==start);
            begin(room,start,initial);
            m.head=initial+n;
            orderly_tail(&m);
            const unsigned copied=n<=4096?n:0;
            assert(tail==initial+copied && !dev->dropped);
            assert(dev->tx_used==TX_BYTES-room+copied && TX_BYTES-dev->tx_used>=512);
            assert(dev->tx_head==(start+copied)%TX_BYTES);
        }
        // R359 got the first block but lost the suffix of the final line.
        const char stop[]="NX769J UFS STOP state=0x1e5b drain=1 idle=1 transfer_error=0 sync_ok=1\n";
        begin(TX_BYTES,start,initial);
        m.head=initial+460+sizeof(stop)-1;
        for(unsigned j=0;j<sizeof(stop)-1;++j)
            m.text[(initial+460+j)&(NX_EARLY_BYTES-1)]=stop[j];
        report(&m);
        assert(tail==initial+512 && tail!=m.head);
        orderly_tail(&m);
        assert(tail==m.head && dev->tx_used==460+sizeof(stop)-1);
        expect(start+460,stop,sizeof(stop)-1);
        orderly_tail(&m);
        assert(dev->tx_used==460+sizeof(stop)-1 && !dev->dropped);
        memset(m.text,'x',sizeof(m.text));
    }
    puts("PASS 2136 gap cases, 16392 bounded tail cases and two split final lines");
}
"""


class PreviewGap(unittest.TestCase):
    def test_whole_marker_before_advancing_cursor(self):
        cc = os.getenv("CC") or shutil.which("clang") or shutil.which("gcc")
        if not cc:
            self.skipTest("host C compiler required")
        with tempfile.TemporaryDirectory() as d:
            src, exe = Path(d)/"gap.c", Path(d)/"gap.exe"
            src.write_text(fixture())
            subprocess.run([cc, "-std=c11", "-O2", "-Wall", "-Werror",
                            "-DNX769J_DUAL_CDC=1", "-DNX769J_OBSERVER_USB_STATUS=1",
                            *shlex.split(os.getenv("CFLAGS","")), "-UNDEBUG",
                            "-I", str(USB), str(src), "-o", str(exe)], check=True)
            subprocess.run([str(exe),"measure"], check=True,timeout=5)
            subprocess.run([str(exe)], check=True, timeout=10)


if __name__ == "__main__":
    unittest.main()
