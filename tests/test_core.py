from dataclasses import asdict
from pathlib import Path
import struct
import tempfile
import unittest

from pyasn1.codec.ber import encoder
from pysnmp.proto.api import v2c
from pysnmp.proto import rfc1902 as smi

from fieldwork.diagnostics import Monitor,inspect_datagram,write_pcap
from fieldwork.domain import Binding,Device,oid_parts,typed
from fieldwork.mibs import Catalog,compile_catalog
from fieldwork.storage import StateStore, export_profiles,import_profiles
from fieldwork.window import EngineBook
from fieldwork.widgets import serialize_table

PARENT="""FWS-ROOT DEFINITIONS ::= BEGIN
IMPORTS enterprises FROM SNMPv2-SMI;
testRoot OBJECT IDENTIFIER ::= { enterprises 9999 }
END"""
CHILD="""FWS-CHILD DEFINITIONS ::= BEGIN
IMPORTS testRoot FROM FWS-ROOT
    OBJECT-TYPE, Integer32 FROM SNMPv2-SMI;
testThing OBJECT-TYPE
  SYNTAX INTEGER { idle(1), active(2) }
  MAX-ACCESS read-only STATUS current DESCRIPTION "Rack sensor status"
  ::= { testRoot 7 }
testFlags OBJECT-TYPE
  SYNTAX BITS { enabled(0), busy(9) }
  MAX-ACCESS read-only STATUS current DESCRIPTION "Operational flags"
  ::= { testRoot 8 }
END"""
COMPOSITE="""FWS-TABLE DEFINITIONS ::= BEGIN
IMPORTS enterprises, Integer32, OBJECT-TYPE FROM SNMPv2-SMI;
root OBJECT IDENTIFIER ::= { enterprises 49791 }
testTable OBJECT-TYPE SYNTAX SEQUENCE OF TestEntry MAX-ACCESS not-accessible STATUS current
  DESCRIPTION "Composite table." ::= { root 1 }
testEntry OBJECT-TYPE SYNTAX TestEntry MAX-ACCESS not-accessible STATUS current DESCRIPTION "Row."
  INDEX { slot, IMPLIED portName } ::= { testTable 1 }
TestEntry ::= SEQUENCE { slot Integer32, portName OCTET STRING, reading Integer32 }
slot OBJECT-TYPE SYNTAX Integer32 MAX-ACCESS not-accessible STATUS current DESCRIPTION "Slot." ::= { testEntry 1 }
portName OBJECT-TYPE SYNTAX OCTET STRING MAX-ACCESS not-accessible STATUS current DESCRIPTION "Port." ::= { testEntry 2 }
reading OBJECT-TYPE SYNTAX Integer32 MAX-ACCESS read-only STATUS current DESCRIPTION "Value." ::= { testEntry 3 }
END"""

