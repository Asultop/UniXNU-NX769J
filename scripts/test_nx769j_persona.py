"""Run the board persona selector with retained kernel objects and simulated exec."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'package/drivers/Nx769jPersona.c'
STUB = r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef uint32_t uid_t;
typedef int persona_type_t;
enum { PERSONA_DEFAULT = 5, PERSONA_SYSTEM = 4, PERSONA_SYSTEM_PROXY = 6 };
struct persona { unsigned id,uid; int type,refs; char pna_login[64]; };
struct process { unsigned uid,id; char p_comm[16]; };
typedef struct process *proc_t;
static struct persona pool[20];
static int used, busy, failure, hfs, adoptions, lookups, transitions;
static int PE_parse_boot_argn(const char *k, void *dst, size_t n) {
    assert(!strcmp(k,"nx-hfs") && n==4);
    memcpy(dst,&hfs,n);
    return 1;
}
static struct persona *persona_alloc(uid_t id,const char *s,int t,void *p,uid_t uid,int *e) {
    (void)p;(void)e;
    assert(used<20);
    struct persona *v=&pool[used++];
    *v=(struct persona){id,uid,t,1,""};
    strcpy(v->pna_login,s);
    return v;
}
static int persona_init_begin(struct persona *p) { (void)p;return 0; }
static void persona_init_end(struct persona *p,int e) { (void)p;assert(!e); }
static struct persona *persona_lookup(unsigned id) {
    lookups++;
    for(int i=0;i<used;i++) if(pool[i].id==id){pool[i].refs++;return &pool[i];}
    return NULL;
}
static void persona_put(struct persona *p) { assert(p && --p->refs>=1); }
static int persona_get_type(struct persona *p){return p->type;}
static unsigned persona_get_uid(struct persona *p){return p->uid;}
static unsigned proc_getuid(proc_t p){return p->uid;}
static unsigned proc_persona_id(proc_t p){return p->id;}
static int proc_pid(proc_t p){(void)p;return 103;}
static unsigned current_persona_get_id(void){return 99;}
static int proc_transstart(proc_t p,int a,int b){(void)p;(void)a;(void)b;transitions++;return busy;}
static void proc_transend(proc_t p,int a){(void)p;(void)a;}
static int persona_proc_adopt(proc_t p,struct persona *v,void *fn){
    (void)fn;
    if(!failure){p->id=v->id;adoptions++;}
    persona_put(v);
    return failure;
}
'''
CASES = r'''
static void balanced(void){for(int i=0;i<used;i++)assert(pool[i].refs==1);}
int main(void){
    struct process p={501,99,"lsd"};
    nx769j_persona_ensure(&p);
    assert(used==3 && p.id==1000);balanced();
    struct process system={0,0,"launchd"};
    busy=1;nx769j_persona_ensure(&system);busy=0;
    assert(system.id==0);balanced();
    failure=EINVAL;nx769j_persona_ensure(&system);failure=0;
    assert(system.id==0);balanced();
    nx769j_persona_ensure(&system);
    assert(system.id==99);balanced();
    assert(nx_persona_create(99,"wrong",4,0)==EEXIST);
    assert(nx_persona_create(99,"system",5,0)==EEXIST);
    assert(nx_persona_create(99,"system",4,501)==EEXIST);
    assert(nx_persona_create(99,"system",4,0)==0);balanced();

    /* A deregistered ID can be reused after bootstrap. Do not adopt the
     * replacement merely because its numeric ID was cached. */
    pool[1].id=404;
    struct persona *replacement=persona_alloc(1000,"other",5,NULL,501,NULL);
    p.id=99;
    int prior=adoptions;
    nx769j_persona_ensure(&p);
    assert(p.id==99 && adoptions==prior);balanced();
    strcpy(replacement->pna_login,NX_MOBILE_LOGIN);
    replacement->uid=502;
    nx769j_persona_ensure(&p);
    assert(p.id==99 && adoptions==prior);balanced();
    replacement->uid=501;
    replacement->type=PERSONA_SYSTEM_PROXY;
    nx769j_persona_ensure(&p);
    assert(p.id==99 && adoptions==prior);balanced();
    replacement->type=PERSONA_DEFAULT;
    nx769j_persona_ensure(&p);
    assert(p.id==1000 && adoptions==prior+1);balanced();

    /* Native Data can assign different sessions to two UID 0 services.
     * No UID-based substitution even for a stale ID or missing session. */
    hfs=1;nx_persona_ready=0;used=0;adoptions=lookups=transitions=0;
    struct process initial={0,UINT32_MAX,"usermanagerd"};
    nx769j_persona_ensure(&initial);
    assert(used==0 && initial.id==UINT32_MAX);
    persona_alloc(99,"universal",4,NULL,UINT32_MAX,NULL);
    persona_alloc(199,"system",6,NULL,UINT32_MAX,NULL);
    persona_alloc(200,"proxy",6,NULL,501,NULL);
    persona_alloc(1000,"personal",5,NULL,501,NULL);
    struct process children[]={
        {0,199,"usermanagerd"},{0,199,"privileged"},{0,200,"agent"},
        {501,200,"lsd"},{501,1000,"client"},{501,241,"stale"},
        {0,UINT32_MAX,"unbound"},{501,UINT32_MAX,"unbound"}
    };
    for(unsigned i=0;i<sizeof(children)/sizeof(children[0]);i++){
        unsigned before=children[i].id;
        nx769j_persona_ensure(&children[i]);
        nx769j_persona_ensure(&children[i]);
        assert(children[i].id==before);balanced();
    }
    assert(used==4 && !adoptions && !lookups && !transitions);
    return 0;
}
'''


class PersonaTests(unittest.TestCase):
    def test_spawn_allocation_failure_precedes_cleanup(self):
        """No image, child, transition or port actions exist on this error."""
        cc = os.environ.get('CC') or shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('Requires a C compiler')
        patch = (ROOT / 'patches/xnu-12377/nx769j-resident-persona.patch').read_text()
        source = '\n'.join(s[1:] for s in patch.splitlines() if s.startswith((' ', '+')))
        start = source.index('if (__spawn_data == NULL)')
        branch = source[start:source.index('imgp = &__spawn_data->imgp;', start)]
        code = r'''
#include <errno.h>
#include <stddef.h>
static int cleanup;
static int spawn_start(void *__spawn_data) {
    int error = 0;
''' + branch + r'''
    if (__spawn_data) return 0;
    goto bad;
bad:
    cleanup++;
    return error;
}
int main(void) {
    int data;
    if (spawn_start(NULL) != ENOMEM || cleanup) return 1;
    if (spawn_start(&data) != 0 || cleanup) return 2;
    return 0;
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'spawn-alloc.exe'
            subprocess.run([cc, '-std=c11', '-Wall', '-Wextra', '-Werror',
                            '-x', 'c', '-', '-o', str(exe)], input=code.encode(), check=True)
            subprocess.run([exe], check=True)

    def test_spawn_respects_validated_attributes(self):
        cc = os.environ.get('CC') or shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('Requires a C compiler')
        patch = (ROOT / 'patches/xnu-12377/nx769j-resident-persona.patch').read_text()
        spawn = patch.split('including exec_resettextvp', 1)[1].split(
            'error = proc_transstart(p, 0, 0);', 1)[0]
        hook = '\n'.join(s[1:] for s in spawn.splitlines() if s.startswith('+'))
        code = r'''
#include <assert.h>
#include <stdbool.h>
#include <string.h>
#include <stdio.h>
#define NX769J_RESIDENT_IO 1
typedef unsigned uid_t;
struct attrs { void *ip_px_persona; };
struct child { unsigned id; const char *p_name; };
static int changed;
static unsigned proc_persona_id(struct child *p) { return p->id; }
static unsigned proc_getuid(struct child *p) { (void)p; return 501; }
static int proc_getpid(struct child *p) { (void)p; return 102; }
static void nx769j_persona_ensure(struct child *p) { changed++; p->id=1000; }
static void before_bank(struct child *p, struct attrs *imgp) {
''' + hook + r'''
}
int main(void) {
    struct attrs attrs = { &attrs };
    struct child p = { 201, "lsd" };
    before_bank(&p, &attrs);
    assert(changed==0 && p.id==201);
    attrs.ip_px_persona = NULL;
    p.id = 99;
    before_bank(&p, &attrs);
    assert(changed==1 && p.id==1000);
    p.id = 99;
    before_bank(&p, NULL);
    assert(changed==2 && p.id==1000);
    return 0;
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            src, exe = Path(tmp) / 'spawn.c', Path(tmp) / 'spawn.exe'
            src.write_text(code)
            subprocess.run([cc, '-std=c11', '-Wall', '-Wextra', '-Werror',
                            str(src), '-o', str(exe)], check=True)
            rows = subprocess.check_output([exe], text=True).splitlines()
        self.assertEqual(len(rows), 3)
        self.assertIn('explicit=1 prior=201 proc=201', rows[0])
        self.assertIn('explicit=0 prior=99 proc=1000', rows[1])

    def test_registration_and_reference_ownership(self):
        cc = os.environ.get('CC') or shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('Requires a C compiler')
        code = '\n'.join(line for line in SOURCE.read_text().splitlines()
                         if not line.startswith('#include'))
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'persona.c'
            exe = Path(tmp) / 'persona.exe'
            src.write_text(STUB + code + CASES)
            subprocess.run([cc, '-std=c11', '-Wall', '-Wextra', '-Werror',
                            str(src), '-o', str(exe)], check=True)
            subprocess.run([exe], check=True, capture_output=True)

    def test_diagnostics(self):
        folder = ROOT / 'patches/xnu-12377'
        name = 'nx769j-resident-persona-query.patch'
        self.assertEqual((folder / 'series').read_text().splitlines().count(name), 1)
        added = '\n'.join(line[1:] for line in (folder / name).read_text().splitlines()
                          if line.startswith('+') and not line.startswith('+++'))
        for marker in ('pna_login', 'persona_name', '%s', 'return '):
            self.assertNotIn(marker, added)
        self.assertNotRegex(added, r'\bcopy(?:in|out)\s*\(')
        self.assertEqual(added.count('kpersona_copyout(&kinfo, infop, &version);'), 2)
        self.assertIn('kpersona_copyout(&kinfo, infop, NULL);', added)
        self.assertIn('op > 0 && op <= PERSONA_OP_FIND_BY_TYPE', added)
        self.assertIn('NX769J PQUERY', added)
        self.assertIn('NX769J PREG', added)

    def test_lookup_result_limits_and_version(self):
        cc = os.environ.get('CC') or shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('Requires a C compiler')
        patch = (ROOT / 'patches/xnu-12377/nx769j-resident-persona-query.patch').read_text()
        added = '\n'.join(s[1:] for s in patch.splitlines() if s.startswith('+'))
        helper = added[added.index('static void\nnx_persona_result'):].split('\n#else', 1)[0]
        code = r'''
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define PERSONA_OP_INFO 5
#define PERSONA_OP_PIDINFO 6
#define PERSONA_ID_NONE UINT32_MAX
#define KAUTH_UID_NONE UINT32_MAX
#define PERSONA_INFO_V2 2
#define proc_getpid(p) 94
struct kpersona_info { unsigned persona_id, persona_type, persona_uid; };
static const char *role;
static void proc_selfname(char *buf, size_t n) { snprintf(buf, n, "%s", role); }
''' + helper + r'''
int main(void) {
    struct kpersona_info info = {1000,5,501};
    role = "containermanagerd_extra";
    nx_persona_result(5, 0, 2, &info, 0);
    role = "usermanagerd";
    for (unsigned i=0; i<40; i++) nx_persona_result(6, 71, 2, &info, 0);
    for (unsigned i=0; i<12; i++) nx_persona_result(6, 98, 0, NULL, 3);
    nx_persona_result(5, 0, 1, &info, 0);
    role = "containermanagerd";
    nx_persona_result(5, 1000, 2, &info, 14);
    role = "containermanagerd_system";
    nx_persona_result(5, 1000, 2, &info, 0);
    role = "lsd";
    for (unsigned i=0; i<6; i++) nx_persona_result(6, 102, 1, &info, 0);
    return 0;
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            src, exe = Path(tmp) / 'lookup.c', Path(tmp) / 'lookup.exe'
            src.write_text(code)
            subprocess.run([cc, '-std=c11', '-Wall', '-Wextra', '-Werror',
                            str(src), '-o', str(exe)], check=True)
            rows = subprocess.check_output([exe], text=True).splitlines()
        self.assertEqual(len(rows), 43)
        self.assertEqual(rows[0], 'NX769J PLOOK role=1 pid=94 op=6 target=71 v=2 '
                                  'errno=0 id=1000 type=5 uid=501')
        self.assertTrue(all('target=98 v=0 errno=3 id=4294967295 type=-1 uid=4294967295'
                            in row for row in rows[32:36]))
        self.assertIn('target=0 v=1 errno=0 id=1000 type=5 uid=4294967295', rows[36])
        self.assertIn('errno=14 id=4294967295 type=-1 uid=4294967295', rows[37])
        self.assertEqual([re.search(r'role=(\d)', row)[1] for row in rows[37:]],
                         list('342222'))


if __name__ == '__main__':
    unittest.main()
