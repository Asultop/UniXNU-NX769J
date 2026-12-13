// Reuse one reader import while the writer changes GPU content without CPU writes.
#import "mtlshare.h"
#import <objc/runtime.h>
#include <errno.h>
#include <poll.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

extern char **environ;
static int console;
#define LOG(...) dprintf(console, "MTLXPROC: " __VA_ARGS__)

enum { width = 1125, height = 2436, stride = 4608, bytes = stride * height,
       tile = 64, readerFD = 3, frames = 3 };
// The AIR control left green pixels in this surface. Every frame must change them.
static const unsigned channels[frames] = {2, 0, 1};
static const uint32_t bgra[frames] = {0xff0000ff, 0xffff0000, 0xff00ff00};

static uint64_t nowMS(void)
{
    return clock_gettime_nsec_np(CLOCK_MONOTONIC) / 1000000;
}

// One byte per handoff. Neither stdout nor console traffic can act as an ACK.
static BOOL token(int fd, BOOL writing, uint8_t value)
{
    struct pollfd p = {fd, writing ? POLLOUT : POLLIN, 0};
    uint64_t until = nowMS() + 12000;
    for (;;) {
        uint64_t now = nowMS();
        if (now >= until) break;
        int n = poll(&p, 1, (int)(until - now));
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0 || !(p.revents & p.events)) break;
        uint8_t got = 0;
        ssize_t r = writing ? send(fd, &value, 1, MSG_DONTWAIT) : recv(fd, &got, 1, MSG_DONTWAIT);
        if (r < 0 && (errno == EINTR || errno == EAGAIN)) continue;
        if (r == 1 && (writing || got == value)) return YES;
        break;
    }
    LOG("FAIL ipc pid %d write %d token %u\n", getpid(), writing, value);
    return NO;
}

static BOOL finish(id<MTLCommandBuffer> cmd)
{
    [cmd commit];
    [cmd waitUntilCompleted];
    if (cmd.status == MTLCommandBufferStatusCompleted && !cmd.error) return YES;
    LOG("FAIL command pid %d status %lu error %ld\n", getpid(), (unsigned long)cmd.status, (long)cmd.error.code);
    return NO;
}

static id<MTLTexture> importSurface(id<MTLDevice> device, IOSurfaceRef surface, MTLTextureUsage usage)
{
    MTLTextureDescriptor *d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                                                               width:width height:height mipmapped:NO];
    d.usage = usage;
    d.storageMode = MTLStorageModeShared;
    return [device newTextureWithDescriptor:d iosurface:surface plane:0];
}

static unsigned check(const uint8_t *base, uint32_t color, unsigned *padding)
{
    unsigned wrong = 0;
    for (unsigned y = 0; y < height; ++y) {
        const uint32_t *row = (const uint32_t *)(base + y * stride);
        for (unsigned x = 0; x < width; ++x)
            wrong += row[x] != (x + y < 63 ? color : 0xff000000);
        for (unsigned x = width * 4; x < stride; ++x)
            *padding += base[y * stride + x] != 0xa5;
    }
    return wrong;
}

