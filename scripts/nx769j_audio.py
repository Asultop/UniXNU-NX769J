#!/usr/bin/env python3
"""Validate NX769J audio wiring in saved Android DTBs. Never open a device."""
import argparse
import hashlib
from pathlib import Path

if __package__:
    from .nx769j_connectivity import Handoff, IPCC, cells
    from .nx769j_stock_fdt import require, tree
    from .nx769j_wifi import GCC
else:
    from nx769j_connectivity import Handoff, IPCC, cells
    from nx769j_stock_fdt import require, tree
    from nx769j_wifi import GCC

ADSP = '/soc/remoteproc-adsp@03000000'
EDGE = ADSP + '/glink-edge'
GPR = EDGE + '/qcom,gpr'
SPF = '/soc/spf_core_platform'
CARD = SPF + '/sound'
LPASS = SPF + '/lpass-cdc'
VOTE = '/soc/vote_lpass_audio_hw'
AMP_BUS = '/soc/qcom,qupv3_i2c_geni_se@9c0000/i2c@98c000'
CODEC_BUS = '/soc/qcom,qupv3_1_geni_se@ac0000/i2c@a8c000'
WCD = CODEC_BUS + '/wcd939x_i2c@e'
CODEC = LPASS + '/wcd939x-codec'
RX = LPASS + '/rx-macro@6AC0000/rx_swr_master/wcd939x-rx-slave'
TX = LPASS + '/va-macro@6D44000/va_swr_master/wcd939x-tx-slave'


def check_gpr(hd):
    hd.expect(ADSP, 'compatible', b'qcom,pineapple-adsp-pas\0')
    hd.expect(IPCC, 'compatible', b'qcom,ipcc\0')
    hd.expect(IPCC, 'reg', cells(0x406000, 0x1000))
    hd.expect(IPCC, '#mbox-cells', cells(2))
    hd.expect(IPCC, '#interrupt-cells', cells(3))
    hd.expect(EDGE, 'transport', b'smem\0')
    hd.expect(EDGE, 'qcom,glink-label', b'lpass\0')
    hd.expect(EDGE, 'qcom,remote-pid', cells(2))
    hd.expect(EDGE, 'mboxes', hd.ref(IPCC) + cells(3, 0))
    hd.expect(EDGE, 'interrupt-parent', hd.ref(IPCC))
    hd.expect(EDGE, 'interrupts', cells(3, 0, 1))
    hd.expect(GPR, 'qcom,glink-channels', b'adsp_apps\0')
    hd.expect(GPR, 'qcom,intents', cells(512, 20))
    # Child IDs select local services. They are not the remote APM port.
    for node, name, service in ((GPR, 'gpr', 2), (GPR + '/spf_core', 'spf_core', 3),
                                (GPR + '/audio-pkt', 'audio-pkt', 0x17), (GPR + '/q6prm', 'audio_prm', 7)):
        hd.expect(node, 'compatible', b'qcom,' + name.encode() + b'\0')
        hd.expect(node, 'reg', cells(service))
    hd.expect(GPR + '/audio-pkt', 'qcom,audiopkt-ch-name', b'apr_audio_svc\0')


