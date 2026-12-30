"""Execute the pinned XNU empty-object helper and its stock error path on the host.

NX769J_XNU_WORK points at the extracted 24A446 XNU root. The fixture
starts after fast-path selection. It never builds or runs a kernel.
"""
from hashlib import sha256
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'package/tests/Nx769jGpuWireEmpty.c'
XNU = Path(os.getenv('NX769J_XNU_WORK', str(Path.home()/'unixnu-out/r349-cooling/release-src')))
CC = os.getenv('CC', 'cc')
# Pin the unchanged functions and selected caller blocks. A separate
# selection guard between them does not change the tested instructions.
SLICES = 'dd14505d7ca424fdbc2e0c9b095a7eb0fb97b8fab7f0dfe46d41ff64e1568a2d'


def function(source, signature):
    head = '\n' + signature + '('
    if source.count(head) != 1:
        raise ValueError(f'Expected a single {signature}')
    start = source.index(head) + 1
    return source[start:source.index('\n}', start)+2]


def between(text, start, end):
    begin = text.index(start)
    return text[begin:text.index(end, begin)]


def headers(root, tmp):
    def read(name):
        return (root / 'osfmk' / name).read_text(encoding='utf-8')

    out = read('vm/vm_pageout.c')
    empty = function(out, 'static kern_return_t\nvm_object_iopl_wire_empty')
    cache = function(out, 'void\nvm_object_set_pmap_cache_attr')
    account = function(read('vm/vm_resident.c'), 'void\nvm_page_insert_flush_accounting')
    request = function(out, 'kern_return_t\nvm_object_iopl_request')
    setup = between(request, '\tif (user_page_list) {\n\t\tuser_page_list[0].device = FALSE;',
                    '\n\tif (cntrl_flags & UPL_NOZEROFILLIO)')
    lock = between(request, '\t\tvm_object_lock(object);\n\t\tif (!(cntrl_flags & UPL_COPYOUT_FROM))',
                   '\n\t}\n\t/*\n\t * paging in progress also protects')
    selected = between(request, '\tentry = 0;\n\n\txfer_size = size;', '\n\tfault_info.behavior =')
    finish = request[request.index('\nfinish:\n')+1:]
    parts = (empty, cache, account, setup, lock, selected, finish)
    if sha256('\n'.join(parts).encode()).hexdigest() != SLICES:
        raise ValueError('Unexpected 24A446 VM helper or caller. Review before changing the pin.')

    types = read('mach/memory_object_types.h')
    definitions = []
    for source, names in (
        (types, 'MAX_UPL_SIZE_BYTES UPL_COPYOUT_FROM UPL_SET_IO_WIRE UPL_SET_LITE UPL_SET_INTERRUPTIBLE '
                'UPL_NOZEROFILL UPL_NOZEROFILLIO UPL_REQUEST_NO_FAULT UPL_BLOCK_ACCESS'),
        (read('mach/message.h'), 'MACH_SEND_INTERRUPTED'),
        (read('kern/kern_types.h'), 'THREAD_UNINT THREAD_ABORTSAFE'),
        (read('vm/vm_pageout_xnu.h'), 'UPL_INTERNAL UPL_KERNEL_OBJECT'),
        (read('mach/vm_purgable.h'), 'VM_PURGABLE_DENY VM_PURGABLE_VOLATILE VM_PURGABLE_EMPTY'),
        (read('vm/memory_types.h'), 'VM_WIMG_MASK VM_WIMG_USE_DEFAULT'),
    ):
        for name in names.split():
            line, = re.findall(r'^#define\s+' + name + r'\s+[^\n]+', source, re.M)
            definitions.append(line)
    definitions.append(between(types, 'struct upl_page_info {', '\n#else\n\nstruct upl_page_info'))
    definitions.append(between(read('vm/vm_page_internal.h'), 'struct vmpi_acct {', '\n\n__options_closed_decl'))
    generated = {
        'types.inc': '\n'.join(definitions),
        'helpers.inc': '\n'.join((account, cache, empty)),
        'selected.inc': '\n'.join((setup, lock, selected, '\tabort();', finish)),
    }
    for name, code in generated.items():
        (tmp / name).write_text(code + '\n', encoding='utf-8')


class WireEmpty(unittest.TestCase):
    @unittest.skipUnless(shutil.which(CC) and (XNU/'osfmk/vm/vm_pageout.c').is_file(),
                         'set NX769J_XNU_WORK to the 24A446 XNU tree and supply CC')
    def test_prefix(self):
        with tempfile.TemporaryDirectory() as name:
            tmp = Path(name)
            headers(XNU, tmp)
            exe = tmp/'wire-empty'
            subprocess.run([CC, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-O2',
                            *shlex.split(os.getenv('CFLAGS', '')), '-UNDEBUG',
                            '-I', tmp, FIXTURE, '-o', exe], check=True, timeout=30)
            subprocess.run([exe], check=True, timeout=60, cwd=tmp)


if __name__ == '__main__':
    unittest.main()