static BOOL readFrames(IOSurfaceRef surface)
{
    id<MTLDevice> device = MTLCreateSystemDefaultDevice();
    if (!device || strcmp(object_getClassName(device), "NativeBridgeMetalDevice") ||
        ![device.name isEqualToString:@"Turnip Adreno (TM) 750 (raytracing disabled)"]) {
        LOG("FAIL device\n");
        return NO;
    }
    id<MTLCommandQueue> queue = [device newCommandQueue];
    id<MTLTexture> source = importSurface(device, surface, MTLTextureUsageShaderRead);
    id<MTLFunction> fn = [nx769j_fixture(device, NO) newFunctionWithName:@"invert_texels"];
    NSError *error = nil;
    id<MTLComputePipelineState> pipe = fn ? [device newComputePipelineStateWithFunction:fn error:&error] : nil;
    MTLTextureDescriptor *d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                                               width:tile height:tile mipmapped:NO];
    d.usage = MTLTextureUsageShaderWrite;
    d.storageMode = MTLStorageModePrivate;
    id<MTLTexture> inverted = [device newTextureWithDescriptor:d];
    id<MTLBuffer> out = [device newBufferWithLength:bytes + tile * tile * 4 options:MTLResourceStorageModeShared];
    if (!queue || !source || !pipe || !inverted || !out.contents) {
        LOG("FAIL setup queue %d import %d pipe %d error %ld output %d\n",
            queue != nil, source != nil, pipe != nil, (long)error.code, inverted && out.contents);
        return NO;
    }
    LOG("ready pid %d id %u A750 1125x2436 stride 4608 imports 1\n", getpid(), IOSurfaceGetID(surface));
    if (!token(readerFD, YES, 0)) return NO;
    for (unsigned i = 0; i < frames; ++i) @autoreleasepool {
        if (!token(readerFD, NO, i + 1)) return NO;
        // GPU reads first. A CPU lock before the shader could hide stale GPU data.
        memset(out.contents, 0xa5, out.length);
        id<MTLCommandBuffer> cmd = [queue commandBuffer];
        id<MTLComputeCommandEncoder> compute = [cmd computeCommandEncoder];
        if (!compute) return NO;
        [compute setComputePipelineState:pipe];
        [compute setTexture:source atIndex:0];
        [compute setTexture:inverted atIndex:1];
        [compute dispatchThreads:MTLSizeMake(tile, tile, 1) threadsPerThreadgroup:MTLSizeMake(8, 8, 1)];
        [compute endEncoding];
        id<MTLBlitCommandEncoder> blit = [cmd blitCommandEncoder];
        if (!blit) return NO;
        [blit copyFromTexture:inverted sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0, 0, 0)
                   sourceSize:MTLSizeMake(tile, tile, 1) toBuffer:out destinationOffset:bytes
           destinationBytesPerRow:tile * 4 destinationBytesPerImage:tile * tile * 4];
        [blit copyFromTexture:source sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0, 0, 0)
                   sourceSize:MTLSizeMake(width, height, 1) toBuffer:out destinationOffset:0
           destinationBytesPerRow:stride destinationBytesPerImage:bytes];
        [blit endEncoding];
        if (!finish(cmd)) return NO;
        unsigned shader = 0, padding = 0;
        const uint32_t *rgba = (const uint32_t *)((const uint8_t *)out.contents + bytes);
        uint32_t mask = 0xffu << (8 * channels[i]);
        for (unsigned y = 0; y < tile; ++y)
            for (unsigned x = 0; x < tile; ++x)
                shader += rgba[y * tile + x] != (0xffffffffu ^ (x + y < 63 ? mask : 0));
        unsigned gpu = check(out.contents, bgra[i], &padding);
        if (IOSurfaceLock(surface, kIOSurfaceLockReadOnly, NULL)) return NO;
        const uint8_t *base = IOSurfaceGetBaseAddress(surface);
        unsigned cpu = base ? check(base, bgra[i], &padding) : width * height;
        if (IOSurfaceUnlock(surface, kIOSurfaceLockReadOnly, NULL)) return NO;
        LOG("frame %u pid %d id %u seed %u bgra %08x shader %u blit %u cpu %u padding %u\n",
            i + 1, getpid(), IOSurfaceGetID(surface), IOSurfaceGetSeed(surface), bgra[i], shader, gpu, cpu, padding);
        if (shader || gpu || cpu || padding || !token(readerFD, YES, i + 1)) return NO;
    }
    return YES;
}

