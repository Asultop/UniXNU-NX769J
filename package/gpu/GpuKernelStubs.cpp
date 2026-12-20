// 3rds/Orange-UniXNU-NX769J@14dd5a6f7b7f839eee6a053000c5987e9aca08c0:package/gpu/GpuKernelStubs.cpp
// SPDX-License-Identifier: BSD-2-Clause-Patent
// Board hooks the UniXNU Adreno740 sources expect from the sheng board and its other drivers, answered for NX769J. None of
// them carries a feature this board has yet; each answer is the "not available" the caller already handles.
#include <IOKit/IOLib.h>
#include <IOKit/IOMemoryDescriptor.h>

extern "C" {
// NativeAdrenoMemory::release(): which user maps still hold a page (sheng's iPadOS patch zzzz-sheng-ipados27-bringup); a
// diagnostic only. None reported.
// Strong so Adreno740's weak_import reference resolves in-image instead of
// creating a chained fixup import the 24A446 prelink does not accept.
unsigned int
native_pmap_user_mappings(unsigned int, void **, uint64_t *, char *)
{
	return 0;
}

// NativeAdrenoPublish: the GOP framebuffer hand-off of GopFramebuffer. The
// controlled fb-gpu build links NativeGOPPresenter.o, whose strong definitions
// replace these CPU-fallback stubs. A CPU-only build keeps the weak answers.
__attribute__((weak)) IOReturn
native_gop_handoff_call(uint32_t, task_t, const void *, size_t, void *, size_t)
{
	return kIOReturnUnsupported;
}

__attribute__((weak)) IOMemoryDescriptor *
native_gop_handoff_memory(void)
{
	return nullptr;
}

// NativeAdrenoPublish: sheng's persistent boot log export. Not on this board: refused.
int
boot_log_export_put(uint32_t, uint32_t, uint32_t, const void *, uint32_t)
{
	return -1;
}

// NativeAdrenoSubmit: sheng's GPU DCVS state ([1] is the current level). No GPU governor yet: level 0.
volatile uint32_t native_gpu_dcvs[15];
}

// The publish layer asks XNU's gpupool-device-pager-close hook to watch a
// descriptor's pager close. This kernel has no such hook yet, so the call is
// answered here and the layer keeps the pool grant until its own unmap path
// (view->tracked_ stays false), which is the pre-hook behaviour.
extern "C" kern_return_t
iokit_physical_descriptor_close_notify(IOMemoryDescriptor *, void (*)(void *), void *)
{
	return KERN_FAILURE;
}
