from pathlib import Path
import difflib

old=Path('/home/alivn/unixnu-out/r127-persist2/nx769j/ios-27.0.1-24A446/nx769j_ios27_resident/tree/.cache/xnu-work/bsd/kern/kern_exec.c')
new=Path('/home/alivn/unixnu-out/r127-persist3/nx769j/ios-27.0.1-24A446/nx769j_ios27_resident/tree/.cache/xnu-work/bsd/kern/kern_exec.c')
data=''.join(difflib.unified_diff(old.read_text().splitlines(True),new.read_text().splitlines(True),
    fromfile='a/bsd/kern/kern_exec.c',tofile='b/bsd/kern/kern_exec.c',n=6))
Path('/mnt/c/AsulTop/UniXNU-NX769J-DPSK/patches/xnu-12377/nx769j-resident-desktop.patch').write_text(data)