int nx769j_reader(const char *identifier, int fd)
{
    console = fd;
    char *end;
    unsigned long sid = strtoul(identifier, &end, 10);
    if (!sid || *end || sid > UINT32_MAX) return 2;
    IOSurfaceRef surface = IOSurfaceLookup((uint32_t)sid);
    if (!surface) { LOG("FAIL lookup id %lu\n", sid); return 1; }
    @try {
        if (IOSurfaceGetID(surface) != sid || IOSurfaceGetWidth(surface) != width ||
            IOSurfaceGetHeight(surface) != height || IOSurfaceGetBytesPerRow(surface) != stride ||
            IOSurfaceGetBytesPerElement(surface) != 4 || IOSurfaceGetPixelFormat(surface) != 'BGRA' ||
            IOSurfaceGetAllocSize(surface) < bytes) { LOG("FAIL geometry\n"); return 1; }
        return readFrames(surface) ? 0 : 1;
    } @finally {
        CFRelease(surface);
        close(readerFD);
    }
}

static int spawnReader(pid_t *child, uint32_t sid, int sockets[2])
{
    char identifier[16];
    snprintf(identifier, sizeof(identifier), "%u", sid);
    char *args[] = {"mtltest", NX769J_READER, identifier, NULL};
    posix_spawn_file_actions_t actions;
    int err = posix_spawn_file_actions_init(&actions);
    if (err) return err;
    err = posix_spawn_file_actions_addclose(&actions, sockets[0]);
    if (!err && sockets[1] != readerFD) {
        err = posix_spawn_file_actions_adddup2(&actions, sockets[1], readerFD);
        if (!err) err = posix_spawn_file_actions_addclose(&actions, sockets[1]);
    }
    if (!err) err = posix_spawn(child, "/private/var/ngpu/bin/mtltest", &actions, NULL, args, environ);
    posix_spawn_file_actions_destroy(&actions);
    return err;
}

static int reap(pid_t child)
{
    for (unsigned attempt = 0; attempt < 2; ++attempt) {
        uint64_t until = nowMS() + 2000;
        do {
            int status;
            pid_t r = waitpid(child, &status, WNOHANG);
            if (r == child) return attempt ? -1 : status;
            if (r < 0 && errno != EINTR) return -1;
            usleep(10000);
        } while (nowMS() < until);
        if (!attempt) kill(child, SIGKILL);
    }
    return -1;
}

int nx769j_share(id<MTLDevice> device, id<MTLCommandQueue> queue,
                 id<MTLRenderPipelineState> pipe, IOSurfaceRef surface, int fd)
{
    console = fd;
    uint32_t sid = IOSurfaceGetID(surface);
    LOG("start pid %d id %u seed %u\n", getpid(), sid, IOSurfaceGetSeed(surface));
    id<MTLTexture> target = importSurface(device, surface, MTLTextureUsageRenderTarget);
    int sockets[2], one = 1;
    if (!target || !sid || socketpair(AF_UNIX, SOCK_STREAM, 0, sockets)) {
        LOG("FAIL writer target %d errno %d\n", target != nil, errno);
        return 1;
    }
    pid_t child = -1;
    int err = 0;
    if (setsockopt(sockets[0], SOL_SOCKET, SO_NOSIGPIPE, &one, sizeof(one)) ||
        setsockopt(sockets[1], SOL_SOCKET, SO_NOSIGPIPE, &one, sizeof(one))) err = errno;
    if (!err) err = spawnReader(&child, sid, sockets);
    close(sockets[1]);
    if (err) { close(sockets[0]); LOG("FAIL spawn %d\n", err); return 1; }
    BOOL ok = NO;
    int status;
    @try {
        ok = token(sockets[0], NO, 0);
        for (unsigned i = 0; ok && i < frames; ++i) @autoreleasepool {
            id<MTLCommandBuffer> cmd = [queue commandBuffer];
            ok = nx769j_triangle(cmd, pipe, target, channels[i]) && finish(cmd) &&
                 token(sockets[0], YES, i + 1) && token(sockets[0], NO, i + 1);
        }
    } @finally {
        close(sockets[0]);
        status = reap(child);
        LOG("reader pid %d status %d\n", child, status);
    }
    if (!ok || status) { LOG("FAIL exchange\n"); return 1; }
    LOG("PASS frames 3 imports 1\n");
    return 0;
}
