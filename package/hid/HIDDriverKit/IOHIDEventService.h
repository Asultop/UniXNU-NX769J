#pragma once
/* Kernel IMPL surface for IOHIDFamily-2238 IOHIDEventService.cpp. */

#include <IOKit/IOReturn.h>
#include <IOKit/IOTypes.h>

class IOService;
class IOBufferMemoryDescriptor;
class OSAction;
class OSDictionary;
class IOHIDEvent;

#define IOHIDEventService_Start_Args \
        IOService * provider

#define IOHIDEventService_Stop_Args \
        IOService * provider

#define IOHIDEventService__Start_Args \
        IOService * provider

#define IOHIDEventService__DispatchKeyboardEvent_Args \
        uint64_t timeStamp, \
        uint32_t usagePage, \
        uint32_t usage, \
        uint32_t value, \
        IOOptionBits options, \
        bool repeat

#define IOHIDEventService__DispatchRelativePointerEvent_Args \
        uint64_t timeStamp, \
        IOFixed dx, \
        IOFixed dy, \
        uint32_t buttonState, \
        IOOptionBits options, \
        bool accelerate

#define IOHIDEventService__DispatchAbsolutePointerEvent_Args \
        uint64_t timeStamp, \
        IOFixed x, \
        IOFixed y, \
        uint32_t buttonState, \
        IOOptionBits options, \
        bool accelerate

#define IOHIDEventService__DispatchRelativeScrollWheelEvent_Args \
        uint64_t timeStamp, \
        IOFixed dx, \
        IOFixed dy, \
        IOFixed dz, \
        IOOptionBits options, \
        bool accelerate

#define IOHIDEventService_SetLED_Args \
        uint32_t usage, \
        bool on

#define IOHIDEventService_SetEventMemory_Args \
        IOBufferMemoryDescriptor * memory

#define IOHIDEventService_EventAvailable_Args \
        uint32_t length

#define IOHIDEventService__CopyEvent_Args \
        OSDictionary * matching, \
        uint64_t context, \
        OSAction * action

#define IOHIDEventService__CompleteCopyEvent_Args \
        OSAction * action, \
        IOBufferMemoryDescriptor * eventBuffer, \
        uint64_t context

#define IOHIDEventService_handleCopyMatchingEvent_Args \
        OSDictionary * matching, \
        IOHIDEvent ** event

#define IOHIDEventService_SetProperties_Args \
        OSDictionary * properties

#define IOHIDEventService__SetUserProperties_Args \
        OSDictionary * properties, \
        uint64_t context, \
        OSAction * action

#define IOHIDEventService__CompleteSetProperties_Args \
        OSAction * action, \
        IOReturn result, \
        uint64_t context

#define IOHIDEventService__SetLED_Args \
        uint32_t usagePage, \
        uint32_t usage, \
        bool on, \
        uint64_t context, \
        OSAction * action

#define IOHIDEventService_SetLEDState_Args \
        uint32_t usagePage, \
        uint32_t usage, \
        bool on

#define IOHIDEventService__CompleteSetLED_Args \
        OSAction * action, \
        IOReturn result, \
        uint64_t context

#define IOHIDEventService_Methods \
\
public:\
\
    virtual kern_return_t\
    Dispatch(const IORPC rpc) APPLE_KEXT_OVERRIDE;\
\

#define IOHIDEventService_KernelMethods \
\
protected:\
    kern_return_t\
    Start_Impl(IOHIDEventService_Start_Args);\
\
    kern_return_t\
    Stop_Impl(IOHIDEventService_Stop_Args);\
\
    kern_return_t\
    _Start_Impl(IOHIDEventService__Start_Args);\
\
    kern_return_t\
    _DispatchKeyboardEvent_Impl(IOHIDEventService__DispatchKeyboardEvent_Args);\
\
    kern_return_t\
    _DispatchRelativePointerEvent_Impl(IOHIDEventService__DispatchRelativePointerEvent_Args);\
\
    kern_return_t\
    _DispatchAbsolutePointerEvent_Impl(IOHIDEventService__DispatchAbsolutePointerEvent_Args);\
\
    kern_return_t\
    _DispatchRelativeScrollWheelEvent_Impl(IOHIDEventService__DispatchRelativeScrollWheelEvent_Args);\
\
    void\
    SetLED_Impl(IOHIDEventService_SetLED_Args);\
\
    kern_return_t\
    SetEventMemory_Impl(IOHIDEventService_SetEventMemory_Args);\
\
    kern_return_t\
    EventAvailable_Impl(IOHIDEventService_EventAvailable_Args);\
\
    void\
    _CopyEvent_Impl(IOHIDEventService__CopyEvent_Args);\
\
    void\
    _CompleteCopyEvent_Impl(IOHIDEventService__CompleteCopyEvent_Args);\
\
    kern_return_t\
    handleCopyMatchingEvent_Impl(IOHIDEventService_handleCopyMatchingEvent_Args);\
\
    kern_return_t\
    SetProperties_Impl(IOHIDEventService_SetProperties_Args);\
\
    void\
    _SetUserProperties_Impl(IOHIDEventService__SetUserProperties_Args);\
\
    void\
    _CompleteSetProperties_Impl(IOHIDEventService__CompleteSetProperties_Args);\
\
    void\
    _SetLED_Impl(IOHIDEventService__SetLED_Args);\
\
    kern_return_t\
    SetLEDState_Impl(IOHIDEventService_SetLEDState_Args);\
\
    void\
    _CompleteSetLED_Impl(IOHIDEventService__CompleteSetLED_Args);\
\
