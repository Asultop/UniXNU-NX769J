// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jDriverManager.h"
#include <assert.h>
#include <stdio.h>
struct test {
    uint64_t time;
    unsigned calls, stops[32], nstops, events, fail, fail_stage, fail_stop, skipped;
};
struct adapter { struct test *test; unsigned id; };
static int errno_start(void *context, unsigned stage, uint64_t deadline) {
    (void)context; (void)stage; (void)deadline; return -5;
}
static int start(void *context, unsigned stage, uint64_t deadline) {
    struct adapter *a=context; (void)deadline; ++a->test->calls;
    return a->id!=a->test->fail || stage!=a->test->fail_stage;
}
static int stop(void *context, unsigned stage, uint64_t deadline) {
    struct adapter *a=context; (void)stage; (void)deadline;
    a->test->stops[a->test->nstops++]=a->id;
    return a->id!=a->test->fail_stop;
}
static int late_stop(void *context, unsigned stage, uint64_t deadline) {
    struct adapter *a=context; (void)stage;
    a->test->time=deadline;
    return 1;
}
static uint64_t now(void *context) { return ((struct test *)context)->time; }
static void report(void *context, struct nx_driver_event event) {
    if(event.result==NX_DRIVER_SKIPPED)++((struct test *)context)->skipped;
    ++((struct test *)context)->events;
}
static struct nx_driver_definition definitions[]={{"platform",0,0},{"storage",1,0},{"battery",2,0}};
int main(void) {
    unsigned module, stage;
    for (unsigned scenario=0; scenario<4; ++scenario) {
        struct nx_driver_manager m={0};
        struct test t={.fail=99,.fail_stop=99};
        struct adapter a[3]={{&t,0},{&t,1},{&t,2}};
        struct nx_driver_ops ops[3]={{start,stop,&a[0]},{start,stop,&a[1]},{start,stop,&a[2]}};
        struct nx_driver_environment env={now,report,&t};
        assert(nx_driver_manager_init(&m,definitions,ops,3,env)==NX_DRIVER_OK);
        assert(nx_driver_attach(&m,2,100)==NX_DRIVER_INVALID);
        assert(nx_driver_start(&m,1,100)==NX_DRIVER_OK);
        assert(nx_driver_attach(&m,4,100)==NX_DRIVER_DEPENDENCY);
        assert(nx_driver_attach(&m,3,100)==NX_DRIVER_INVALID);
        assert(nx_driver_attach(&m,2,100)==NX_DRIVER_OK);
        assert(nx_driver_attach(&m,2,100)==NX_DRIVER_INVALID);
        if (scenario==0) {
            assert(nx_driver_attach(&m,4,100)==NX_DRIVER_OK && m.ready==7 && t.calls==21);
        } else if (scenario==1) {
            t.time=100;
            assert(nx_driver_attach(&m,4,100)==NX_DRIVER_TIMEOUT && m.ready==3 && !t.nstops);
            t.time=0;
        } else {
            t.fail=2;
            if (scenario==3) t.fail_stop=2;
            assert(nx_driver_attach(&m,4,100)==(scenario==3 ? NX_DRIVER_DIRTY : NX_DRIVER_FAILED));
            assert(t.nstops==1 && t.stops[0]==2 && m.ready==3 && m.selected==3);
            assert(m.active==(scenario==3 ? 7u : 3u));
            if (scenario==3) assert(m.dirty==4 && nx_driver_attach(&m,4,100)==NX_DRIVER_INVALID);
            t.fail_stop=99;
        }
        assert(nx_driver_stop(&m,100)==NX_DRIVER_OK && !m.active && !m.ready && !m.dirty);
        assert(t.stops[t.nstops-1]==0 && t.stops[t.nstops-2]==1);
    }
    for(module=0;module<3;++module)for(stage=0;stage<NX_DRIVER_STAGES;++stage) {
        struct nx_driver_manager m={0};struct test test={0};
        struct adapter a[3]={{&test,0},{&test,1},{&test,2}};
        struct nx_driver_ops ops[3]={{start,stop,&a[0]},{start,stop,&a[1]},{start,stop,&a[2]}};
        struct nx_driver_environment env={now,report,&test};
        test.fail=module;test.fail_stage=stage;test.fail_stop=99;
        assert(nx_driver_manager_init(&m,definitions,ops,3,env)==NX_DRIVER_OK);
        assert(nx_driver_start(&m,4,100)==NX_DRIVER_FAILED);
        assert(m.ready==0 && m.active==0 && test.nstops==module+1);
        for(unsigned i=0;i<test.nstops;++i)assert(test.stops[i]==module-i);
        assert(nx_driver_start(&m,4,100)==NX_DRIVER_INVALID);
        assert(nx_driver_manager_init(&m,definitions,ops,3,env)==NX_DRIVER_INVALID);
    }
    struct test test={0};struct nx_driver_manager m={0};
    struct adapter a[3]={{&test,0},{&test,1},{&test,2}};
    struct nx_driver_ops ops[3]={{start,stop,&a[0]},{start,stop,&a[1]},{start,stop,&a[2]}};
    struct nx_driver_environment env={now,report,&test};
    test.fail=99;test.fail_stop=99;
    assert(nx_driver_manager_init(&m,definitions,ops,3,env)==NX_DRIVER_OK);
    assert(nx_driver_start(&m,4,100)==NX_DRIVER_OK && m.ready==7);
    assert(test.calls==3*NX_DRIVER_STAGES);
    test.fail_stop=2;
    assert(nx_driver_stop(&m,100)==NX_DRIVER_DIRTY && m.active==7 && m.ready==7 && m.dirty==4);
    test.fail_stop=99;
    assert(nx_driver_stop(&m,100)==NX_DRIVER_OK && !m.active && !m.ready);
    struct nx_driver_manager missing={0};ops[2].advance=0;test.calls=0;
    assert(nx_driver_manager_init(&missing,definitions,ops,3,env)==NX_DRIVER_OK);
    assert(nx_driver_start(&missing,4,100)==NX_DRIVER_UNBOUND && test.calls==0);
    struct nx_driver_manager errno_case={0};ops[0].advance=errno_start;ops[2].advance=start;
    assert(nx_driver_manager_init(&errno_case,definitions,ops,3,env)==NX_DRIVER_OK);
    assert(nx_driver_start(&errno_case,4,100)==NX_DRIVER_FAILED && !errno_case.ready);
    ops[0].advance=start;
    struct nx_driver_manager expired={0};ops[2].advance=start;test.time=100;
    assert(nx_driver_manager_init(&expired,definitions,ops,3,env)==NX_DRIVER_OK);
    assert(nx_driver_start(&expired,4,100)==NX_DRIVER_TIMEOUT && expired.active==0);
    struct nx_driver_manager selective={0};test.time=0;test.calls=0;
    definitions[0].stages=(1u<<NX_DRIVER_PROBE)|(1u<<NX_DRIVER_READY);
    assert(nx_driver_manager_init(&selective,definitions,ops,3,env)==NX_DRIVER_OK);
    assert(nx_driver_start(&selective,1,100)==NX_DRIVER_OK && test.calls==2 && test.skipped==5);
    assert(nx_driver_stop(&selective,100)==NX_DRIVER_OK);
    struct nx_driver_manager late={0};test.time=0;ops[0].quiesce=late_stop;
    assert(nx_driver_manager_init(&late,definitions,ops,3,env)==NX_DRIVER_OK);
    assert(nx_driver_start(&late,1,100)==NX_DRIVER_OK);
    assert(nx_driver_stop(&late,100)==NX_DRIVER_DIRTY && late.active==1 && late.dirty==1);
    struct nx_driver_manager cycle={0};definitions[0].dependencies=4;
    assert(nx_driver_manager_init(&cycle,definitions,ops,3,env)==NX_DRIVER_INVALID);
    puts("driver lifecycle: 21 stage failures, reverse quiesce, retained dirty dependencies and unbound preflight passed");
    return 0;
}
