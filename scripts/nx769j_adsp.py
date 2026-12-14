#!/usr/bin/env python3
"""Check NX769J modem FAT split images and the Android handoff. Read only."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import struct

import fdt

REGIONS = {
    'cmd-db': ('aop_cmd_db_region@81c60000', 0x81c60000, 0x20000),
    'smem': ('smem_region@81d00000', 0x81d00000, 0x200000),
    'adsp_dtb': ('q6_adsp_dtb_region@9de80000', 0x9de80000, 0x80000),
    'adsp': ('adspslpi_region@9df00000', 0x9df00000, 0x4080000),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_handoff(blob):
    require(len(blob) >= 40 and struct.unpack_from('>I', blob)[0] == fdt.DTB_MAGIC,
            'Expected an Android ABL device tree')
    nodes = dict(fdt.walk(blob))
    handles = {}
    for region, (name, address, length) in REGIONS.items():
        props = nodes.get('/reserved-memory/' + name, {})
        require(props.get('reg') == struct.pack('>QQ', address, length) and props.get('no-map') == b'',
                f'Unexpected NX769J {region} reservation')
        handles[region] = props.get('phandle', b'')
    remote = '/soc/remoteproc-adsp@03000000'
    dsp = nodes.get(remote, {})
    require(dsp.get('compatible') == b'qcom,pineapple-adsp-pas\0' and
            dsp.get('status', b'ok') in (b'ok\0', b'okay\0', b'ok') and
            all(len(handles[k]) == 4 for k in ('adsp', 'adsp_dtb')) and
            dsp.get('memory-region') == handles['adsp'] + handles['adsp_dtb'],
            'Unexpected ADSP firmware and DTB order')
    ipcc = nodes.get('/soc/qcom,ipcc@406000', {})
    handle = ipcc.get('phandle', b'')
    require(len(handle) == 4 and ipcc.get('reg') == struct.pack('>II', 0x406000, 0x1000), 'Bad IPCC')
    check_power(nodes, dsp, handle)
    smp = nodes.get('/soc/qcom,smp2p-adsp', {})
    edge = nodes.get(remote + '/glink-edge', {})
    for route, signal in ((smp, 2), (edge, 0)):
        require(route.get('qcom,remote-pid') == struct.pack('>I', 2) and
                route.get('mboxes') == handle + struct.pack('>II', 3, signal), 'Bad ADSP mailbox')
    require(smp.get('qcom,local-pid') == bytes(4) and smp.get('qcom,smem') == struct.pack('>II', 443, 429),
            'Unexpected SMP2P endpoint')
    pmic = nodes.get('/soc/qcom,pmic_glink', {})
    channel = b'PMIC_RTR_ADSP_APPS\0'
    require(edge.get('transport') == b'smem\0' and edge.get('qcom,glink-label') == b'lpass\0' and
            nodes.get(remote + '/glink-edge/qcom,pmic_glink_rpmsg', {}).get('qcom,glink-channels') == channel and
            pmic.get('qcom,pmic-glink-channel') == channel and
            pmic.get('qcom,protection-domain') == b'tms/servreg\0msm/adsp/charger_pd\0' and
            nodes.get('/soc/qcom,pmic_glink/qcom,battery_charger', {}).get('compatible') == b'qcom,battery-charger\0',
            'Unexpected PMIC GLINK endpoint')


def check_bandwidth(nodes, dsp):
    """Resolve the Pineapple LPASS and crypto paths to the Apps BCM voter."""
    voter = nodes.get('/soc/rsc@17a00000/drv@2/bcm_voter', {})
    hlos = voter.get('phandle', b'')
    require(voter.get('compatible') == b'qcom,bcm-voter\0' and len(hlos) == 4 and
            hlos not in (bytes(4), b'\xff' * 4) and
            not {'qcom,no-amc', 'qcom,crm-name', 'qcom,tcs-wait'}.intersection(voter),
            'Unexpected Apps BCM voter')
    endpoints = {}
    for name in ('lpass_lpicx_noc', 'lpass_lpiaon_noc', 'lpass_ag_noc', 'aggre2_noc',
                 'system_noc', 'gem_noc', 'mc_virt'):
        providers = [n for n in nodes.values() if n.get('compatible') == f'qcom,pineapple-{name}\0'.encode()]
        require(len(providers) == 1, f'Expected one {name} provider')
        node = providers[0]
        require(node.get('#interconnect-cells') == struct.pack('>I', 1) and
                node.get('qcom,bcm-voter-names', b'').startswith(b'hlos\0') and
                node.get('qcom,bcm-voters', b'')[:4] == hlos, f'Unexpected HLOS voter for {name}')
        if name in ('lpass_lpicx_noc', 'aggre2_noc', 'mc_virt'):
            handle = node.get('phandle', b'')
            require(len(handle) == 4 and handle not in (bytes(4), b'\xff' * 4, hlos) and
                    handle not in endpoints.values(), f'Unexpected {name} phandle')
            endpoints[name] = handle
    ebi = endpoints['mc_virt'] + struct.pack('>I', 0x200)
    require(dsp.get('interconnects') == endpoints['lpass_lpicx_noc'] + struct.pack('>I', 0x2b) + ebi +
            endpoints['aggre2_noc'] + struct.pack('>I', 0x29) + ebi, 'Unexpected ADSP DDR paths')


def check_power(nodes, dsp, ipcc):
    """Follow the actual ABL phandles. Their numbers can vary across DTBs."""
    def linked(node, prop, target, args=b''):
        phandle = target.get('phandle', b'')
        return len(phandle) == 4 and phandle not in (bytes(4), b'\xff' * 4) and node.get(prop) == phandle + args

    lock = nodes.get('/soc/hwlock', {})
    tcsr = nodes.get('/soc/syscon@1f40000', {})
    shared = nodes.get('/reserved-memory/smem_region@81d00000', {})
    master = nodes.get('/soc/qcom,smp2p-adsp/master-kernel', {})
    require(tcsr.get('compatible') == b'syscon\0' and
            tcsr.get('reg') == struct.pack('>II', 0x1f40000, 0x20000) and
            lock.get('compatible') == b'qcom,tcsr-mutex\0' and lock.get('#hwlock-cells') == struct.pack('>I', 1) and
            linked(lock, 'syscon', tcsr, struct.pack('>II', 0, 0x1000)) and
            linked(shared, 'hwlocks', lock, struct.pack('>I', 3)) and
            master.get('qcom,entry-name') == b'master-kernel\0' and
            linked(dsp, 'qcom,smem-states', master, bytes(4)) and dsp.get('qcom,smem-state-names') == b'stop\0',
            'Unexpected SMEM mutex or AP stop entry')
    slave = nodes.get('/soc/qcom,smp2p-adsp/slave-kernel', {})
    routes = dsp.get('interrupts-extended', b'')
    require(dsp.get('reg-names') == b'cx\0mx\0' and
            dsp.get('interconnect-names') == b'rproc_ddr\0crypto_ddr\0' and
            dsp.get('interrupt-names') == b'wdog\0fatal\0handover\0ready\0stop-ack\0' and
            slave.get('qcom,entry-name') == b'slave-kernel\0' and len(routes) == 60 and
            all(routes[12*i:12*i+12] == slave.get('phandle', b'') + struct.pack('>II', bit, 0)
                for i, bit in enumerate((0, 2, 1, 3), 1)), 'Unexpected ADSP proxy order or remote signals')
    aoss = nodes.get('/soc/power-controller@c300000', {})
    require(aoss.get('compatible') == b'qcom,aoss-qmp\0' and
            aoss.get('reg') == struct.pack('>II', 0xc300000, 0x400) and
            aoss.get('mboxes') == ipcc + bytes(8) and linked(dsp, 'qcom,qmp', aoss) and
            dsp.get('qcom,signal-aop') == b'', 'Unexpected ADSP AOSS route')
    path = '/soc/rsc@17a00000'
    rsc = nodes.get(path, {})
    drv = path + '/drv@2'
    require(rsc.get('compatible') == b'qcom,rpmh-rsc\0' and
            rsc.get('reg-names') == b'drv-0\0drv-1\0drv-2\0' and
            rsc.get('reg') == struct.pack('>6I', 0x17a00000, 65536, 0x17a10000, 65536, 0x17a20000, 65536) and
            nodes.get(drv, {}).get('qcom,drv-id') == struct.pack('>I', 2) and
            nodes.get(drv, {}).get('qcom,tcs-offset') == struct.pack('>I', 0xd00), 'Unexpected apps RSC DRV2')
    check_bandwidth(nodes, dsp)
    clock = nodes.get(drv + '/clock-controller', {})
    require(clock.get('compatible') == b'qcom,pineapple-rpmh-clk\0' and dsp.get('clock-names') == b'xo\0' and
            linked(dsp, 'clocks', clock, bytes(4)), 'Unexpected ADSP XO clock')
    for rail, output in [('cx', 's4'), ('mx', 'l2')]:
        arc = drv + '/rpmh-regulator-l' + rail + 'lvl'
        owner = nodes.get(arc, {})
        supply = nodes.get(arc + '/regulator-pm-v6d-' + output + '-level', {})
        require(owner.get('compatible') == b'qcom,rpmh-arc-regulator\0' and
                owner.get('qcom,resource-name') == ('l' + rail + '.lvl\0').encode() and
                linked(dsp, rail + '-supply', supply) and
                dsp.get(rail + '-uV-uA') == struct.pack('>II', 0x180, 0), 'Unexpected ADSP proxy ' + rail)


def check_service(data):
    service = json.loads(data)
    require(service.get('sr_domain') == dict(soc='msm', domain='adsp', subdomain='charger_pd', qmi_instance_id=74)
            and any(s.get('provider') == 'tms' and s.get('service') == 'servreg'
                    for s in service.get('sr_service', [])), 'Unexpected battmgr service registration')


def check_split(stem, read):
    """Check all PT_LOAD extents including BSS and identify this particular split set."""
    _, base, length = REGIONS[stem]
    header = read(stem + '.b00', 8192)
    mdt = read(stem + '.mdt', 65536)
    require(len(header) >= 52 and header[:7] == b'\x7fELF\x01\x01\x01', f'{stem}: expected ELF32 LE')
    offset, = struct.unpack_from('<I', header, 28)
    stride, count = struct.unpack_from('<HH', header, 42)
    require(offset == 52 and stride == 32 and 3 <= count <= 100 and len(header) == offset + count * stride,
            f'{stem}: inconsistent program header table')
    digest = hashlib.sha256(header)
    high, loads, copied, zeroed = base, 0, 0, 0
    for i in range(count):
        kind, _, _, pa, size, memory, flags, _ = struct.unpack_from('<8I', header, offset + stride * i)
        name = f'{stem}.b{i:02d}'
        if i == 0:
            require(kind == 0 and size == len(header) and flags == 0x07000000, f'{name}: bad header segment')
            continue
        if i == count - 1:
            require(kind == 0 and flags == 0x02000000 and 0 < size <= 65536, f'{name}: missing hash segment')
            tail = read(name, size)
            require(len(tail) == size and mdt == header + tail, f'{name}: MDT metadata mismatch')
            digest.update(tail)
            continue
        require(kind == 1 and size <= memory and memory and high <= pa and pa + memory <= base + length and
                (loads or pa == base), f'{name}: invalid or overlapping load range')
        if size:
            data = read(name, size)
            require(len(data) == size, f'{name}: segment size mismatch')
            digest.update(data)
        high = pa + memory
        loads += 1
        copied += size
        zeroed += memory - size
    if stem == 'adsp':
        require(high == base + length, 'ADSP does not match the NX769J reservation')
    return dict(start=hex(base), end=hex(high), segments=loads, file_bytes=copied, zero_fill=zeroed,
                split_sha256=digest.hexdigest(), mdt_sha256=hashlib.sha256(mdt).hexdigest())


def inspect(path):
    from pyfatfs.PyFatFS import PyFatFS
    with path.open('rb') as fp:
        sha = hashlib.file_digest(fp, 'sha256').hexdigest()
    with PyFatFS(str(path), read_only=True) as fs:
        def read(name, maximum):
            path = '/image/' + name
            require(fs.getsize(path) <= maximum, f'{name}: file exceeds limit')
            return fs.readbytes(path)
        check_service(read('battmgr.jsn', 16384))
        return dict(modem_sha256=sha, charger_pd=74, adsp=check_split('adsp', read),
                    adsp_dtb=check_split('adsp_dtb', read))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--abl-fdt', type=Path, required=True)
    cli.add_argument('modem', type=Path, nargs='+')
    args = cli.parse_args()
    check_handoff(args.abl_fdt.read_bytes())
    print(json.dumps([inspect(p) for p in args.modem], indent=2))
