"""Counter continuity, typed snapshots and polling against an independent agent."""
import asyncio
from pathlib import Path
import tempfile
import unittest

from fieldwork.domain import Binding, Device, oid_parts
from fieldwork.network import Client
from fieldwork.observations import (
    OidSampler, Sample, Snapshot, counter_rate, diff_snapshots, load_snapshot, save_snapshot,
)
from tests.peer import Peer, compile_peer

IF_COUNTER = oid_parts("1.3.6.1.2.1.2.2.1.10.1")


def reading(number, at=1.0, kind="Counter64", uptime=100, marker=0, oid=IF_COUNTER):
    return Sample("", at, Binding(oid, kind, str(number), None, number), uptime, marker)


class ObservationTests(unittest.TestCase):
    def test_counter64_precision_and_single_rollover(self):
        end=2**64
        self.assertEqual(counter_rate(reading(end-9),reading(end-3,3)), (3.0,""))
        for bits in (32,64):
            kind=f"Counter{bits}"
            a=reading(2**bits-2,kind=kind)
            b=reading(4,3,kind,102)
            self.assertEqual(counter_rate(a,b),(3.0,"poll.wrap"))

    def test_no_rate_across_failures_resets_or_missing_continuity(self):
        a=reading(20)
        for b in (reading(30,2,uptime=20),reading(32,2,marker=3),reading(22,2,uptime=None)):
            self.assertEqual(counter_rate(a,b),(None,"poll.discontinuity"))
        self.assertEqual(counter_rate(reading(21,marker=None),reading(3,2,marker=None)),(None,"poll.decreased"))
        self.assertEqual(counter_rate(a,reading(30,2,"Gauge32")),(None,""))
        self.assertEqual(counter_rate(Sample("",1,None),reading(30,2)),(None,"poll.baseline"))
        self.assertEqual(counter_rate(a,reading(30,0)),(None,"poll.baseline"))
        self.assertEqual(counter_rate(a,reading(30,2,oid=(1,3))),(None,"poll.baseline"))

    def test_typed_snapshot_diff_orders_numerically_and_distinguishes_raw_bytes(self):
        def b(i,kind,value,raw=None,number=None):
            return Binding((1,3,i),kind,value,raw,number)
        def capture(values):
            return Snapshot.capture(Device(),"WALK",[(1,3)],values)
        left=capture([b(10,"OCTET STRING","v",b"v"),b(2,"OCTET STRING","",b"\x00"),
                      b(3,"INTEGER","5",number=5),b(20,"OCTET STRING","",b"")])
        right=capture([b(10,"OCTET STRING","v",b"v"),b(2,"OCTET STRING","",b"\xff"),
                       b(3,"Gauge32","5",number=5),b(11,"Counter64",str(2**64-1),number=2**64-1)])
        rows,counts=diff_snapshots(left,right)
        self.assertEqual([r["OID"] for r in rows],["1.3.2","1.3.3","1.3.10","1.3.11","1.3.20"])
        self.assertEqual([r["_kind"] for r in rows],["changed","changed","equal","added","removed"])
        self.assertEqual(counts,{"changed":2,"equal":1,"added":1,"removed":1})
        self.assertEqual(rows[3]["_sort"]["Right value"],2**64-1)

    def test_save_and_load_protected_snapshots(self):
        value="String returned by confidential equipment"
        d=Device(host="::1",community="never-in-the-file")
        snap=Snapshot.capture(d,"BULK WALK",[IF_COUNTER[:6]],
            [Binding(IF_COUNTER,"OCTET STRING",value,value.encode(),None),
             Binding((1,3,3),"Counter64",str(2**64-1),None,2**64-1)])
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"тест.fwsnap"
            save_snapshot(path,snap)
            raw=path.read_bytes()
            self.assertNotIn(value.encode(),raw)
            self.assertNotIn(d.community.encode(),raw)
            restored=load_snapshot(path)
            self.assertEqual(restored.device,"[::1]:161")
            self.assertEqual(restored.caption(),snap.caption())
            self.assertEqual(restored.values,snap.values)
            path.write_bytes(b"not a snapshot")
            with self.assertRaises(ValueError):
                load_snapshot(path)
            path.write_bytes(raw[:20])
            with self.assertRaises((ValueError,OSError)):
                load_snapshot(path)

    def test_diff_twenty_thousand_typed_observations(self):
        data=[Binding((1,3,i),"Counter64",str(i),None,i) for i in range(20000)]
        d=Device()
        a=Snapshot.capture(d,"WALK",[(1,3)],data)
        b=Snapshot.capture(d,"BULK WALK",[(1,3)],data[1:])
        rows,counts=diff_snapshots(a,b)
        self.assertEqual((len(rows),counts["equal"],counts["removed"]),(20000,19999,1))

    def test_snmp4j_poll_v1_fallback_and_v2_continuity(self):
        compile_peer()
        peer=Peer()
        async def sample_peer():
            v1=Client(Device(port=peer.port,version="v1"))
            v2=Client(Device(port=peer.port))
            try:
                first=await OidSampler(v1,IF_COUNTER).read()
                self.assertEqual(first.binding.number,813642)
                self.assertIsNone(first.discontinuity)
                poll=OidSampler(v2,IF_COUNTER)
                peer.sample(2**32-3,1800,100)
                a=await poll.read()
                peer.sample(9,1900,100)
                b=await poll.read()
                peer.sample(1,2000,1999)
                c=await poll.read()
                rate,reason=counter_rate(a,b)
                self.assertAlmostEqual(rate*(b.at-a.at),12)
                self.assertEqual(reason,"poll.wrap")
                self.assertEqual(counter_rate(b,c),(None,"poll.discontinuity"))
            finally:
                v1.close()
                v2.close()
        try:
            asyncio.run(sample_peer())
        finally:
            peer.close()

