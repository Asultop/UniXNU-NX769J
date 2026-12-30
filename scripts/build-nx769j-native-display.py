#!/usr/bin/env python3
"""Build the resident NX769J touch/DPU provider archive from exact XNU records.

NX769J_DISPLAY_TICKET_AUDIT=1 selects a diagnostic DIRECT build in an
empty NX769J_DISPLAY_OUT. It only samples already deferred queue heads.
"""
import hashlib, json, os, subprocess, sys
from pathlib import Path
import runpy
ROOT=Path(__file__).resolve().parents[1]
TREE=Path(os.environ.get('NX769J_DISPLAY_TREE') or ROOT).resolve()
DEVICE=Path(os.environ.get('UNIXNU_DEVICE') or ROOT)
IOREC=TREE/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'
CREC=TREE/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT/startup.o.json'
OUT=Path(os.environ.get('NX769J_DISPLAY_OUT') or TREE/'build/native-resident-display').resolve()

GOP_COMMIT = '526b52c107b3ed530683c0ae14dde0e400f4d24b'
GOP_SOURCE = 'c95091d206c590edb21f575d43d9d366d862fb5d255a1498cc05d86c5b092e98'
GOP_WIRE = '6e28d74dbf9c4a3df7fcf497e308830b45a7e7fa5d316be13e8af35324d3d3ec'
GOP_HALF = 'a7271b437deb79b1c5e2fc59e6d06a70ba07edca7155ba408222de978c48dcef'
OLD_SOURCE = '6260912583decf8c4374085c5021cffa2f59898fd5c2873d75871196839dab66'


def _historical_presenter(text):
    # waitSwap has marked this sequence delivered before it tries to map.
    # An unsuccessful mapping never reached the worker. Retire just that
    # offer, outside the lock, using completeSwap's sequence check. No
    # timeout or unacknowledged user job goes through this path.
    before = 'IOLockUnlock(gate);OSSafeReleaseNULL(map);__atomic_fetch_add(&native_gop_gpu_failures,1,__ATOMIC_RELAXED);return kIOReturnNoMemory;'
    after = '''IOLockUnlock(gate);
        OSSafeReleaseNULL(map);
        completeSwap(sequence, kIOReturnNoMemory);
        return kIOReturnNoMemory;'''
    if text.count(before) != 1:
        raise ValueError('Missing unique presenter mapping failure')
    text = text.replace(before, after)
    # A stop or client close can race createMappingInTask. Do not populate
    # the cache after that sequence has already been abandoned.
    before = 'Kept *victim=&kept[0];'
    after = '''if (!online || !swap.offered || swap.sequence != sequence) {
                IOLockUnlock(gate);
                map->release();
                memory->release();
                return kIOReturnAborted;
            }
            Kept *victim=&kept[0];'''
    if text.count(before) != 1:
        raise ValueError('Missing unique presenter mapping cache')
    text = text.replace(before, after)
    # Invalidate the offer before draining cached mappings. The mapping
    # thread checks the same sequence while holding the same gate.
    before = '''    dropKept();
    IOLockLock(gate);
    gpuClient=false;
    auto done=swap;swap={};
    IOLockUnlock(gate);'''
    if text.count(before) != 1:
        raise ValueError('Missing presenter teardown')
    after = before.split('\n', 1)[1] + '\n    dropKept();'
    text = text.replace(before, after)
    return text


