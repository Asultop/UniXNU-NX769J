"""Exercise the executable-path policy added to the existing GPU open grant."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class AppGrantTests(unittest.TestCase):
    def test_paths_and_vnode_lifetime(self):
        text = (ROOT / 'patches/xnu-12377/nx769j-gpu-app-grants.patch').read_text()
        added = '\n'.join(line[1:] for line in text.splitlines()
                          if line.startswith('+') and not line.startswith('+++'))
        start = added.index('static bool nx769j_gpu_app_path(')
        end = added.index('\n}', added.index('static bool nx769j_gpu_app_open(')) + 2
        functions = added[start:end]
        source = r'''
#include <cassert>
#include <cstring>
using vnode_t = void *;
const char *strnstr(const char *p,const char *needle,size_t n) {
    const size_t length=strlen(needle);
    for(size_t i=0;i<n && p[i];++i)
        if(length<=n-i && !strncmp(p+i,needle,length)) return p+i;
    return nullptr;
}
struct IOService { bool gpu=true; void *metaCast(const char *) { return gpu?this:nullptr; } };
const char *test_path="/Applications/Preferences.app/Preferences";
int gets=0, put_count=0, get_error=0;
bool no_vnode=false, unterminated=false;
void *current_proc() { return nullptr; }
vnode_t proc_getexecutablevnode(void *) { ++gets; return no_vnode?nullptr:(void *)1; }
int vn_getpath_fsenter(vnode_t, char *out,int *length) {
    if(unterminated) { memset(out,'x',*length); return 0; }
    strcpy(out,test_path); *length=strlen(out)+1; return get_error;
}
void vnode_put(vnode_t node) { assert(node); ++put_count; }
''' + functions + r'''
int main() {
    const char *yes[]={"/Applications/Preferences.app/Preferences",
        "/Applications/Weather.app/PlugIns/WeatherWidget.appex/WeatherWidget",
        "/System/Applications/Foo.app/Foo", "/System/Cryptexes/OS/Applications/Foo.app/Foo",
        "/private/var/containers/Bundle/Application/UUID/Foo.app/Foo",
        "/var/containers/Bundle/Application/UUID/Foo.app/Foo",
        "/System/Library/ExtensionKit/Extensions/GPUExtension.appex/GPUExtension"};
    const char *no[]={"", "/usr/bin/Foo", "/tmp/Foo.app/Foo", "/ApplicationsFake/Foo.app/Foo",
        "/Applications/.app/Foo", "/Applications/Foo.app/", "/Applications/Foo.app",
        "/System/Library/Elsewhere/Foo.appex/Foo"};
    for(auto path:yes) assert(nx769j_gpu_app_path(path));
    for(auto path:no) assert(!nx769j_gpu_app_path(path));
    assert(!nx769j_gpu_app_path(nullptr));
    IOService service;
    assert(nx769j_gpu_app_open(&service) && gets==1 && put_count==1);
    service.gpu=false; assert(!nx769j_gpu_app_open(&service) && gets==1);
    service.gpu=true; get_error=1;
    assert(!nx769j_gpu_app_open(&service) && put_count==2);
    get_error=0; unterminated=true;
    assert(!nx769j_gpu_app_open(&service) && put_count==3);
    no_vnode=true; assert(!nx769j_gpu_app_open(&service) && put_count==3);
}
'''
        compiler = shutil.which('clang++') or shutil.which('c++')
        if not compiler:
            self.skipTest('C++ compiler is unavailable')
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / 'app-grants.exe'
            subprocess.run([compiler, '-std=c++17', '-Wall', '-Werror', '-x', 'c++', '-', '-o', str(binary)],
                           input=source, text=True, check=True)
            subprocess.run([str(binary)], check=True)
        self.assertIn('bool app_open = false', text)
        self.assertIn('app_open && length == 9', text)
        self.assertEqual(text.count('+\tif (!native_sandbox_grant(service, true)'), 1)
        self.assertEqual(text.count('+\t\t\t    && !native_sandbox_grant(service, true)'), 1)


if __name__ == '__main__':
    unittest.main()
