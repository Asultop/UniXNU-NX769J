"""Check successful Mach-O activation diagnostics for the 24A446 poster bundles."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


PATCH = Path(__file__).resolve().parents[1] / 'patches/xnu-12377/nx769j-resident-poster-exec.patch'
TEXT = PATCH.read_text(encoding='utf-8')
ADDED = '\n'.join(line[1:] for line in TEXT.splitlines()
                  if line.startswith('+') and not line.startswith('+++'))
HELPER, HOOK = ADDED.split('\n#endif\n', 1)
CC = shutil.which('clang') or shutil.which('cc') or shutil.which('gcc')


STUB = r'''
#include <stdint.h>
#include <string.h>
#include <stdio.h>
#define EXECUTABLE_KEY "executable_path="
#define VATTR_IS_SUPPORTED(v, a) ((v)->supported & a##_bit)
enum { va_fileid_bit=1, va_linkid_bit=2, va_parentid_bit=4, va_nlink_bit=8 };
struct vnode_attr {
    unsigned supported;
    uint64_t va_fileid, va_linkid, va_parentid;
    unsigned va_nlink;
};
struct image_params { const char *ip_strings; const struct vnode_attr *ip_vattr; };
typedef struct proc { const char *p_name; int pid; } *proc_t;
static int boot_arg;
#define proc_getpid(p) ((p)->pid)
#define PE_parse_boot_argn(key, dst, size) (*(dst) = boot_arg, boot_arg >= 0)
'''


CASES = r'''
#define EXT EXECUTABLE_KEY "/System/Library/ExtensionKit/Extensions/"
#define CLOCK "ClockPosterExtension.appex/ClockPosterExtension"
#define OTHER EXECUTABLE_KEY "/System/Library/PrivateFrameworks/ClockPoster.framework/PlugIns/"
int main(void) {
    struct vnode_attr attrs = {15, 178871, 178871, 178870, 2};
    struct image_params image = {EXT CLOCK, &attrs};
    struct proc task = {"ClockPosterExtension", 309};
    for (boot_arg = -1; boot_arg <= 2; ++boot_arg)
        if (boot_arg != 1) activate(&task, &image, 0);
    boot_arg = 1;
    activate(&task, &image, 1);
    image.ip_strings = NULL;
    activate(&task, &image, 0);
    image.ip_strings = EXECUTABLE_KEY "/private/var/hidden/" CLOCK;
    activate(&task, &image, 0);
    image.ip_strings = EXT CLOCK ".backup";
    activate(&task, &image, 0);
    image.ip_strings = EXT CLOCK;
    task.p_name = "CollectionsPoster";
    activate(&task, &image, 0);
    task.p_name = "ClockPosterExtension";
    image.ip_vattr = NULL;
    activate(&task, &image, 0);
    image.ip_vattr = &attrs;
    for (int i=0; i<20; ++i) activate(&task, &image, 0);
    // Both Clock paths share file and parent IDs on the original image.
    image.ip_strings = OTHER CLOCK;
    task.pid = 342;
    activate(&task, &image, 0);
    attrs.supported = va_fileid_bit;
    attrs.va_fileid = UINT64_C(0x100000001);
    activate(&task, &image, 0);
    attrs = (struct vnode_attr){15, 178942, 178942, 178941, 1};
    image.ip_strings = EXT "CollectionsPoster.appex/CollectionsPoster";
    task.p_name = "CollectionsPoster";
    task.pid = 350;
    activate(&task, &image, 0);
}
'''


class PosterExec(unittest.TestCase):
    def test_series_and_success_path(self):
        series = PATCH.with_name('series').read_text().splitlines()
        self.assertEqual(series.count(PATCH.name), 1)
        self.assertGreater(series.index(PATCH.name), series.index('nx769j-resident-persona.patch'))
        self.assertEqual(TEXT.count('--- a/'), 1)
        self.assertIn('+++ b/bsd/kern/kern_exec.c', TEXT)
        self.assertRegex(TEXT, r'if \(!error\) nx769j_poster_exec\(p, imgp\);\n\+#endif\n \tgoto done;\n\n badtoolate:')
        self.assertFalse(re.search(r'\b(vnode_\w+|copyin\w*|vn_getpath\w*|namei|VFS_VGET)\s*\(', ADDED))
        self.assertNotIn('%s', ADDED)
        self.assertNotIn('%p', ADDED)

    @unittest.skipUnless(CC, 'C compiler required')
    def test_route_identity_bounds_and_release_build(self):
        source = STUB + HELPER + '\n#endif\n' + r'''
static void activate(proc_t p, const struct image_params *imgp, int error) {
    (void)p; (void)imgp; (void)error;
''' + HOOK + '\n}\n' + CASES
        with tempfile.TemporaryDirectory() as work:
            src = Path(work) / 'poster.c'
            exe = Path(work) / 'poster.exe'
            src.write_text(source, encoding='ascii')
            for resident, debug, development in ((1, 1, 0), (1, 0, 1), (1, 0, 0), (0, 1, 1)):
                with self.subTest(resident=resident, debug=debug, development=development):
                    subprocess.run([CC, '-std=c11', '-Wall', '-Wextra', '-Werror',
                                    f'-DNX769J_RESIDENT_IO={resident}', f'-DDEBUG={debug}',
                                    f'-DDEVELOPMENT={development}', str(src), '-o', str(exe)], check=True)
                    rows = subprocess.check_output([str(exe)], text=True).splitlines()
                    if not resident or not (debug or development):
                        self.assertEqual(rows, [])
                        self.assertNotIn(b'NX769J POSTER', exe.read_bytes())
                        continue
                    self.assertEqual(rows, [
                        'NX769J POSTER exec=1 pid=309 fileid=178871 parentid=178870 linkid=178871 nlink=2'
                    ] * 8 + [
                        'NX769J POSTER exec=2 pid=342 fileid=178871 parentid=178870 linkid=178871 nlink=2',
                        'NX769J POSTER exec=2 pid=342 fileid=4294967297 parentid=0 linkid=0 nlink=0',
                        'NX769J POSTER exec=3 pid=350 fileid=178942 parentid=178941 linkid=178942 nlink=1',
                    ])


if __name__ == '__main__':
    unittest.main()
