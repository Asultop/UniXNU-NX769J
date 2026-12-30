#pragma once
/* Kernel IMPL surface for IOHIDFamily-2238 IOHIDInterface.cpp. */

#include <IOKit/IOReturn.h>
#include <IOKit/IOTypes.h>
#include <IOKit/hid/IOHIDDeviceTypes.h>

class IOService;
class IOMemoryDescriptor;
class IOBufferMemoryDescriptor;
class OSAction;

#define IOHIDInterface_AddReportToPool_Args \
        IOBufferMemoryDescriptor * report

#define IOHIDInterface_Open_Args \
        IOService * forClient, \
        IOOptionBits options, \
        OSAction * action

#define IOHIDInterface_Close_Args \
        IOService * forClient, \
        IOOptionBits options

#define IOHIDInterface_SetReport_Args \
        IOMemoryDescriptor * report, \
        IOHIDReportType reportType, \
        uint32_t reportID, \
        IOOptionBits options

#define IOHIDInterface_GetReport_Args \
        IOMemoryDescriptor * report, \
        IOHIDReportType reportType, \
        uint32_t reportID, \
        IOOptionBits options

#define IOHIDInterface_GetSupportedCookies_Args \
        IOBufferMemoryDescriptor ** cookies

#define IOHIDInterface_SetElementValues_Args \
        uint32_t count, \
        IOMemoryDescriptor * elementValues

#define IOHIDInterface_GetElementValues_Args \
        uint32_t count, \
        IOMemoryDescriptor * elementValues

#define IOHIDInterface_SendDebugBuffer_Args \
        IOMemoryDescriptor * debug

#define IOHIDInterface_Methods \
\
public:\
\
    virtual kern_return_t\
    Dispatch(const IORPC rpc) APPLE_KEXT_OVERRIDE;\
\

#define IOHIDInterface_KernelMethods \
\
protected:\
    kern_return_t\
    AddReportToPool_Impl(IOHIDInterface_AddReportToPool_Args);\
\
    kern_return_t\
    Open_Impl(IOHIDInterface_Open_Args);\
\
    kern_return_t\
    Close_Impl(IOHIDInterface_Close_Args);\
\
    kern_return_t\
    SetReport_Impl(IOHIDInterface_SetReport_Args);\
\
    kern_return_t\
    GetReport_Impl(IOHIDInterface_GetReport_Args);\
\
    kern_return_t\
    GetSupportedCookies_Impl(IOHIDInterface_GetSupportedCookies_Args);\
\
    kern_return_t\
    SetElementValues_Impl(IOHIDInterface_SetElementValues_Args);\
\
    kern_return_t\
    GetElementValues_Impl(IOHIDInterface_GetElementValues_Args);\
\
    kern_return_t\
    SendDebugBuffer_Impl(IOHIDInterface_SendDebugBuffer_Args);\
\

/* Kernel IOHIDInterface.cpp calls the DriverKit ReportAvailable callback.
 * The 2238 drop declares it in HIDDriverKit/IOHIDInterface.iig. */
#ifndef NX769J_IOHIDINTERFACE_REPORT_AVAILABLE_DEFINED
#define NX769J_IOHIDINTERFACE_REPORT_AVAILABLE_DEFINED 1
#endif
