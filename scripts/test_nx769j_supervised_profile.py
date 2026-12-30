"""Check the 24A446 data, graphics and power contracts in the staged sources."""
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BUILD = runpy.run_path(str(ROOT/'scripts/build-nx769j-resident-image.py'))


class Supervision(unittest.TestCase):
    def test_physical_widget_repair_binding(self):
        tags = [b'NX769J WIDGET repair moved=', b'NX769J WIDGET cache moved=', b'nx-widget-repair',
                b'.nx769j-widget-main', b'.nx769j-widget-system', b'NX769J HFSX bv41 register=',
                b'NX769J LSFS production=OS', b'_nx769j_hfs_16g_active', b'_nx769j_hfs_physical_active',
                b'NX769J HFSX 16GiB admitted', b'NX769J HFSX preboot reuse status=', b'NX769J APPDIR bundles=',
                b'NX769J SystemOS system mount=1', b'NX769J UFS FINAL fence=1 ', b'_nx769j_cdc_orderly_finish',
                b'.nx769j-com.apple.CalendarWidget.CalendarUpNextWidget']
        blob = b'\0'.join(tags) + b'\0'
        command = 'nx-widget-repair=1 nx-owner-disk=1 nx-hfs-16=1'

        def check(kernel=blob, cmd=command, mode='persistent-16g', identity=3, view='alias', repair=True):
            BUILD['check_calendar_cache'](kernel, cmd, False, mode, False, repair)
            BUILD['check_widget_trial'](kernel, cmd, False, identity, mode, view, False, repair)

        check()
        for tag in tags:
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                check(kernel=blob.replace(tag, b''))
        for mode in set(BUILD['HFS_MODES']) - {'persistent-16g'}:
            with self.assertRaises(ValueError):
                check(mode=mode)
        for opt in ('nx-widget-repair=1', 'nx-widget-ls=1', 'nx-air=2', 'nx-hfs-grow=1',
                    'nx769j-calendar=1', 'nx-widget-repair=0'):
            with self.assertRaises(ValueError):
                check(cmd=command + ' ' + opt)
        for args in (dict(repair=False), dict(repair=1), dict(cmd=''), dict(identity=1), dict(view='bind'),
                     dict(kernel=blob + b'physical_writes=disabled'), dict(kernel=blob + b'NX769J AIRB i=')):
            with self.assertRaises(ValueError):
                check(**args)

    def test_physical_bo_walk_requires_orderly_16g(self):
        tags = [b'nx-bo-walk', b'NX769J BO id=', b'NX769J GM id=', b'_nx769j_hfs_physical_active',
                b'_nx769j_hfs_16g_active', b'NX769J UFS FINAL fence=1 ', b'_nx769j_cdc_orderly_finish']
        blob = b'\0'.join(tags) + b'\0'
        command = 'nx769j-gpu-display-vote=1 nx-bo-walk=1 nx-hfs-16=1'
        check = BUILD['check_bo_walk']
        check(blob, command, 1, 'persistent-16g', True)
        prefix = b'_nx769j_bo_prepare_prefix_path\0_nx769j_bo_claim_prefix\0_nx769j_is_current_presenter\0'
        check(blob + prefix, command, 1, 'persistent-16g', True)
        for bad in (prefix.replace(b'_path', b''), prefix.replace(b'_claim', b'_other'),
                    prefix.replace(b'_presenter', b'_client')):
            with self.assertRaises(ValueError):
                check(blob + bad, command, 1, 'persistent-16g', True)
        with self.assertRaises(ValueError):
            check(blob + prefix, command.replace('nx-bo-walk=1', ''), 0, 'persistent-16g', True)
        for tag in tags:
            with self.assertRaises(ValueError):
                check(blob.replace(tag, b''), command, 1, 'persistent-16g', True)
        for k, cmd, mode in ((blob, command, 'shadow-16g'), (blob+b'physical_writes=disabled', command, 'persistent-16g'),
                             (blob, command.replace('nx-hfs-16=1', ''), 'persistent-16g')):
            with self.assertRaises(ValueError):
                check(k, cmd, 1, mode, True)
        with self.assertRaises(ValueError):
            check(blob, command.replace('walk=1', 'walk=2'), 2, 'persistent-16g', True)

    def test_calendar_refresh_requires_a_verified_grown_registration(self):
        tags = [b'NX769J WIDGET LS ready=', b'nx-widget-ls', b'.nx769j-widget-main',
                b'.nx769j-widget-system', b'NX769J HFSX shadow grow status=', b'nx-hfs-grow',
                b'_nx769j_hfs_shadow_grow_ready', b'NX769J WIDGET refresh moved=',
                b'.nx769j-com.apple.CalendarWidget.CalendarUpNextWidget', b'NX769J LSFS mode=',
                b'NX769J LSFS project=OS', b'physical_writes=disabled', b'NX769J HFSX bv41 register=',
                b'_nx769j_hfs_shadow_active', b'_nx769j_hfs_shadow_budget', b'_nx769j_owner_hfs_blocks',
                b'_hfs_extendfs']
        kernel = b'\0'.join(tags) + b'\0'
        opts = 'nx-widget-ls=2 nx-hfs-grow=1'
        def verify(blob, cmd=opts, mode='shadow', namespace='alias', refresh=True):
            BUILD['check_calendar_cache'](blob, cmd, False, mode, refresh)
            BUILD['check_widget_trial'](blob, cmd, True, 1, mode, namespace, refresh)
            BUILD['check_shadow_grow'](blob, cmd, True, mode, namespace)
        verify(kernel)
        for marker in tags:
            with self.subTest(marker=marker), self.assertRaises(ValueError):
                verify(kernel.replace(marker+b'\0', b''))
        for mode in set(BUILD['HFS_MODES']) - {'shadow'}:
            with self.assertRaises(ValueError):
                verify(kernel,mode=mode)
        for cmd in ('nx-widget-ls=2', 'nx-hfs-grow=1', opts.replace('ls=2','ls=1'),
                    opts + ' nx769j-calendar=1', opts + ' nx-widget-ls=1'):
            with self.assertRaises(ValueError):
                verify(kernel,cmd)
        with self.assertRaises(ValueError):
            verify(kernel,refresh=False)
        with self.assertRaises(ValueError):
            verify(kernel,namespace='bind')

    def test_gpu_bo_walk_profile(self):
        check = BUILD['check_bo_walk']
        tags = [b'nx-bo-walk\0',b'NX769J BO id=',b'NX769J GM id=',b'_nx769j_hfs_shadow_active\0',
                b'physical_writes=disabled']
        kernel = b'|'.join(tags)
        base = 'nx769j-gpu-display-vote=1'
        check(b'', '', 0, 'persistent-16g', False)
        check(kernel, base, 0, 'shadow', True)
        for n in (1,2):
            cmd = base + f' nx-bo-walk={n}'
            check(kernel, cmd, n, 'shadow', True)
            for key in tags:
                with self.assertRaises(ValueError):
                    check(kernel.replace(key,b''), cmd, n, 'shadow', True)
            for bad in (0,3,3-n,True,'1'):
                with self.assertRaises(ValueError):
                    check(kernel, cmd, bad, 'shadow', True)
            for args in ((cmd, 'persistent-16g', True), (cmd, 'shadow', False),
                         (cmd + ' nx-bo-walk=1', 'shadow', True), (cmd + 'x'*1024,'shadow', True)):
                with self.assertRaises(ValueError):
                    check(kernel, args[0], n, args[1], args[2])

    def test_shadow_growth_needs_both_kernel_halves(self):
        check = BUILD['check_shadow_grow']
        tags = [b'NX769J HFSX shadow grow status=', b'nx-hfs-grow\0', b'_nx769j_hfs_shadow_grow_ready\0',
                b'physical_writes=disabled', b'_hfs_extendfs\0', b'NX769J HFSX bv41 register=',
                b'_nx769j_hfs_shadow_active\0', b'_nx769j_hfs_shadow_budget\0', b'_nx769j_owner_hfs_blocks\0']
        kernel = b'|'.join(tags)
        opt = 'nx-hfs-grow=1'
        check(kernel, opt, True, 'shadow', 'alias')
        packed = b'NX769J HFSX packed current=\0_lz4raw_encode_buffer\0_lz4raw_decode_buffer\0'
        check(kernel + packed, opt, True, 'shadow', 'alias')
        for tag in (b'_lz4raw_encode_buffer', b'_lz4raw_decode_buffer'):
            with self.assertRaises(ValueError):
                check(kernel + packed.replace(tag,b''), opt, True, 'shadow', 'alias')
        with self.assertRaises(ValueError):
            check(packed, '', False, 'persistent-16g', 'alias')
        check(kernel+b'NX769J WIDGET LS ready=\0NX769J LSFS project=OS\0',
              opt+' nx-widget-ls=1', True, 'shadow', 'alias')
        check(b'', '', False, 'persistent-16g', 'alias')
        for tag in tags:
            with self.assertRaises(ValueError):
                check(kernel.replace(tag,b''), opt, True, 'shadow', 'alias')
        for tag in (b'_nx769j_hfs_physical_active\0', b'nx-hfs-16\0', b'NX769J WIDGET LS ready=',
                    b'NX769J CHRONO expired shadow moved=', b'NX769J HFSX readcheck ino='):
            with self.assertRaises(ValueError):
                check(kernel + tag, opt, True, 'shadow', 'alias')
        for mode in set(BUILD['HFS_MODES']) - {'shadow'}:
            with self.assertRaises(ValueError):
                check(kernel,opt,True,mode,'alias')
        for args in [('',True,'alias'),(opt,1,'alias'),(opt,True,'bind'),(opt,False,'alias'),
                     (opt+' '+opt,True,'alias')]:
            with self.assertRaises(ValueError):
                check(kernel,args[0],args[1],'shadow',args[2])

    def test_root_projection_without_store_rebuild_or_trace(self):
        check = BUILD['check_widget_trial']
        kernel = b'NX769J LSFS production=OS\0NX769J HFSX bv41 register='
        for mode in BUILD['HFS_SUPERVISED']:
            check(kernel, '', False, 3, mode, 'alias')
            for tag in (b'NX769J LSFS mode=', b'NX769J LSFS observe=1\0', b'NX769J LSFS project=OS\0',
                        b'NX769J WIDGET LS ready=', b'NX769J LS archive ready=', b'NX769J HFSX readcheck ino='):
                with self.assertRaises(ValueError):
                    check(kernel+tag, '', False, 3, mode, 'alias')
            with self.assertRaises(ValueError):
                check(kernel, '', False, 3, mode, 'bind')

    def test_widget_store_trial_isolated_from_persistent_profiles(self):
        check = BUILD['check_widget_trial']
        overlay = [b'physical_writes=disabled', b'NX769J HFSX bv41 register=',
                   b'_nx769j_hfs_shadow_active\0', b'_nx769j_hfs_shadow_budget\0', b'NX769J LSFS mode=']
        project, observe = b'NX769J LSFS project=OS\0', b'NX769J LSFS observe=1\0'
        registry = [b'NX769J WIDGET LS ready=', b'nx-widget-ls\0',
                    b'.nx769j-widget-main\0', b'.nx769j-widget-system\0']
        option = 'nx-widget-ls=1'
        kernel = b''.join(overlay + registry + [project])
        check(b'', '', False, 0, 'persistent-16g', 'alias')
        check(b''.join(overlay)+observe, '', False, 2, 'shadow', 'alias')
        check(b''.join(overlay)+project, '', False, 1, 'shadow', 'alias')
        check(kernel, option, True, 1, 'shadow', 'alias')
        for tag in overlay + registry + [project]:
            with self.assertRaises(ValueError):
                check(kernel.replace(tag, b''),option,True,1,'shadow','alias')
        for tag in (observe, b'NX769J HFSX 16GiB admitted', b'NX769J LS archive ready=',
                    b'NX769J LS shadow ready=', b'_nx769j_hfs_physical_active\0',
                    b'NX769J CHRONO expired shadow moved='):
            with self.assertRaises(ValueError):
                check(kernel+tag, option, True, 1, 'shadow', 'alias')
        for mode in set(BUILD['HFS_MODES']) - {'shadow'}:
            with self.assertRaises(ValueError):
                check(kernel, option, True, 1, mode, 'alias')
        for command, active, identity, view in [
                ('',True,1,'alias'), (option,False,1,'alias'), (option,True,2,'alias'),
                (option,True,True,'alias'), (option,True,1,'bind'),
                (option+' '+option,True,1,'alias'), (option+' nx769j-calendar=1',True,1,'alias')]:
            with self.assertRaises(ValueError):
                check(kernel,command,active,identity,'shadow',view)

    def test_calendar_cache_never_targets_physical_data(self):
        check = BUILD['check_calendar_cache']
        tags = [b'NX769J CHRONO expired shadow moved=', b'nx769j-calendar\0',
                b'.nx769j-com.apple.CalendarWidget.CalendarUpNextWidget\0',
                b'physical_writes=disabled', b'_nx769j_hfs_shadow_active\0',
                b'NX769J HFSX bv41 register=']
        option = 'nx769j-calendar=1'
        kernel = b''.join(tags)
        check(b'', '', False, 'persistent')
        check(kernel, option, True, 'shadow')
        for tag in tags:
            with self.assertRaises(ValueError):
                check(kernel.replace(tag, b''), option, True, 'shadow')
        for mode in BUILD['HFS_MODES']:
            if mode != 'shadow':
                with self.assertRaises(ValueError):
                    check(kernel, option, True, mode)
        for k, cmd, enabled in [(kernel, '', False), (kernel, option, False),
                                (kernel, option+' '+option, True),
                                (kernel+b'_nx769j_hfs_physical_active\0', option, True)]:
            with self.assertRaises(ValueError):
                check(k, cmd, enabled, 'shadow')

    def test_clock_appearance(self):
        check = BUILD['check_clock_appearance']
        marks = [b'nx769j-plain-clock\0', b'-SBDisallowGlassTime\0YES\0',
                 b'NX769J CLOCK SpringBoard plain=1']
        option = 'nx769j-plain-clock=1'
        check(b'', '', False)
        check(b''.join(marks), option, True)
        for one in marks:
            with self.assertRaises(ValueError):
                check(b''.join(marks).replace(one, b''), option, True)
        with self.assertRaises(ValueError):
            check(b''.join(marks), option+' '+option, True)

    def test_delta_binding(self):
        check = BUILD['check_display_delta']
        option = 'nx-rgb=1'
        marks = (b'nx-rgb\0', b' posted=%llu change=%u\n', b'NX769J DIRECT confirmed=',
                 b'_nx769j_gop_client_closed\0', b'_nx769j_gc_release_slot\0')
        kernel = b''.join(marks)
        check(b'', '', False, 'r272')
        check(kernel, option, True, 'mainline')
        for missing in marks:
            with self.assertRaises(ValueError):
                check(kernel.replace(missing, b''), option, True, 'mainline')
        for arg, enabled, profile in [(option, 1, 'mainline'), (option, False, 'mainline'),
                                     (option, True, 'r272'), ('', True, 'mainline'),
                                     (option+' '+option, True, 'mainline'),
                                     (option+' nx769j-direct=0', True, 'mainline')]:
            with self.assertRaises(ValueError):
                check(kernel, arg, enabled, profile)

    def test_paired_graphics_switches(self):
        check = BUILD['check_graphics_options']
        prefix = 'smp=1 nx769j-bringup=pack'
        selectors = ('nx-rgb=1', 'nx-writer=1', 'nx-irq=1', 'nx-store=1')
        kernel = (b'nx-rgb\0 posted=%llu change=%u\nNX769J DIRECT confirmed='
                  b'_nx769j_gop_client_closed\0_nx769j_gc_release_slot\0'
                  b'nx-writer\0NX769J WRITER total=nx-irq\0NX769J CP IRQ state='
                  b'NX769J CP IRQ done=_nx769j_gpu_spi_claim\0_nx769j_gpu_spi_mask\0'
                  b'_nx769j_resident_gpu_drain\0')
        for mask in range(16):
            flags = tuple(bool(mask & (1 << i)) for i in range(4))
            command = prefix+BUILD['graphics_suffix'](*flags)
            self.assertEqual(command.split()[2:], [s for s, on in zip(selectors, flags) if on])
            check(kernel, command, 'mainline', *flags)
            for option in selectors:
                with self.assertRaises(ValueError):
                    check(kernel, command+' '+option, 'mainline', *flags)
        for tag in (b'_nx769j_gpu_spi_claim', b'_nx769j_gpu_spi_mask', b'NX769J CP IRQ done=',
                    b'_nx769j_gop_client_closed', b'NX769J WRITER total='):
            with self.assertRaises(ValueError):
                check(kernel.replace(tag, b''), command, 'mainline', *flags)
        for bad in (kernel+b'_nx769j_writer_fences\0', b''):
            with self.assertRaises(ValueError):
                check(bad, command, 'mainline', *flags)
        with self.assertRaises(ValueError):
            check(kernel, 'x'*1024+' '+command, 'mainline', *flags)
        with self.assertRaises(ValueError):
            check(kernel, command, 'r272', *flags)
        markers = [b'nx-ub\0',b'NX769J TBIRQ irq=',b'NX769J UBWC pair=',b'NX769J UBWC latch=',
                   b'_nx769j_tb710_seal\0',b'_tb710fu_dpu_ubwc_note_gpu_write\0',b'_nx769j_display_dpu_live\0']
        kernel += b''.join(markers)
        prefix += ' dpu-scanout=2'
        flags = (True,True,True,False,True)
        command = prefix + BUILD['graphics_suffix'](*flags)
        check(kernel, command, 'mainline', *flags)
        for mark in markers:
            with self.assertRaises(ValueError):
                check(kernel.replace(mark,b''), command, 'mainline', *flags)
        for mask in range(16):
            if mask == 7:
                continue
            flags = tuple(bool(mask & (1 << i)) for i in range(4))+(True,)
            with self.assertRaises(ValueError):
                check(kernel, prefix+BUILD['graphics_suffix'](*flags), 'mainline', *flags)

    def test_vote_binding(self):
        check = BUILD['check_resident_vote']
        base = BUILD['resident_command']('pack', smp=True, epss_cap_khz=1400000, pmic_ro=True)
        check(b'', base, False, False, False, 'base')
        command = base.replace('nx769j-gpu-display-vote=0', 'nx769j-gpu-display-vote=1')
        pieces = [b'_nx769j_resident_gpu_vote_start\0', b'_nx769j_resident_gpu_vote_stop\0',
                  b'_nx769j_gpu_supply_mv\0', b'NX769J GPU resident vote armed',
                  b'NX769J GPU resident vote n=', b'NX769J GPU resident vote stopped']
        kernel = b''.join(pieces)
        check(kernel, command, True, True, True, 'r272')
        for tag in pieces:
            with self.assertRaises(ValueError):
                check(kernel.replace(tag, b''), command, True, True, True, 'r272')
        for bad in (base, command+' nx769j-gpu-display-vote=0', command.replace('smp=1', ''),
                    command.replace('nx769j-pmic-ro=1', '')):
            with self.assertRaises(ValueError):
                check(kernel, bad, True, True, True, 'r272')
        for opts in [(True, False, True, 'r272'), (True, True, False, 'r272'),
                     (True, True, True, 'base'), (1, True, True, 'r272')]:
            with self.assertRaises(ValueError):
                check(kernel, command, *opts)

    @unittest.skipUnless(os.name == 'posix', 'host C++ compiler')
    def test_supervised_data(self):
        header = ROOT/'package/drivers/Nx769jSupervisedData.h'
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp)/'supervised'
            for flag, symbol in [([], 'nx769j_hfs_shadow_active'),
                                 (['-DNX769J_HFS_16G=1'], 'nx769j_hfs_16g_active')]:
                src = f'''#include "{header}"
int ready;
extern "C" int {symbol}(void) {{ return ready; }}
int main() {{
    if (nx769j_supervised_data()) return 1;
    ready=1;
    return !nx769j_supervised_data();
}}
'''
                cmd = ['c++', '-Wall', '-Werror', '-std=c++17', '-x', 'c++', *flag, '-', '-o', exe]
                subprocess.run(cmd, input=src, text=True, check=True)
                subprocess.run([exe], check=True)
                if flag:
                    for bad in ('NX769J_TCS_CONTROL', 'NX769J_FAN_PULSE'):
                        r = subprocess.run(cmd+['-D'+bad+'=1'], input=src, text=True, capture_output=True)
                        self.assertNotEqual(r.returncode, 0)
                        self.assertIn('Diagnostic PMIC transactions', r.stderr)

    @unittest.skipUnless(os.environ.get('NX769J_REPLAY_XNU'), 'requires the ordered XNU replay')
    def test_file_class(self):
        vfs = (Path(os.environ['NX769J_REPLAY_XNU'])/'bsd/vfs/kpi_vfs.c').read_text()
        section = vfs[vfs.index('static uint64_t nx769j_ram_mount_id;'):vfs.index('#if 0', vfs.index('nx769j_native_file_class('))]
        get_start = vfs.index('if (!_err && VATTR_IS_ACTIVE(vap, va_dataprotect_class)')
        getter = vfs[get_start:vfs.index('return _err;', get_start)]
        fcntl = (Path(os.environ['NX769J_REPLAY_XNU'])/'bsd/kern/kern_descrip.c').read_text()
        first = fcntl.index('extern bool nx769j_fd_class_d(vnode_t);', fcntl.index('case F_GETPROTECTIONCLASS:'))
        fd = fcntl[first:fcntl.index('#endif', first)]
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp)/'file-class'
            subprocess.run(['cc', '-Wall', '-Wextra', '-Werror', '-std=c11', '-x', 'c', '-', '-o', exe],
                           input=MODEL + section + '\nstatic void get(vnode_t vp, struct vnode_attr *vap, int _err){ vfs_context_t ctx=&caller;\n'
                           + getter + '}\nstatic struct vnode_attr effective(vnode_t vp, struct vnode_attr va, int error){\n'
                           + fd + '\nreturn va;}\n' + CASES, text=True, check=True)
            subprocess.run([exe], check=True)


