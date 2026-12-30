#pragma once
/* Compile prefix for the truncated 24A446 IOHIDFamily public headers. */
#include <IOKit/IOKernelReportStructs.h>

#ifndef kIOHIDRequiresTCCAuthorizationKey
#define kIOHIDRequiresTCCAuthorizationKey "RequiresTCCAuthorization"
#endif
#ifndef kIOHIDRegisterServiceKey
#define kIOHIDRegisterServiceKey "RegisterService"
#endif
#ifndef kIOHIDMultipleInterfaceEnabledKey
#define kIOHIDMultipleInterfaceEnabledKey "MultipleInterfaceEnabled"
#endif
#ifndef kIOHIDProtectedAccessKey
#define kIOHIDProtectedAccessKey "ProtectedAccess"
#endif
#ifndef kIOHIDRMDeviceStateKey
#define kIOHIDRMDeviceStateKey "HIDRMDeviceState"
#endif
#ifndef kIOHIDDeviceForceInterfaceRematchKey
#define kIOHIDDeviceForceInterfaceRematchKey "IOHIDDeviceForceInterfaceRematch"
#endif
#ifndef kIOHIDDKStartKey
#define kIOHIDDKStartKey "HIDDKStart"
#endif
#ifndef kIOHIDDeviceMessagePropertyUpdateKeys
/* Donor setProperty walks this list. HIDRMDeviceState is written onto the
 * device by IOHIDEventService; the remaining donor table entries are still
 * being recovered from the 24A446 kext. */
#define kIOHIDDeviceMessagePropertyUpdateKeys "HIDRMDeviceState"
#endif
#ifndef kIOHIDSupportsIOFastPathKey
#define kIOHIDSupportsIOFastPathKey "SupportsIOFastPath"
#endif
#ifndef kIOHIDSpatialBluetoothAccessoryKey
#define kIOHIDSpatialBluetoothAccessoryKey "IsSpatialBluetoothHID"
#endif
#ifndef kIOHIDDeviceTypeHintKey
#define kIOHIDDeviceTypeHintKey "DeviceTypeHint"
#endif
#ifndef kIOHIDDeviceTypeHeadsetKey
#define kIOHIDDeviceTypeHeadsetKey "Headset"
#endif
#ifndef kIOHIDPropagatePropertyKeys
#define kIOHIDPropagatePropertyKeys "HIDRMDeviceState"
#endif
#ifndef kIOHIDDeviceOpenedByEventSystemKey
#define kIOHIDDeviceOpenedByEventSystemKey "DeviceOpenedByEventSystem"
#endif
#ifndef kIOHIDSupportsInputTopology
/* Donor 24A446 IOHIDFamily publishes SupportsHIDInputTopology. */
#define kIOHIDSupportsInputTopology "SupportsHIDInputTopology"
#endif

#include <IOKit/graphics/IOGraphicsTypes.h>
#ifndef NX769J_HID_BOUNDS_DEFINED
typedef IOGBounds Bounds;
#define NX769J_HID_BOUNDS_DEFINED 1
#endif

#ifndef NX769J_HIDRM_DEVICE_STATE_DEFINED
typedef enum {
    kHIDRMDeviceStateUnknown = 0,
    kHIDRMDeviceStateAllowed,
    kHIDRMDeviceStateDenied,
    kHIDRMDeviceStateApproving
} HIDRMDeviceState;
#define NX769J_HIDRM_DEVICE_STATE_DEFINED 1
#endif
