#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build the NX769J GOP provider against the original 24A446 D94AP fileset.

The ABI generator and fixture follow hannana-26/UniXNU-houji-ios27 7f433e5
and UniXNU-sheng. Keep the original IOSurface and IOMobileGraphicsFamily.
Only the owned GOP, state and HID classes run late constructors.
"""
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
from kernel_target import ARCH, IOS_VERSION, TRIPLE, check_object
from nx769j_legacy_direct import patch as patch_direct_scanout

if os.environ.get('XNU_NATIVE_LEGACY_DISPLAY') != '1':
    print('Skipping the D94AP GOP provider for the non-display configuration')
    sys.exit(0)
if (ARCH != 'arm64e' or IOS_VERSION != '27.0' or os.environ.get('UNIXNU_IPSW_BUILD') != '24A446'
        or os.environ.get('UNIXNU_XNU_TARGET') != 'ios' or os.environ.get('XNU_KERNEL_CHAINED_FIXUPS') != '1'
        or os.environ.get('UNIXNU_ROOT_OS_UUID', '').upper() != 'E3F4AED0-4454-4D5B-833C-E27E99C4F67B'
        or os.environ.get('XNU_NATIVE_ADRENO') != '0'):
    raise SystemExit('Expected the board-owned arm64e D94AP 24A446 fileset')
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'build/native-legacy-display'
OUT.mkdir(parents=True, exist_ok=True)
FAMILY_TEXT = (0xfffffff00a17cc80, 0xfffffff00a19b000)
ABI_PATH = Path(__file__).resolve().with_name('legacy-display-24A446-d94ap.json')
abi = json.loads(ABI_PATH.read_text())
# The fileset emitter retains D94AP at its original address. The static
# prelinker's --slide option is not the collection slide for MH_FILESET.
if (abi['kernelcache_sha256'] != 'fa07057bf34f33af1ec26681ad0c87c13e5aaa548a300740eddb0e92876e5f95'
        or abi['collection_slide'] != '0x0'
        or hashlib.sha256(ABI_PATH.read_text().encode()).hexdigest() != '6045173deec02c82f38e77be17376d860b3260440e5ce365a1b1dbace154303d'):
    raise SystemExit('Wrong or unreviewed D94AP display fixture')
slide = int(abi['collection_slide'], 16)
# Original targets are fixed collection addresses. XnuPrelink recomputes the
# BTI/B adapter displacement after placing native text; no prior build is needed.
slots = [(int(t, 16), int(d, 16)) for t, d in abi['slots']]
D, R = abi['display'], abi['request']


def run(cmd, **kw):
    return subprocess.check_output([str(x) for x in cmd], timeout=300, **kw)


def require(v, why):
    if not v:
        raise SystemExit(why)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def replace_function(text, signature, replacement):
    """Replace one complete C++ function body using balanced braces."""
    require(text.count(signature) == 1, f'Expected one function: {signature}')
    start = text.index(signature)
    brace = text.index('{', start)
    depth = 0
    for index in range(brace, len(text)):
        if text[index] == '{':
            depth += 1
        elif text[index] == '}':
            depth -= 1
            if depth == 0:
                return text[:start] + replacement + text[index + 1:]
    raise SystemExit(f'Unterminated function: {signature}')


def discriminator(name):
    """clang ptrauth_string_discriminator: SipHash-2-4 with the fixed key, modulo 0xffff, plus one."""
    mask = (1 << 64) - 1
    rotl = lambda x, b: ((x << b) | (x >> (64 - b))) & mask  # noqa: E731
    key = bytes([0xb5, 0xd4, 0xc9, 0xeb, 0x79, 0x10, 0x4a, 0x79, 0x6f, 0xec, 0x8b, 0x1b, 0x42, 0x87, 0x81, 0xd4])
    k0, k1 = struct.unpack('<2Q', key)
    v = [0x736f6d6570736575 ^ k0, 0x646f72616e646f6d ^ k1, 0x6c7967656e657261 ^ k0, 0x7465646279746573 ^ k1]

    def rounds(n):
        for _ in range(n):
            v[0] = (v[0] + v[1]) & mask; v[1] = rotl(v[1], 13) ^ v[0]; v[0] = rotl(v[0], 32)
            v[2] = (v[2] + v[3]) & mask; v[3] = rotl(v[3], 16) ^ v[2]
            v[0] = (v[0] + v[3]) & mask; v[3] = rotl(v[3], 21) ^ v[0]
            v[2] = (v[2] + v[1]) & mask; v[1] = rotl(v[1], 17) ^ v[2]; v[2] = rotl(v[2], 32)
    data = name.encode()
    full = len(data) & ~7
    for i in range(0, full, 8):
        m = struct.unpack_from('<Q', data, i)[0]
        v[3] ^= m; rounds(2); v[0] ^= m
    b = len(data) << 56 & mask
    for i, c in enumerate(data[full:]):
        b |= c << (8 * i)
    v[3] ^= b; rounds(2); v[0] ^= b; v[2] ^= 0xff; rounds(4)
    return (v[0] ^ v[1] ^ v[2] ^ v[3]) % 0xffff + 1


# Prototypes of the original slots the owned backend overrides or calls; every other slot is an opaque dispatch target.
PROTOTYPES = {
    'isMainDisplay': 'bool isMainDisplay()', 'getDotPitch': 'IOReturn getDotPitch(uint32_t *)',
    'supportedFrameInfo': 'IOReturn supportedFrameInfo(uint32_t,uint32_t *,char *,uint32_t *)=0',
    'getDisplayDimensions': 'void getDisplayDimensions(uint32_t *,uint32_t *)', 'startHardware': 'bool startHardware()',
    'kickSwapQueue': 'void kickSwapQueue()', 'completeCurrentSwap': 'void completeCurrentSwap()',
    'validateSwap': 'bool validateSwap(const OriginalLegacySwapRequest *)',
    'getRefreshAttributes': 'bool getRefreshAttributes(uint64_t *,bool)',
    'collectCompletionReports': 'IOReturn collectCompletionReports(uint32_t,void *,uint32_t *,uint32_t)=0',
    'applyStateRequest': 'int applyStateRequest(OriginalLegacyStateRequest *,bool)',
    # Slot 366: swap_wait_gated calls it (this only, result logged) after a swap waited 5 s, then cancels its own queue (slot 367).
    'cancelSwapsAfterTimeout': 'bool cancelSwapsAfterTimeout()',
    # Slot 316 initializes optional family state and returns void; x0 is not an IOSurface result.
    'create_default_fb_surface': 'void create_default_fb_surface()'}
by_slot = {slot: name for name, slot in abi['methods'].items()}
pure = {i for i, (t, _) in enumerate(slots) if t == slots[214][0]}
renames = []
for base, (name, suffix) in abi['names'].items():
    mangled = f'_ZN25IOMobileFramebufferLegacy{len(name)}{name}{suffix}'
    slot = abi['methods'].get(base) or int(base[len('opaque'):])
    require(discriminator(mangled) == slots[slot][1], f'Reviewed name {name} has the diversity of slot {slot}')
    renames.append(f'#define {base} {name}\n')
leaves = ' '.join(f'LEAF({i})' for i in abi['leaves'])
header = f'''// SPDX-License-Identifier: BSD-2-Clause-Patent
// Opaque ABI storage for the original iOS 27 (24A446) class, generated from {ABI_PATH.name}. Each original slot is declared
// under a name whose pointer-authentication discriminator is the original slot's diversity (the names below), so original
// callers authenticate the owned subclass's entries. Only qualified base prototypes may be called from source.
#pragma once
#include <IOKit/IOService.h>
#include <libkern/libkern.h>
extern "C" OSObject *native_legacy_default_surface_create(OSObject *,uint32_t,uint32_t);
struct OriginalLegacySwapRequest;
struct OriginalLegacyStateRequest {{uint32_t skipRequested,requested,skipPowered,powered;uint8_t changed;uint8_t pad[11];}};
static constexpr unsigned kLegacyVsyncClients={D['vsync_clients']};
static constexpr unsigned kRequestRect0={R['rect0']},kRequestRect1={R['rect1']},kRequestMasks={R['masks']},kRequestOptions={R['options']},kRequestDims={R['dims']},kRequestSurfaces={R['surfaces']};
#define NATIVE_LEGACY_LEAVES(LEAF) {leaves}
#define NATIVE_LEGACY_DEFAULT_SURFACE 1
#define NATIVE_LEGACY_CANCEL_SWAPS 1
static constexpr unsigned kLegacyDefaultSurface={D['default_surface']};
{''.join(renames)}class IOMobileFramebufferLegacy : public IOService {{
 OSDeclareAbstractStructors(IOMobileFramebufferLegacy)
 unsigned char originalPrivate[{abi['instance_size']}-sizeof(IOService)];
public:
 bool installDefaultSurface(uint32_t width,uint32_t height) {{
  auto self=reinterpret_cast<unsigned char *>(this);
  OSObject *root=nullptr,*surface=nullptr;
  memcpy(&surface,self+kLegacyDefaultSurface,sizeof(surface));
  if(surface)return true;
  memcpy(&root,self+{D['surface_root']},sizeof(root));
  if(!root)return false;
  surface=native_legacy_default_surface_create(root,width,height);
  if(!surface)return false;
  // Transfer the factory reference to the family; its stop path releases this field.
  memcpy(self+kLegacyDefaultSurface,&surface,sizeof(surface));
  return true;
 }}
 void installBootDimensions(uint32_t width,uint32_t height) {{
  memcpy(reinterpret_cast<unsigned char *>(this)+{D['width']},&width,4);memcpy(reinterpret_cast<unsigned char *>(this)+{D['height']},&height,4);
 }}
 const OriginalLegacySwapRequest *pendingSwapRequest() const {{
  const OriginalLegacySwapRequest *request=nullptr;
  memcpy(&request,reinterpret_cast<const unsigned char *>(this)+{D['head']},sizeof(request));return request;
 }}
 const OriginalLegacySwapRequest *queuedAfter(const OriginalLegacySwapRequest *request) const {{
  if(!request)return nullptr;
  const OriginalLegacySwapRequest *next=nullptr;
  memcpy(&next,reinterpret_cast<const unsigned char *>(request)+{R['next']},sizeof(next));return next;
 }}
 // Tail queue: head {D['head']}, tail pointer {D['tail']}, each request's next {R['next']} and previous-link {R['prev']}; the head moves
 // to the current-swap slot {D['current']} for the original completion body.
 bool activateOnlyPendingSwap(const OriginalLegacySwapRequest *request) {{
  auto self=reinterpret_cast<unsigned char *>(this);
  auto bytes=reinterpret_cast<const unsigned char *>(request);
  const void *current=nullptr,*head=nullptr,*tail=nullptr,*next=nullptr,*previous=nullptr;
  memcpy(&current,self+{D['current']},8);memcpy(&head,self+{D['head']},8);memcpy(&tail,self+{D['tail']},8);
  if(!request || current || head!=request)return false;
  memcpy(&next,bytes+{R['next']},8);memcpy(&previous,bytes+{R['prev']},8);
  if(previous!=self+{D['head']})return false;
  if(next) {{
   const void *link=self+{D['head']};
   memcpy(const_cast<unsigned char *>(reinterpret_cast<const unsigned char *>(next))+{R['prev']},&link,8);
  }} else if(tail!=bytes+{R['next']})return false;
  memcpy(self+{D['current']},&request,8);
  if(next) {{memcpy(self+{D['head']},&next,8);}}
  else {{const void *empty=nullptr,*emptyTail=self+{D['head']};memcpy(self+{D['head']},&empty,8);memcpy(self+{D['tail']},&emptyTail,8);}}
  return true;
 }}
 void free() override;
 bool init(OSDictionary *properties=nullptr) override;
 IOReturn setProperties(OSObject *) override;
 void systemWillShutdown(IOOptionBits) override;
 IOService *probe(IOService *,SInt32 *) override;
 bool start(IOService *) override;
 void stop(IOService *) override;
 IOWorkLoop *getWorkLoop() const override;
 IOReturn newUserClient(task_t,void *,UInt32,IOUserClient **) override;
 IOReturn setPowerState(unsigned long,IOService *) override;
'''
for i in range(168, len(slots)):
    if i in by_slot:
        header += f' virtual {PROTOTYPES[by_slot[i]]};\n'
    elif i in pure:
        header += f' virtual __attribute__((noreturn)) void opaque{i}()=0;\n'
    else:
        header += f' virtual __attribute__((deprecated("Unclassified ABI: never call from source"))) void opaque{i}();\n'
header += f'}};\nstatic_assert(sizeof(IOMobileFramebufferLegacy)=={abi["instance_size"]},"Actual original instance extent");\n'
(OUT / 'OriginalLegacyFramebufferABI.h').write_text(header)
# The board probe and the owned support code, compiled with the kernel's own C++ flags.
r = json.loads((ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json').read_text().strip().rstrip(','))
source = ROOT / 'kits/nx769j/display/LegacyDisplayProbe.cpp'

def compile_cpp(src, dst, extra=()):
    cmd, args, i = [], r['arguments'], 0
    while i < len(args):
        value = args[i]
        if value == r['file']:
            cmd.append(str(src))
        elif value == '-o':
            cmd += ['-o', str(dst)]
            i += 1
        elif value in ('-MF', '-MT', '-MJ', '-MQ', '--serialize-diagnostics'):
            i += 1
        elif value in ('-MD', '-MMD', '-MP'):
            pass
        elif value == '-Xclang' and args[i + 1].startswith('-W'):
            i += 1
        elif not value.startswith('-W'):
            cmd.append(value)
        i += 1
    cmd += ['-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', '-Wno-unnecessary-virtual-specifier', '-Wno-c99-designator',
            '-Wno-missing-designated-field-initializers', '-Wno-reorder-init-list',
            '-Wno-deprecated-enum-enum-conversion',
            '-I', str(ROOT), '-I', str(ROOT / '.cache/xnu-work/osfmk'), '-I', str(ROOT / '.cache/fakeroot/usr/include'), *extra]
    cmd = [value for value in cmd if not (isinstance(value,str) and value.startswith('--target='))]
    cmd += ['--target=arm64e-apple-ios27.0']
    run(cmd, cwd=r['directory'])
    check_object(dst.read_bytes(), src.stem)


def compile_c(src, dst, extra=(), recipe='osfmk/DEVELOPMENT/startup.o.json'):
    """A C board core with the flags of one kernel C file (same record as sheng's builder)."""
    rc = json.loads((ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837' / recipe).read_text().strip().rstrip(','))
    cmd, args, i = [], rc['arguments'], 0
    while i < len(args):
        value = args[i]
        if value == rc['file']:
            cmd.append(str(src))
        elif value in ('-o', '-MF', '-MT', '-MJ'):
            if value == '-o':
                cmd += ['-o', str(dst)]
            i += 1
        elif value == '-Xclang' and args[i + 1].startswith('-W'):
            i += 1
        elif not value.startswith('-W'):
            cmd.append(value)
        i += 1
    cmd += ['-Wall', '-Wextra', '-Werror', '-mgeneral-regs-only',
            '-I', str(ROOT / '.cache/xnu-work/osfmk'), '-I', str(ROOT / '.cache/fakeroot/usr/include'),
            '-I', str(ROOT / 'kits/nx769j'), *extra]
    cmd = [value for value in cmd if not (isinstance(value,str) and value.startswith('--target='))]
    cmd += ['--target=arm64e-apple-ios27.0']
    run(cmd, cwd=rc['directory'])
    check_object(dst.read_bytes(), src.stem)


# Stage the board scanout and conversion callbacks in a private source copy.
gop = ROOT / 'drivers/GopFramebuffer'
original = gop / 'NativeLegacyDisplay.cpp'
presenter = gop / 'NativeGOPPresenter.cpp'
native_gop_wire = gop / 'NativeGOPWire.h'
require(sha(original) == '59b4473102808d2ccf8e946d35e813e251f94c0de42fba6de97859c4b9641643',
        'Review the D94AP source map lifetime before changing the GOP revision')
require(sha(presenter) == '6260912583decf8c4374085c5021cffa2f59898fd5c2873d75871196839dab66',
        'Review the NativeGOPPresenter handoff revision')
require(sha(native_gop_wire) == '6e28d74dbf9c4a3df7fcf497e308830b45a7e7fa5d316be13e8af35324d3d3ec',
        'Review the NativeGOPWire ABI revision')
declaration = 'extern "C" void native_legacy_copy_timing_observed(uint64_t ticks,uint64_t bytes);'
callback = 'native_legacy_copy_timing_observed(copyEnd-copyStart,stored);'
half_callback = 'native_legacy_copy_timing_observed(copyEnd-copyStart,length);'
text = original.read_text()
require(text.count(declaration) == 1 and text.count(callback) == 1 and text.count(half_callback) == 1,
        'Expected one complete BGRA copy and one completed half-float copy')
half_signature = '''static bool convertHalfRows(volatile void *dst,uint64_t dstLength,uint64_t dstStride,const void *src,uint64_t srcLength,uint64_t srcStride,
                            uint32_t width,uint32_t height)'''
half_replacement = half_signature + ''' {
    const uint8_t *table=halfTable();
    if(!table)return false;
    return nx769j_half_copy_convert(dst,dstLength,dstStride,src,srcLength,srcStride,width,height,table);
}'''
text = replace_function(text, half_signature, half_replacement)
text = text.replace(declaration, declaration + '\nextern "C" bool nx769j_half_copy_convert('
                    'volatile void *,uint64_t,uint64_t,const void *,uint64_t,uint64_t,uint32_t,uint32_t,const uint8_t *);'
                    '\nextern "C" void nx769j_half_copy_observed(uint64_t,uint64_t);')
text = text.replace(half_callback, 'nx769j_half_copy_observed(copyEnd-copyStart,length);')
text = patch_direct_scanout(text)
include = '#include <IOKit/IOLib.h>'
require(text.count(include) == 1, 'Expected one IOLib include')
declarations = ('\n#include "../../kits/nx769j/usb/Nx769jScreenshot.h"'
                '\nextern "C" void nx769j_shot_arm(void *);'
                '\nextern "C" bool nx769j_scanout_capture(void *, uint8_t *);')
text = text.replace(include, include + declarations, 1)
text += """
extern "C" bool nx769j_scanout_capture(void *panel, uint8_t *out) {
    return panel && out && static_cast<NativeLegacyDisplay *>(panel)->nxCaptureRGB(out);
}
"""
staged = OUT / original.name
text = text.replace(declaration, declaration + '\nextern "C" void nx769j_bgra_copy_observed('
                    'uint64_t,uint64_t,const uint32_t *,uint64_t,uint64_t,uint64_t,uint64_t,uint32_t,uint32_t);')
text = text.replace(callback, 'nx769j_bgra_copy_observed(copyEnd-copyStart,stored,'
                    'reinterpret_cast<const uint32_t *>(source->getVirtualAddress()),source->getLength(),'
                    'sourceStride,width,height,format,planes);')
text=text.replace('../../kits/nx769j/usb/Nx769jScreenshot.h','package/usb/Nx769jScreenshot.h')
staged.write_text(text)
compile_cpp(staged, OUT / 'NativeLegacyDisplay.o', extra=('-I', str(gop)))



def macho(data):
    """Load commands, segments and sections of an arm64e relocatable object."""
    magic, cpu, _, _, count = struct.unpack_from('<5I', data)
    require(magic == 0xfeedfacf and cpu == 0x100000c, 'arm64 Mach-O object')
    commands, segments, offset = [], [], 32
    for _ in range(count):
        command, size = struct.unpack_from('<2I', data, offset)
        commands.append((command, offset, size))
        if command == 0x19:
            nsects = struct.unpack_from('<I', data, offset + 64)[0]
            sections = []
            for i in range(nsects):
                at = offset + 72 + 80 * i
                va, length, fileoff = struct.unpack_from('<QQI', data, at + 32)
                sections.append({'name': data[at:at + 16].rstrip(b'\0').decode(), 'va': va, 'size': length,
                                 'fileoff': fileoff, 'command_offset': at})
            segments.append({'sections': sections})
        offset += size
    return {'commands': commands, 'segments': segments}


def object_vtable(raw, symbol, count_slots):
    image = macho(raw)
    st = next(p for c, p, _ in image['commands'] if c == 2)
    sy, count, strings, _ = struct.unpack_from('<4I', raw, st + 8)
    symbols = []
    for i in range(count):
        ix, kind, section, _, va = struct.unpack_from('<IBBHQ', raw, sy + i * 16)
        symbols.append((raw[strings + ix:raw.index(b'\0', strings + ix)].decode(), va, kind))
    vtable = next(va for name, va, _ in symbols if name == symbol)
    entries = {}
    for segment in image['segments']:
        for sec in segment['sections']:
            if sec['va'] <= vtable < sec['va'] + sec['size']:
                ro, rc = struct.unpack_from('<2I', raw, sec['command_offset'] + 56)
                for i in range(rc):
                    offset, bits = struct.unpack_from('<2I', raw, ro + i * 8)
                    # extern, 8 bytes, ARM64_RELOC_AUTHENTICATED_POINTER
                    if bits >> 27 & 1 and bits >> 25 & 3 == 3 and bits >> 28 == 11:
                        word = struct.unpack_from('<Q', raw, sec['fileoff'] + offset)[0]
                        entries[sec['va'] + offset] = (symbols[bits & 0xffffff][0], word)
    compiled = [entries.get(vtable + 16 + i * 8) for i in range(count_slots)]
    require(all(compiled) and vtable + 16 + count_slots * 8 not in entries, f'Exact {symbol} {count_slots}-entry vtable')
    return symbols, compiled


obj = OUT / 'NativeLegacyDisplay.o'
raw = obj.read_bytes()
symbols, compiled = object_vtable(raw, '__ZTV19NativeLegacyDisplay', len(slots))
for i, (name, word) in enumerate(compiled):
    require(word >> 63 and word >> 48 & 1 and word >> 49 & 3 == 0 and (word >> 32) & 0xffff == slots[i][1],
            f'Slot {i} ({name}) signed with IA, address diversity and the original diversity {slots[i][1]:#x}')
family = range(*FAMILY_TEXT)
bindings = {name: int(va, 16) + slide for name, va in abi['bindings'].items()}
owned, native = [], []
for i, (name, _) in enumerate(compiled):
    if name.startswith(('__ZN19NativeLegacyDisplay', '__ZNK19NativeLegacyDisplay')):
        owned.append(i)
    elif '25IOMobileFramebufferLegacy' in name:
        require(i not in pure, f'No unresolved original abstract target at slot {i}')
        require(bindings.get(name, slots[i][0] + slide) == slots[i][0] + slide, 'One original address per name')
        bindings[name] = slots[i][0] + slide
    else:
        require(i < 168 and slots[i][0] not in family, f'Slot {i} ({name}) is inherited unchanged by the original family')
        native.append(i)
require(pure <= set(owned), 'Every original abstract slot is implemented by the owned backend')
undefined = {n for n, _, k in symbols if k == 1 and 'IOMobileFramebufferLegacy' in n}
require(undefined <= set(bindings), 'Every original-class import is bound: ' + ', '.join(sorted(undefined - set(bindings))))


def original_objects(prefix, bindings, data_symbols):
    asm = OUT / (prefix + '-bindings.S')
    # Absolute symbols get no fixup: a pointer to one is neither signed nor moved. Every original function is therefore reached through
    # an owned stub in kernel text (the vtable signs and moves it like any native code), whose branch lands on the original. Data
    # symbols are reached through GOT entries, which keep their absolute value.
    text, addresses = '.text\n.p2align 2\n', ''
    for name, va in sorted(bindings.items()):
        target = f'{va:#x}'
        if name in data_symbols:
            # Reached through GOT entries: plain pointers that the emitter does not move.
            addresses += f'.globl {name}\n.set {name}, {va:#x}\n'
        else:
            # The absolute target lives in the other object, so the branch stays a relocation the linker resolves.
            addresses += f'.globl {name}.original\n.set {name}.original, {target}\n'
            text += f'.globl {name}\n{name}:\n bti c\n b {name}.original\n'
    asm.write_text(text)
    (OUT / (prefix + '-addresses.S')).write_text(addresses)
    sdk = run(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()
    objects = []
    for stem in (prefix + '-bindings', prefix + '-addresses'):
        dest = OUT / (stem + '.o')
        run(['xcrun', 'clang', '-target', TRIPLE, '-isysroot', sdk,
             '-c', OUT / (stem + '.S'), '-o', dest])
        check_object(dest.read_bytes(), stem)
        objects.append(dest)
        require(dest.read_bytes()[8:12] == raw[8:12], 'Assembly and C++ require the same kernel ABI')
    return objects


adapters = original_objects('original', bindings, {'__ZN25IOMobileFramebufferLegacy10gMetaClassE', '__ZTV25IOMobileFramebufferLegacy'})
object_editor = ROOT / 'scripts/macho-object-edit.py'
late = OUT / 'NativeLegacyDisplay.late.o'
run([sys.executable, object_editor, '--empty-section=__DATA,__mod_init_func',
     '--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp', obj, late])
# Houji's primary wiring treats NativeGOPPresenter as a separate driver
# object, removes its constructor section, and invokes its static initializer
# exactly once from native_legacy_display_probe.
presenter_build = ROOT / 'build/native-gop-presenter'
presenter_build.mkdir(exist_ok=True)
wrapper = source.with_name('Nx769jGpuPresenter.inc')
converted_presenter = presenter_build / 'NativeGOPPresenter.cpp'
converted_presenter.write_bytes(wrapper.read_bytes())
presenter_obj = presenter_build / 'NativeGOPPresenter.o'
compile_cpp(converted_presenter, presenter_obj, extra=('-I', str(gop), '-I', str(source.parent)))
check_object(presenter_obj.read_bytes(), 'NativeGOPPresenter')
presenter_late = OUT / 'NativeGOPPresenter.late.o'
run([sys.executable, object_editor, '--empty-section=__DATA,__mod_init_func',
     '--globalize-symbol=__GLOBAL__sub_I_NativeGOPPresenter.cpp', presenter_obj, presenter_late])

# AppleKeyStoreState is built by the preceding catalog recipe. Do not link
# the standalone archive as well: the component must initialize exactly once.
require(os.environ.get('XNU_NATIVE_RAM_BLOCK') == '1' and os.environ.get('XNU_OWNER_DATA_MOUNT') == '1',
        'D94AP key events require the RAM Data configuration')
events = ROOT / 'build/apple-key-store-state/NativeKeyStoreEvents.o'
check_object(events.read_bytes(), 'AppleKeyStoreState')
events_late = OUT / 'NativeKeyStoreEvents.late.o'
run([sys.executable, object_editor, '--empty-section=__DATA,__mod_init_func',
     '--globalize-symbol=__GLOBAL__sub_I_NativeKeyStoreEvents.cpp', events, events_late])
state = ROOT / 'kits/nx769j/KeyStoreBoard.cpp'
compile_cpp(state, OUT / 'KeyStoreBoard.o', extra=('-DNX769J_D94AP_RAM_EVENTS=1',))
compile_cpp(source, OUT / 'LegacyDisplayProbe.o')
scanout_mode = ROOT / 'kits/nx769j/display/Nx769jScanoutMode.cpp'
panel_refresh = source.with_name('Nx769jPanelRefresh.cpp')
dpu_smmu = ROOT / 'kits/nx769j/display/Nx769jDpuSmmu.cpp'
compile_cpp(scanout_mode, OUT / 'Nx769jScanoutMode.o')
compile_cpp(panel_refresh, OUT / 'Nx769jPanelRefresh.o')
compile_cpp(dpu_smmu, OUT / 'Nx769jDpuSmmu.o')
dpu = source.parent / 'dpu/DpuQualifyProbe.cpp'
platform_headers = Path(os.environ['UNIXNU_DEVICE']) / 'drivers/Unixnu-sm8650-common/kits/Sm8650Platform'
compile_c(platform_headers / 'Sm8650Gcc.c', OUT / 'Sm8650Gcc.o')
compile_cpp(dpu, OUT / 'DpuQualifyProbe.o', extra=('-I', str(platform_headers)))
# The support source is generated, not checked in (UniXNU-sheng 639d6a0
# flow): same ABI surface and boot-progress stubs, with NX769J GOP messages.
support = OUT / 'LegacyDisplaySupport27.cpp'
support.write_text('''// SPDX-License-Identifier: BSD-2-Clause-Patent
// Generated by build-gop-legacy-display-27.py. The iPadOS 27 IOSurface has no allocation-size getter: bound the copy by the
// surface's memory descriptor instead. Board probes not yet built for iPadOS 27 start nothing.
#include <IOKit/IOMemoryDescriptor.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSNumber.h>
extern "C" IOMemoryDescriptor *native_legacy_surface_descriptor(OSObject *);
extern "C" OSObject *native_legacy_surface_create(OSObject *,void *,OSDictionary *);
extern "C" IOReturn native_legacy_surface_allocate(OSObject *);
extern "C" uint64_t native_legacy_surface_width(OSObject *),native_legacy_surface_height(OSObject *);
extern "C" uint64_t native_legacy_surface_stride(OSObject *);
extern "C" uint32_t native_legacy_surface_format(OSObject *),native_legacy_surface_planes(OSObject *);
extern "C" OSObject *native_legacy_default_surface_create(OSObject *root,uint32_t width,uint32_t height) {
    if(!root || !width || !height || width>16384 || height>16384)return nullptr;
    const uint64_t stride=(uint64_t(width)*4+127)&~uint64_t(127);
    const uint64_t bytes=(stride*height+4095)&~uint64_t(4095);
    OSDictionary *properties=OSDictionary::withCapacity(6);
    if(!properties)return nullptr;
    const char *keys[]={"IOSurfaceWidth","IOSurfaceHeight","IOSurfaceBytesPerRow",
                        "IOSurfaceBytesPerElement","IOSurfacePixelFormat","IOSurfaceAllocSize"};
    const uint64_t values[]={width,height,stride,4,0x42475241,bytes};
    bool valid=true;
    for(unsigned i=0;i<6 && valid;++i) {
        OSNumber *number=OSNumber::withNumber(values[i],64);
        valid=number && properties->setObject(keys[i],number);
        if(number)number->release();
    }
    OSObject *surface=valid?native_legacy_surface_create(root,nullptr,properties):nullptr;
    properties->release();
    if(!surface){printf("NX769J GOP default surface factory failed\\n");return nullptr;}
    IOReturn status=native_legacy_surface_allocate(surface);
    IOMemoryDescriptor *memory=native_legacy_surface_descriptor(surface);
    valid=status==kIOReturnSuccess && memory && memory->getLength()>=bytes &&
          native_legacy_surface_width(surface)==width && native_legacy_surface_height(surface)==height &&
          native_legacy_surface_stride(surface)==stride && native_legacy_surface_format(surface)==0x42475241 &&
          native_legacy_surface_planes(surface)==0;
    printf("NX769J GOP default surface %p status 0x%x valid %u %ux%u stride %llu bytes %llu\\n",
           surface,status,valid,width,height,stride,bytes);
    if(!valid){surface->release();return nullptr;}
    return surface;
}
extern "C" uint64_t native_legacy_surface_allocation(OSObject *surface) {
    IOMemoryDescriptor *memory=native_legacy_surface_descriptor(surface);return memory?memory->getLength():0;
}
// The board diagnostic page is not drawn on iPadOS 27: the keystore service's extension rows go nowhere.
extern "C" {char boot_progress_ext[8][48];}
// No boot progress animation runs on iPadOS 27: the scanout is always free and no pulse anchors to the framebuffer.
extern "C" int boot_progress_prepare_scanout(void) {return 1;}
extern "C" void boot_progress_cancel_scanout(void) {}
extern "C" void boot_progress_stage(const char *) {}
extern "C" int boot_progress_pulse_anchor(uintptr_t,uint64_t,unsigned,unsigned,unsigned) {return 0;}
''')
compile_cpp(support, OUT / 'LegacyDisplaySupport27.o')
preview = source.with_name('GopPreview.cpp')
compile_cpp(preview, OUT / 'GopPreview.o')
# The supervised SMP worker samples the seven-core topology. Do not
# link the 20F66 governor or its ApplePMGR adapters into the D94AP fileset.
opp = ROOT / 'kits/nx769j/cpu/ObserverEpss.cpp'
compile_cpp(opp, OUT / 'ObserverEpss.o')
adsp = ROOT / 'kits/nx769j/battery/adsp'
# The ADSP owner must still authorize a cold channel before the first poll.
peer = adsp.parent / 'transport' / 'PeerService.cpp'
compile_cpp(peer, OUT / 'PeerService.o')
wifi = ROOT / 'kits/nx769j/WifiProbe.cpp'
compile_cpp(wifi, OUT / 'WifiProbe.o')
# QcomRpmh.c is verified C11 source used by the read-only cmd-db survey.
compile_c(wifi.with_name('QcomRpmh.c'), OUT / 'QcomRpmh.o')

gpu = ROOT / 'kits/nx769j/gpu/observer'
# The GMU staging path has no dependency on the A740 or Metal drivers.
# Put the bytes in __TEXT. D94AP has no spare page in __DATA_CONST.
from nx769j_gpu_firmware import read_shared_gmu

gmu_image = os.environ.get('NX769J_GMU_IMAGE')
gmu_flags = []
gmu_digest = None
if gmu_image:
    data = read_shared_gmu(gmu_image, os.environ['UNIXNU_DEVICE'])
    gmu_digest = hashlib.sha256(data).hexdigest()
    header = OUT / 'Nx769jGmuImage.h'
    header.write_text('static const uint8_t nx769jGmuImage[] __attribute__((section("__TEXT,__const"))) = {\n' +
                      ''.join(','.join(str(v) for v in data[i:i + 32]) + ',\n' for i in range(0, len(data), 32)) +
                      '};\n', encoding='ascii')
    gmu_flags = ['-DNX769J_STAGE_GMU=1', '-I', str(OUT)]
    print(f'NX769J GMU CPU staging: {len(data)} bytes sha256={gmu_digest}')
compile_cpp(gpu / 'Survey.cpp', OUT / 'GpuSurvey.o', extra=gmu_flags)

touch = ROOT / 'kits/nx769j/touch'
touch_sources = [touch / 'GoodixBus.cpp', touch / 'GoodixTouch.cpp']
for unit in touch_sources:
    compile_cpp(unit, OUT / (unit.stem + '.o'), extra=('-DNX769J_HID_27=1',))

# Same source-API strategy as UniXNU-sheng 639d6a0. Use the profile's
# pinned IOHIDFamily headers, not an iPadOS 17 class or a second checkout.
hid_path = ABI_PATH.with_name('hid-device-24A446-d94ap.json')
hid = json.loads(hid_path.read_text())
require(hashlib.sha256(hid_path.read_text().encode()).hexdigest() ==
        '969f4c22fefdc1ae82b1a060cf47a01cb50f04d6d6d0ffe3aeeb16f9e19cfc11' and
        hid['kernelcache_sha256'] == abi['kernelcache_sha256'] and hid['collection_slide'] == '0x0' and
        int(hid['instance_size'], 16) == 0xd0, 'Wrong D94AP IOHIDDevice fixture')
hid_source = ROOT / 'kits/nx769j/keys/NativeHidInput.cpp'
hid_feed = ROOT / 'refer/IOHIDFamily'
hid_revision = 'e31e90a24c27ad6cbe981650d12a1a4124065b03'
runpy.run_path(str(ROOT / 'scripts/prepare-storage-headers.py'))['pinned_source'](hid_feed, hid_revision)
mac_sdk = Path(run(['xcrun', '--sdk', 'macosx', '--show-sdk-path'], text=True).strip())
kernel_headers = mac_sdk / 'System/Library/Frameworks/Kernel.framework/Versions/A/Headers'
require(kernel_headers.is_dir(), 'Missing macOS Kernel.framework headers')
hid_object = OUT / 'NativeHidInput.o'
with tempfile.TemporaryDirectory(prefix='headers-', dir=OUT) as tmp:
    for directory, name in (('IOHIDFamily', 'hid'), ('IOHIDSystem/IOKit/hidsystem', 'hidsystem')):
        include = Path(tmp) / 'IOKit' / name
        include.mkdir(parents=True)
        for path in sorted((hid_feed / directory).glob('*.h')):
            shutil.copyfile(path, include / path.name)
    graphics = Path(tmp) / 'IOKit/graphics'
    graphics.mkdir(parents=True)
    graphics_header = Path(os.environ['UNIXNU_DEVICE']) / 'package/hid/IOGraphicsTypes.h'
    if not graphics_header.is_file():
        graphics_header = ROOT / 'package/hid/IOGraphicsTypes.h'
    shutil.copyfile(graphics_header, graphics / 'IOGraphicsTypes.h')
    hid_driverkit = Path(tmp) / 'HIDDriverKit'
    hid_driverkit.mkdir(parents=True)
    # The pinned kernel IOHIDDevice.h pulls its DriverKit projection before defining the kernel class. UniXNU does
    # not build DriverKit services; the projection contributes no kernel ABI needed by this adapter.
    (hid_driverkit / 'IOHIDDevice.h').write_text(
        '#pragma once\n'
        '#define IOHIDDevice_Methods virtual kern_return_t Dispatch(const IORPC rpc) APPLE_KEXT_OVERRIDE;\n'
        '#define IOHIDDevice_KernelMethods\n')
    compile_cpp(hid_source, hid_object, extra=('-I', tmp, '-idirafter', str(kernel_headers)))

hid_slots = [(int(t, 16), int(d, 16)) for t, d in hid['slots']]
hid_symbols, hid_compiled = object_vtable(hid_object.read_bytes(), '__ZTV14NativeHidInput', len(hid_slots))
# Check the constructor, destructor and two data imports separately from virtuals.
hid_bindings = {name: int(va, 16) for name, va in hid['bindings'].items()
                if name in ('__ZN11IOHIDDeviceC2EPK11OSMetaClass', '__ZN11IOHIDDeviceD2Ev',
                            '__ZN11IOHIDDevice10gMetaClassE', '__ZTV11IOHIDDevice')}
for i, (name, word) in enumerate(hid_compiled):
    target, diversity = hid_slots[i]
    require(word >> 63 and word >> 48 & 1 and word >> 49 & 3 == 0 and (word >> 32) & 0xffff == diversity,
            f'IOHIDDevice slot {i} ({name}) does not match D94AP')
    if target == slots[214][0]:
        require('14NativeHidInput' in name, f'Unimplemented abstract HID slot {i}')
    if '11IOHIDDevice' in name:
        require(hid_bindings.setdefault(name, target) == target, f'Conflicting HID binding {name}')
# Direct super calls do not always appear in the owned vtable.
for name, _, kind in hid_symbols:
    if kind != 1 or '11IOHIDDevice' not in name or name in hid_bindings:
        continue
    wanted = discriminator(name[1:])
    targets = [va for va, diversity in hid_slots if diversity == wanted]
    require(len(targets) == 1 and targets[0] != slots[214][0], f'Ambiguous or abstract HID call {name}')
    hid_bindings[name] = targets[0]
require({n: hex(t) for n, t in hid_bindings.items()} == hid['bindings'], 'Unexpected D94AP HID imports')
adapters += original_objects('hid', hid_bindings, {'__ZN11IOHIDDevice10gMetaClassE', '__ZTV11IOHIDDevice'})
hid_late = OUT / 'NativeHidInput.late.o'
run([sys.executable, object_editor, '--empty-section=__DATA,__mod_init_func',
     '--globalize-symbol=__GLOBAL__sub_I_NativeHidInput.cpp', hid_object, hid_late])
print(f'NX769J HID: {len(hid_slots)} IOHIDDevice slots, {len(hid_bindings)} original bindings')

archive = OUT / 'libNativeLegacyDisplay.late.a'
archive.unlink(missing_ok=True)
run(['xcrun', 'ar', 'rcs', archive, late, hid_late, events_late, OUT / 'KeyStoreBoard.o', *adapters,
     presenter_late, OUT / 'LegacyDisplayProbe.o', OUT / 'Nx769jScanoutMode.o',
     OUT / 'Nx769jPanelRefresh.o', OUT / 'Nx769jDpuSmmu.o',
     OUT / 'DpuQualifyProbe.o', OUT / 'Sm8650Gcc.o',
     OUT / 'LegacyDisplaySupport27.o', OUT / 'GopPreview.o',
     OUT / 'ObserverEpss.o', OUT / 'PeerService.o', OUT / 'GpuSurvey.o', OUT / 'WifiProbe.o',
     OUT / 'QcomRpmh.o', OUT / 'GoodixBus.o', OUT / 'GoodixTouch.o'])

sources = [wifi, wifi.with_name('WifiPcie.h'), wifi.with_name('WifiRadio.h'),
           wifi.with_name('Nx769jWifiBoard.h'), wifi.with_name('QcomRpmh.h'), wifi.with_name('QcomRpmh.c'),
           wifi.with_name('WcnPower.h'), wifi.with_name('BootResetCore.h'), wifi.with_name('SmmuBypass.h'),
           gpu / 'Survey.cpp', *sorted(gpu.glob('*.h')), Path(__file__).with_name('nx769j_gpu_firmware.py'),
           adsp / 'Survey.cpp', peer, *sorted(adsp.glob('*.h')), *sorted((adsp.parent / 'transport').glob('*.h')),
           original, staged, presenter, *sorted(gop.glob('Native*.h')), source,
           source.with_name('Nx769jHalfCopy.h'),
           source.with_name('Nx769jScanoutMode.cpp'), source.with_name('Nx769jScanoutMode.h'),
           source.with_name('Nx769jVmReport.h'), source.with_name('Nx769jScanout.inc'),
           source.parent.parent / 'usb/AppsSmmuLock.h', panel_refresh,
           panel_refresh.with_name('Nx769jPanelRefresh.h'),
           panel_refresh.with_name('Nx769jPanelModes.h'), dpu_smmu,
           dpu_smmu.with_name('Nx769jDpuSmmu.h'), support, preview, ABI_PATH,
           dpu, dpu.with_name('DpuQualify.h'), platform_headers / 'Sm8650Mdss.h',
           platform_headers / 'Sm8650Gcc.c', platform_headers / 'Sm8650GeniUart.h',
           platform_headers / 'Sm8650QupDma.h',
           opp, opp.with_name('Bcl.h'), opp.with_name('Tsens.h'), opp.with_name('ObserverPolicy.h'), state, ROOT / 'drivers/AppleKeyStoreState/NativeKeyStoreEvents.cpp',
           hid_source, hid_path, *touch_sources, *sorted(touch.glob('Goodix*.h')),
           touch / 'Nx769jTouchRate.h', touch.parent / 'usb/Nx769jSwipe.h',
           wrapper, source.with_name('Nx769jCpTiming.h'), source.with_name('Nx769jFenceWake.inc'),
           source.with_name('Nx769jPixelProof.h'),
           Path(__file__).resolve()]


def source_name(path):
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


(OUT / 'build-report.json').write_text(json.dumps(dict(
    gmu_image_sha256=gmu_digest, source_sha256={source_name(p): sha(p) for p in sources},
    generated_abi_sha256=sha(OUT / 'OriginalLegacyFramebufferABI.h'),
    kernelcache_sha256=abi['kernelcache_sha256'], compiled_object_sha256=sha(obj), archive_sha256=sha(archive),
    bindings={n: hex(v) for n, v in bindings.items()}, virtual_entries=len(slots), owned_entries=owned,
    hid_revision=hid_revision, hid_virtual_entries=len(hid_slots), hid_bindings={n: hex(v) for n, v in hid_bindings.items()},
    inherited_native_entries=native, original_bindings='fixed-collection-addresses', original_instructions_modified=False), indent=2) + '\n')
print(f'Built the owned Legacy backend on the iOS 27 class: {len(owned)} owned, {len(native)} native, {len(bindings)} original bindings')