MODEL = r"""
#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#include <string.h>
#include <stdio.h>
#define NX769J_RESIDENT_IO 1
#define MNT_CPROTECT 0x80
#define MNT_RDONLY 1
struct mount { uint64_t id; unsigned flags; const char *f_fstypename; };
typedef struct mount *mount_t;
struct vnode { mount_t mp; int kind; };
typedef struct vnode *vnode_t;
struct vnode_attr { bool active, supported; unsigned va_dataprotect_class; };
struct proc { const char *p_name; } caller = {"spotlightknowledged.updater"};
typedef struct proc *proc_t;
typedef proc_t vfs_context_t;
#define vfs_context_proc(ctx) (ctx)
#define proc_pid(p) 123
#define current_proc() (&caller)
#define vfs_mount_id(mp) ((mp)->id)
#define vnode_mount(v) ((v)->mp)
#define vfs_statfs(mp) (mp)
#define vfs_flags(mp) ((mp)->flags)
#define vnode_isdir(v) ((v)->kind==1)
#define vnode_isreg(v) ((v)->kind==2)
#define VATTR_IS_ACTIVE(v,k) ((v)->active)
#define VATTR_IS_SUPPORTED(v,k) ((v)->supported)
#define VATTR_RETURN(v,k,n) do { (v)->k=(n); (v)->supported=true; } while(0)
"""
CASES = r"""
int main(void) {
    struct mount h = {42,0,"hfs"};
    struct vnode v = {&h,2};
    struct vnode_attr a={true,false,0};
    nx769j_ram_class_d_enable(&h);
    nx769j_class_observation(&v,&a,0,false);
    get(&v,&a,0);
    assert(!a.supported && !a.va_dataprotect_class);
    assert(effective(&v,a,0).va_dataprotect_class==4 && !effective(&v,a,13).supported);
    h.flags=MNT_CPROTECT; assert(!effective(&v,a,0).supported);
    h.flags=MNT_RDONLY; assert(!effective(&v,a,0).supported);
    h.flags=0; h.id++; assert(!effective(&v,a,0).supported); h.id--;
    caller.p_name="PosterBoardHelper";
    get(&v,&a,0);
    assert(!a.supported);
    caller.p_name="PosterBoard";
    get(&v,&a,0);
    assert(a.supported && a.va_dataprotect_class==4);
    a.supported=false; a.va_dataprotect_class=0;
    caller.p_name="SpringBoard";
    get(&v,&a,0);
    assert(a.supported && a.va_dataprotect_class==4);
    a.supported=true; a.va_dataprotect_class=3;
    assert(effective(&v,a,0).va_dataprotect_class==3);
    get(&v,&a,0);
    assert(a.supported && a.va_dataprotect_class==3);
    a.supported=false; a.va_dataprotect_class=0;
    v.kind=1;
    get(&v,&a,13);
    assert(!a.supported);
    h.flags=MNT_RDONLY; get(&v,&a,0); assert(!a.supported);
    h.flags=MNT_CPROTECT; get(&v,&a,0); assert(!a.supported);
    h.flags=0; h.id++; get(&v,&a,0); assert(!a.supported);
    h.id--; get(&v,&a,0); assert(a.supported && a.va_dataprotect_class==4);
    h.f_fstypename="apfs"; v.kind=2;
    a.supported=false;
    get(&v,&a,0); assert(a.supported && a.va_dataprotect_class==4);
    return 0;
}
"""

if __name__ == '__main__':
    unittest.main()
