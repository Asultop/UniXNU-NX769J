"""Compile the opt-in 24A446 SpringBoard argument adapter from the standalone patch."""
from pathlib import Path
import os
import shlex
import shutil
import subprocess
import tempfile
import unittest


PATCH = Path(__file__).resolve().parents[1] / 'patches/xnu-12377/nx769j-resident-clock-appearance.patch'

STUBS = r"""
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <limits.h>
#define NCARGS 262144
#define EXECUTABLE_KEY "executable_path="
#define IMGPF_INTERPRET 8
#define SB EXECUTABLE_KEY "/System/Library/CoreServices/SpringBoard.app/SpringBoard"
struct nameidata { struct { const char *cn_nameptr; size_t cn_namelen; } ni_cnd; };
struct image_params {
    const char *ip_strings;
    char *ip_startargv, *ip_endargv, *ip_strendp;
    int ip_flags, ip_argc, ip_envc, ip_argspace, ip_strspace;
    struct nameidata *ip_ndp;
};
static int mode;
#if defined(NX769J_RESIDENT_IO) && NX769J_RESIDENT_IO && (DEVELOPMENT || DEBUG)
static int PE_parse_boot_argn(const char *name, unsigned *out, size_t len) {
    assert(!strcmp(name, "nx769j-plain-clock") && len == sizeof(*out));
    if (mode < 0) return 0;
    *out = (unsigned)mode;
    return 1;
}
#endif
"""

CASES = r"""
}
static void run(int test) {
    char bytes[512], old[512];
    const char original[] = "SpringBoard\0-Original\0YES";
    const char environment[] = "FIRST=test\0SECOND=a long value with spaces and punctuation -key other\0THIRD=end";
    const char addition[] = "-SBDisallowGlassTime\0YES";
    const char *extra = NULL;
    struct nameidata nd = {{"SpringBoard",11}};
    struct image_params p = {
        .ip_strings=SB, .ip_startargv=bytes+16, .ip_argc=3,
        .ip_envc=3, .ip_argspace=240, .ip_strspace=296, .ip_ndp=&nd,
    };
    memset(bytes, 0x6f, sizeof(bytes));
    memcpy(p.ip_startargv, original, sizeof(original));
    p.ip_endargv = p.ip_startargv + sizeof(original);
    int ptr = 8;
    mode = 1;
    switch (test) {
        case 0: break;
        case 1: mode = -1; break;
        case 2: mode = 0; break;
        case 3: mode = 2; break;
        case 4: p.ip_strings=SB "Helper"; break;
        case 5: p.ip_strings=EXECUTABLE_KEY "/System/Library/DataClassMigrators/SpringBoard.migrator/SpringBoard"; break;
        case 6: p.ip_strings=NULL; break;
        case 7: p.ip_ndp=NULL; break;
        case 8: nd.ni_cnd.cn_nameptr=NULL; break;
        case 9: nd.ni_cnd.cn_nameptr="SpringBoarf"; break;
        case 10: nd.ni_cnd.cn_namelen=10; break;
        case 11: p.ip_flags=IMGPF_INTERPRET; break;
        case 12: ptr=4; break;
        case 13: extra="-SBDisallowGlassTime"; break;
        case 14: extra="--SBDisallowGlassTime=NO"; break;
        case 15: extra="--"; break;
        case 16: p.ip_strspace=(int)sizeof(addition)+6; break;
        case 17: p.ip_argspace=(int)sizeof(addition)+22; break;
        case 18: p.ip_argc=0; break;
        case 19: p.ip_argc=2; break;
        case 20: p.ip_argc=4; break;
        case 21: p.ip_argc=INT_MAX; break;
        case 22: p.ip_endargv[-1]='!'; break;
        case 23: p.ip_argspace=(int)sizeof(addition)+23; p.ip_strspace=(int)sizeof(addition)+7; break;
        case 24: p.ip_envc=0; break;
        case 25: p.ip_strings=EXECUTABLE_KEY "/Applications/Preferences.app/Preferences"; break;
        default: assert(0);
    }
    if (extra) {
        memcpy(p.ip_endargv,extra,strlen(extra)+1); p.ip_endargv+=strlen(extra)+1; ++p.ip_argc;
        memcpy(p.ip_endargv,"NO",3); p.ip_endargv+=3; ++p.ip_argc;
    }
    const int envbytes = p.ip_envc ? (int)sizeof(environment) : 0;
    memcpy(p.ip_endargv, environment, envbytes);
    p.ip_strendp = p.ip_endargv + envbytes;
    struct image_params oldp;
    memcpy(&oldp, &p, sizeof(p));
    memcpy(old, bytes, sizeof(bytes));
    invoke(&p, ptr);
    if ((test != 0 && test != 23 && test != 24) ||
        !NX769J_RESIDENT_IO || !(DEVELOPMENT || DEBUG)) {
        assert(!memcmp(bytes,old,sizeof(bytes)) && !memcmp(&p,&oldp,sizeof(p)));
        return;
    }
    assert(p.ip_startargv==oldp.ip_startargv && p.ip_argc==oldp.ip_argc+2 && p.ip_envc==oldp.ip_envc);
    const int size=(int)sizeof(addition);
    assert(p.ip_strspace==oldp.ip_strspace-size && p.ip_argspace==oldp.ip_argspace-size-16);
    assert(p.ip_endargv==oldp.ip_endargv+size && p.ip_strendp==oldp.ip_strendp+size);
    assert(!memcmp(bytes,old,oldp.ip_endargv-bytes));
    assert(!memcmp(oldp.ip_endargv,addition,sizeof(addition)));
    assert(!memcmp(p.ip_endargv,environment,envbytes));
    assert(!memcmp(p.ip_strendp,old+(p.ip_strendp-bytes),sizeof(old)-(p.ip_strendp-bytes)));
}
int main(void) {
    for (int i=0; i<26; ++i) run(i);
}
"""


class ClockAppearance(unittest.TestCase):
    def test_exact_process_and_argv_env_accounting(self):
        text = PATCH.read_text(encoding="utf8")
        self.assertIn('Align the tail of the combined argv+envv area', text)
        chunks = text.split('@@\n')
        self.assertEqual(len(chunks), 3)
        helper, hook = ['\n'.join(s[1:] for s in part.splitlines() if s.startswith('+'))
                        for part in chunks[1:]]
        invoke = 'static void invoke(struct image_params *imgp, int new_ptr_size) {\n' \
                 '    (void)imgp; (void)new_ptr_size;\n'
        compiler = os.getenv('CC') or shutil.which('cc') or shutil.which('gcc')
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'clock.c'
            binary = source.with_suffix('.exe')
            source.write_text('\n'.join([STUBS, helper, invoke, hook, CASES]), encoding='ascii')
            for resident, development, debug in [(1, 1, 0), (1, 0, 1), (1, 0, 0), (0, 1, 1)]:
                with self.subTest(config=(resident, development, debug)):
                    subprocess.run([compiler, '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
                                    *shlex.split(os.getenv('CFLAGS', '')), '-UNDEBUG',
                                    f'-DNX769J_RESIDENT_IO={resident}', f'-DDEVELOPMENT={development}',
                                    f'-DDEBUG={debug}', str(source), '-o', str(binary)], check=True)
                    rows = subprocess.check_output([str(binary)], text=True, timeout=10)
                    expected = 3 if resident and (development or debug) else 0
                    self.assertEqual(rows.splitlines(), ['NX769J CLOCK SpringBoard plain=1 argc=5'] * expected)


if __name__ == '__main__':
    unittest.main()
