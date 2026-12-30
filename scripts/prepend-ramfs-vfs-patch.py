from pathlib import Path

p=Path('/mnt/c/AsulTop/UniXNU-NX769J-DPSK/patches/xnu-12377/nx769j-resident-desktop.patch')
body=p.read_text()
vfs='''--- a/bsd/vfs/vfs_conf.c
++ b/bsd/vfs/vfs_conf.c
@@ -104,6 +104,8 @@
 #endif /* MOCKFS */
 
 #if defined(NX769J_RESIDENT_IO)
+extern struct vfsops ramfs_vfsops;
+extern const struct vnodeopv_desc ramfs_vnodeop_opv_desc;
 extern struct vfsops apfs_vfsops;
 extern int apfs_mountroot(mount_t, vnode_t, vfs_context_t);
 extern const struct vnodeopv_desc apfs_vnodeop_opv_desc;
@@ -200,6 +202,13 @@
 #endif /* BINDFS */
 
 #if defined(NX769J_RESIDENT_IO)
+\t{
+\t\t.vfc_vfsops = &ramfs_vfsops,
+\t\t.vfc_name = "ramfs",
+\t\t.vfc_typenum = 0x72616d66,
+\t\t.vfc_flags = MNT_LOCAL,
+\t\t.vfc_vfsflags = VFC_VFSGENERICARGS | VFC_VFS64BITREADY | VFC_VFSNATIVEXATTR,
+\t},
 \t{
 \t\t.vfc_vfsops = &apfs_vfsops,
@@ -320,6 +329,7 @@
 \t&dead_vnodeop_opv_desc,
 #if defined(NX769J_RESIDENT_IO)
 \t&apfs_vnodeop_opv_desc,
+\t&ramfs_vnodeop_opv_desc,
 #endif
 #if FIFO && SOCKETS
 \t&fifo_vnodeop_opv_desc,
'''
if not body.startswith('--- a/bsd/kern'):
    raise SystemExit('unexpected desktop patch')
p.write_text(vfs+body)
