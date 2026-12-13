// Shared entry points for the optional two-process 20F66 Metal test.
#pragma once
#import <IOSurface/IOSurfaceRef.h>
#import <Metal/Metal.h>

#define NX769J_READER "--nx769j-surface-reader"

id<MTLLibrary> nx769j_fixture(id<MTLDevice> device, BOOL verbose);
BOOL nx769j_triangle(id<MTLCommandBuffer> cmd, id<MTLRenderPipelineState> pipe,
                     id<MTLTexture> texture, uint32_t rgb);
int nx769j_share(id<MTLDevice> device, id<MTLCommandQueue> queue,
                 id<MTLRenderPipelineState> pipe, IOSurfaceRef surface, int fd);
int nx769j_reader(const char *identifier, const char *mode, int fd);