def check_buses(hd):
    hd.expect(GCC, 'compatible', b'qcom,pineapple-gcc\0syscon\0')
    hd.expect(GCC, '#clock-cells', cells(1))
    gcc = hd.ref(GCC)
    for bus, base, spi in ((AMP_BUS, 0x98c000, 467), (CODEC_BUS, 0xa8c000, 356)):
        hd.expect(bus.rpartition('/')[0], 'compatible', b'qcom,geni-se-qup\0')
        hd.expect(bus, 'compatible', b'qcom,i2c-geni\0')
        hd.expect(bus, 'reg', cells(base, 0x4000))
        hd.expect(bus, '#address-cells', cells(1))
        hd.expect(bus, '#size-cells', cells(0))
        hd.spi(bus, spi)
    hd.expect(CODEC_BUS, 'clock-names', b'se-clk\0')
    hd.expect(CODEC_BUS, 'clocks', gcc + cells(0x6a))
    hd.expect(WCD, 'compatible', b'qcom,wcd939x-i2c\0')
    hd.expect(WCD, 'reg', cells(0xe))
    hd.expect(AMP_BUS, 'clock-names', b'se-clk\0core-clk\0')
    hd.expect(AMP_BUS, 'clocks', gcc + cells(0x51) + gcc + cells(0x4a))
    hd.expect(AMP_BUS, 'qcom,clk-freq-out', cells(400000))
    for channel, address in enumerate((0x35, 0x34)):
        amp = AMP_BUS + f'/aw882xx_smartpa@{address:x}'
        hd.expect(amp, 'compatible', b'awinic,aw882xx_smartpa\0')
        hd.expect(amp, 'reg', cells(address))
        hd.expect(amp, 'sound-channel', cells(channel))
        for direction, port, topology in [('rx', 0x1006, 0x1000ff01), ('tx', 0x1007, 0x1000ff00)]:
            hd.expect(amp, f'aw-{direction}-port-id', cells(port))
            hd.expect(amp, f'aw-{direction}-topo-id', cells(topology))


def check_card(hd):
    hd.expect(SPF, 'compatible', b'qcom,spf-core-platform\0')
    hd.expect(CARD, 'compatible', b'qcom,pineapple-asoc-snd\0')
    hd.expect(CARD, 'qcom,model', b'pineapple-mtp-snd-card\0')
    hd.expect(CARD, 'qcom,wsa-max-devs', cells(0))
    hd.expect(CARD, 'qcom,mi2s-audio-intf', cells(1))
    hd.expect(CARD, 'qcom,tdm-audio-intf', cells(0))
    hd.expect(VOTE, 'compatible', b'qcom,audio-ref-clk\0')
    hd.expect(VOTE, '#clock-cells', cells(1))
    hd.expect(CARD, 'clock-names', b'lpass_audio_hw_vote\0')
    hd.expect(CARD, 'clocks', hd.ref(VOTE) + cells(0))
    hd.expect(CARD, 'wcd939x-i2c-handle', hd.ref(WCD))
    hd.expect(LPASS, 'compatible', b'qcom,lpass-cdc\0')
    hd.expect(CODEC, 'compatible', b'qcom,wcd939x-codec\0')
    card = hd.enabled(CARD)
    names = card.get('asoc-codec-names', b'').split(b'\0')
    codecs = card.get('asoc-codec', b'')
    require(names[-1] == b'' and len(codecs) == 4 * (len(names) - 1), 'Bad codec list')
    for name, node in ((b'lpass-cdc', LPASS), (b'wcd939x_codec', CODEC)):
        require(names.count(name) == 1, 'Missing or ambiguous codec name')
        at = names.index(name) * 4
        require(codecs[at:at + 4] == hd.ref(node), 'Wrong card codec ' + node)
    for slave, direction, device in ((RX, 'rx', 0x01170224), (TX, 'tx', 0x01170223)):
        master = slave.rpartition('/')[0]
        hd.enabled(master.rpartition('/')[0])
        hd.expect(master, 'compatible', b'qcom,swr-mstr\0')
        hd.expect(master, '#address-cells', cells(2))
        hd.expect(master, '#size-cells', cells(0))
        hd.expect(slave, 'compatible', b'qcom,wcd939x-slave\0')
        hd.expect(slave, 'reg', cells(0xe, device))
        hd.expect(CODEC, f'qcom,{direction}-slave', hd.ref(slave))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dtb', type=Path, nargs='+')
    failed = False
    for path in parser.parse_args().dtb:
        try:
            blob = path.read_bytes()
            print(path, hashlib.sha256(blob).hexdigest())
            hd = Handoff(tree(blob))
        except (OSError, ValueError) as error:
            print(f'FAIL {path}: {error}')
            failed = True
            continue
        for label, check in (('GPR', check_gpr), ('GENI/AW882XX', check_buses), ('WCD939X', check_card)):
            try:
                check(hd)
            except ValueError as error:
                print(f'FAIL {label}: {error}')
                failed = True
            else:
                print(f'PASS {label} stock bindings only')
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
