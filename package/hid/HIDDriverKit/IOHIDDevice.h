#pragma once
/* Kernel IMPL surface for IOHIDFamily-2238 IOHIDDevice.cpp. */

#include <IOKit/IOReturn.h>
#include <IOKit/IOTypes.h>
#include <IOKit/hid/IOHIDDeviceTypes.h>

class IOService;
class IOBufferMemoryDescriptor;
class IOMemoryDescriptor;
class OSAction;

#define IOHIDDevice__Start_Args \
        IOService * provider

#define IOHIDDevice__SetProperty_Args \
        IOBufferMemoryDescriptor * serialization

#define IOHIDDevice__ProcessReport_Args \
        HIDReportCommandType command, \
        IOMemoryDescriptor * report, \
        IOHIDReportType reportType, \
        IOOptionBits options, \
        uint32_t completionTimeout, \
        OSAction * action

#define IOHIDDevice__HandleReport_Args \
        uint64_t timestamp, \
        IOMemoryDescriptor * report, \
        uint32_t reportLength, \
        IOHIDReportType reportType, \
        IOOptionBits options

#define IOHIDDevice__CompleteReport_Args \
        OSAction * action, \
        IOReturn status, \
        uint32_t actualByteCount

#define IOHIDDevice_Methods \
\
public:\
\
    virtual kern_return_t\
    Dispatch(const IORPC rpc) APPLE_KEXT_OVERRIDE;\
\

#define IOHIDDevice_KernelMethods \
\
protected:\
    kern_return_t\
    _Start_Impl(IOHIDDevice__Start_Args);\
\
    void\
    _SetProperty_Impl(IOHIDDevice__SetProperty_Args);\
\
    void\
    _ProcessReport_Impl(IOHIDDevice__ProcessReport_Args);\
\
    kern_return_t\
    _HandleReport_Impl(IOHIDDevice__HandleReport_Args);\
\
    void\
    _CompleteReport_Impl(IOHIDDevice__CompleteReport_Args);\
\
