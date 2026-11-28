"""Real SMI parsing, deterministic dependency resolution and safe managed operations."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from fieldwork.domain import Binding, oid_parts
from fieldwork.mib_library import ModuleLibrary, Cancelled
from fieldwork.mibs import Catalog, MIB_DIR
from tests.test_core import PARENT, CHILD, COMPOSITE


class MibLibraryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name).resolve()
        self.cache=self.root/"managed"

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        path=self.root/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(text,encoding="utf-8")
        return path

    def load(self, paths=(), state=None, previous=None, standards=False):
        library=ModuleLibrary(self.cache,state,previous or Catalog.standard().doc)
        library.scan(paths,standards=standards)
        catalog=library.compile(standards)
        return library,catalog

    def test_clean_offline_usm_and_required_standard_symbols(self):
        target=MIB_DIR/"SNMP-USER-BASED-SM-MIB.txt"
        with patch("socket.socket.connect",side_effect=AssertionError("Network forbidden")):
            library,c=self.load([target])
        self.assertFalse(c.doc["problems"])
        self.assertEqual(c.resolve("usmUserTable"),oid_parts("1.3.6.1.6.3.15.1.2.2"))
        self.assertEqual(c.resolve("usmStatsWrongDigests.0"),oid_parts("1.3.6.1.6.3.15.1.1.5.0"))
        node=c.by_name["SNMP-USER-BASED-SM-MIB::usmUserStatus"]
        self.assertEqual(c.syntax(node)[1]["enumeration"]["active"],1)
        self.assertIn("SNMP-FRAMEWORK-MIB",c.modules)
        self.assertIn("SNMPv2-TC",c.modules)
        self.assertEqual(library.state["roots"],["SNMP-USER-BASED-SM-MIB"])

    def test_multiple_modules_extensions_nested_search_and_import_order(self):
        parent=self.write("defs/arbitrary.asn",PARENT)
        child=self.write("child.mib",CHILD)
        wrapper=self.write("top", """FWS-TOP DEFINITIONS ::= BEGIN
IMPORTS testThing FROM FWS-CHILD;
top OBJECT IDENTIFIER ::= { testThing 1 }
END""")
        state={"search":[(self.root/"defs").as_posix()]}
        first,c=self.load([wrapper,child],state)
        second,d=self.load([child,wrapper],state)
        self.assertFalse(c.doc["problems"])
        self.assertEqual(c.resolve("top.0"),d.resolve("top.0"))
        self.assertEqual(c.resolve("top.0"),oid_parts("1.3.6.1.4.1.9999.7.1.0"))
        self.assertLess(c.doc["order"].index("FWS-ROOT"),c.doc["order"].index("FWS-CHILD"))
        self.assertLess(c.doc["order"].index("FWS-CHILD"),c.doc["order"].index("FWS-TOP"))
        self.assertEqual(first.state["roots"],["FWS-CHILD","FWS-TOP"])
        self.assertEqual(first.selected["FWS-ROOT"].original,str(parent))
        multi=self.write("combined.txt",PARENT.rstrip()+" "+CHILD)
        _,e=self.load([multi])
        self.assertFalse(e.doc["problems"])
        self.assertEqual(e.resolve("testThing.0"),c.resolve("testThing.0"))

    def test_imported_types_enumerations_indices_and_macros(self):
        types=self.write("conventions.my","""FWS-TYPES DEFINITIONS ::= BEGIN
IMPORTS TEXTUAL-CONVENTION FROM SNMPv2-TC;
FwState ::= TEXTUAL-CONVENTION STATUS current DESCRIPTION "An original state."
SYNTAX INTEGER { off(1), on(2) }
END""")
        table=self.write("table.ASN1",COMPOSITE.replace(
            "IMPORTS enterprises, Integer32, OBJECT-TYPE FROM SNMPv2-SMI;",
            "IMPORTS enterprises, Integer32, OBJECT-TYPE FROM SNMPv2-SMI FwState FROM FWS-TYPES;").replace(
            'reading OBJECT-TYPE SYNTAX Integer32','reading OBJECT-TYPE SYNTAX FwState'))
        library,c=self.load([table])
        self.assertFalse(c.doc["problems"])
        node=c.by_name["FWS-TABLE::reading"]
        self.assertEqual(c.present(Binding(node.oid+(1,1,65),"INTEGER","2",None,2)),"on (2)")
        _,row,_=c.table(c.resolve("testTable"))
        self.assertEqual(c.index_label(row,(4,69,116,104)),"slot=4, portName=Eth")
        self.assertIn("TEXTUAL-CONVENTION",library.selected["SNMPv2-TC"].exports)
        self.assertIn("OBJECT-TYPE",library.selected["SNMPv2-SMI"].exports)

    def test_smi_application_types_and_ip_address_index(self):
        catalog=Catalog.standard()
        for name in ("Unsigned32","Counter32","Counter64","IpAddress"):
            from fieldwork.mibs import Node
            node=Node("SNMPv2-SMI",{"name":"test","syntax":{"type":name}},(1,3))
            self.assertEqual(catalog.syntax(node)[0],name)
        table=self.write("ip-table.mib",COMPOSITE.replace("enterprises, Integer32,","enterprises, IpAddress, Integer32,").replace("OCTET STRING","IpAddress").replace("IMPLIED ",""))
        lib,c=self.load([table])
        self.assertFalse(c.doc["problems"])
        _,row,_=c.table(c.resolve("testTable"))
        self.assertEqual(c.index_label(row,(4,192,0,2,3)),"slot=4, portName=192.0.2.3")

    def test_missing_module_and_symbol_retry_without_reimport(self):
        child=self.write("child.txt",CHILD)
        library,c=self.load([child])
        issue=c.doc["issues"]["FWS-CHILD"][0]
        self.assertEqual((issue["kind"],issue["dependency"],issue["symbols"]),("missing","FWS-ROOT",["testRoot"]))
        self.assertGreater(issue["line"],1)
        self.assertIn(str(self.root),issue["searched"])
        self.write("wrong-name.custom",PARENT)
        library,c=self.load([],library.state,c.doc)
        self.assertIn("FWS-CHILD",c.modules)
        broken=CHILD.replace("testRoot FROM","absentRoot FROM")
        child.write_text(broken,encoding="utf-8")
        library,c=self.load([child])
        self.assertTrue(any(i["kind"]=="symbol" and i["symbols"]==["absentRoot"] for i in c.doc["issues"]["FWS-CHILD"]))

    def test_cycles_are_distinguished_from_blocked_dependents(self):
        a=self.write("a", """CYCLE-A DEFINITIONS ::= BEGIN IMPORTS rootB FROM CYCLE-B;
