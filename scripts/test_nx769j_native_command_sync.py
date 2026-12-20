"""Behavioral checks for the R65 NativeMetal command queue and event delta."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

PATCH = (Path(__file__).resolve().parents[1] / "patches/nativemetal/ios27" /
         "0023-ios27-command-sync.patch")


def lines():
    return "\n".join(line[1:] for line in PATCH.read_text(encoding="utf-8").splitlines()
                     if line.startswith((" ", "+")) and not line.startswith("+++"))


def between(text, left, right):
    start = text.index(left)
    return text[start:text.index(right, start)]


def build_and_run(program, objc=False):
    cc = shutil.which("clang++") or shutil.which("g++")
    if not cc:
        raise unittest.SkipTest("C++ compiler required")
    with tempfile.TemporaryDirectory() as temp:
        source = Path(temp) / ("sync.mm" if objc else "sync.cpp")
        source.write_text(program, encoding="utf-8")
        binary = Path(temp) / "sync"
        flags = ["-fobjc-arc", "-framework", "Foundation"] if objc else []
        subprocess.run([cc, "-std=c++20", *flags, str(source), "-o", str(binary)], check=True)
        subprocess.run([str(binary)], timeout=15, check=True)


class CommandSync(unittest.TestCase):
    def test_slot_balance_and_retirement(self):
        text = lines()
        take = between(text, "const bool submitter =", "    cb->_device =")
        finish = between(text, "if (_nxHeldSlot) {", "    if (fpNotifyComplete)")
        abandon = between(text, "if (_nxHeldSlot) dispatch", "    if (_committedShadow")
        check = between(text, "if (!fenceRetired && wrc", "\n")
        retirement = between(text, "_gpuFenceRetired = fenceRetired;", "\n")
        # Keep the patch's exact admission, ownership transfer, release and
        # error guards. The host emulates scheduling without a Metal device.
        take = (take.replace("(__bridge const void *)self", "this")
                .replace("[self _isOnSubmitQueue]", "onSubmit")
                .replace("[[NMV2CommandBuffer alloc] init]", "make()"))
        build_and_run(r"""
