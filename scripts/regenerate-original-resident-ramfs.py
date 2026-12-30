from pathlib import Path
import difflib
import re

old=Path('/home/alivn/unixnu-out/r127-persist2/nx769j/ios-27.0.1-24A446/nx769j_ios27_resident/tree/.cache/xnu-work/bsd/kern/kern_exec.c')
s=old.read_text()
fn=s.index('native_owner_data_prepare(proc_t p, user_addr_t scratch)')
start=s.index('\t#if defined(NX769J_RESIDENT_IO)',fn)
branch_end=s.index('#else\n',start)
s=s[:start]+s[branch_end+len('#else\n'):]
tail='native_owner_data_status = error;\n\treturn error;\n#endif\n}\n#endif\n\nstatic int\nload_init_program_at_path'
if tail not in s: raise SystemExit('resident tail missing')
s=s.replace(tail,'native_owner_data_status = error;\n\treturn error;\n}\n#endif\n\nstatic int\nload_init_program_at_path',1)
current=old.read_text()
patch=''.join(difflib.unified_diff(s.splitlines(True),current.splitlines(True),fromfile='a/bsd/kern/kern_exec.c',tofile='b/bsd/kern/kern_exec.c',n=6))
Path('/mnt/c/AsulTop/UniXNU-NX769J-DPSK/patches/xnu-12377/nx769j-resident-ramfs.patch').write_text(patch)