def stage_presenter(source, destination, terminal=False, *, mainline=None):
    """Stage the checked presenter without changing the upstream checkout."""
    text = source.read_text(encoding='utf-8')
    digest = hashlib.sha256(text.encode()).hexdigest()
    if mainline is None:
        mainline = digest == GOP_SOURCE
    if digest != (GOP_SOURCE if mainline else OLD_SOURCE):
        raise ValueError('Presenter revision does not match the selected GPU profile')
    if mainline:
        # #32 already serializes reservation, mapping publication, failure
        # and withdrawal. Keep the new task and per-connection state intact.
        for filename, pin in (('NativeGOPWire.h', GOP_WIRE), ('NativeHalfCodes.h', GOP_HALF)):
            if hashlib.sha256(source.with_name(filename).read_text().encode()).hexdigest() != pin:
                raise ValueError('Mismatched mainline presenter header ' + filename)
        weak = '__attribute__((weak)) bool native_legacy_gpu_offer_admit(void *display) {(void)display;return true;}'
        if text.count(weak) != 1:
            raise ValueError('Unexpected admission hook')
        text = '#define NX769J_GOP_MAINLINE 1\n' + text.replace(
            weak, 'bool native_legacy_gpu_offer_admit(void *display);')
    else:
        text = _historical_presenter(text)
    # Only the Adreno handoff carries board lease tags. Validate the tag
    # under the same gate as the offered/delivered sequence. Once accepted,
    # publish the slot before clearing the swap and waking the copy worker.
    # Mapping failures and direct NativeGOPClient calls keep completeSwap.
    declaration = '    IOReturn completeSwap(uint64_t sequence,int status);'
    definition = 'IOReturn NativeGOPPresenter::completeSwap(uint64_t sequence,int status) {'
    admitted = '    if(!swap.offered || !swap.delivered || swap.sequence!=sequence) {IOLockUnlock(gate);return kIOReturnBadArgument;}'
    if mainline:
        admitted = admitted.replace('!swap.delivered', '!swap.map')
    hook = 'bool (*accept)(uint64_t,int &)'
    replacements = (
        ('#include "NativeGOPWire.h"', '''#include "NativeGOPWire.h"
#define NX769J_GOP_ACCEPT_HOOK 1
static bool nx769j_accept_handoff(uint64_t, int &);'''),
        (declaration, declaration + '\n    IOReturn completeChecked(uint64_t,int,' + hook + ');'),
        (definition, definition + '''
    return completeChecked(sequence,status,nullptr);
}
IOReturn NativeGOPPresenter::completeChecked(uint64_t sequence,int status,''' + hook + ''') {'''),
        (admitted, admitted + '''
    if (accept && !accept(sequence,status)) {
        IOLockUnlock(gate);
        return kIOReturnBadArgument;
    }'''),
        ('return p->completeSwap(q.sequence,(int)q.status);',
         'return p->completeChecked(q.sequence,(int)q.status,nx769j_accept_handoff);'),
    )
    for before, after in replacements:
        if text.count(before) != 1:
            raise ValueError('Missing unique presenter completion hook')
        text = text.replace(before, after)
    if mainline:
        # A direct client and the AGX route may share a task. Only the
        # connection that received the map can complete it.
        for old, new in (
            ('completeSwap(uint64_t sequence,int status)',
             'completeSwap(uint64_t sequence,int status,NativeGOPClient *client)'),
            ('completeChecked(uint64_t,int,' + hook + ');',
             'completeChecked(uint64_t,int,' + hook + ',NativeGOPClient *client=nullptr);'),
            ('int status,' + hook + ') {', 'int status,' + hook + ',NativeGOPClient *client) {'),
            ('return completeChecked(sequence,status,nullptr);',
             'return completeChecked(sequence,status,nullptr,client);'),
            ('client->controller->completeSwap(q.sequence,(int)q.status);',
             'client->controller->completeSwap(q.sequence,(int)q.status,client);'),
            (admitted, admitted.replace('!swap.map', '!swap.map || gpuConnection!=client')),
        ):
            if text.count(old) != (2 if old.startswith('completeSwap(') else 1):
                raise ValueError('Unexpected presenter connection check: ' + old)
            text = text.replace(old, new)
    if terminal:
        marker = '    void setMemorySource(IOService *source) {memorySource=source;}'
        if text.count(marker) != 1:
            raise ValueError('Missing unique AGX handoff close hook')
        text = text.replace(marker, '#define NX769J_GOP_CLIENT_CLOSE 1\n'
                            '#include "Nx769jClosedOffer.inc"\n' + marker)
    destination.mkdir(parents=True, exist_ok=True)
    (destination / source.name).write_text(text, encoding='utf-8')

def ticket_audit_enabled(direct):
    flag = os.environ.get('NX769J_DISPLAY_TICKET_AUDIT', '0')
    if flag == '0':
        return False
    output = os.environ.get('NX769J_DISPLAY_OUT')
    if flag != '1' or direct != '1' or not output:
        raise ValueError('NX769J_DISPLAY_TICKET_AUDIT=1 requires DIRECT and NX769J_DISPLAY_OUT')
    path = Path(output).resolve()
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        raise ValueError('NX769J_DISPLAY_TICKET_AUDIT requires a fresh NX769J_DISPLAY_OUT')
    return True


