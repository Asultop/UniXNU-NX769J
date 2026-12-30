from pathlib import Path

p=Path('/home/alivn/unixnu-out/r127-persist3/nx769j/ios-27.0.1-24A446/nx769j_ios27_resident/tree/.cache/xnu-work/bsd/kern/kern_exec.c')
s=p.read_text()
start=s.index('\tif (!error) native_staged_apps_prepare')
end=s.index('#if defined(NX769J_RESIDENT_IO)',start)
b=s[start:end]
b=b.replace(r'\t','\t').replace(r'\"','"').replace(r'\\n',r'\n')
b=b.replace('printf(\\"NX769J disabled.plist error=%d\\\\n\\",disabled_error);',
            'printf("NX769J disabled.plist error=%d\\n",disabled_error);')
p.write_text(s[:start]+b+s[end:])
