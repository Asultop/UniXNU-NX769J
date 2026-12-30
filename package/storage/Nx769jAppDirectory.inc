// SPDX-License-Identifier: BSD-2-Clause-Patent
// The caller holds the verified read-only /Applications view.
#if !defined(NX769J_APP_DIRECTORY) || NX769J_APP_DIRECTORY != 1
#error "The staged directory probe requires NX769J_APP_DIRECTORY=1"
#endif

struct nx769j_app_scan {
#if defined(NX769J_APFS_APP_ALIAS) && NX769J_APFS_APP_ALIAS == 1
	char path[MAXPATHLEN];
	char expected[MAXPATHLEN];
	unsigned native;
#endif
	uint64_t records[256];
	uint64_t ids[52];
	vnode_t safari;
	unsigned bundles, pages, info;
};

static int
nx769j_app_entry(vnode_t dir, const struct direntry *entry, bool bundle, struct nx769j_app_scan *scan)
{
	const char *name = entry->d_name;
	const size_t len = entry->d_namlen;
	if (bundle) {
		if (len < 5 || memcmp(name + len - 4, ".app", 4)) return 0;
#if defined(NX769J_APFS_APP_ALIAS) && NX769J_APFS_APP_ALIAS == 1
		int member = nx769j_apfs_app_member(dir, name, len, entry->d_ino);
		if (member < 0 || entry->d_type != DT_DIR) return ESTALE;
		if (!member) {
			scan->native++;
			return 0;
		}
#endif
		if (scan->bundles >= 52) return E2BIG;
		for (unsigned i = 0; i < scan->bundles; ++i) {
			if (scan->ids[i] == entry->d_ino) return EEXIST;
		}
	} else {
		if (strcmp(name, "Info.plist")) return 0;
		if (scan->info) return EEXIST;
		if (entry->d_ino != 0x0fffffff000874fdULL) return ESTALE;
	}
	if (entry->d_ino <= UINT32_MAX || entry->d_type != (bundle ? DT_DIR : DT_REG)) return ESTALE;
	vfs_context_t ctx = vfs_context_current();
	vnode_t child = NULLVP;
	int error = vnode_lookupat(name, VNODE_LOOKUP_NOFOLLOW_ANY | VNODE_LOOKUP_NOCROSSMOUNT,
	    &child, ctx, dir);
	if (!error && (!child || vnode_mount(child) != vnode_mount(dir) || vnode_isvroot(child) ||
	    (bundle ? (!vnode_isdir(child) || vnode_mountedhere(child)) : !vnode_isreg(child)))) {
		error = EXDEV;
	}
	if (!error) {
		struct vnode_attr va;
		VATTR_INIT(&va);
		VATTR_WANTED(&va, va_fileid);
#if defined(NX769J_APFS_APP_ALIAS) && NX769J_APFS_APP_ALIAS == 1
		VATTR_WANTED(&va, va_parentid);
		VATTR_WANTED(&va, va_uid);
		VATTR_WANTED(&va, va_gid);
#endif
		error = vnode_getattr(child, &va, ctx);
		if (!error && !VATTR_IS(&va, va_fileid, entry->d_ino)) error = ESTALE;
#if defined(NX769J_APFS_APP_ALIAS) && NX769J_APFS_APP_ALIAS == 1
		const uint64_t parent = bundle ? 0x0fffffff0000001eULL : 0x0fffffff000874e4ULL;
		if (!error && (!VATTR_IS(&va, va_parentid, parent) ||
		    !VATTR_IS(&va, va_uid, 0) || !VATTR_IS(&va, va_gid, 0))) error = ESTALE;
		if (!error) {
			int n = snprintf(scan->expected, sizeof(scan->expected), "/Applications/%s",
			    bundle ? name : "MobileSafari.app/Info.plist");
			int length = sizeof(scan->path);
			if (n < 1 || (size_t)n >= sizeof(scan->expected)) error = ENAMETOOLONG;
			if (!error) error = vn_getpath_fsenter(child, scan->path, &length);
			if (!error && strcmp(scan->path, scan->expected)) error = ESTALE;
		}
#endif
	}
	if (!error && bundle && !strcmp(name, "MobileSafari.app")) {
		if (scan->safari || entry->d_ino != 0x0fffffff000874e4ULL) {
			error = ESTALE;
		} else {
			scan->safari = child;
			child = NULLVP;
		}
	}
	if (child) vnode_put(child);
	if (!error && bundle) scan->ids[scan->bundles++] = entry->d_ino;
	if (!error && !bundle) scan->info++;
	return error;
}

