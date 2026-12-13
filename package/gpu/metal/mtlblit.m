// Standalone 20F66 probe. No MSL compiler or embedded shader library required.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <objc/runtime.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#if NX769J_QUARTZ_PROBE
#include "mtltest_qc_replay.h"
#endif
#if NX769J_XPROC_PROBE
#import "mtlshare.h"
#endif
#if NX769J_AIR_PROBE
int nx769j_air_probe(id<MTLDevice> device, id<MTLCommandQueue> queue, int fd);
#endif

static int console;
#define LOG(...) dprintf(console, "MTLBLIT: " __VA_ARGS__)

static int probe(void)
{
    LOG("start\n");
    id<MTLDevice> device = MTLCreateSystemDefaultDevice();
    if (!device) {
        LOG("FAIL no device\n");
        return 1;
    }
    const char *name = object_getClassName(device);
    LOG("device %s class %s\n", device.name.UTF8String, name);
    if (strcmp(name, "NativeBridgeMetalDevice")) {
        LOG("FAIL unexpected device\n");
        return 1;
    }
    id<MTLCommandQueue> queue = [device newCommandQueue];
    if (!queue) {
        LOG("FAIL no queue\n");
        return 1;
    }
    LOG("queue ready\n");
    enum { length = 65536, start = 4096, count = 16384, copy = 32768 };
    id<MTLBuffer> source = [device newBufferWithLength:length options:MTLResourceStorageModeShared];
    id<MTLBuffer> target = [device newBufferWithLength:length options:MTLResourceStorageModeShared];
    if (!source.contents || !target.contents || source.contents == target.contents) {
        LOG("FAIL shared buffers\n");
        return 1;
    }
    memset(source.contents, 0xa5, length);
    memset(target.contents, 0x5a, length);
    id<MTLCommandBuffer> cmd = [queue commandBuffer];
    id<MTLBlitCommandEncoder> blit = [cmd blitCommandEncoder];
    if (!blit) {
        LOG("FAIL no blit encoder\n");
        return 1;
    }
    [blit fillBuffer:source range:NSMakeRange(start, count) value:0x37];
    [blit copyFromBuffer:source sourceOffset:start toBuffer:target destinationOffset:copy size:count];
    [blit endEncoding];
    LOG("commit fill+copy\n");
    [cmd commit];
    [cmd waitUntilCompleted];
    if (cmd.status != MTLCommandBufferStatusCompleted || cmd.error) {
        LOG("FAIL status %lu error %ld\n", (unsigned long)cmd.status, (long)cmd.error.code);
        return 1;
    }
    const uint8_t *s = source.contents, *d = target.contents;
    unsigned fillErrors = 0, copyErrors = 0, guards = 0;
    for (unsigned i = 0; i < length; ++i) {
        if (i >= start && i < start + count) fillErrors += s[i] != 0x37;
        else guards += s[i] != 0xa5;
        if (i >= copy && i < copy + count) copyErrors += d[i] != 0x37;
        else guards += d[i] != 0x5a;
    }
    int failed = fillErrors || copyErrors || guards;
    LOG("%s completed bytes %u fill_wrong %u copy_wrong %u guard_changed %u\n",
        failed ? "FAIL" : "PASS", count, fillErrors, copyErrors, guards);
#if NX769J_AIR_PROBE
    if (!failed) failed = nx769j_air_probe(device, queue, console);
#endif
#if NX769J_QUARTZ_PROBE
    if (!failed) {
        // Bound first-use specialization and all three GPU waits, not just submission.
        alarm(30);
        failed = qcReplay(device, queue, console, "MTLQC: ");
        alarm(0);
    }
#endif
    return failed;
}

int main(int argc, char **argv)
{
    @autoreleasepool {
        console = open("/dev/console", O_WRONLY);
        if (console < 0) console = STDERR_FILENO;
        @try {
#if NX769J_XPROC_PROBE
            if (argc != 1) {
                if (argc != 4 || strcmp(argv[1], NX769J_READER)) return 2;
                return nx769j_reader(argv[2], argv[3], console);
            }
#endif
            return probe();
        } @catch (NSException *exception) {
            LOG("FAIL exception %s\n", exception.name.UTF8String);
            return 1;
        }
    }
}
