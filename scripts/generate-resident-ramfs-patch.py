from pathlib import Path
import subprocess

source = Path('/home/alivn/unixnu-out/r127-persist3/nx769j/ios-27.0.1-24A446/nx769j_ios27_resident/tree/.cache/xnu-work/bsd/kern/kern_exec.c')
text = source.read_text()
needle = '\tif (!error) native_staged_apps_prepare(p, scratch, data_mount);\n#if defined(NX769J_RESIDENT_IO)'
insert = r'''\tif (!error) native_staged_apps_prepare(p, scratch, data_mount);
\tif (!error) {
\t\tstatic const char disabled[] = "<?xml version=\\"1.0\\" encoding=\\"UTF-8\\"?>\\n"
\t\t    "<!DOCTYPE plist PUBLIC \\"-//Apple//DTD PLIST 1.0//EN\\" "
\t\t    "\\"http://www.apple.com/DTDs/PropertyList-1.0.dtd\\">\\n"
\t\t    "<plist version=\\"1.0\\"><dict>"
\t\t    "<key>com.apple.CommCenter</key><true/>"
\t\t    "<key>com.apple.CommCenterMobileHelper</key><true/>"
\t\t    "<key>com.apple.CommCenterRootHelper</key><true/>"
\t\t    "<key>com.apple.mediaserverd</key><true/>"
\t\t    "<key>com.apple.audio.coreaudiod</key><true/>"
\t\t    "<key>com.apple.bluetoothd</key><true/>"
\t\t    "<key>com.apple.accessoryd</key><true/>"
\t\t    "<key>com.apple.nearbyd</key><true/>"
\t\t    "<key>com.apple.dietapplecamerad</key><true/>"
\t\t    "<key>com.apple.dietappleh13camerad</key><true/>"
\t\t    "<key>com.apple.nfcd</key><true/>"
\t\t    "</dict></plist>\\n";
\t\tvfs_context_t ctx=vfs_context_current();
\t\tint disabled_error=native_gpu_addon_parents(p,scratch,
\t\t    \\"/private/var/db/com.apple.xpc.launchd/disabled.plist\\");
\t\tif (!disabled_error) disabled_error=native_gpu_addon_write(
\t\t    \\"/private/var/db/com.apple.xpc.launchd/disabled.plist\\",
\t\t    (const uint8_t *)disabled,sizeof(disabled)-1,0644,ctx);
\t\tprintf(\\"NX769J disabled.plist error=%d\\\\n\\",disabled_error);
\t}
#if defined(NX769J_RESIDENT_IO)'''
if needle not in text:
    raise SystemExit('resident insertion point missing')
source.write_text(text.replace(needle, insert, 1))
root = source.parents[2]
patch = subprocess.check_output(['git', '-C', str(root), 'diff', '--', 'bsd/vfs/vfs_conf.c', 'bsd/kern/kern_exec.c'])
Path('/mnt/c/AsulTop/UniXNU-NX769J-DPSK/patches/xnu-12377/nx769j-resident-ramfs.patch').write_bytes(patch)
