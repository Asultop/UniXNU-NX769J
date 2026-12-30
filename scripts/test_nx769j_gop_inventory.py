"""Synthetic strict-rejection tests. No capture or image is written."""
import struct
import unittest
import zlib

import nx769j_gop_inventory as audit


def row(seq, bad=False):
    pixels = bytes(i % 251 for i in range(2232))
    header = struct.pack("<IIQIIII",seq,seq,1000*seq,0,2480,1116,2480)
    crc = zlib.crc32(header+pixels)
    data = pixels.hex()
    if bad:
        data = data[:2038] + data[2550:]
    return f"NX769J FB V3 {seq} {seq} {1000*seq} 0 2480 {crc:08x} {data}\n".encode()


class Inventory(unittest.TestCase):
    def test_packet_sized_gap_is_not_repaired(self):
        raw=audit.BOOT_LEASE+row(1)+row(2,True)+row(3)
        result=audit.inventory(raw)
        self.assertFalse(result["ok"])
        self.assertEqual(result["strictly_valid_frames"],[1,3])
        self.assertEqual(result["rejected_frames"],[2])
        bad,=result["errors"]
        self.assertEqual(bad["kind"],"crc")
        self.assertEqual([e["missing_hex_bytes"] for e in bad["matching_peer_rows"]],[512,512])
        with self.assertRaisesRegex(ValueError, "Bad CRC"):
            list(audit.gop.captures(raw))

    def test_framed_control_and_default_checkpoints(self):
        r=row(1)
        clean=audit.BOOT_LEASE+b"\r\nNX769J EARLY default ROP key ready\r\n\r\nNX769J EARLY default JOP key ready\r\n"
        raw=clean+r[:130]+b"\r\nNX769J WD ACK deadbeef\r\n"+r[130:]
        results=[audit.inventory(raw,n) for n in (1,41,512,65533)]
        self.assertTrue(results[0]["ok"])
        self.assertTrue(all(x==results[0] for x in results))

    def test_odd_hex_does_not_block_independent_mini(self):
        mini=b''
        for y in range(320):
            v=bytes(288)
            crc=zlib.crc32(struct.pack("<IIQIIII",1,1,1000,y,1,144,320)+v)
            mini+=f"NX769J MINI V1 1 1 1000 {y} {crc:08x} {v.hex()}\n".encode()
        raw=audit.BOOT_LEASE+row(1)[:-2]+b"\n"+mini+row(2)
        result=audit.inventory(raw,2039)
        self.assertFalse(result["ok"])
        self.assertEqual(result["mini_count"],1)
        self.assertEqual(result["errors"][0]["kind"],"odd_hex")
        self.assertEqual(result["strictly_valid_frames"],[2])

    def test_markers_conflicts_and_lease_boundary(self):
        markers=b"\r\nNX769J EARLY dro\r\nNX769J EARLY dropped=0x00000000000000ab\r\n"
        report=audit.inventory(audit.BOOT_LEASE+markers+row(1))
        self.assertFalse(report["ok"])
        self.assertEqual(report["gaps"]["complete"],1)
        self.assertEqual(report["gaps"]["declared_loss_bytes"],171)
        self.assertEqual(report["gaps"]["possible_fragments"][0]["prefix_bytes"],18)
        conflict=audit.inventory(audit.BOOT_LEASE+row(1)+row(1,True))
        self.assertEqual(conflict["rejected_frames"],[1])
        with self.assertRaisesRegex(ValueError, "one lease"):
            audit.inventory(audit.BOOT_LEASE+row(1)+audit.BOOT_LEASE)


if __name__=="__main__":
    unittest.main()
