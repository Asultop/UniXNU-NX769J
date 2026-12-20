"""Run the actual R68 cache under Foundation and region math under Clang."""
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
import unittest


PATCH = Path(__file__).resolve().parents[1] / "patches/nativemetal/ios27/0025-ios27-pipeline-lru.patch"
ADDED = "\n".join(row[1:] for row in PATCH.read_text().splitlines()
                  if row.startswith("+") and not row.startswith("+++"))


def exercise(code, mac=False):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)/"run"
        args = ["clang++", "-std=c++17", "-Wall", "-Werror", "-x"]
        args += ["objective-c++", "-fobjc-arc", "-framework", "Foundation"] if mac else ["c++"]
        subprocess.run(args + ["-", "-o", out], input=code, text=True, check=True)
        subprocess.run([out], check=True, timeout=15)


class Residency(unittest.TestCase):
    @unittest.skipUnless(platform.system() == "Darwin", "Foundation runtime on compiler host")
    def test_retention_and_eviction(self):
        code = ADDED.split("// NX769J pipeline residency.")[1].split("// End NX769J pipeline residency.")[0]
        exercise("#import <Foundation/Foundation.h>\n#include <cassert>\n" + code[code.index("@interface"):] + r"""
int main() {
  @autoreleasepool {
    NXPipelineCache *cache = [NXPipelineCache new];
    assert(![cache admit:@1 key:@"cs:a" capacity:2]);
    assert(![cache admit:@2 key:@"ps:b" capacity:2]);
    assert([cache[@"cs:a"] isEqual:@1]);
    NXPipelineNode *victim = [cache admit:@3 key:@"ps:c" capacity:2];
    assert([victim->value isEqual:@2] && cache.count == 2 && !cache[@"ps:b"]);
    assert(![cache admit:@4 key:@"cs:a" capacity:2] && [cache[@"cs:a"] isEqual:@1]);
    assert([((NXPipelineNode *)[cache admit:@5 key:@"cs:e" capacity:2])->value isEqual:@3]);
    assert(![cache admit:@6 key:@"x" capacity:0] && !cache[@"x"]);
    for (int i=0; i<8192; i++) {
        @autoreleasepool {
            NSString *k = [NSString stringWithFormat:@"%u", (unsigned)i];
            assert([cache[@"cs:a"] isEqual:@1]);
            [cache admit:@(i) key:k capacity:2];
            assert([cache[k] intValue]==i && cache.count==2);
        }
    }
    __weak NSObject *weak = nil;
    @autoreleasepool {
        NXPipelineCache *single = [NXPipelineCache new];
        NSObject *obj = [NSObject new];
        weak = obj;
        [single admit:obj key:@"one" capacity:1];
        obj = nil;
        assert(weak);
        NXPipelineNode *evicted = [single admit:@2 key:@"two" capacity:1];
        assert(weak && weak == evicted->value && !single[@"one"]);
    }
    assert(!weak);
  }
}
""", True)

    @unittest.skipUnless(shutil.which("clang++"), "requires Clang")
    def test_alignment_overflow_and_roundtrip(self):
        math = ADDED[ADDED.index("static bool nx_region_axis"):ADDED.index("// End NX769J region")]
        exercise(r"""
#include <cassert>
#include <stdint.h>
using NSUInteger = uint64_t;
struct MTLSize { NSUInteger width,height,depth; };
struct MTLRegion { struct { NSUInteger x,y,z; } origin; MTLSize size; };
""" + math + r"""
int main() {
    MTLSize tile{16,8,2};
    MTLRegion input[] = {{{7,8,1},{40,8,2}},{{16,8,2},{16,16,4}}}, out[2];
    nx_regions(input,out,tile,false,false,2);
    assert(out[0].origin.x==0 && out[0].size.width==3 && out[0].size.depth==2);
    nx_regions(out,out,tile,true,false,2);
    assert(out[0].size.width==48 && out[1].origin.x==16 && out[1].size.depth==4);
    nx_regions(input,out,tile,false,true,2);
    assert(out[0].origin.x==1 && out[0].size.width==1 && !out[0].size.depth);
    for (NSUInteger x=0; x<100; ++x) for (NSUInteger l=0; l<100; ++l) {
        NSUInteger a,b;
        assert(nx_region_axis(x,l,7,false,false,&a,&b));
        assert(a==x/7 && b==(l ? (x+l+6)/7-a : 0));
        assert(nx_region_axis(x,l,7,false,true,&a,&b));
        assert(a==(x+6)/7 && b==((x+l)/7>a ? (x+l)/7-a : 0));
    }
    NSUInteger a,b;
    assert(!nx_region_axis(UINT64_MAX,1,8,false,true,&a,&b));
    assert(!nx_region_axis(0,UINT64_MAX,2,true,true,&a,&b));
    assert(!nx_region_axis(0,1,0,true,false,&a,&b));
}
""")

    def test_integrated_both_pipelines(self):
        self.assertEqual(ADDED.count("[st->_pipelineCache admit:pso"), 2)
        self.assertIn("expectedKind:kNMV2ArgBufDepthStencil", ADDED)
        self.assertIn("strongSelf->_pipelineCache = [NXPipelineCache new]", ADDED)
        self.assertIn("st->_pipelineCache = [NXPipelineCache new]", ADDED)


if __name__ == "__main__":
    unittest.main()
