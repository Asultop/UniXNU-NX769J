// Exercise the pinned bridge's public runtime_examples AIR fixture on the board.
// Loading AIR directly tests translation, not the Apple metallib container loader.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <IOSurface/IOSurfaceRef.h>
#import <objc/runtime.h>
#if NX769J_XPROC_PROBE
#import "mtlshare.h"
#endif
#include <dlfcn.h>
#include <stdio.h>
#include <string.h>

static int console;
#define LOG(...) dprintf(console, "MTLAIR: " __VA_ARGS__)

typedef const void *(*GetAir)(size_t *);
typedef id (*LoadAir)(const void *, size_t);

id<MTLLibrary> nx769j_fixture(id<MTLDevice> device, BOOL verbose)
{
    // Use the existing instance only. Loading another copy would create a second gDevice.
    const char *image = class_getImageName(object_getClass(device));
    void *handle = image ? dlopen(image, RTLD_LAZY | RTLD_NOLOAD) : NULL;
    GetAir get = (GetAir)dlsym(handle ?: RTLD_DEFAULT, "nmb_fixture_air");
    LoadAir load = (LoadAir)dlsym(handle ?: RTLD_DEFAULT, "native_bridge_metal_library_with_air");
    size_t size = 0;
    const void *air = get ? get(&size) : NULL;
    if (verbose) LOG("fixture bytes %zu loader %d\n", size, load != NULL);
    id<MTLLibrary> library = (air && size && load) ? load(air, size) : nil;
    if (handle) dlclose(handle);
    return library;
}

static BOOL finish(id<MTLCommandBuffer> cmd, const char *stage)
{
    LOG("commit %s\n", stage);
    [cmd commit];
    [cmd waitUntilCompleted];
    if (cmd.status == MTLCommandBufferStatusCompleted && !cmd.error) return YES;
    LOG("FAIL %s status %lu error %ld\n", stage, (unsigned long)cmd.status, (long)cmd.error.code);
    return NO;
}

