#!/usr/bin/env python3
"""Pair the R136 fileset carrier and R385 selector with a fresh DarwinBoot."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib
from unittest.mock import patch

import nx769j_bds as bds

BOARD = Path(__file__).resolve().parents[1]
CHARGER = BOARD/'firmware/charger'
RAM = runpy.run_path(str(CHARGER/'build-ram-loader.py'))
BASE = '1b8578c467ca28b0ce51ab4db6d3e71569f17e270f1dca157fd1741f132aa386'
DARWIN = 'e27fa7b0708023282b7bc9850e2b913efe96b51c'
REQUIRED = ('window-auto=0 outside-bs=0 outside-splash-tail=0 payload-disk-outside=0 '
            'cpumask=0xfd smp=1 armcpu-spi-ipi=1 armcpu-self-ipi=1 armcpu-diagnostics=1 '
            'nx769j-cdc=1 nx769j-cdc-wd=1 nx769j-cdc-early=1 nx769j-kick=1 nx769j-fb=1 '
            'offline-legacy-cpu-present=1').split()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def configuration(arguments=None):
    template = (BOARD/'firmware/menu/prelink.toml').read_text(encoding='ascii')
    if arguments is not None:
        value = arguments.strip()
        require(value.isascii() and value.isprintable(), 'Boot arguments must be one printable ASCII line')
        template, count = re.subn(r'^args = .*$', lambda _: 'args = ' + json.dumps(value), template, flags=re.M)
        require(count == 1, 'Missing fileset arguments')
    config = tomllib.loads(template)
    entries = config['entry']
    xnu = entries[0]
    require(config['boot'] == bds.SELECTOR and config['ui'] == {'theme':'oc-like'} and
            config['kits'] == {'autoload':False} and
            [e['id'] for e in entries] == ['xnu','android','twrp','edl','fastboot','shutdown'] and
            [(e['type'],e['action']) for e in entries[1:]] ==
            [('action',a) for a in ('boot-android','boot-recovery','edl','fastboot','shutdown')] and
            xnu['type']=='xnu' and xnu['path']=='Payloads/kernel.macho' and
            xnu['initrd']=='Payloads/scratch-data.img', 'Unexpected fileset menu routing')
    line = xnu['args']
    # Firmware adds USB observations after opening the disk. The final NUL
    # also has to fit in DarwinBoot's 1024-byte command line.
    require(len(line.encode('ascii')) + len(b' nx769j-fw=0x00000000\0') <= 1024, 'No room for nx769j-fw')
    tokens = line.split()
    for item in REQUIRED:
        require([x for x in tokens if x.split('=')[0] == item.split('=')[0]] == [item],
                'Missing or conflicting handoff argument ' + item)
    require(not any(t.split('=')[0] in ('nx769j-fw','cpus') for t in tokens), 'Reserved loader argument')
    return template.encode('ascii')


def mailbox(kernel):
    """Read the root file-backed writable segments used by NxPrepareObserver."""
    ordered = b'NX769J PRELINK STOP NST1 10180\0' in kernel
    size = 0x10180 if ordered else 0x10140
    count, extent = struct.unpack_from('<II',kernel,16)
    pos, end = 32, 32 + extent
    require(end <= len(kernel), 'Truncated root header')
    found = []
    modem = b'NX769J MPSS exit mask=' in kernel
    low = []
    for _ in range(count):
        require(pos+8 <= end, 'Short root command')
        cmd, length = struct.unpack_from('<II',kernel,pos)
        require(8 <= length <= end-pos and not length % 8, 'Invalid root command')
        if cmd == 25:
            require(length >= 72, 'Short root segment')
            va, span, off, n, _, prot = struct.unpack_from('<QQQQII',kernel,pos+24)
            require(n <= span and off+n <= len(kernel), 'Invalid root segment')
            if prot == 3:
                if modem:
                    p = off
                    while (p := kernel.find(b'NX9MPSS2',p,off+n)) >= 0:
                        if not ((va+p-off)&63):
                            require(p+32 <= off+n and not any(kernel[p+8:p+32]),
                                    'Invalid MPSS record extent')
                            low.append((p,va+p-off))
                        p+=8
                p = off
                while (p := kernel.find(b'NX27LOG1',p,off+n)) >= 0:
                    if not ((va + p - off) & 63):
                        require(p + size <= off+n and not any(kernel[p+8:p+size]), 'Invalid mailbox extent')
                        found.append((p,va+p-off))
                    p += 8
        pos += length
    require(pos==end and len(found)==1, 'Missing or ambiguous CPU1 mailbox')
    result=dict(bytes=size, orderly=ordered, file_offset=found[0][0], vmaddr=found[0][1])
    if modem:
        require(len(low)==1 and ordered and (low[0][0]+32<=found[0][0] or
                low[0][0]>=found[0][0]+size), 'Missing, ambiguous or overlapping MPSS record')
        result['modem']=dict(file_offset=low[0][0],vmaddr=low[0][1],bytes=32)
    return result


def stage_progress(driver, console, extent=0x10140, clock=False):
    """Instrument the pinned fileset loader after observer and sparse staging."""
    shutil.copyfile(console/'iso_font.c', driver/'iso_font.c')
    for name in ('Nx769jPrelinkProgress.h', 'Nx769jPrelinkCopy.h', 'Nx769jPrelinkTiming.h'):
        shutil.copyfile(CHARGER/name, driver/name)
    renderer = (BOARD/'package/usb/Nx769jBootLog.h').read_text()
    timing = (BOARD/'firmware/xnup/Nx769jLoaderProgress.h').read_text()
    # Keep only the row filter, without importing the Resident entry ABI.
    renderer += '\n' + timing[timing.index('static inline int nx_loader_dirty_row('):
                               timing.index('static inline uint64_t nx_loader_us(')]
    renderer = renderer.replace('__builtin_memcmp(', 'CompareMem(').replace('__builtin_memcpy(', 'CopyMem(')
    (driver/'Nx769jBootLog.h').write_text(renderer)
    require(extent in (0x10140,0x10180), 'Unexpected CPU1 layout')
    launch = driver/'Launch.h'
    for old,new in [('0x10100',hex(extent)), ('0x100f8',hex(extent-8))]:
        text=launch.read_text()
        require(text.count(old)==(3 if old=='0x10100' else 1), 'Changed mailbox scan')
        launch.write_text(text.replace(old,new))
    path = driver/'DarwinBoot.c'
    original = path.read_text()
    if clock:
        shutil.copyfile(BOARD/'firmware/xnup/Nx769jClock.h',driver/'Nx769jClock.h')
        shutil.copyfile(CHARGER/'Nx769jPrelinkClock.h',driver/'Nx769jPrelinkClock.h')
        for old,new in (
            ('#include "NxAdspBridge.h"', '#include "NxAdspBridge.h"\n#include "Nx769jPrelinkClock.h"'),
            ('  UINTN  FloorCandidate;', '  UINTN  ClockCandidate = MAX_UINTN;\n  UINTN  FloorCandidate;'),
            ('    // The lowest address the window', '''    if (AsciiStrCmp ((CONST CHAR8 *)(Data + *Offset - 36), "nx769j-clock") == 0) {
      if (ClockCandidate != MAX_UINTN || Length != sizeof (struct nx_boot_clock)) return FALSE;
      ClockCandidate = *Offset;
    }
    // The lowest address the window'''),
            ('  if (FloorCandidate != MAX_UINTN) {', '''  if (ClockCandidate != MAX_UINTN) {
    if (Path != 1 || mNxClockOffset != MAX_UINTN) return FALSE;
    mNxClockOffset = ClockCandidate;
  }
  if (FloorCandidate != MAX_UINTN) {'''),
            ('  if (!AdtNode (Tree,', '  mNxClockOffset = MAX_UINTN;\n  if (!AdtNode (Tree,'),
            ('  if (!AdtWindowConsistent (WindowFloor,', '''  if (!NxStampClock (Tree, TreeSize)) { Status = EFI_COMPROMISED_DATA; goto Fail; }
  if (!AdtWindowConsistent (WindowFloor,''')):
            require(original.count(old)==1,'Changed clock hook '+old)
            original=original.replace(old,new)
    start = original.index('STATIC\nEFI_STATUS\nEFIAPI\nBoot (')
    end = original.index('STATIC UNIXNU_LOADER_PROTOCOL mLoader', start)
    text = original[start:end]
    require('NX769J sparse kernel verified' in text and 'NxStartObserver (Observer)' in text and
            '0x80000035' in original[:start], 'Missing fileset or observer stage')

    def replace(old, new, count=1):
        nonlocal text
        require(text.count(old) == count, 'Unexpected DarwinBoot anchor ' + old)
        text = text.replace(old, new)

    replace('  (VOID)This;', '  (VOID)This;\n  NxBegin ();')
    for status, count in [('EFI_INVALID_PARAMETER',1),('EFI_UNSUPPORTED',1),('EFI_BAD_BUFFER_SIZE',2),('Status',3)]:
        replace('return '+status+';', 'return NxRefuse ('+status+');', count)
    steps = [
        ('  if (!RamdiskLayout (Request->Ramdisk,', 'CHECK PACKED RAM DISK'),
        ('  Status = gBS->HandleProtocol (Request->Volume,', 'OPEN FILESET VOLUME'),
        ('  Status = ReadFile (Root, Request->KernelPath,', 'READ SPARSE KERNEL'),
        ('    CopyRamdisk (Raw, Image, ImageSize, TRUE);', 'EXPAND AND VERIFY KERNEL'),
        ('  Status = ParseKernel (Image, ImageSize, &Kernel);', 'CHECK MH_FILESET AND XNU ENTRY'),
        ('  Status = ReadFile (Root, TreePath, SIZE_16MB, &Tree,', 'READ APPLE DEVICE TREE'),
        ('  Status = ReadFile (Root, TreePath, SIZE_16MB, &TrustCaches,', 'CHECK TRUST CACHE'),
        ('  Status = ReadFile (Root, TreePath, SIZE_64MB, &Addon,', 'CHECK GRAPHICS AND POLICY INPUTS'),
        ('  if (DarwinBootArgDisabled (CommandLine, "nx769j-batt=2")) {', 'CHECK OPTIONAL RAM MEDIA'),
        ('  Status = ReadBootVideo (Video);', 'VERIFY DISPLAY AND MEMORY WINDOW'),
        ('  ZeroMem ((VOID *)(UINTN)Address, (UINTN)Used);', 'STAGE KERNEL AND BOOT ARGUMENTS'),
        ('  // Every file is read;', 'CHECK EFI MEMORY OWNERSHIP'),
        ('  if (DarwinBootArgDisabled (CommandLine, "nx769j-cdc-early=1") &&', 'PREPARE CPU1 CONSOLE'),
        ('  // Only commit once the XNU entry', 'CHECK DEVICE HANDOFF RECORDS'),
        ('  for (Attempt = 0; Attempt < 3; Attempt++) {', 'FINAL MEMORY MAP AND EXIT'),
        ('      UINT64 Mailbox = (Observer != 0) ? NxStartObserver (Observer) : 0;', 'EXIT COMPLETE  /  START CPU1 CDC'),
    ]
    for stage,(anchor,title) in enumerate(steps, 2):
        indent = anchor[:len(anchor)-len(anchor.lstrip())]
        replace(anchor, f'{indent}NxStep ({stage}, "{stage:02d} {title}");\n' + anchor)
    # The original layout, segment validation, full SHA and both copy loops
    # remain intact. Avoid zeroing bytes that those loops overwrite.
    replace('    Raw = AllocateZeroPool (Expanded);', '    Raw = AllocatePool (Expanded);')
    replace('    CopyRamdisk (Raw, Image, ImageSize, TRUE);',
            '    mNxSparseSaved = NxSparseClear (Raw, Expanded, Image, ImageSize);\n'
            '    CopyRamdisk (Raw, Image, ImageSize, TRUE);')
    replace('  ZeroMem ((VOID *)(UINTN)Address, (UINTN)Used);',
            '  mNxFilesetSaved = NxFilesetClear ((VOID *)(UINTN)Address, (UINTN)Used, &Kernel, ImageSize);')
    replace('  Status = ReadBootVideo (Video);',
            '  Status = ReadBootVideo (Video);\n'
            '  if (EFI_ERROR (Status) || !NxPortrait (Video)) mNxPixels = NULL;')
    replace('      UINT64 Mailbox = (Observer != 0) ? NxStartObserver (Observer) : 0;',
            '      if (Observer) {\n'
            '        struct nx_diag_handoff *H = (VOID *)(UINTN)Observer;\n'
            '        NxRecordTiming (H->log, sizeof (H->log));\n'
            '      }\n'
            '      UINT64 Mailbox = (Observer != 0) ? NxStartObserver (Observer) : 0;\n'
            '      NxStep (18, Mailbox ? "18 DARWINENTER  /  XNU AND CPU1 CDC" : "18 DARWINENTER  /  XNU");')
    # Keep the GOP in boot_args. Suppress the legacy corner marker only on
    # the qualified full-screen panel. The cache and MMU handoff stays intact.
    replace(' Video[0], Video[2] * Video[4], Mailbox);',
            ' mNxPixels ? 0 : Video[0], Video[2] * Video[4], Mailbox);', 2)
    replace('  // The same facts in large type', '  if (mNxPixels == NULL) {\n  // The same facts in large type')
    replace('  NxStep (16,', '  }\n  NxStep (16,')
    # Keep the exact QEMU serial output. Do not call console protocols in
    # the final-map loop or after a successful ExitBootServices.
    text = re.sub(r'(?m)^(\s*)Print \(', r'\1NxPrint (', text)
    text = re.sub(r'(?m)^(\s*)DEBUG \(\(DEBUG_ERROR, "EBS FAIL', r'\1NxRefuse (Status);\n\1DEBUG ((DEBUG_ERROR, "EBS FAIL', text)
    require(text.count('NxStep (') == 17 and text.count('NxRefuse (') == 11,
            'Unexpected progress or failure sites')
    path.write_text(original[:start] + '#include "Nx769jPrelinkProgress.h"\n\n' + text + original[end:])


def bind(bt, mu, original, menu, loader):
    require(sha(original) == BASE and sha(menu) == bds.MENU_SHA, 'Wrong R136 FD or R385 selector')
    tools = mu/'BaseTools/Source/C/bin'
    lz, tiano = tools/'LzmaCompress', tools/'TianoCompress'
    require(sha(lz.read_bytes()) == RAM['COMPRESSOR'] and sha(tiano.read_bytes()) == bds.TIANO,
            'Unexpected Mu compressor')
    def convert(data, argv):
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp)/'in', Path(tmp)/'out'
            src.write_bytes(data)
            subprocess.run([*argv, '-o',dst,src], check=True)
            return dst.read_bytes()
    def compress(data, **kwargs):
        return convert(data,[lz,'-e'])
    def codec(data, decode):
        return convert(data,[tiano,'-d' if decode else '-e','--uefi'])
    def inventory(blob):
        return [(g,sha(f)) for _,g,f in bt.fv_files(bt.compressed_volume(blob)[4],8)[2]
                if g not in (RAM['LOADER'], bds.MENU, bds.BDS)]
    with patch.object(bt.lzma,'compress',compress):
        updated,_ = bt.replace_loader(original, menu, bds.MENU)
        updated,_ = bt.replace_loader(updated, loader, RAM['LOADER'])
    result = bds.build(bt, updated, codec, compress)
    bds.verify(bt, result, {'single_fv_menu': bds.receipt()}, True)
    require(inventory(original) == inventory(result) and len(inventory(result)) == 58 and
            bt.loader_pe(result, RAM['LOADER']) == loader and bt.loader_pe(result,bds.MENU) == menu and
            len(bt.compressed_volume(result)[4])-8 <= 0x410000, 'Unexpected paired FV contents')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('core','mu','base','menu','kernel','console','out'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--args-file',type=Path)
    parser.add_argument('--mpss-pages',action='store_true',help='Prove the effective memory type and access to all five modem pages')
    a = parser.parse_args()
    core,mu,out = a.core.resolve(),a.mu.resolve(),a.out.resolve()
    sys.path.insert(0,str(core/'scripts'))
    from unixnu import boot_template as bt
    original, menu = a.base.read_bytes(), a.menu.read_bytes()
    require(sha(original)==BASE and sha(menu)==bds.MENU_SHA, 'Wrong R136 FD or R385 selector')
    conf = configuration(a.args_file.read_text(encoding='ascii') if a.args_file else None)
    revision = subprocess.check_output(['git','-C',core,'ls-tree','HEAD','drivers/DarwinBoot'],text=True)
    require(revision.strip() == '160000 commit '+DARWIN+'\tdrivers/DarwinBoot', 'Unexpected DarwinBoot gitlink')
    kernel = a.kernel.read_bytes()
    require(len(kernel) >= 32 and struct.unpack_from('<II',kernel)==(0xfeedfacf,0x0100000c)
            and struct.unpack_from('<I',kernel,12)[0]==12 and b'com.apple.kernel\0' in kernel,
            'Expected a prelinked arm64 MH_FILESET')
    pin = sha(kernel)
    box = mailbox(kernel)
    clock = b'NX769J CLOCK apid=' in kernel
    fan = b'NX769J COOLING fileset n=' in kernel
    require(not fan or box['orderly'], 'Cooling requires a complete supervised mailbox')
    if clock:
        require('nx769j-pmic-ro=1' in tomllib.loads(conf.decode())['entry'][0]['args'].split(),
                'Clock provider requires nx769j-pmic-ro=1')
    # CLANGPDB uses /usr/bin/clang. Keep the freestanding CPU1 build
    # on the matching ELF tools even if the XNU Darwin wrapper is first.
    llvm = Path('/usr/bin')
    require(all((llvm/name).is_file() for name in ('clang','ld.lld','llvm-objcopy')),
            'Missing native ELF compiler or linker')
    os.environ['NX769J_LLVM_BIN'] = str(llvm)
    os.environ['PATH'] = str(llvm) + os.pathsep + os.environ['PATH']
    require(not a.out.is_symlink() and not (out.exists() and
            (not out.is_dir() or any(out.iterdir()))), 'Expected new or empty firmware output')
    out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='nx769j-fileset-') as tmp:
        work=Path(tmp)
        RAM['stage'](core,mu,work,original,True,a.kernel.resolve(),provider_fv=True,load_only=True,prelink=True,fan_auto=fan)
        driver=work/'DarwinBootPkg/Driver'
        stage_progress(driver,a.console.resolve(),box['bytes'],clock)
        if a.mpss_pages:
            require('modem' in box and box['orderly'], 'MPSS pages require the guarded monitor')
            runpy.run_path(str(CHARGER/'owner/stage_mpss_v3.py'))['stage'](driver)
        sources = {p.name:sha(p.read_bytes()) for p in driver.iterdir() if p.is_file()}
        if b'NX769J MPSS exit mask=' in kernel:
            source=(driver/'DarwinBoot.c').read_text()
            start=source.index('NxMpssQuietReserve (')
            get=source.index('Status = gBS->GetMemoryMap (',start)
            sample=source.index('NxMpssQuietMap (',get)
            rewrite=source.index('DarwinDescribeInputs (',get)
            exit_at=source.index('Status = gBS->ExitBootServices (',get)
            finish=source.index('NxMpssQuietFinish (',exit_at)
            require(kernel.count(b'NX9MPSS2'+bytes(24))==1 and b'NX9MPSS1' not in kernel and
                    sample < rewrite < exit_at and 'gBS->' not in source[sample:exit_at] and
                    finish < source.index('NxStartObserver (Observer)',exit_at) and
                    source.count('NxMpssQuietAbort (')==1 and 'NxMpssExit.h' in sources,
                    'Unpaired or misplaced modem boot handoff')
        loader=RAM['build'](core,mu,work,out)
    require(loader.count(bytes.fromhex(pin))==1 and b'06 CHECK MH_FILESET' in loader and
            b'18 DARWINENTER' in loader and b'EFI / FILESET' in loader and
            'NX769J sparse kernel verified'.encode('utf-16le') in loader, 'Missing fileset loader binding')
    require((b'NX769J FAN observer cutoff=1' in loader)==fan and
            all(b'NX769J EDL '+s in loader for s in (b'STOPPING ',b'QUIESCED ',b'ERROR ORDERLY REFUSED')),
            'CPU1 handoff mismatch')
    require(a.mpss_pages==(b'NX769J MPSS pages attr=' in loader),'Missing MPSS permission report')
    fd = bind(bt, mu, original, menu, loader)
    _,_,_,section,expanded = bt.compressed_volume(fd)
    for name,data in [('normal.fd',fd),('encoded.bin',section[24:]),('expanded.bin',expanded),('unixnu.toml',conf)]:
        (out/name).write_bytes(data)
    receipt=dict(kernel_sha256=pin, darwinboot=DARWIN, base_sha256=BASE, loader_sha256=sha(loader),
                 menu_sha256=sha(menu), single_fv_menu=bds.receipt(), preserved_modules=58,
                 fileset=True, mailbox=box, clock=clock, fan_auto=fan, boot_arguments=len(tomllib.loads(conf.decode())['entry'][0]['args']),
                 configuration_sha256=sha(conf), fd_sha256=sha(fd), sources=sources)
    (out/'uefi.json').write_text(json.dumps(receipt,sort_keys=True,indent=2)+'\n')
    print('Paired MH_FILESET',pin,'FD',sha(fd))


if __name__=='__main__':
    main()
