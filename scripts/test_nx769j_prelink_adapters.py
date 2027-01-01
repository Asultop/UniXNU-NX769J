#!/usr/bin/env python3
"""Exercise the patched XNU adapters on a host with an observable queue sink."""
import argparse
from pathlib import Path
import subprocess
import tempfile

HEADER = r"""
#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
#include <string.h>
#include <setjmp.h>
static jmp_buf bad;
#define VERIFY(v) do { if (!(v)) longjmp(bad, 1); } while (0)
#define IFRF_EMBRYONIC 1
typedef struct interface { void *if_inp; unsigned if_refflags, flags; } *ifnet_t;
static void if_set_xflags(ifnet_t p, unsigned flags) { p->flags |= flags; }
typedef struct handle { struct { uint16_t ols_id; } ol_subsystem; } *os_log_t;
typedef unsigned os_log_type_t, firehose_tracepoint_namespace_t, firehose_tracepoint_flags_t;
typedef struct { unsigned ftid_value; } firehose_tracepoint_id_u;
typedef struct { size_t len; } log_payload_s;
enum { OS_LOG_BUFFER_MAX_SIZE=1024, firehose_tracepoint_namespace_log,
       firehose_tracepoint_namespace_metric, firehose_stream_metric,
       _firehose_tracepoint_flags_pc_style_uuid_relative=1,
       _firehose_tracepoint_flags_metric_has_context_data=2,
       _firehose_tracepoint_flags_log_has_subsystem=4,
       _firehose_tracepoint_flags_metric_has_subsystem=8 };
static bool disabled, reject;
static int oslog_p_coprocessor_total_msgcount, oslog_p_coprocessor_dropped_msgcount;
#define counter_inc(p) (++*(p))
#define os_log_turned_off() (disabled)
#define os_log_safe() (!disabled)
#define os_log_subsystem_id_valid(sid) ((sid) != 0)
#define FIREHOSE_TRACE_ID_MAKE(ns,t,f,o) ((ns) | (t) | (f) | (o))
#define log_payload_init(p,s,id,t,n,m) do { assert((n)==(m)); (void)(id); (p)->len=(n); } while(0)
static uint8_t buffer[1041];
static size_t used;
static bool log_queue_log(log_payload_s *p, uint8_t *bytes, bool stream) {
    if (reject) return false;
    assert(stream && p->len <= sizeof(buffer));
    used = p->len;
    memcpy(buffer,bytes,used);
    return true;
}
"""
MAIN = r"""
static void invalid(ifnet_t p) {
    if (!setjmp(bad)) { nx769j_ifnet_set_xflag29(p); assert(false); }
}
int main(void) {
    struct interface net = {0,1,0x10000000};
    nx769j_ifnet_set_xflag29(&net);
    assert(net.flags==0x30000000);
    invalid(NULL);
    net.if_inp=&net; invalid(&net);
    net.if_inp=NULL; net.if_refflags=0; invalid(&net);
    struct handle h={{7}};
    char uuid[16]={1}, data[1024]={5};
    assert(os_log_coprocessor(data,1004,1,uuid,2,3,true) && used==1024 && buffer[20]==5);
    assert(nx769j_os_log_coprocessor_with_log(&h,data,1002,1,uuid,2,3,true));
    assert(used==1024 && buffer[20]==7 && buffer[22]==5);
    assert(!nx769j_os_log_coprocessor_with_log(&h,data,1003,1,uuid,2,3,true));
    assert(!os_log_coprocessor(NULL,1,1,uuid,2,3,true));
    assert(!os_log_coprocessor(data,UINT64_MAX,1,uuid,2,3,true));
    assert(!os_log_coprocessor(data,0,1,NULL,2,3,true));
    struct nx_metric_header hd={0};
    struct nx_metric_span name={data,976,{0}};
    struct nx_metric_list list={0};
#define SEND() nx769j_log_rtb_metric(&h,&hd,data+1,&name,&list,(uint8_t*)uuid,2,3,true)
    assert(SEND()==0 && used==1041 && buffer[1040]==0);
    name.length=977; assert(SEND()==1);
    name.length=1;
    for (int i=0;i<3;i++) { hd.shape=i; assert(SEND()==0 && used==66+40*i); }
    hd.shape=3; assert(SEND()==1);
    hd.shape=0; hd.bins=1; assert(SEND()==1);
    hd.kind=2; assert(SEND()==0);
    hd.bins=255; assert(SEND()==1);
    hd.bins=0; list.count=1; assert(SEND()==1);
    const struct nx_metric_span *p=&name;
    list.spans=&p; assert(SEND()==0 && used==67);
    reject=true; assert(SEND()==1);
    reject=false; disabled=true; assert(SEND()==1);
    return 0;
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', type=Path, required=True)
    args = parser.parse_args()
    xnu = args.tree / '.cache/xnu-work'
    log = (xnu / 'libkern/os/log.c').read_text()
    net = (xnu / 'bsd/net/kpi_interface.c').read_text()
    interface = net[net.index('void nx769j_ifnet_set_xflag29'):net.index('errno_t\nifnet_get_rx_steering_rules(')]
    sender = log[log.index('static bool\nnx769j_log_coprocessor_sid'):log.index('static inline firehose_tracepoint_t\nfirehose_trace_start(')]
    metric = log[log.index('struct nx_metric_header {'):]
    with tempfile.TemporaryDirectory() as work:
        source = Path(work) / 'adapters.c'
        binary = source.with_suffix('')
        source.write_text('\n'.join([HEADER, interface, sender, metric, MAIN]))
        subprocess.run(['cc', '-std=c11', '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                        '-O1', '-no-pie', source, '-o', binary], check=True)
        subprocess.run([binary], check=True)
    print('PASS IOSkywalk guards and RTBuddy log and metric boundaries (host ASan/UBSan)')


if __name__ == '__main__':
    main()