def client_close_enabled(direct):
    flag = os.environ.get('NX769J_GOP_CLIENT_CLOSE', '0')
    if flag == '0':
        return False
    if (flag != '1' or direct != '1' or os.environ.get('UNIXNU_IPSW_BUILD') != '24A446'
            or os.environ.get('UNIXNU_IOS_VERSION') != '27.0'
            or os.environ.get('XNU_RESIDENT_DRIVERS') != '1'
            or os.environ.get('XNU_RESIDENT_IO') != '1'
            or os.environ.get('NX769J_METAL_PROFILE') not in ('r272', 'mainline')):
        raise ValueError('AGX handoff close requires 24A446 Resident DIRECT with a paired NativeMetal profile')
    return True


def main():
    direct = os.environ.get('NX769J_RESIDENT_DIRECT', '0')
    terminal = client_close_enabled(direct)
    writer = os.environ.get('NX769J_GPU_WRITER', '0')
    companion = os.environ.get('NX769J_TB_UBWC', '0')
    bridge = os.environ.get('NX769J_TB_BRIDGE', '0')
    if bridge not in ('0', '1') or (bridge == '1' and
            (writer != '1' or os.environ.get('NX769J_GPU_IRQ') != '1')):
        raise ValueError('TB710FU interaction requires a paired NX writer and interrupt build')
    if companion not in ('0','1') or (companion == '1' and
            (writer != '1' or os.environ.get('NX769J_GPU_IRQ') != '1')):
        raise ValueError('TB710FU companions require paired writer and interrupt archives')
    if writer not in ('0','1') or (writer == '1' and not (
            terminal and direct == '1' and os.environ.get('NX769J_METAL_PROFILE') == 'mainline'
            and os.environ.get('NX769J_DISPLAY_OUT') and not OUT.is_relative_to(TREE)
            and not OUT.exists())):
        raise ValueError('Use a fresh mainline DIRECT presenter output for the writer path')
    if os.environ.get('XNU_RESIDENT_DRIVERS')!='1':
        return
    if direct not in ('0', '1') or (direct == '1' and
            (os.environ.get('UNIXNU_IPSW_BUILD') != '24A446' or
             os.environ.get('XNU_RESIDENT_IO') != '1' or
             os.environ.get('NX769J_METAL_PROFILE') not in ('r272', 'mainline'))):
        raise ValueError('Resident DIRECT requires the 24A446 NativeMetal V2 profile')
    ticket_audit = ticket_audit_enabled(direct)
    if not IOREC.is_file() or not CREC.is_file(): raise SystemExit('missing exact XNU compile records')
    record=json.loads(IOREC.read_text().strip().rstrip(','))
    sys.path.insert(0,str(TREE/'scripts'))
    compiler=runpy.run_path(str(ROOT/'scripts/build-nx769j-battery.py'))['compile_command']
    mainline = os.environ.get('NX769J_METAL_PROFILE') == 'mainline'
    gcc = DEVICE/'drivers/Unixnu-sm8650-common/kits/Sm8650Platform/Sm8650Gcc.c'
    if mainline:
        stage_gcc=runpy.run_path(str(ROOT/'scripts/nx769j_bluetooth_gcc.py'))['stage']
        gcc,uart14=stage_gcc(DEVICE,OUT)
    sources=[
        (DEVICE/'package/touch/GoodixBus.cpp',True),
        (DEVICE/'package/touch/GoodixTouch.cpp',True),
        (DEVICE/'package/display/Nx769jDpuSmmu.cpp',False),
        (DEVICE/'package/display/dpu/DpuQualifyProbe.cpp',False),
        (DEVICE/'package/display/Nx769jScanoutMode.cpp',False),
        (DEVICE/'package/display/Nx769jPanelRefresh.cpp',False),
        (DEVICE/'package/display/Nx769jResidentPresenter.cpp',False),
        (DEVICE/'package/display/GopPreview.cpp',False),
        (DEVICE/'package/drivers/Nx769jResidentIo.c',False),
        (DEVICE/'package/drivers/Nx769jResidentThermal.cpp',False),
        (DEVICE/'package/drivers/Nx769jPowerOwner.cpp',False),
        (gcc,False),
    ]
    OUT.mkdir(parents=True,exist_ok=True);objects=[]
    presenter = OUT / 'resident-gop'
    upstream = TREE/'drivers/GopFramebuffer/NativeGOPPresenter.cpp'
    if mainline:
        checkout = upstream.parent.resolve()
        head = subprocess.check_output(['git','-C',checkout,'rev-parse','HEAD'], text=True).strip()
        if head != GOP_COMMIT:
            raise ValueError('Mainline presenter must use GopFramebuffer ' + GOP_COMMIT)
    stage_presenter(upstream, presenter, terminal, mainline=mainline)
    for source,goodix in sources:
        obj=OUT/(source.stem+'.o')
        use_record=record if source.suffix!='.c' else json.loads(CREC.read_text().strip().rstrip(','))
        if source.name=='Nx769jResidentIo.c':
            bsd=CREC.parents[2]/'bsd/DEVELOPMENT/bsd_init.o.json'
            use_record=json.loads(bsd.read_text().strip().rstrip(','))
        command=compiler(use_record,obj,source,TREE)+[
            '-I',str(presenter),'-I',str(TREE/'drivers/GopFramebuffer'),'-I',str(DEVICE/'package/drivers'),'-I',str(DEVICE/'package/display'),'-I',str(DEVICE/'package/display/dpu'),
            '-I',str(DEVICE/'package/touch'),'-I',str(DEVICE/'package/usb'),
            '-I',str(DEVICE/'drivers/Unixnu-sm8650-common/kits/Sm8650Platform'),
            '-I',str(TREE/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT'),
            '-mgeneral-regs-only','-mstrict-align','-Wno-missing-field-initializers']
        if source.suffix=='.cpp': command.append('-DXNU_NATIVE_LEGACY_DISPLAY=1')
        if goodix:command.append('-DNX769J_HID_27=1')
        if bridge == '1' and source.name in ('GoodixTouch.cpp', 'Nx769jResidentPresenter.cpp'):
            command.append('-DNX769J_TB_BRIDGE=1')
        if direct == '1' and source.name == 'Nx769jResidentPresenter.cpp':
            command.append('-DNX769J_RESIDENT_DIRECT=1')
            if writer == '1':
                command.append('-DNX769J_GPU_WRITER=1')
            if companion == '1':
                command.append('-DNX769J_TB_UBWC=1')
            if ticket_audit:
                command.append('-DNX769J_DISPLAY_TICKET_AUDIT=1')
        if source.name=='GopPreview.cpp': command.append('-DNX769J_RESIDENT_IO=1')
        if source.name=='Nx769jResidentIo.c':
            command.append('-DNX769J_RESIDENT_HID=1')
            pair = os.environ.get('NX769J_UFS_ROOT_PAIR', '0')
            if pair not in ('0','1'):
                raise ValueError('Invalid resident root pair selection')
            if pair == '1':
                command.append('-DNX769J_UFS_ROOT_PAIR=1')
        subprocess.run(command,cwd=use_record['directory'],check=True);objects.append(obj)
    archive=OUT/'libNX769JDisplay.a'
    # Cached GNU archives may contain a long-name table. Appending Darwin
    # members does not convert that table and ld-classic can reject the whole
    # archive. Always create a fresh archive with exactly the current objects.
    archive.unlink(missing_ok=True)
    ar=['llvm-ar','--format=darwin','rcsD'] if os.environ.get('NX769J_DISPLAY_OUT') else ['xcrun','ar','rcs']
    subprocess.run([*ar,str(archive),*(str(x) for x in objects)],check=True)
    if mainline:
        digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
        uart14['object_sha256'] = digest(OUT/'Sm8650Gcc.o')
        receipt = dict(profile='mainline', component='GopFramebuffer', revision=GOP_COMMIT, uart14=uart14,
                       presenter=GOP_SOURCE, headers=[GOP_WIRE, GOP_HALF],
                       staged_sha256=digest(presenter/upstream.name), archive_sha256=digest(archive),
                       board_source=digest(DEVICE/'package/display/Nx769jResidentPresenter.cpp'),
                       gop_client_close=terminal, direct=direct == '1',
                       writer_report=writer == '1',
                       tb_ubwc=companion == '1',
                       tb_sources={name:digest(DEVICE/'package/display'/name) for name in
                                   ('Nx769jTb710Dpu.h','Nx769jTb710Pair.h','Nx769jTb710Companion.inc',
                                    'Nx769jGpuPresenter.inc','Nx769jDpuSmmu.cpp','Nx769jDpuSmmu.h')} if companion == '1' else {},
                       scanout_sha256=digest(DEVICE/'package/display/Nx769jResidentScanout.inc'))
        if bridge == '1':
            receipt['tb_bridge'] = {
                'touch': digest(DEVICE/'package/touch/GoodixTouch.cpp'),
                'touch_obj': digest(OUT/'GoodixTouch.o'),
                'presenter_obj': digest(OUT/'Nx769jResidentPresenter.o')}
        (OUT/'gop-mainline.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print(f'NX769J native display/touch archive: {archive}')

if __name__=='__main__':main()