static BOOL compute(id<MTLDevice> device, id<MTLCommandQueue> queue, id<MTLLibrary> library)
{
    enum { count = 4096, guard = 256 };
    id<MTLFunction> fn = [library newFunctionWithName:@"scale_and_offset"];
    NSError *error = nil;
    id<MTLComputePipelineState> pipe = fn ? [device newComputePipelineStateWithFunction:fn error:&error] : nil;
    if (!pipe) {
        LOG("FAIL compute pipeline %ld\n", (long)error.code);
        return NO;
    }
    const size_t bytes = sizeof(float) * count;
    id<MTLBuffer> src = [device newBufferWithLength:bytes options:MTLResourceStorageModeShared];
    id<MTLBuffer> dst = [device newBufferWithLength:bytes + 2 * guard options:MTLResourceStorageModeShared];
    if (!src.contents || !dst.contents || src.contents == dst.contents) return NO;
    float *input = src.contents;
    uint8_t *raw = dst.contents;
    for (unsigned i = 0; i < count; ++i) input[i] = (float)(i + 1);
    memset(raw, 0xa5, bytes + 2 * guard);
    id<MTLCommandBuffer> cmd = [queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
    if (!enc) return NO;
    const float scale = 2;
    [enc setComputePipelineState:pipe];
    [enc setBuffer:src offset:0 atIndex:0];
    [enc setBuffer:dst offset:guard atIndex:1];
    [enc setBytes:&scale length:sizeof(scale) atIndex:2];
    [enc dispatchThreads:MTLSizeMake(count, 1, 1) threadsPerThreadgroup:MTLSizeMake(64, 1, 1)];
    [enc endEncoding];
    if (!finish(cmd, "compute")) return NO;
    unsigned wrong = 0, changed = 0;
    const float *out = (const float *)(raw + guard);
    for (unsigned i = 0; i < count; ++i) wrong += out[i] != (float)(3 * i + 2);
    for (unsigned i = 0; i < guard; ++i) {
        changed += raw[i] != 0xa5;
        changed += raw[guard + bytes + i] != 0xa5;
    }
    LOG("compute 4096 wrong %u guard_changed %u\n", wrong, changed);
    return !wrong && !changed;
}

static BOOL checkPixels(const char *stage, const uint8_t *base, size_t w, size_t h, size_t stride)
{
    unsigned green = 0, black = 0, wrong = 0, padding = 0;
    for (size_t y = 0; y < h; ++y) {
        const uint32_t *row = (const uint32_t *)(base + stride * y);
        for (size_t x = 0; x < w; ++x) {
            green += row[x] == 0xff00ff00;
            black += row[x] == 0xff000000;
            wrong += row[x] != (x + y < 63 ? 0xff00ff00 : 0xff000000);
        }
        for (size_t x = w * 4; x < stride; ++x) padding += base[y * stride + x] != 0xa5;
    }
    LOG("%s %zux%zu stride %zu green %u black %u wrong %u padding_changed %u\n",
        stage, w, h, stride, green, black, wrong, padding);
    return !wrong && !padding;
}

BOOL nx769j_triangle(id<MTLCommandBuffer> cmd, id<MTLRenderPipelineState> pipe,
                     id<MTLTexture> texture, uint32_t rgb)
{
    MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];
    pass.colorAttachments[0].texture = texture;
    pass.colorAttachments[0].loadAction = MTLLoadActionClear;
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    pass.colorAttachments[0].clearColor = MTLClearColorMake(0, 0, 0, 1);
    const float vertices[][2] = {{-1, 1}, {1, 1}, {-1, -1}};
    float colors[3][4] = {0};
    for (unsigned i = 0; i < 3; ++i) {
        for (unsigned c = 0; c < 3; ++c) colors[i][c] = ((rgb >> (8 * c)) & 255) / 255.0f;
        colors[i][3] = 1;
    }
    id<MTLRenderCommandEncoder> enc = [cmd renderCommandEncoderWithDescriptor:pass];
    if (!enc) return NO;
    [enc setRenderPipelineState:pipe];
    [enc setViewport:(MTLViewport){0, 0, 64, 64, 0, 1}];
    [enc setVertexBytes:vertices length:sizeof(vertices) atIndex:0];
    [enc setVertexBytes:colors length:sizeof(colors) atIndex:1];
    [enc drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    [enc endEncoding];
    return YES;
}

static BOOL render(id<MTLDevice> device, id<MTLCommandQueue> queue, id<MTLRenderPipelineState> pipe,
                   IOSurfaceRef surface)
{
    const char *stage = surface ? "surface" : "private";
    const size_t w = surface ? 1125 : 64, h = surface ? 2436 : 64, stride = surface ? 4608 : 256;
    if (surface) {
        if (IOSurfaceGetWidth(surface) != w || IOSurfaceGetHeight(surface) != h ||
            IOSurfaceGetBytesPerRow(surface) != stride || IOSurfaceGetAllocSize(surface) < h * stride ||
            IOSurfaceLock(surface, 0, NULL)) return NO;
        void *base = IOSurfaceGetBaseAddress(surface);
        if (base) memset(base, 0xa5, stride * h);
        if (IOSurfaceUnlock(surface, 0, NULL) || !base) return NO;
    }
    MTLTextureDescriptor *desc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                                                                   width:w height:h mipmapped:NO];
    desc.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
    desc.storageMode = surface ? MTLStorageModeShared : MTLStorageModePrivate;
    id<MTLTexture> texture = surface ? [device newTextureWithDescriptor:desc iosurface:surface plane:0]
                                     : [device newTextureWithDescriptor:desc];
    if (!texture) return NO;
    id<MTLCommandBuffer> cmd = [queue commandBuffer];
    if (!nx769j_triangle(cmd, pipe, texture, 0x00ff00)) return NO;
    if (!surface) {
        id<MTLBuffer> buf = [device newBufferWithLength:stride * h options:MTLResourceStorageModeShared];
        id<MTLBlitCommandEncoder> blit = [cmd blitCommandEncoder];
        if (!buf.contents || !blit) return NO;
        memset(buf.contents, 0xa5, stride * h);
        [blit copyFromTexture:texture sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0, 0, 0)
                   sourceSize:MTLSizeMake(w, h, 1) toBuffer:buf destinationOffset:0
           destinationBytesPerRow:stride destinationBytesPerImage:stride * h];
        [blit endEncoding];
        return finish(cmd, stage) && checkPixels(stage, buf.contents, w, h, stride);
    }
    if (!finish(cmd, stage) || IOSurfaceLock(surface, kIOSurfaceLockReadOnly, NULL)) return NO;
    const uint8_t *base = IOSurfaceGetBaseAddress(surface);
    BOOL ok = base && checkPixels(stage, base, w, h, stride);
    return !IOSurfaceUnlock(surface, kIOSurfaceLockReadOnly, NULL) && ok;
}

int nx769j_air_probe(id<MTLDevice> device, id<MTLCommandQueue> queue, int fd)
{
    console = fd;
    LOG("start\n");
    id<MTLLibrary> library = nx769j_fixture(device, YES);
    if (!library) { LOG("FAIL fixture\n"); return 1; }
    if (!compute(device, queue, library)) { LOG("FAIL compute\n"); return 1; }
    MTLRenderPipelineDescriptor *desc = [MTLRenderPipelineDescriptor new];
    desc.vertexFunction = [library newFunctionWithName:@"colored_vertex"];
    desc.fragmentFunction = [library newFunctionWithName:@"colored_fragment"];
    desc.colorAttachments[0].pixelFormat = MTLPixelFormatBGRA8Unorm;
    NSError *error = nil;
    id<MTLRenderPipelineState> pipe = [device newRenderPipelineStateWithDescriptor:desc error:&error];
    if (!pipe) { LOG("FAIL render pipeline %ld\n", (long)error.code); return 1; }
    if (!render(device, queue, pipe, NULL)) { LOG("FAIL private\n"); return 1; }
    NSDictionary *props = @{(id)kIOSurfaceWidth:@1125, (id)kIOSurfaceHeight:@2436,
        (id)kIOSurfaceBytesPerElement:@4, (id)kIOSurfaceBytesPerRow:@4608,
        (id)kIOSurfacePixelFormat:@((uint32_t)'BGRA')};
    IOSurfaceRef surface = IOSurfaceCreate((__bridge CFDictionaryRef)props);
    if (!surface) { LOG("FAIL surface\n"); return 1; }
    @try {
        if (!render(device, queue, pipe, surface)) { LOG("FAIL surface\n"); return 1; }
        LOG("PASS compute private surface\n");
#if NX769J_XPROC_PROBE
        return nx769j_share(device, queue, pipe, surface, fd);
#else
        return 0;
#endif
    } @finally {
        CFRelease(surface);
    }
}