rootA OBJECT IDENTIFIER ::= { rootB 1 } END""")
        self.write("b", """CYCLE-B DEFINITIONS ::= BEGIN IMPORTS rootA FROM CYCLE-A;
rootB OBJECT IDENTIFIER ::= { rootA 1 } END""")
        c=self.write("c", """CYCLE-C DEFINITIONS ::= BEGIN IMPORTS rootA FROM CYCLE-A;
rootC OBJECT IDENTIFIER ::= { rootA 2 } END""")
        _,catalog=self.load([a,c])
        self.assertNotIn("CYCLE-C",catalog.modules)
        self.assertEqual(catalog.doc["issues"]["CYCLE-A"][0]["kind"],"cycle")
        self.assertEqual(catalog.doc["issues"]["CYCLE-C"][0]["kind"],"dependency")

    def test_duplicates_revisions_and_compatible_provider(self):
        template=PARENT.replace("IMPORTS enterprises", "IMPORTS MODULE-IDENTITY, enterprises").replace(
            "testRoot OBJECT IDENTIFIER", 'testMib MODULE-IDENTITY LAST-UPDATED "@DATE@" ORGANIZATION "QA" CONTACT-INFO "QA" DESCRIPTION "QA" REVISION "@DATE@" DESCRIPTION "QA" ::= { enterprises 9998 }\ntestRoot OBJECT IDENTIFIER')
        older=self.write("old.mib",template.replace("@DATE@","200001010000Z"))
        newer=self.write("new.txt",template.replace("@DATE@","202601010000Z").replace("testRoot ","anotherRoot "))
        child=self.write("child.my",CHILD)
        _,c=self.load([newer,child,older])
        self.assertIn("FWS-CHILD",c.modules)
        self.assertEqual(c.resolve("testRoot"),oid_parts("1.3.6.1.4.1.9999"))
        self.assertTrue(any(i["kind"]=="conflict" for i in c.doc["issues"]["FWS-ROOT"]))
        same=self.write("same",older.read_text("utf-8"))
        lib,d=self.load([same,older,child])
        self.assertEqual(len(d.modules["FWS-ROOT"]),2)
        self.assertEqual(lib.selected["FWS-ROOT"].revision,"200001010000Z")
        self.assertEqual(len({r.digest for r in lib.records["FWS-ROOT"]}),2)
        second=self.write("second.mib",CHILD.replace("FWS-CHILD","FWS-SECOND").replace("testRoot","anotherRoot"))
        _,conflict=self.load([child,second,older,newer])
        self.assertTrue(any(i["kind"]=="revision" for values in conflict.doc["issues"].values() for i in values))

    def test_unload_dependency_order_reload_and_remove_preserves_originals(self):
        parent=self.write("parent.mib",PARENT)
        child=self.write("child.my",CHILD)
        lib,c=self.load([child])
        selected={"FWS-ROOT"}|lib.dependents({"FWS-ROOT"})
        self.assertEqual(selected,{"FWS-ROOT","FWS-CHILD"})
        order=lib.unload(selected)
        self.assertLess(order.index("FWS-CHILD"),order.index("FWS-ROOT"))
        self.assertNotIn("FWS-CHILD",Catalog(lib.doc).modules)
        state=lib.state
        state["excluded"].remove("FWS-CHILD")
        lib,c=self.load([],state)
        self.assertIn("FWS-ROOT",c.modules)
        self.assertEqual(lib.state["excluded"],[])
        succeeded,failed=lib.remove({"FWS-CHILD","FWS-ROOT"})
        self.assertFalse(failed)
        self.assertEqual(set(succeeded),{"FWS-CHILD","FWS-ROOT"})
        self.assertTrue(parent.exists() and child.exists())
        self.assertFalse(lib.state["files"])
        _,c=self.load([],lib.state)
        self.assertNotIn("FWS-CHILD",c.modules)
        with self.assertRaises(ValueError):
            c.resolve("testThing")

    def test_shared_source_file_can_remove_one_module_then_the_other(self):
        original=self.write("combined.mib",PARENT+"\n"+CHILD)
        lib,c=self.load([original])
        lib.remove({"FWS-CHILD"})
        self.assertTrue(lib.state["files"])
        lib,c=self.load([],lib.state)
        self.assertIn("FWS-ROOT",c.modules)
        self.assertNotIn("FWS-CHILD",c.modules)
        lib.remove({"FWS-ROOT"})
        self.assertFalse(lib.state["files"])
        self.assertTrue(original.exists())

    def test_partial_delete_reports_failures(self):
        parent=self.write("parent",PARENT)
        child=self.write("child",CHILD)
        lib,c=self.load([parent,child])
        original_unlink=Path.unlink
        def fail_one(path,*args,**kwargs):
            if path.stem==lib.selected["FWS-ROOT"].digest:
                raise PermissionError("QA locked managed source")
            return original_unlink(path,*args,**kwargs)
        with patch.object(Path,"unlink",fail_one):
            success,failed=lib.remove({"FWS-CHILD","FWS-ROOT"})
        self.assertEqual(success,["FWS-CHILD"])
        self.assertIn("QA locked",failed["FWS-ROOT"])
        self.assertTrue(parent.exists() and child.exists())

    def test_cache_invalidation_and_failed_replacement_retains_working_module(self):
        parent=self.write("parent",PARENT)
        lib,c=self.load([parent])
        old_digest=lib.selected["FWS-ROOT"].digest
        parent.write_text("FWS-ROOT DEFINITIONS ::= BEGIN root @@@ END",encoding="utf-8")
        bad,d=self.load([parent],lib.state,c.doc)
        self.assertIn("FWS-ROOT",d.modules)
        self.assertTrue(any(i["kind"]=="retained" for i in d.doc["issues"]["FWS-ROOT"]))
        self.assertEqual(bad.selected["FWS-ROOT"].digest,old_digest)
        resumed,e=self.load([],bad.state)
        self.assertIn("FWS-ROOT",e.modules)
        self.assertFalse(e.doc["problems"])
        self.assertGreater(resumed.cached,0)
        child=self.write("child",CHILD)
        stable,f=self.load([child],resumed.state,e.doc)
        parent.write_text("FWS-ROOT DEFINITIONS ::= BEGIN IMPORTS testThing FROM FWS-CHILD; testRoot OBJECT IDENTIFIER ::= { testThing 1 } END",encoding="utf-8")
        restored,g=self.load([parent],stable.state,f.doc)
        self.assertIn("FWS-CHILD",g.modules)
        self.assertTrue(any(i["kind"]=="cycle" for i in g.doc["issues"]["FWS-ROOT"]))
        order=restored.unload({"FWS-ROOT","FWS-CHILD"})
        self.assertEqual(order,["FWS-CHILD","FWS-ROOT"])

    def test_cancel_preserves_prior_state(self):
        event=threading.Event()
        event.set()
        lib=ModuleLibrary(self.cache,cancel=event)
        with self.assertRaises(Cancelled):
            lib.scan()
        self.assertFalse(lib.state["files"])

    def test_real_net_snmp_vendor_module_and_lldp_tree(self):
        for name,symbol in (("NET-SNMP-EXTEND-MIB","nsExtendObjects"),("LLDP-MIB","lldpRemTable")):
            lib,c=self.load([MIB_DIR/(name+".txt")])
            self.assertFalse(c.doc["problems"])
            self.assertIn(name,c.modules)
            self.assertTrue(c.resolve(name+"::"+symbol))
            self.assertEqual(len(c.by_name),len(c.nodes))

    def test_hundred_interdependent_modules_folder_and_unchanged_cache(self):
        folder=self.root/"vendor"
        for i in range(100):
            source=(f"QA-{i} DEFINITIONS ::= BEGIN IMPORTS "
                    +(f"root{i-1} FROM QA-{i-1};" if i else "enterprises FROM SNMPv2-SMI;")
                    +f" root{i} OBJECT IDENTIFIER ::= {{ "+(f"root{i-1} 1" if i else "enterprises 49999")+" } END")
            self.write(f"vendor/{99-i}.mib",source)
        lib,c=self.load([folder])
        self.assertFalse(c.doc["problems"])
        self.assertEqual(len([n for n in c.modules if n.startswith("QA-")]),100)
        self.assertEqual(c.resolve("root99"),oid_parts("1.3.6.1.4.1.49999")+(1,)*99)
        lib,d=self.load([],lib.state,c.doc)
        self.assertEqual(lib.parsed,0)
        self.assertGreaterEqual(lib.cached,215)
        self.assertEqual(c.resolve("root99"),d.resolve("root99"))
