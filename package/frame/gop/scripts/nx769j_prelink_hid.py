"""Board-scoped IOHIDInterface matches for the 24A446 Apple fileset."""
from hashlib import sha256
from pathlib import Path
import plistlib
import shutil

FAMILY = 'com.apple.iokit.IOHIDFamily'
DONOR = 'b13160d11a7b513135d6f59ff447de7b09b601571d5b7515b98b731d2bc44122'
EMITTER = 'ed98bb6718497e3a05cfaabef318b81bdad78b98260ada5ae89930e141fcda61'
ENDPOINTS = (
    ('NX769J Digitizer', 'NX769J GT9916R', 'SPI', 13, 4),
    ('NX769J Side Keys', 'NX769J side keys', 'SPMI', 1, 6),
)


def descriptor(product, transport, page, usage):
    # Match the native parent as well as the interface usage. HIDDefaultBehavior
    # is a presence test in IOHIDFamily. Use the normal IOKit match category
    # so a late DriverKit personality cannot claim an already open interface.
    return dict(CFBundleIdentifier=FAMILY, IOPersonalityPublisher=FAMILY,
                IOClass='IOHIDEventDriver', IOProviderClass='IOHIDInterface',
                IOParentMatch=dict(IOProviderClass='NativeHidInput',
                                   IOPropertyMatch=dict(Product=product, Transport=transport)),
                Transport=transport, HIDDefaultBehavior='',
                DeviceUsagePairs=[dict(DeviceUsagePage=page, DeviceUsage=usage)])


def family(entries):
    matches = [e for e in entries if e.get('CFBundleIdentifier') == FAMILY]
    if len(matches) != 1 or not isinstance(matches[0].get('IOKitPersonalities'), dict):
        raise ValueError('Missing or repeated Apple HID owner')
    return matches[0]['IOKitPersonalities']


def inspect(entries, *, installed):
    table = family(entries).copy()
    if installed:
        for name, *spec in ENDPOINTS:
            if table.pop(name, None) != descriptor(*spec):
                raise ValueError('Changed HID endpoint ' + name)
    if sha256(plistlib.dumps(table)).hexdigest() != DONOR:
        raise ValueError('Unexpected 24A446 IOHIDFamily personality set')
    return dict(family=FAMILY, original=len(table), board=2 if installed else 0, donor=DONOR)


def install(entries):
    inspect(entries, installed=False)
    table = family(entries)
    for name, *spec in ENDPOINTS:
        table[name] = descriptor(*spec)
    inspect(entries, installed=True)


def stage(kit):
    # Run before serialization, segment sizing and the upstream digest.
    # No writes to either the donor or the checked-out XnuPrelink.
    emitter = kit / 'fileset_emit.py'
    text = emitter.read_text()
    anchor = "    metadata['_PrelinkInfoDictionary'] = retained"
    if sha256(text.encode()).hexdigest() != EMITTER or text.count(anchor) != 1:
        raise ValueError('Review prelink metadata emitter')
    shutil.copyfile(Path(__file__), kit / 'nx769j_prelink_hid.py')
    emitter.write_text(text.replace(anchor, '    import nx769j_prelink_hid\n'
                                    '    nx769j_prelink_hid.install(retained)\n' + anchor))


def verify(root):
    section, = [s for s in root.sections if s['segment'] == '__PRELINK_INFO' and s['name'] == '__info']
    raw = root.read(section['va'], section['size'])
    entries = plistlib.loads(raw.rstrip(b'\0'))['_PrelinkInfoDictionary']
    if FAMILY not in root.entries or len(entries) != len({e['CFBundleIdentifier'] for e in entries}):
        raise ValueError('Unexpected fileset owners')
    return inspect(entries, installed=True)
