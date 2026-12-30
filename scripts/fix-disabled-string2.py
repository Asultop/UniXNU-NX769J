from pathlib import Path

p=Path('/home/alivn/unixnu-out/r127-persist3/nx769j/ios-27.0.1-24A446/nx769j_ios27_resident/tree/.cache/xnu-work/bsd/kern/kern_exec.c')
s=p.read_text()
needle='if (!error) native_staged_apps_prepare(p, scratch, data_mount);'
start=s.find('\\t'+needle)
if start < 0: start=s.find('\t'+needle)
if start < 0: raise SystemExit('insert point missing')
end=s.index('#if defined(NX769J_RESIDENT_IO)',start)
block='''\tif (!error) native_staged_apps_prepare(p, scratch, data_mount);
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
\t\t    "/private/var/db/com.apple.xpc.launchd/disabled.plist");
\t\tif (!disabled_error) disabled_error=native_gpu_addon_write(
\t\t    "/private/var/db/com.apple.xpc.launchd/disabled.plist",
\t\t    (const uint8_t *)disabled,sizeof(disabled)-1,0644,ctx);
\t\tprintf("NX769J disabled.plist error=%d\\\\n",disabled_error);
\t}
'''
# Convert the literal tab escape in the generated block into source tabs.
block=block.replace('\\t','\t')
p.write_text((s[:start]+block+s[end:]).replace('#if defined(NX769J_RESIDENT_IO)#if defined(NX769J_RESIDENT_IO)', '#if defined(NX769J_RESIDENT_IO)'))