#include <cassert>
#define nil nullptr
struct Gate { int count, waits; };
enum { DISPATCH_TIME_NOW = 0, DISPATCH_TIME_FOREVER = 1, NM_V2_OK=0, NM_V2_ERR_FAULT=-5 };
static int dispatch_semaphore_wait(Gate *gate,int when) {
    if (!gate->count) { gate->waits+=when; return 1; }
    gate->count--;
    return 0;
}
static void dispatch_semaphore_signal(Gate *gate) { ++gate->count; }
struct NMV2CommandBuffer {
    Gate *_nxHeldSlot = nullptr;
    bool _gpuFenceRetired = false;
    int complete(int wrc,bool fenceRetired) {
""" + check + "\n" + retirement + "\n" + finish + r"""
        return wrc;
    }
    ~NMV2CommandBuffer() {
""" + abandon + r"""
    }
};
struct Queue {
    Gate gate{1,0};
    Gate *_nxSlots = &gate;
    const void *tNMV2ActiveSubmitQueue = nullptr;
    bool onSubmit=false, failure=false;
    NMV2CommandBuffer *make() { return failure ? nullptr : new NMV2CommandBuffer; }
    NMV2CommandBuffer *take() {
""" + take + r"""
        return cb;
    }
};
int main() {
    Queue q;
    q.failure=true;
    assert(!q.take() && q.gate.count==1);
    q.failure=false;
    auto *a=q.take();
    assert(a && q.gate.count==0);
    q.onSubmit=true;
    assert(!q.take() && !q.gate.waits);
    q.onSubmit=false;
    q.tNMV2ActiveSubmitQueue=&q;
    assert(!q.take() && !q.gate.waits);
    q.tNMV2ActiveSubmitQueue=nullptr;
    assert(!q.take() && q.gate.waits==1);
    assert(a->complete(0,false)==NM_V2_ERR_FAULT && !a->_gpuFenceRetired);
    auto *b=q.take();
    assert(b && q.gate.count==0);
    delete a;
    assert(q.gate.count==0);
    assert(b->complete(0,true)==0 && b->_gpuFenceRetired);
    delete b;
    assert(q.gate.count==1);
    auto *c=q.take();
    assert(c && c->complete(-7,false)==-7 && !c->_gpuFenceRetired);
    delete c;
    for(int i=0;i<130;i++) {
        auto *abandoned=q.take();
        assert(abandoned && q.gate.count==0);
        delete abandoned;
        assert(q.gate.count==1);
    }
}
""")

    def test_queue_descriptor_and_unsupported_paths(self):
        patch = lines()
        self.assertIn("q->_nxSlots = dispatch_semaphore_create((long)maxCount)", patch)
        self.assertIn("[nq setCompletionQueue:custom]", patch)
        self.assertIn("if (maxCount > (NSUInteger)NSIntegerMax) return nil", patch)
        for method in ("resourceStateCommandEncoder", "accelerationStructureCommandEncoder"):
            self.assertIn(f"return [self {method}];", patch)
            self.assertIn(f"){method}WithDescriptor:", patch)
            body = between(patch, ")" + method + " {", "\n}")
            self.assertIn("return nil;", body)
            self.assertIn("NM_V2_NOTE_UNSUPPORTED", body)

    def test_event_time_and_local_notifications(self):
        text = lines()
        self.assertIn("[self _nxAdvanceSharedValue:iosVal publish:NO]", text)
        self.assertIn("if (publish && _eventRes.cpu_ptr)", text)
        self.assertIn("if (publish && _ioSurfaceSharedEvent &&", text)
        self.assertIn("waitUntilSignaledValue:value timeoutMS:milliseconds]", text)
        self.assertIn("if (milliseconds == 0ULL) return NO;", text)
        self.assertIn("return met || observed >= value;", text)
        if sys.platform == "darwin":
            # Exercise the exact event path using a local IOSurface stand-in.
            body = between(text, "if ([self signaledValue] >= value)", "    if (milliseconds == UINT64_MAX)")
            build_and_run(r"""
#import <Foundation/Foundation.h>
#include <cassert>
@protocol NMV2IOSurfaceSharedEventProtocol
- (BOOL)waitUntilSignaledValue:(uint64_t)value timeoutMS:(uint64_t)ms;
@end
@interface Shared : NSObject <NMV2IOSurfaceSharedEventProtocol> {
@public
    Shared *_ioSurfaceSharedEvent;
    uint64_t current, last;
    BOOL raced;
}
@end
@implementation Shared
- (uint64_t)signaledValue { return _ioSurfaceSharedEvent ? _ioSurfaceSharedEvent->current : current; }
- (BOOL)waitUntilSignaledValue:(uint64_t)value timeoutMS:(uint64_t)milliseconds {
""" + body + r"""
    last = milliseconds;
    if (raced) current = value;
    return NO;
}
@end
int main() {
    @autoreleasepool {
        Shared *ev=[Shared new], *native=[Shared new];
        ev->_ioSurfaceSharedEvent=native;
        assert([ev waitUntilSignaledValue:0 timeoutMS:5] && native->last==0);
        assert(![ev waitUntilSignaledValue:3 timeoutMS:0] && native->last==0);
        assert(![ev waitUntilSignaledValue:3 timeoutMS:UINT64_MAX-1]);
        assert(native->last==UINT64_MAX-1);
        native->raced=YES;
        assert([ev waitUntilSignaledValue:UINT64_MAX timeoutMS:11] && native->last==11);
        assert([ev waitUntilSignaledValue:UINT64_MAX timeoutMS:0]);
    }
}
""", objc=True)


if __name__ == "__main__":
    unittest.main()