class CoreTests(unittest.TestCase):
    def test_offline_dependencies_errors_and_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            parent=root/"arbitrary.my"
            child=root/"child.txt"
            parent.write_text(PARENT)
            child.write_text(CHILD)
            catalog,copied=compile_catalog([child],cache_dir=root/"cached")
            self.assertFalse(catalog.doc["problems"])
            self.assertEqual(catalog.resolve("FWS-CHILD::testThing.0"),oid_parts("1.3.6.1.4.1.9999.7.0"))
            self.assertEqual(catalog.present(Binding.from_wire(catalog.resolve("testThing.0"),smi.Integer32(2))),"active (2)")
            bit=Binding.from_wire(catalog.resolve("testFlags.0"),typed("BITS","0,9"))
            self.assertIn("busy",catalog.present(bit))
            self.assertEqual(len(copied),2)
            parent.unlink()
            catalog,_=compile_catalog([child])
            self.assertTrue(any(i["kind"]=="missing" and i["dependency"]=="FWS-ROOT" for i in catalog.doc["issues"]["FWS-CHILD"]))
            self.assertNotIn("FWS-CHILD",catalog.modules)
            bad=root/"broken.mib"
            bad.write_text("BAD-MIB DEFINITIONS ::= BEGIN\na OBJECT IDENTIFIER ::= { iso @@@ }\nEND")
            catalog,_=compile_catalog([bad])
            self.assertTrue(any("broken.mib" in s and "line" in s for s in catalog.doc["problems"]))

    def test_standard_smi1_smi2_table_and_numeric_only(self):
        c=Catalog.standard()
        self.assertIn("RFC1213-MIB",c.modules)
        self.assertEqual(c.lookup(c.resolve("ifDescr.7")).module,"IF-MIB")
        _,row,cols=c.table(c.resolve("ifDescr.7"))
        self.assertEqual(c.index_label(row,(7,)),"ifIndex=7")
        self.assertTrue(any(n.name=="ifSpeed" for n in cols))
        _,xrow,_=c.table(c.resolve("ifXTable"))
        self.assertEqual(c.index_label(xrow,(7,)),"ifIndex=7")
        no=Catalog.standard(standards=False)
        self.assertFalse(no.nodes)
        self.assertEqual(no.resolve(".1.3.6.1"),(1,3,6,1))
        self.assertEqual(no.label((1,3,6,1)),"")

    def test_composite_indices(self):
        with tempfile.TemporaryDirectory() as folder:
            file=Path(folder)/"composite.mib"
            file.write_text(COMPOSITE)
            c,_=compile_catalog([file])
            self.assertEqual(c.doc["problems"],[])
            _,row,_=c.table(c.resolve("testTable"))
            self.assertEqual(c.index_label(row,(5,101,116,104)),"slot=5, portName=eth")

    def test_types_and_bounds(self):
        for type_,text in (("Counter32",str(2**32-1)),("Counter64",str(2**64-1)),("Gauge32","0"),("TimeTicks","6200"),
                           ("INTEGER","-2147483648"),("IpAddress","192.0.2.8"),("OBJECT IDENTIFIER","1.3.6.1.2.1")):
            with self.subTest(type=type_):
                b=Binding.from_wire((1,3),typed(type_,text))
                self.assertEqual(b.type,type_)
                self.assertIn(text,b.value)
        self.assertEqual(Binding.from_wire((1,3),typed("HEX","ff 00")).value,"0xFF 00")
        for typ,text in (("Counter64",str(2**64)),("HEX","zz"),("IpAddress","999.4.4.4"),("BITS","-1")):
            with self.assertRaises(ValueError):
                typed(typ,text)
        with self.assertRaises(ValueError):
            oid_parts("1.50.1")

    def test_dpapi_and_transportable_profiles(self):
        with tempfile.TemporaryDirectory() as folder:
            store=StateStore(folder)
            device=asdict(Device(community="private-test-string",auth_password="unit-test-password"))
            items=[{"name":"edge","favorite":True,"device":device}]
            store.save({"profiles":items})
            self.assertNotIn(b"private-test",store.path.read_bytes())
            self.assertEqual(store.load()["profiles"],items)
            path=Path(folder)/"export.json"
            for include in (True,False):
                export_profiles(path,items,include)
                self.assertNotIn("unit-test-password",path.read_text())
                self.assertNotIn("private-test-string",path.read_text())
                self.assertEqual(import_profiles(path)[0]["device"]["community"],device["community"] if include else "")

    def test_raw_capture_pcap_and_redaction(self):
        pdu=v2c.GetRequestPDU()
        v2c.apiPDU.set_defaults(pdu)
        v2c.apiPDU.set_varbinds(pdu,[(oid_parts("1.3.6.1.2.1.1.1.0"),v2c.Null(""))])
        msg=v2c.Message()
        v2c.apiMessage.set_defaults(msg)
        v2c.apiMessage.set_community(msg,"nonpublic-test")
        v2c.apiMessage.set_pdu(msg,pdu)
        data=encoder.encode(msg)
        for capture in (False,True):
            m=Monitor(lambda _:None,lambda:capture)
            frame=m.frame(data,("127.0.0.1",32000),("127.0.0.1",161),True)
            self.assertEqual("_raw" in frame,capture)
            self.assertNotIn("nonpublic-test",str({k:v for k,v in frame.items() if k!="_raw"}))
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"out.pcap"
            self.assertEqual(write_pcap(path,[frame]),1)
            packet=path.read_bytes()
            self.assertEqual(struct.unpack_from("<I",packet,20)[0],101)
            self.assertEqual(struct.unpack_from("!HH",packet,60),(32000,161))
            self.assertEqual(packet[68:],data)
            self.assertEqual(inspect_datagram(data)["pdu"],"GetRequestPDU")
            frame.update(source=["::1",32001],destination=["::1",162])
            self.assertEqual(write_pcap(path,[frame]),1)
            v6=path.read_bytes()
            self.assertEqual(v6[40]>>4,6)
            self.assertEqual(struct.unpack_from("!HH",v6,80),(32001,162))
            self.assertEqual(v6[88:],data)

    def test_engine_changes_and_duplicates(self):
        book=EngineBook()
        f={"version":"v3","direction":"RX","source":["127.0.0.1",1111],"engine_id":"aa","boots":1,"engine_time":20,"timestamp":"time"}
        book.observe(f)
        book.observe({**f,"boots":2})
        self.assertEqual(book.rows()[0]["Status"],"Engine boots changed")
        book.observe({**f,"source":["127.0.0.2",1111]})
        self.assertTrue(all(r["Status"]=="Duplicate engine ID" for r in book.rows()))
        book.observe({**f,"engine_id":"bb"})
        self.assertEqual(book.rows()[0]["Status"],"Engine ID changed")

    def test_csv_json_and_txt_roundtrip(self):
        import csv,json
        with tempfile.TemporaryDirectory() as folder:
            for ext in ("csv","txt","json"):
                path=Path(folder)/("out."+ext)
                serialize_table(path,["OID","Value"],[["1.3","a,\tb\nc"]])
                if ext=="json":
                    self.assertEqual(json.loads(path.read_text())[0]["Value"],"a,\tb\nc")
                else:
                    with path.open(encoding="utf-8-sig",newline="") as stream:
                        rows=list(csv.reader(stream,delimiter="\t" if ext=="txt" else ","))
                        self.assertEqual(rows[1][1],"a,\tb\nc")

