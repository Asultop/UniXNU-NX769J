# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Stage an independent five-page check after prelink progress injection."""
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = {
    'NxMpssExit.h': 'bb4fef7251d7e6d245e3f0b96c27c6db892305c409d6931782a702029f181ce0',
    'NxMpssMap.h': '47298a20bf7e4919167b441ac0da9bf0b81f054bba594f9bf77fb310a8191f65',
    'NxMpssPages.h': '16e212a140c509f30cf0b537717b593d9bb3c294287a6ffba25c626ee61dbbf4',
    'NxMpssRecord.h': '4a6fcd6d4dc16f5e5d6ca94a5271c47ac603fb5579d97a4a299d81fac14e87e6',
}


def checked(path):
    data = path.read_bytes()
    if sha256(data).hexdigest() != BASE[path.name]:
        raise ValueError('Unexpected MPSS base ' + path.name)
    return data


def once(text, old, new):
    if text.count(old) != 1:
        raise ValueError('Expected a unique ' + old)
    return text.replace(old, new)


def exit_header():
    text = checked(HERE/'NxMpssExit.h').decode('ascii')
    for old, new in [
        ('#include "NxMpssPages.h"', '#include "NxMpssPagesV3.h"'),
        ('Hold->Base = NxMpssReservePages ();', 'Hold->Base = NxMpssV3Reserve ();'),
        ('Hold->Held = NxMpssPagesHeld (', 'Hold->Held = NxMpssV3Held ('),
        ('BOOLEAN Complete = Hold->Held && Hold->Mask == NX_MPSS_REGIONS;',
         'BOOLEAN Complete = Hold->Held && Hold->Mask == NX_MPSS_REGIONS &&\n'
         '                     NxMpssVacant (Record) && NxMpssV3Finalize (Hold->Base);'),
    ]:
        text = once(text, old, new)
    return text.encode('ascii')


def stage(driver: Path):
    """Only modify the caller's temporary DarwinBootPkg/Driver copy."""
    if (driver.is_symlink() or driver.name != 'Driver' or
            driver.parent.name != 'DarwinBootPkg' or not driver.is_dir()):
        raise ValueError('Expected a staged DarwinBootPkg/Driver')
    path = driver/'DarwinBoot.c'
    if path.is_symlink() or path.stat().st_nlink != 1:
        raise ValueError('Expected a private DarwinBoot.c')
    for name in BASE:
        checked(driver/name)
    inf = (driver/'DarwinBoot.inf').read_text()
    for flag in ('NX_ADSP_LATE', 'NX_MPSS_BOOT', 'NX_RAIL_DIAGNOSTIC',
                 'NX_PROVIDER_FV', 'NX_PROVIDER_LOAD_ONLY'):
        if '-D'+flag not in inf.split():
            raise ValueError('Missing '+flag)
    if any(x in inf for x in ('NX_MPSS_LEGACY', 'NX_ADSP_INSPECT_ONLY', 'NX_PROVIDER_START_LIMIT')):
        raise ValueError('Unsupported modem launch profile')
    text = path.read_bytes().decode('utf-8')
    text = once(text, '#include "NxMpssExit.h"', '#include "NxMpssExitV3.h"')
    timing = '        NxRecordTiming (H->log, sizeof (H->log));'
    text = once(text, timing, timing+'\n        NxMpssV3Report (H->log, sizeof (H->log));')
    anchors = [
        'VOID EFIAPI DarwinFlush (UINT64 Memory, UINT64 Size);',
        '#include "NxMpssExitV3.h"', 'NxMpssQuietReserve (',
        'Status = gBS->GetMemoryMap (', 'NxMpssQuietMap (', 'DarwinDescribeInputs (',
        'Status = gBS->ExitBootServices (', 'NxMpssQuietFinish (',
        'DarwinFlush ((UINTN)MpssBox, sizeof (*MpssBox));',
        timing, 'NxMpssV3Report (', 'NxStartObserver (Observer)', 'NxMpssQuietAbort (',
    ]
    end = 0
    for anchor in anchors:
        end = text.index(anchor, end)+len(anchor)
    for unique in ('NxMpssQuietReserve (', 'NxMpssQuietMap (', 'NxMpssQuietFinish (',
                   'NxMpssV3Report (', 'NxMpssQuietAbort ('):
        if text.count(unique) != 1:
            raise ValueError('Duplicate MPSS handoff site '+unique)
    additions = {'NxMpssPagesV3.h': (HERE/'NxMpssPagesV3.h').read_bytes(),
                 'NxMpssExitV3.h': exit_header()}
    if any((driver/name).exists() or (driver/name).is_symlink() for name in additions):
        raise ValueError('Modem page checks already staged')
    for name, data in additions.items():
        with (driver/name).open('xb') as dest:
            dest.write(data)
    path.write_bytes(text.encode('utf-8'))
