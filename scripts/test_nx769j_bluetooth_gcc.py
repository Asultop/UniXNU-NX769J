"""Run the staged 24A446 UART14 vote code against independent register lifetimes."""
from pathlib import Path
from hashlib import sha256
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import nx769j_bluetooth_gcc as gcc
else:
    import nx769j_bluetooth_gcc as gcc

ROOT = Path(__file__).resolve().parents[1]
STUB = """typedef struct IOLock IOLock;
IOLock *IOLockAlloc(void);
void IOLockFree(IOLock *);
void IOLockLock(IOLock *);
void IOLockUnlock(IOLock *);
"""
CASES = r'''
#define main original_vote_test
#include "Sm8650GccTests.c"
#undef main
int main(int argc, char **argv) {
    assert(argc==2);
    volatile uint32_t a=0, b=0, *regs[]={&a,&b};
    unsigned n=0;
    const uint32_t peers[]={0,1u<<4,1u<<5,1u<<6,1u<<7,1u<<8,1u<<9,1u<<17,
                            1u<<25,1u<<26,1u<<27,1u<<28,1u<<16};
    for (uint32_t old=0;old<16;old++) for(unsigned i=0;i<13;i++) {
        volatile uint32_t *current=regs[n&1], *other=regs[1-(n&1)];
        const uint32_t foreign=1u<<14;
        *current=old|foreign;
        *other=0x40e;
        assert(sm8650_geni_uart14_vote(current,true));
        assert(sm8650_geni_uart14_vote(current,true));
        assert(!sm8650_geni_uart14_vote(other,false) && *other==0x40e);
        assert(!sm8650_geni_uart14_vote(other,true) && *other==0x40e);
        assert(*current==(foreign|0x40f));
        *current|=peers[i];
        assert(sm8650_geni_uart14_vote(current,false));
        const unsigned expected=foreign|peers[i]|((i && i!=12)?15u:old);
        assert(*current==expected);
        *current|=0x400;
        assert(sm8650_geni_uart14_vote(current,false) && *current==(expected|0x400));
        assert(!sm8650_geni_uart14_vote(current,true) && *current==(expected|0x400));
        ++n;
    }
    a=0;
    assert(n==208 && sm8650_geni_uart14_vote(&a,true));
    const uint32_t loss=argv[1][0]=='1' ? UINT32_MAX : 0xf;
    a=loss;
    assert(!sm8650_geni_uart14_vote(&a,false) && a==loss);
    a=0x40f;
    assert(!sm8650_geni_uart14_vote(&a,true) && !sm8650_geni_uart14_vote(&a,false) && a==0x40f);
    printf("PASS %u UART14 lifetimes, terminal loss %x\n",n,loss);
    return 0;
}
'''


class Uart14(unittest.TestCase):
    def test_checked_private_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            for pin in ('REVISION', 'ORIGINAL', 'PATCH', 'RESULT'):
                with self.subTest(pin=pin), patch.object(gcc, pin, '0'*len(getattr(gcc, pin))):
                    with self.assertRaises(ValueError):
                        gcc.stage(ROOT, tmp)
            path, receipt = gcc.stage(ROOT, tmp)
            self.assertEqual(receipt['output_sha256'], sha256(path.read_bytes()).hexdigest())
            self.assertEqual((path, receipt), gcc.stage(ROOT, tmp))
            path.write_bytes(b'previous build')
            with self.assertRaisesRegex(ValueError, 'existing'):
                gcc.stage(ROOT, tmp)
            self.assertEqual(path.read_bytes(), b'previous build')

    def test_reacquisition_and_conflicts(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            path, _ = gcc.stage(ROOT, d)
            (d/'IOKit').mkdir()
            (d/'IOKit/IOLocks.h').write_text(STUB)
            (d/'cycle.c').write_text(CASES)
            flags = ['-std=c11', '-Wall', '-Wextra', '-Werror', '-O1', '-UNDEBUG']
            if os.getenv('NX769J_DRIVER_SANITIZERS') == '1':
                flags += ['-fsanitize=address,undefined', '-fno-sanitize-recover=all', '-no-pie']
            subprocess.run([os.getenv('CC', 'cc'), *flags, '-I', ROOT/gcc.SOC/gcc.KIT,
                            '-I', ROOT/'package/tests', '-I', d, path, d/'cycle.c', '-o', d/'cycle'],
                           check=True, timeout=45)
            for mode in ('0', '1'):
                subprocess.run([d/'cycle', mode], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