static int
nx769j_app_pages(vnode_t dir, bool bundle, struct nx769j_app_scan *scan)
{
	vfs_context_t ctx = vfs_context_current();
	int error = VNOP_OPEN(dir, FREAD, ctx);
	if (error) return error;
	off_t offset = 0;
	int eof = 0;
	for (unsigned page = 0; !error && !eof && page < 128; ++page) {
		uio_t uio = uio_create(1, offset, UIO_SYSSPACE, UIO_READ);
		if (!uio) {
			error = ENOMEM;
			break;
		}
		int count = 0;
		error = uio_addiov(uio, CAST_USER_ADDR_T(scan->records), sizeof(scan->records));
		if (!error) error = vnode_readdir64(dir, uio,
		    VNODE_READDIR_EXTENDED | VNODE_READDIR_REQSEEKOFF, &eof, &count, ctx);
		const size_t resid = (size_t)uio_resid(uio);
		const off_t next = uio_offset(uio);
		uio_free(uio);
		if (error) break;
		if (resid > sizeof(scan->records) || next < offset ||
		    (!eof && resid == sizeof(scan->records))) {
			error = EIO;
			break;
		}
		// VNOP_READDIR has dropped the filesystem lock before any lookup.
		const size_t used = sizeof(scan->records) - resid;
		const size_t header = offsetof(struct direntry, d_name);
		for (size_t at = 0; !error && at < used;) {
			const struct direntry *entry = (const struct direntry *)((const char *)scan->records + at);
			if (used - at <= header || count <= 0 || entry->d_reclen > used - at ||
			    (entry->d_reclen & 7) || !entry->d_namlen || entry->d_namlen >= sizeof(entry->d_name) ||
			    header + entry->d_namlen >= entry->d_reclen ||
			    strnlen(entry->d_name, entry->d_namlen + 1) != entry->d_namlen ||
			    memchr(entry->d_name, '/', entry->d_namlen) ||
			    entry->d_seekoff <= (uint64_t)offset || entry->d_seekoff > (uint64_t)next) {
				error = EIO;
				break;
			}
			offset = (off_t)entry->d_seekoff;
			at += entry->d_reclen;
			count--;
			error = nx769j_app_entry(dir, entry, bundle, scan);
		}
		if (!error && (count || offset != next)) error = EIO;
		if (!error) scan->pages++;
	}
	int closed = VNOP_CLOSE(dir, FREAD, ctx);
	return error ? error : (!eof ? E2BIG : closed);
}

static int
nx769j_app_directory(vnode_t apps)
{
	struct nx769j_app_scan *scan = kalloc_type(struct nx769j_app_scan, Z_WAITOK | Z_ZERO);
	int error = scan ? 0 : ENOMEM;
#if defined(NX769J_APFS_APP_ALIAS) && NX769J_APFS_APP_ALIAS == 1
	if (!error && !nx769j_apfs_app_view(apps)) error = EXDEV;
#else
	if (!error && (!apps || !vnode_isdir(apps) || !vnode_isvroot(apps) ||
	    !vfs_isrdonly(vnode_mount(apps)))) error = EXDEV;
#endif
	if (!error) error = nx769j_app_pages(apps, true, scan);
	if (!error && (scan->bundles != 52 || !scan->safari)) error = ENOENT;
#if defined(NX769J_APFS_APP_ALIAS) && NX769J_APFS_APP_ALIAS == 1
	if (!error && scan->native != 219) error = ESTALE;
	printf("NX769J APPNS native=%u verified=%u status=%d\n",
	    scan ? scan->native : 0, scan ? scan->bundles : 0, error);
#endif
	if (!error) error = nx769j_app_pages(scan->safari, false, scan);
	if (!error && !scan->info) error = ENOENT;
	printf("NX769J APPDIR bundles=%u info=%u pages=%u status=%d\n", scan ? scan->bundles : 0,
	    scan ? scan->info : 0, scan ? scan->pages : 0, error);
	if (scan) {
		if (scan->safari) vnode_put(scan->safari);
		kfree_type(struct nx769j_app_scan, scan);
	}
	return error;
}
