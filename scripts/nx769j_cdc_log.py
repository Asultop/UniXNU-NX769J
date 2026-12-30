"""Stage one 24A446 Resident console object without changing BSD log storage."""
from hashlib import sha256
from pathlib import Path


PRF = '5a8ba53cc713fbd6ff690a79717f0b122d9c36220968407332dd900466519dbd'
LOG = '37e7bb34a47cbafcb228452fbc27faed0341c5ba42b530bf9259d2e8d1fb0b93'
ADAPTER = Path(__file__).resolve().parents[1] / 'package/usb/Nx769jCdcLog.inc'


def enabled(env):
    flag = env.get('NX769J_CDC_LOG_PACKET', '0')
    if flag == '0':
        return False
    if (flag != '1' or env.get('UNIXNU_IPSW_BUILD') != '24A446' or
            env.get('UNIXNU_XNU_ARCH') != 'arm64e' or env.get('UNIXNU_IOS_VERSION') != '27.0' or
            env.get('XNU_RESIDENT_IO') != '1' or env.get('NX769J_ORDERLY_EDL') != '1'):
        raise ValueError('CDC log packets require 24A446 arm64e Resident IO with orderly EDL')
    return True


def transform(source):
    # In this build the *only* printf_log_locked call emits the timestamp.
    # The immediately following vprintf_log_locked call owns the final flush
    # even if the body is empty, redirected, or has no newline.
    base = source.read_bytes()
    log = (source.parents[2] / 'libkern/os/log.c').read_bytes()
    if sha256(base).hexdigest() != PRF or sha256(log).hexdigest() != LOG:
        raise ValueError('Unknown BSD log formatter or caller')
    adapter = ADAPTER.read_bytes().replace(b'\r\n', b'\n')
    data = base.decode()

    def change(old, new):
        nonlocal data
        if data.count(old) != 1:
            raise ValueError('Unexpected formatter site ' + old[:40])
        data = data.replace(old, new)

    mark = 'static void snprintf_func(int, void *);'
    change(mark, adapter.decode() + '\n' + mark)
    change('\t\tnx769j_cdc_console(&byte, 1);',
           '\t\tif (pca->flags == TOLOGLOCKED) {\n'
           '\t\t\tnx_cdc_byte_locked(byte);\n'
           '\t\t} else {\n'
           '\t\t\tnx769j_cdc_console(&byte, 1);\n'
           '\t\t}')
    mark = 'bool\nprintf_log_locked(bool addcr, const char *fmt, ...)'
    change(mark, 'static bool nx_cdc_format_locked(const char *, va_list, bool, bool);\n\n' + mark)
    change('retval = vprintf_log_locked(fmt, args, addcr);',
           'retval = nx_cdc_format_locked(fmt, args, addcr, true);')
    mark = 'vprintf_log_locked(const char *fmt, va_list ap, bool driverkit)\n{'
    change(mark, mark + '\n\treturn nx_cdc_format_locked(fmt, ap, driverkit, false);\n}\n\n'
           'static bool\nnx_cdc_format_locked(const char *fmt, va_list ap, bool driverkit, bool stamp)\n{')
    change('\t\tpca.flags |= TOCONS;', '\t\tnx_cdc_flush_locked();\n\t\tpca.flags |= TOCONS;')
    change('\treturn pca.last_char_was_cr;',
           '\tif (!stamp) {\n\t\tnx_cdc_flush_locked();\n\t}\n\treturn pca.last_char_was_cr;')
    return data.encode()


def stage(source, out):
    dest = out / 'subr_prf.c'
    data = transform(source)
    with dest.open('xb') as stream:
        stream.write(data)
    dest.chmod(0o444)
    return dest
