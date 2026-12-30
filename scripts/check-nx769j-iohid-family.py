#!/usr/bin/env python3
"""Compile exact IOHIDFamily-2238.120.5 base sources against NX769J XNU records."""
import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
import runpy
import sys
ROOT=Path(__file__).resolve().parents[1]
SOURCES=['IOHIDFamily/IOHIDFamilyPrivate.cpp','IOHIDFamily/IOHIDDevice.cpp','IOHIDFamily/IOHIDDeviceElementContainer.cpp','IOHIDFamily/IOHIDElementContainer.cpp','IOHIDFamily/IOHIDElementPrivate.cpp','IOHIDFamily/IOHIDEventService.cpp','IOHIDFamily/IOHIDEventServiceQueue.cpp','IOHIDFamily/IOHIDEventServiceUserClient.cpp','IOHIDFamily/IOHIDInterface.cpp','IOHIDFamily/IOHIDEventSource.cpp','IOHIDFamily/IOHIDEvent.cpp','IOHIDFamily/IOHIDEventDriver.cpp','IOHIDFamily/IOHIDEventQueue.cpp','IOHIDFamily/IOHIDResource.cpp','IOHIDFamily/IOHIDResourceUserClient.cpp','IOHIDFamily/IOHIDKeyboard.cpp','IOHIDFamily/IOHIDUserDevice.cpp','IOHIDFamily/IOHIDLibUserClient.cpp','IOHIDFamily/IOHIDUtility.cpp','IOHIDFamily/IOHIDActionQueue.cpp']
def main(tree,source_root,out):
    tree=tree.resolve();source_root=source_root.resolve();out.mkdir(parents=True,exist_ok=False);sys.path.insert(0,str(tree/'scripts'))
    recipe=json.loads((tree/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json').read_text().strip().rstrip(','))
    compiler=runpy.run_path(str(ROOT/'scripts/build-nx769j-battery.py'))['compile_command'];objects=[]
    with tempfile.TemporaryDirectory(dir=out,prefix='iohid-headers-') as temp_name:
        temp=Path(temp_name);hid=temp/'IOKit/hid';hid.mkdir(parents=True);hidsys=temp/'IOKit/hidsystem';hidsys.mkdir(parents=True)
        graphics=temp/'IOKit/graphics';graphics.mkdir(parents=True);shutil.copyfile(ROOT/'package/hid/IOGraphicsTypes.h',graphics/'IOGraphicsTypes.h')
        usb=temp/'IOKit/usb';usb.mkdir(parents=True);shutil.copyfile(ROOT/'package/hid/IOUSBHostFamily.h',usb/'IOUSBHostFamily.h')
        # IOGraphicsFamily is not part of the XNU checkout.  The selected
        # IOHIDFamily sources only require the graphics-device type at this
        # layer (the real display provider is linked separately), so provide
        # the ABI-neutral declaration rather than inventing an implementation.
        (graphics/'IOGraphicsDevice.h').write_text(
            '#pragma once\n#include <IOKit/graphics/IOGraphicsTypes.h>\nclass IOGraphicsDevice;\n')
        # XNU 12377 does not ship the newer IOReporter headers used by this
        # IOHIDFamily tag.  Keep the exact HID implementation while providing
        # the small, ABI-neutral reporter surface it calls; reporter data is
        # not part of the NX769J native input bring-up contract yet.
        (temp/'IOKit/IOReporter.h').write_text('''#pragma once
#include <libkern/c++/OSObject.h>
#include <IOKit/IOReportTypes.h>
class OSSet;
class IOReporter : public OSObject {
public:
    static IOReturn configureAllReports(OSSet *, IOReportChannelList *, IOReportConfigureAction, void *, void *) { return kIOReturnUnsupported; }
    static IOReturn updateAllReports(OSSet *, IOReportChannelList *, IOReportUpdateAction, void *, void *) { return kIOReturnUnsupported; }
};
class IOSimpleReporter : public IOReporter {
public:
    static IOSimpleReporter *with(OSObject *, uint32_t, uint32_t) { return nullptr; }
    void addChannel(uint64_t, const char *) {}
    void incrementValue(uint64_t, int64_t) {}
};
class IOReportLegend : public OSObject {
public:
    static IOReportLegend *with(OSObject *) { return nullptr; }
    IOReturn addReporterLegend(IOReporter *, const char *, const char *) { return kIOReturnUnsupported; }
    OSObject *getLegend() { return nullptr; }
};
''')
        for src in source_root.glob('IOHIDFamily/*.h'):shutil.copyfile(src,hid/src.name)
        # The 2238 public drop truncates AppleHIDUsageTables.h and
        # IOHIDInductiveAllowList.h, and omits later IOHIDDevice property keys.
        shutil.copyfile(ROOT/'package/hid/AppleHIDUsageTables.h', hid/'AppleHIDUsageTables.h')
        for name in ('IOHIDEventTypes.h','IOHIDEventStructDefs.h','IOHIDEventMacroDefs.h','IOHIDEventFieldDefs.h'):
            src=ROOT/'package/hid'/name
            if src.is_file() and not (hid/name).is_file():
                shutil.copyfile(src, hid/name)
        allow=hid/'IOHIDInductiveAllowList.h'
        if allow.is_file():
            text=allow.read_text()
            if text.rstrip().endswith('\\'):
                allow.write_text(text.rstrip()[:-1]+'\n')
        staged=temp/'IOHIDFamily'; staged.mkdir()
        for src in (source_root/'IOHIDFamily').iterdir():
            if src.suffix in {'.h','.cpp','.c'}:
                shutil.copyfile(src, staged/src.name)
        shutil.copyfile(ROOT/'package/hid/AppleHIDUsageTables.h', staged/'AppleHIDUsageTables.h')
        event_cpp=staged/'IOHIDEvent.cpp'
        if event_cpp.is_file():
            event_cpp.write_text(event_cpp.read_text().replace(
                '#include <math.h>',
                '#ifndef NAN\n#define NAN __builtin_nanf("")\n#endif'))
        for name in ('IOHIDEventTypes.h','IOHIDEventStructDefs.h','IOHIDEventMacroDefs.h','IOHIDEventFieldDefs.h','IOHIDEventServiceFastPathUserClient.h'):
            src=ROOT/'package/hid'/name
            if src.is_file() and not (staged/name).is_file():
                shutil.copyfile(src, staged/name)
            if src.is_file() and not (hid/name).is_file():
                shutil.copyfile(src, hid/name)
        staged_allow=staged/'IOHIDInductiveAllowList.h'
        if staged_allow.is_file():
            text=staged_allow.read_text()
            if text.rstrip().endswith('\\'):
                staged_allow.write_text(text.rstrip()[:-1]+'\n')
        iface_h=staged/'IOHIDInterface.h'
        if iface_h.is_file() and 'ReportAvailable(' not in iface_h.read_text():
            iface_h.write_text(iface_h.read_text().replace(
                '    OSDeclareDefaultStructorsWithDispatch( IOHIDInterface )\n',
                '    OSDeclareDefaultStructorsWithDispatch( IOHIDInterface )\n'
                '    void ReportAvailable(uint64_t timestamp, uint32_t reportID,\n'
                '                         uint32_t reportLength, IOHIDReportType type,\n'
                '                         IOMemoryDescriptor *report, OSAction *action);\n'))
        iface_c=staged/'IOHIDInterface.cpp'
        if iface_c.is_file() and 'IOHIDInterface::ReportAvailable' not in iface_c.read_text():
            iface_c.write_text(iface_c.read_text()+
                '\nvoid IOHIDInterface::ReportAvailable(uint64_t, uint32_t, uint32_t,\n'
                '                                    IOHIDReportType, IOMemoryDescriptor *, OSAction *)\n'
                '{\n}\n')
        private=staged/'IOHIDPrivateKeys.h'
        if private.is_file() and 'kIOHIDRequiresTCCAuthorizationKey' not in private.read_text():
            private.write_text(private.read_text().replace(
                '#endif /* !_IOKIT_HID_IOHIDPRIVATEKEYS_H_ */',
                '#define kIOHIDRequiresTCCAuthorizationKey "RequiresTCCAuthorization"\n'
                '#define kIOHIDRegisterServiceKey "RegisterService"\n'
                '#define kIOHIDMultipleInterfaceEnabledKey "MultipleInterfaceEnabled"\n'
                '#define kIOHIDProtectedAccessKey "ProtectedAccess"\n'
                '#define kIOHIDRMDeviceStateKey "HIDRMDeviceState"\n'
                '#define kIOHIDDeviceForceInterfaceRematchKey "IOHIDDeviceForceInterfaceRematch"\n'
                '#define kIOHIDDKStartKey "HIDDKStart"\n'
                '#define kIOHIDDeviceMessagePropertyUpdateKeys "HIDRMDeviceState"\n'
                '#define kIOHIDSupportsIOFastPathKey "SupportsIOFastPath"\n'
                '#define kIOHIDSpatialBluetoothAccessoryKey "IsSpatialBluetoothHID"\n'
                '#define kIOHIDDeviceTypeHintKey "DeviceTypeHint"\n'
                '#define kIOHIDDeviceTypeHeadsetKey "Headset"\n'
                '#define kIOHIDPropagatePropertyKeys "HIDRMDeviceState"\n'
                '#define kIOHIDDeviceOpenedByEventSystemKey "DeviceOpenedByEventSystem"\n'
                '#define kIOHIDSupportsInputTopology "SupportsHIDInputTopology"\n'
                '#ifndef NX769J_HIDRM_DEVICE_STATE_DEFINED\n'
                'typedef enum { kHIDRMDeviceStateUnknown=0, kHIDRMDeviceStateAllowed, '
                'kHIDRMDeviceStateDenied, kHIDRMDeviceStateApproving } HIDRMDeviceState;\n'
                '#define NX769J_HIDRM_DEVICE_STATE_DEFINED 1\n'
                '#endif\n'
                '#endif /* !_IOKIT_HID_IOHIDPRIVATEKEYS_H_ */\n'))
        hid_private=hid/'IOHIDPrivateKeys.h'
        if hid_private.is_file() and 'kIOHIDRequiresTCCAuthorizationKey' not in hid_private.read_text():
            hid_private.write_text(hid_private.read_text().replace(
                '#endif /* !_IOKIT_HID_IOHIDPRIVATEKEYS_H_ */',
                '#define kIOHIDRequiresTCCAuthorizationKey "RequiresTCCAuthorization"\n'
                '#define kIOHIDRegisterServiceKey "RegisterService"\n'
                '#define kIOHIDMultipleInterfaceEnabledKey "MultipleInterfaceEnabled"\n'
                '#define kIOHIDProtectedAccessKey "ProtectedAccess"\n'
                '#define kIOHIDRMDeviceStateKey "HIDRMDeviceState"\n'
                '#define kIOHIDDeviceForceInterfaceRematchKey "IOHIDDeviceForceInterfaceRematch"\n'
                '#define kIOHIDDKStartKey "HIDDKStart"\n'
                '#define kIOHIDDeviceMessagePropertyUpdateKeys "HIDRMDeviceState"\n'
                '#define kIOHIDSupportsIOFastPathKey "SupportsIOFastPath"\n'
                '#define kIOHIDSpatialBluetoothAccessoryKey "IsSpatialBluetoothHID"\n'
                '#define kIOHIDDeviceTypeHintKey "DeviceTypeHint"\n'
                '#define kIOHIDDeviceTypeHeadsetKey "Headset"\n'
                '#define kIOHIDPropagatePropertyKeys "HIDRMDeviceState"\n'
                '#define kIOHIDDeviceOpenedByEventSystemKey "DeviceOpenedByEventSystem"\n'
                '#define kIOHIDSupportsInputTopology "SupportsHIDInputTopology"\n'
                '#ifndef NX769J_HIDRM_DEVICE_STATE_DEFINED\n'
                'typedef enum { kHIDRMDeviceStateUnknown=0, kHIDRMDeviceStateAllowed, '
                'kHIDRMDeviceStateDenied, kHIDRMDeviceStateApproving } HIDRMDeviceState;\n'
                '#define NX769J_HIDRM_DEVICE_STATE_DEFINED 1\n'
                '#endif\n'
                '#endif /* !_IOKIT_HID_IOHIDPRIVATEKEYS_H_ */\n'))
        # IOHIDSystem's public headers are split between the legacy directory
        # and IOKit/hidsystem.  The exact 2238.120.5 sources include both with
        # quoted includes (for example IOHIDSystem.h -> IOHIDWorkLoop.h), so
        # stage the complete header closure in one deterministic include root.
        for header_dir in (source_root/'IOHIDSystem', source_root/'IOHIDSystem/IOKit/hidsystem'):
            if header_dir.exists():
                for src in header_dir.rglob('*.h'):
                    shutil.copyfile(src, hidsys/src.name)
        dk=temp/'HIDDriverKit';dk.mkdir()
        for name in ('IOHIDDevice.h','IOHIDInterface.h','IOHIDEventService.h','IOHIDDeviceTypes.h','IOHIDEventTypes.h'):
            shutil.copyfile(ROOT/'package/hid/HIDDriverKit'/name, dk/name)
        analytics=temp/'IOKit/coreanalytics';analytics.mkdir(parents=True)
        (analytics/'CoreAnalyticsHub.h').write_text('''#pragma once
#include <IOKit/IOService.h>
#define kCoreAnalyticsMatchingClassName "CoreAnalyticsHub"
class CoreAnalyticsHub : public IOService {
public:
    void analyticsSendEventLazy(OSObject *, OSDictionary *) {}
};
''')
        for relative in SOURCES:
            source=temp/'IOHIDFamily'/Path(relative).name;obj=out/(source.stem+'.o')
            command=compiler(recipe,obj,source,tree)+['-include',str(ROOT/'package/hid/Nx769jHidCompile.h'),'-I',str(temp),'-I',str(temp/'IOKit/hidsystem'),'-I',str(temp/'IOHIDFamily'),'-I',str(source_root),'-I',str(tree/'.cache/fakeroot/usr/include'),'-idirafter',str(tree/'.cache/fakeroot/System/Library/Frameworks/Kernel.framework/Versions/A/PrivateHeaders'),'-D','kIOHIDDevicePrivilegedKey="IOHIDDevicePrivileged"','-Wno-missing-field-initializers','-Wno-error']
            subprocess.run(command,cwd=recipe['directory'],check=True);objects.append(obj)
    archive=out/'libIOHIDFamily2238.a';subprocess.run(['llvm-ar','rcs',str(archive),*(str(x) for x in objects)],check=True);print('IOHIDFamily base archive:',archive)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--tree',type=Path,required=True);p.add_argument('--source-root',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args();main(a.tree,a.source_root,a.out)
