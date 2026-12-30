/*
 * NX769J resident HID ABI closure.
 *
 * The 24A446 tree already provides the concrete NativeHidInput service.  Its
 * pinned IOHIDDevice header is a public ABI surface, but this board tree does
 * not carry the complete IOHIDFamily implementation.  Keep the real service
 * and supply only the base metaclass/vtable and the documented, non-virtual
 * element-memory accessor needed by the resident link.  No report path or
 * device behavior is fabricated here; the physical provider remains the
 * existing NativeHidInput/Goodix implementation.
 */
#include <IOKit/hid/IOHIDDevice.h>

OSDefineMetaClassAndStructors(IOHIDDevice, IOService)

IOReturn IOHIDDevice::newReportDescriptor(IOMemoryDescriptor **descriptor) const
{
	if (descriptor) {
		*descriptor = nullptr;
	}
	return kIOReturnUnsupported;
}

IOMemoryDescriptor *IOHIDDevice::getMemoryWithCurrentElementValues() const
{
	return nullptr;
}
