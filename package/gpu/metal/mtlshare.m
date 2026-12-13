// Reuse one reader import while the writer changes GPU content without CPU writes.
#import "mtlshare.h"
#import <objc/runtime.h>
#include <dlfcn.h>
#include <errno.h>
#include <mach/mach.h>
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
typedef enum { control, byID, byMach } Transport;
static Transport transport;
#if NX769J_STREAM_PROBE
static const char *const modes[] = {"control", "id", "mach"};
#define STREAM(fmt, ...) dprintf(console, "MTLSTREAM: %s " fmt, modes[transport], ##__VA_ARGS__)
#define LOG(...) do { if (transport == control) dprintf(console, "MTLXPROC: " __VA_ARGS__); \
                     else STREAM(__VA_ARGS__); } while (0)
#else
static const char *const modes[] = {"control"};
#define LOG(...) dprintf(console, "MTLXPROC: " __VA_ARGS__)
#endif

enum { width = 1125, height = 2436, stride = 4608, bytes = stride * height,
       tile = 64, readerFD = 3, frames = 3, streamFrames = 32 };
// The AIR control left green pixels in this surface. Every frame must change them.
static const unsigned channels[frames] = {2, 0, 1};
static const uint32_t bgra[frames] = {0xff0000ff, 0xffff0000, 0xff00ff00};

// Encode a different red value in every frame. Keep the channels asymmetric.
static uint32_t color(unsigned i)
{
    return transport == control ? 0xffu << (8 * channels[i]) : 0xa55a00u | (i + 1);
}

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
    // The peer's IPC timeout cannot interrupt a blocked writer in the bridge.
    alarm(10);
    [cmd commit];
    [cmd waitUntilCompleted];
    alarm(0);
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

#if NX769J_STREAM_PROBE
// These are process-wide deltas. Other plugin observers may drain them too.
static void sampleWork(id<MTLDevice> device, const char *stage)
{
    const char *image = class_getImageName(object_getClass(device));
    void *handle = image ? dlopen(image, RTLD_LAZY | RTLD_NOLOAD) : NULL;
    typedef size_t (*ReadWork)(char *, size_t);
    ReadWork readWork = (ReadWork)dlsym(handle ?: RTLD_DEFAULT, "native_bridge_metal_pandora_work");
    char buf[8192] = {0};
    size_t n = readWork ? readWork(buf, sizeof(buf)) : 0;
    if (handle) dlclose(handle);
    buf[sizeof(buf) - 1] = 0;
    dprintf(console, "MTLWORK: %s %s reader %d bytes %zu\n", modes[transport], stage, readWork != NULL, n);
    char *cursor = buf, *line;
    while ((line = strsep(&cursor, "\n"))) {
        if (!strncmp(line, "shadow", 6) || !strncmp(line, "pitched_", 8) || !strncmp(line, "alias", 5))
            dprintf(console, "MTLWORK: %s %s %.90s\n", modes[transport], stage, line);
    }
}
#else
#define sampleWork(device, stage) ((void)0)
#endif

