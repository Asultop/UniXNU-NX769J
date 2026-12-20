"""Verify the NativeMetal AIR reflection and descriptor overlay."""
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "patches/nativemetal/ios27/0022-ios27-pipeline-api.patch"
TEXT = PATCH.read_text(encoding="utf-8")
POST = "\n".join(s[1:] for s in TEXT.splitlines() if s.startswith((" ", "+")) and not s.startswith("+++"))
ADDED = "\n".join(s[1:] for s in TEXT.splitlines() if s.startswith("+") and not s.startswith("+++"))


def method(signature):
    start = ADDED.index("- (" + signature)
    return ADDED[start:ADDED.index("\n}", start) + 2]


class PipelineAPI(unittest.TestCase):
    def test_shared_argument_layout_and_snapshot(self):
        self.assertEqual(POST.count("nm_air_metallib_inspect_argument_buffer("), 1)
        self.assertEqual(POST.count("return nx_new_air_encoder("), 2)
        self.assertIn("(inspected.slot_count && !inspected.slots)", POST)
        self.assertIn("layoutIndex:0u", POST)
        resolver = POST.split("auto make = ^", 1)[1].split("};", 1)[0]
        self.assertIn("nx_new_air_encoder(dev, mlData, fnName, index, fcBuf)", resolver)
        self.assertNotIn("self", resolver)
        self.assertIn("if (validConstants)", ADDED)
        self.assertIn("arg->_type != MTLArgumentTypeBuffer", ADDED)
        self.assertIn("arg->_nxBindingDevice = _device;", ADDED)

    def test_snapshot_before_async_dispatch(self):
        self.assertEqual(ADDED.count("descriptor = [descriptor copy];"), 5)
        self.assertEqual(ADDED.count("constantValues = [constantValues copy];"), 2)
        self.assertIn("descriptor.constantValues = [descriptor.constantValues copy];", ADDED)
        for snap in re.finditer(r"(?:descriptor|constantValues) = \[(?:descriptor|constantValues) copy\];", POST):
            self.assertIn("nm_v2_dispatch_async_compile(^{", POST[snap.end():snap.end() + 155])
        self.assertLess(ADDED.index("nvFn = nm_v2_clone_compiled_function(nvFn)"),
                        ADDED.index("nvFn->_nxBinaryID = 0;"))

    def test_no_binary_identity_until_codegen(self):
        key = ADDED.index("nvFn->_nxBinaryID = nm_v2_next_trace_id();")
        for required in ("MTLFunctionOptionCompileToBinary", "MTLFunctionOptionPipelineIndependent",
                         "nm_v2_compile_air_function(", "if (!nvFn->_ir3Bytecode.length)"):
            self.assertLess(ADDED.index(required), key)
        self.assertEqual(ADDED.count("fn->_nxBinaryID = src->_nxBinaryID;"), 2)
        self.assertEqual(ADDED.count("linked->_nxBinaryID == fn->_nxBinaryID"), 2)
        self.assertIn("_function->_nxBinaryID : _globalTraceObjectID", ADDED)
        self.assertIn("dispatch_semaphore_create(kNXCompileLimit)", ADDED)
        self.assertEqual(ADDED.count("cacheKey = nx_binary_cache_key(cacheKey,"), 3)
        self.assertIn("if (sel == @selector(maximumConcurrentCompilationTaskCount)) continue;", ADDED)

    @unittest.skipUnless(sys.platform == "darwin", "Objective-C runtime required")
    def test_device_dispatch_on_mock_reflections_and_compiled_functions(self):
        # Exercise the injected methods under ARC on a Mac. The fake reflection
        # factory distinguishes instances and checks the forwarded index.
        start = ADDED.index("static NSString *nx_binary_cache_key")
        key_helper = ADDED[start:ADDED.index("\n}", start) + 2]
        source = r"""
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <cassert>
@interface NMV2Function : NSObject {
@public
    __weak id<MTLDevice> _device;
    MTLFunctionType _functionType;
    uint64_t _nxBinaryID;
}
@end
@implementation NMV2Function
- (NSString *)name { return @"blit0"; }
@end
@interface NMV2FunctionHandle : NSObject <MTLFunctionHandle> {
@public
    __weak id<MTLDevice> _device;
    NMV2Function *_function;
    MTLFunctionType _functionType;
    NSString *_name;
    uint64_t _globalTraceObjectID;
}
@end
@implementation NMV2FunctionHandle
- (NSString *)name { return _name; }
- (MTLFunctionType)functionType { return _functionType; }
- (id<MTLDevice>)device { return _device; }
""" + method("MTLResourceID)gpuResourceID") + r"""
@end
""" + key_helper + r"""
@interface NMV2Argument : NSObject {
@public
    __weak id<MTLDevice> _nxBindingDevice;
    MTLArgumentType _type;
    NSUInteger _index;
    id<MTLArgumentEncoder> (^_nxMakeEncoder)(id<MTLDevice>, uint32_t);
}
@end
@implementation NMV2Argument
@end
@interface Device : NSObject
@end
@implementation Device
""" + "\n".join([re.search(r"static constexpr NSUInteger kNXCompileLimit = \d+;", ADDED)[0],
                          method("NSUInteger)maximumConcurrentCompilationTaskCount"),
                          method("id<MTLArgumentEncoder>)newArgumentEncoderWithBufferBinding:"),
                          method("id<MTLFunctionHandle>)functionHandleWithFunction:")]) + r"""
@end
int main() {
    @autoreleasepool {
        id<MTLDevice> dev = (id)[Device new], foreign = (id)[Device new];
        assert([(Device *)dev maximumConcurrentCompilationTaskCount] == kNXCompileLimit);
        NMV2Argument *a = [NMV2Argument new];
        a->_nxBindingDevice = dev;
        a->_type = MTLArgumentTypeBuffer;
        a->_index = 12;
        assert(![dev newArgumentEncoderWithBufferBinding:(id)a]);
        __block int calls = 0;
        a->_nxMakeEncoder = ^id<MTLArgumentEncoder>(id<MTLDevice> d, uint32_t i) {
            assert(d == dev && i == 12);
            ++calls;
            return (id)[NSObject new];
        };
        assert(![dev newArgumentEncoderWithBufferBinding:(id)[NSObject new]]);
        assert(![foreign newArgumentEncoderWithBufferBinding:(id)a]);
        id first = [dev newArgumentEncoderWithBufferBinding:(id)a];
        id second = [dev newArgumentEncoderWithBufferBinding:(id)a];
        assert(first && second && first != second);
        a->_index = NSUIntegerMax;
        assert(![dev newArgumentEncoderWithBufferBinding:(id)a]);
        a->_index = 12;
        a->_type = MTLArgumentTypeTexture;
        assert(![dev newArgumentEncoderWithBufferBinding:(id)a]);
        assert(calls == 2);
        NMV2Function *fn = [NMV2Function new];
        fn->_device = dev;
        assert(![(Device *)dev functionHandleWithFunction:(id)fn]);
        assert([nx_binary_cache_key(@"p", 'c', fn, @[]) isEqualToString:@"p"]);
        fn->_nxBinaryID = 113;
        assert([nx_binary_cache_key(@"p", 'c', fn, @[]) isEqualToString:@"p:c=113"]);
        assert([nx_binary_cache_key(@"p", 'v', nil, @[fn]) isEqualToString:@"p:v0=113"]);
        NSArray *linked = @[[NMV2Function new], fn];
        assert([nx_binary_cache_key(@"p", 'f', nil, linked) isEqualToString:@"p:f1=113"]);
        assert(![(Device *)foreign functionHandleWithFunction:(id)fn]);
        id<MTLFunctionHandle> h1 = [(Device *)dev functionHandleWithFunction:(id)fn];
        id<MTLFunctionHandle> h2 = [(Device *)dev functionHandleWithFunction:(id)fn];
        assert(h1 && h2 && h1 != h2);
        assert(h1.gpuResourceID._impl == 113 && h2.gpuResourceID._impl == 113);
    }
}
"""
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / "dispatch"
            subprocess.run(["xcrun", "--sdk", "macosx", "clang++", "-fobjc-arc", "-std=c++20",
                            "-Wno-deprecated-declarations", "-Wno-unguarded-availability-new",
                            "-framework", "Foundation", "-framework", "Metal", "-x", "objective-c++",
                            "-", "-o", str(exe)], input=source, text=True, check=True)
            subprocess.run([str(exe)], check=True, timeout=10)


if __name__ == "__main__":
    unittest.main()