static BOOL readFrames(IOSurfaceRef surface)
{
    id<MTLDevice> device = MTLCreateSystemDefaultDevice();
    if (!device || strcmp(object_getClassName(device), "NativeBridgeMetalDevice") ||
        ![device.name isEqualToString:@"Turnip Adreno (TM) 750 (raytracing disabled)"]) {
        LOG("FAIL device\n");
        return NO;
    }
    id<MTLCommandQueue> queue = [device newCommandQueue];
    BOOL stream = transport != control;
    const unsigned count = stream ? streamFrames : frames;
    const size_t offset = stream ? 0 : bytes;
    if (stream) sampleWork(device, "before");
    id<MTLTexture> source = importSurface(device, surface, MTLTextureUsageShaderRead);
    if (stream) sampleWork(device, "import");
    id<MTLFunction> fn = [nx769j_fixture(device, NO) newFunctionWithName:@"invert_texels"];
    NSError *error = nil;
    id<MTLComputePipelineState> pipe = fn ? [device newComputePipelineStateWithFunction:fn error:&error] : nil;
    MTLTextureDescriptor *d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                                               width:tile height:tile mipmapped:NO];
    d.usage = MTLTextureUsageShaderWrite;
    d.storageMode = MTLStorageModePrivate;
    id<MTLTexture> inverted = [device newTextureWithDescriptor:d];
    id<MTLBuffer> out = [device newBufferWithLength:offset + tile * tile * 4 options:MTLResourceStorageModeShared];
    if (!queue || !source || !pipe || !inverted || !out.contents) {
        LOG("FAIL setup queue %d import %d pipe %d error %ld output %d\n",
            queue != nil, source != nil, pipe != nil, (long)error.code, inverted && out.contents);
        return NO;
    }
    LOG("ready pid %d id %u A750 1125x2436 stride 4608 imports 1\n", getpid(), IOSurfaceGetID(surface));
    if (!token(readerFD, YES, 0)) return NO;
    uint32_t seed = IOSurfaceGetSeed(surface);
    char samples[streamFrames * 2 + 1] = {0};
    unsigned changed = 0;
    for (unsigned i = 0; i < count; ++i) @autoreleasepool {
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
                   sourceSize:MTLSizeMake(tile, tile, 1) toBuffer:out destinationOffset:offset
           destinationBytesPerRow:tile * 4 destinationBytesPerImage:tile * tile * 4];
        if (!stream) [blit copyFromTexture:source sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0, 0, 0)
                   sourceSize:MTLSizeMake(width, height, 1) toBuffer:out destinationOffset:0
           destinationBytesPerRow:stride destinationBytesPerImage:bytes];
        [blit endEncoding];
        if (!finish(cmd)) return NO;
        unsigned shader = 0, padding = 0;
        const uint32_t *rgba = (const uint32_t *)((const uint8_t *)out.contents + offset);
        // Derive expectations independently of the writer and its channel packing.
        uint32_t foreground = stream ?
            (0xff000000u | ((255 - 165) << 16) | ((255 - 90) << 8) | (255 - (i + 1))) :
            (const uint32_t[]){0xff00ffff, 0xffffff00, 0xffff00ff}[i];
        for (unsigned y = 0; y < tile; ++y)
            for (unsigned x = 0; x < tile; ++x)
                shader += rgba[y * tile + x] != (x + y < 63 ? foreground : 0xffffffffu);
        if (stream) {
            // Only the inverted output is CPU-visible during the exchange.
            snprintf(samples + 2 * i, 3, "%02x", rgba[0] & 255);
            changed += IOSurfaceGetSeed(surface) != seed;
            if (shader) {
                LOG("FAIL frame %u rgba %08x wrong %u\n", i + 1, rgba[0], shader);
                return NO;
            }
            if (!i || i + 1 == count) sampleWork(device, i ? "last" : "first");
            if (!token(readerFD, YES, i + 1)) return NO;
            continue;
        }
        unsigned gpu = check(out.contents, bgra[i], &padding);
        if (IOSurfaceLock(surface, kIOSurfaceLockReadOnly, NULL)) return NO;
        const uint8_t *base = IOSurfaceGetBaseAddress(surface);
        unsigned cpu = base ? check(base, bgra[i], &padding) : width * height;
        if (IOSurfaceUnlock(surface, kIOSurfaceLockReadOnly, NULL)) return NO;
        LOG("frame %u pid %d id %u seed %u bgra %08x shader %u blit %u cpu %u padding %u\n",
            i + 1, getpid(), IOSurfaceGetID(surface), IOSurfaceGetSeed(surface), bgra[i], shader, gpu, cpu, padding);
        if (shader || gpu || cpu || padding || !token(readerFD, YES, i + 1)) return NO;
    }
    if (stream) {
        LOG("red %s\n", samples);
        LOG("read pid %d id %u seed %u changes %u frames %u pixels %u wrong 0\n",
            getpid(), IOSurfaceGetID(surface), seed, changed, count, count * tile * tile);
        if (changed) return NO;
    }
    return YES;
}

#if NX769J_STREAM_PROBE
// mach_ports_lookup returns send rights and a VM allocation owned by this task.
static BOOL releasePorts(mach_port_array_t ports, mach_msg_type_number_t count)
{
    BOOL ok = YES;
    for (unsigned i = 0; i < count; ++i) {
        if (MACH_PORT_VALID(ports[i]) && mach_port_deallocate(mach_task_self(), ports[i])) ok = NO;
    }
    if (count && vm_deallocate(mach_task_self(), (vm_address_t)ports, count * sizeof(*ports))) ok = NO;
    return ok;
}

static IOSurfaceRef inheritedSurface(void)
{
    mach_port_array_t ports = NULL;
    mach_msg_type_number_t count = 0;
    if (mach_ports_lookup(mach_task_self(), &ports, &count)) return NULL;
    IOSurfaceRef surface = NULL;
    BOOL cleared = NO;
    if (count == 3 && MACH_PORT_VALID(ports[2])) {
        mach_port_t saved[] = {ports[0], ports[1], MACH_PORT_NULL};
        cleared = mach_ports_register(mach_task_self(), saved, 3) == KERN_SUCCESS;
        if (cleared) surface = IOSurfaceLookupFromMachPort(ports[2]);
    }
    BOOL released = releasePorts(ports, count);
    LOG("lookup slots %u cleared %d released %d surface %d\n", count, cleared, released, surface != NULL);
    if (!released && surface) { CFRelease(surface); return NULL; }
    return surface;
}
#endif

int nx769j_reader(const char *identifier, const char *mode, int fd)
{
    console = fd;
    unsigned index = 0;
    while (index < sizeof(modes) / sizeof(*modes) && strcmp(modes[index], mode)) ++index;
    if (index == sizeof(modes) / sizeof(*modes)) return 2;
    transport = (Transport)index;
    char *end;
    unsigned long sid = strtoul(identifier, &end, 10);
    if (!sid || *end || sid > UINT32_MAX) return 2;
    IOSurfaceRef surface;
#if NX769J_STREAM_PROBE
    if (transport == byMach) surface = inheritedSurface();
    else
#endif
        surface = IOSurfaceLookup((uint32_t)sid);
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
    char *args[] = {"mtltest", NX769J_READER, identifier, (char *)modes[transport], NULL};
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

#if NX769J_STREAM_PROBE
// Give the child a copy of the actual surface send right in a vacant slot.
// The numeric surface ID in argv is only an identity check in this mode.
static int spawnMachReader(pid_t *child, IOSurfaceRef surface, int sockets[2])
{
    mach_port_array_t ports = NULL;
    mach_msg_type_number_t count = 0;
    kern_return_t kr = mach_ports_lookup(mach_task_self(), &ports, &count);
    if (kr) { LOG("FAIL ports lookup %d\n", kr); return EIO; }
    int err = EBUSY;
    if (count == 3 && ports[2] == MACH_PORT_NULL) {
        mach_port_t right = IOSurfaceCreateMachPort(surface);
        if (MACH_PORT_VALID(right)) {
            mach_port_t temporary[] = {ports[0], ports[1], right};
            kr = mach_ports_register(mach_task_self(), temporary, 3);
            if (!kr) {
                err = spawnReader(child, IOSurfaceGetID(surface), sockets);
                kr = mach_ports_register(mach_task_self(), ports, count);
            }
            if (mach_port_deallocate(mach_task_self(), right) || kr) err = EIO;
        } else err = ENOENT;
    }
    if (!releasePorts(ports, count)) err = EIO;
    if (err) LOG("FAIL port transfer slots %u kr %d err %d\n", count, kr, err);
    return err;
}
#endif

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

static int exchange(id<MTLDevice> device, id<MTLCommandQueue> queue,
                    id<MTLRenderPipelineState> pipe, IOSurfaceRef surface, Transport mode)
{
    transport = mode;
    const unsigned count = mode == control ? frames : streamFrames;
    uint32_t seed = IOSurfaceGetSeed(surface);
    unsigned changed = 0;
    uint32_t sid = IOSurfaceGetID(surface);
    LOG("start pid %d id %u seed %u\n", getpid(), sid, seed);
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
    if (!err) {
#if NX769J_STREAM_PROBE
        if (mode == byMach) err = spawnMachReader(&child, surface, sockets);
        else
#endif
            err = spawnReader(&child, sid, sockets);
    }
    close(sockets[1]);
    if (err) {
        close(sockets[0]);
        if (child > 0) reap(child);
        LOG("FAIL spawn %d\n", err);
        return 1;
    }
    BOOL ok = NO;
    int status;
    @try {
        ok = token(sockets[0], NO, 0);
        for (unsigned i = 0; ok && i < count; ++i) @autoreleasepool {
            id<MTLCommandBuffer> cmd = [queue commandBuffer];
            ok = nx769j_triangle(cmd, pipe, target, color(i)) && finish(cmd);
            if (ok && mode != control) changed += IOSurfaceGetSeed(surface) != seed;
            if (ok) ok = token(sockets[0], YES, i + 1) && token(sockets[0], NO, i + 1);
        }
    } @finally {
        close(sockets[0]);
        status = reap(child);
        LOG("reader pid %d status %d\n", child, status);
    }
    if (!ok || status || changed) { LOG("FAIL exchange changes %u\n", changed); return 1; }
    if (mode == control) LOG("PASS frames 3 imports 1\n");
    else LOG("PASS pid %d id %u seed %u changes %u frames %u imports 1\n", getpid(), sid, seed, changed, count);
    return 0;
}

int nx769j_share(id<MTLDevice> device, id<MTLCommandQueue> queue,
                 id<MTLRenderPipelineState> pipe, IOSurfaceRef surface, int fd)
{
    console = fd;
    for (unsigned i = 0; i < sizeof(modes) / sizeof(*modes); ++i) @autoreleasepool {
        if (exchange(device, queue, pipe, surface, (Transport)i)) return 1;
    }
    return 0;
}
