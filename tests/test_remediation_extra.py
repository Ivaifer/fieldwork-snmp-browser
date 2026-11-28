"""Boundary, migration, metadata and real transport checks for the repair release."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from pyasn1.codec.ber.encoder import encode
from pysnmp.proto.api import v2c
from pysnmp.proto import rfc1902 as smi
from fieldwork.domain import Binding,Device,typed,oid_parts,COLD_START
from fieldwork.display import display_hint
from fieldwork.mibs import Catalog,Node
from fieldwork.mib_library import ModuleLibrary
from fieldwork.network import Client,IncompleteWalk,RequestError,endpoint_key
from fieldwork.observations import Snapshot,save_snapshot,load_snapshot,diff_snapshots
from fieldwork.storage import StateStore,dpapi,MAGIC
from fieldwork.diagnostics import write_pcap
from tests.audit_support import FaultAgent
from tests.peer import Peer,compile_peer,ROOT

EVIDENCE=ROOT/"docs/verification/v0.1.1/evidence"
BASE=oid_parts("1.3.6.1.4.1.49791.100")


class RepairModelTests(unittest.TestCase):
    def test_localized_diagnostics_survive_worker_deepcopy(self):
        from copy import deepcopy
        from fieldwork.i18n import t,render,set_language
        message=t("mib.oid_conflict",oid="1.3.6.1",objects="A::value, B::value")
        cloned=deepcopy({"warnings":[message]})
        self.assertEqual(cloned["warnings"][0].key,"mib.oid_conflict")
        try:
            set_language("ru")
            self.assertIn("конфликт",render(cloned["warnings"][0]))
        finally:set_language("en")

    def test_negative_boundaries_and_neighbours(self):
        values={-129:"0202ff7f",-128:"020180",-127:"020181",-32769:"0203ff7fff",
                -32768:"02028000",-32767:"02028001",-8388608:"0203800000",
                -2147483648:"020480000000",-2147483647:"020480000001",-1:"0201ff",0:"020100",
                127:"02017f",128:"02020080",2147483647:"02047fffffff"}
        for number,expected in values.items():
            with self.subTest(number=number):self.assertEqual(encode(typed("INTEGER",str(number))).hex(),expected)

    def test_display_hint_repeat_last_group_exact_numeric_and_guards(self):
        def octets(raw,hint):return display_hint(Binding(BASE,"OCTET STRING","",raw),hint,{})
        self.assertEqual(octets(b"ABCDEF","1x:"),"41:42:43:44:45:46")
        self.assertEqual(octets(bytes([2,10,11,12]),"*1x:/1x:"),"0a:0b/0c")
        self.assertEqual(octets(bytes([1,2,3,4]),"1d/1x:"),"1/02:03:04")
        self.assertEqual(octets(bytes([0,8]),"*1x:/1d"),"/8")
        self.assertEqual(octets(b"A","0a:1a"),":A")
        self.assertEqual(octets("я".encode(),"2t"),"я")
        self.assertEqual(octets(bytes([7,234,11,28,12,30,20,0]),"2d-1d-1d,1d:1d:1d.1d"),"2026-11-28,12:30:20.0")
        n=Binding(BASE,"Counter64",str(2**64-1),None,2**64-1)
        self.assertEqual(display_hint(n,"d-2",{}),"184467440737095516.15")
        self.assertEqual(display_hint(Binding(BASE,"INTEGER","-128",None,-128),"b",{}),"-10000000B")
        for hint in ("0x","1q","1a:/","d-999999"):
            with self.assertRaises(ValueError):octets(b"A",hint)

    def test_catalog_hint_fallback_has_diagnostic_and_preserves_bytes(self):
        c=Catalog.standard()
        node=c.by_name["BRIDGE-MIB::dot1dBaseBridgeAddress"]
        binding=Binding(node.oid+(0,),"OCTET STRING","ABC",b"ABC")
        self.assertEqual(c.present(binding),"41 42 43")
        self.assertIn(node.full_name,c.presentation_issues)
        self.assertEqual(binding.raw,b"ABC")

    def test_endpoint_normalization_and_scopes(self):
        self.assertEqual(endpoint_key(("::ffff:127.0.0.1",161,0,0)),endpoint_key(("127.0.0.1",161)))
        self.assertEqual(endpoint_key(("0:0:0:0:0:0:0:1",161,0,0)),endpoint_key(("::1",161,0,0)))
        self.assertNotEqual(endpoint_key(("fe80::1",161,0,1)),endpoint_key(("fe80::1",161,0,2)))
        self.assertNotEqual(endpoint_key(("127.0.0.1",161)),endpoint_key(("127.0.0.1",162)))

    def test_partial_snapshot_persistence_and_comparison_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            snapshot=Snapshot.capture(Device(),"WALK",[BASE],[Binding(BASE+(1,),"INTEGER","1",None,1)],complete=False,reason="empty")
            path=Path(tmp)/"partial.fwsnap";save_snapshot(path,snapshot)
            loaded=load_snapshot(path)
            self.assertFalse(loaded.complete)
            self.assertEqual(loaded.reason,"empty")
            self.assertEqual(len(loaded.values),1)
            with self.assertRaises(ValueError):diff_snapshots(loaded,loaded)

    def test_legacy_dpapi_migration_retains_encrypted_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=StateStore(tmp)
            doc={"language":"ru","profiles":[{"name":"legacy","device":{"host":"192.0.2.4","version":"v2c","community":"migration-secret","retries":5}}],"mib_library":{}}
            old=MAGIC+dpapi(json.dumps(doc).encode(),True)
            store.path.write_bytes(old)
            state=store.load()
            self.assertEqual(state["schema_version"],2)
            self.assertEqual(state["profiles"][0]["device"]["set_retries"],0)
            self.assertEqual(state["profiles"][0]["device"]["retries"],5)
            self.assertEqual(state["mib_library"]["validation"],"compatibility")
            self.assertEqual((Path(tmp)/"workspace.v0.backup.dat").read_bytes(),old)
            self.assertEqual(store.path.read_bytes(),old)
            store.save(state)
            self.assertNotIn(b"migration-secret",store.path.read_bytes())

    def test_conflict_provider_is_stable_and_invalidated_on_change(self):
        def document(reverse=False):
            entries=[("A","INTEGER"),("B","OCTET STRING")]
            if reverse:entries.reverse()
            return {"modules":{m:{"value":{"name":"value","oid":"1.3.6.1.4.1.49791.100","syntax":{"type":typ},"nodetype":"scalar"}} for m,typ in entries},"imports":{},"base":[]}
        first,second=Catalog(document()),Catalog(document(True))
        self.assertIn(BASE,first.unresolved)
        self.assertIsNone(first.lookup(BASE+(0,)))
        first.choose_provider(BASE,"A::value")
        second.doc["providers"]=first.doc["providers"]
        second.rebuild_providers()
        self.assertEqual(second.lookup(BASE+(0,)).full_name,"A::value")
        self.assertEqual(second.lookup(BASE+(0,),"B").full_name,"B::value")
        second.by_name["A::value"].info["syntax"]["type"]="Counter32"
        second.rebuild_providers()
        self.assertIn(BASE,second.unresolved)

    def fixture(self,root):
        for source in (ROOT/"tests/fixtures/audit").glob("*.mib"):shutil.copyfile(source,root/source.name)
        shutil.copyfile(ROOT/"tests/fixtures/remediation/AUDIT-EXT.mib",root/"AUDIT-EXT.mib")

    def test_strict_compatibility_and_retained_working_revision(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.fixture(root)
            cache=root/"cache"
            library=ModuleLibrary(cache,{"validation":"strict"}).scan([root/"AUDIT-MIB.mib"])
            good=library.compile()
            self.assertIn("AUDIT-MIB",good.modules)
            path=root/"AUDIT-MIB.mib"
            path.write_text(path.read_text().replace("(1..10)","(10..1)"),encoding="utf-8")
            strict=ModuleLibrary(cache,{**library.state,"pins":{}},good.doc).scan([path])
            retained=strict.compile()
            self.assertEqual(retained.syntax(retained.by_name["AUDIT-MIB::auditCount"])[1]["range"],[{"min":1,"max":10}])
            self.assertTrue(any(i["kind"]=="retained" for i in retained.doc["issues"]["AUDIT-MIB"]))
            self.assertNotIn("AUDIT-MIB::auditCount",retained.invalid_objects)
            fresh=ModuleLibrary(root/"fresh",{"validation":"strict"}).scan([path]).compile()
            self.assertNotIn("AUDIT-MIB",fresh.modules)
            compatibility=ModuleLibrary(root/"compat",{"validation":"compatibility"}).scan([path]).compile()
            self.assertIn("AUDIT-MIB",compatibility.modules)
            self.assertIn("AUDIT-MIB::auditCount",compatibility.invalid_objects)

    def test_conformance_variation_and_conditional_groups_survive_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.fixture(root)
            library=ModuleLibrary(root/"cache",{"validation":"strict"}).scan([root/"AUDIT-EXT.mib"])
            c=library.compile()
            self.assertFalse(c.doc["problems"])
            caps=c.doc["modules"]["AUDIT-EXT"]["auditCaps"]["supports"][0]
            variation=caps["variations"][0]
            self.assertEqual(caps["module"],"AUDIT-MIB")
            self.assertEqual(variation["SYNTAX"]["constraints"]["range"],[{"min":1,"max":5}])
            self.assertEqual(variation["WRITE-SYNTAX"]["constraints"]["range"],[{"min":2,"max":4}])
            self.assertEqual(variation["ACCESS"],"read-write")
            self.assertEqual(variation["DEFVAL"],3)
            rules=c.doc["modules"]["AUDIT-EXT"]["auditRules"]
            self.assertEqual([v["kind"] for v in rules["compliance"][0]["refinements"]],["GROUP","OBJECT"])
            again=ModuleLibrary(root/"cache",library.state,c.doc).scan([]).compile()
            self.assertEqual(caps,again.doc["modules"]["AUDIT-EXT"]["auditCaps"]["supports"][0])
            self.assertIn("AUDIT-MIB::auditGroup",rules["conformance_links"])

    def test_strict_syntax_and_primitive_constraint_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.fixture(root)
            file=root/"AUDIT-MIB.mib";source=file.read_text()
            file.write_text(source.replace("AuditCount (1..10)","INTEGER (-2147483649..5)"),encoding="utf-8")
            result=ModuleLibrary(root/"native",{"validation":"strict"}).scan([file]).compile()
            self.assertNotIn("AUDIT-MIB",result.modules)
            self.assertTrue(any(i["kind"]=="semantic" for i in result.doc["issues"]["AUDIT-MIB"]))
            file.write_text(source.replace("AuditCount, AuditOctets FROM AUDIT-TYPES;","AuditCount, AuditOctets, FROM AUDIT-TYPES;"),encoding="utf-8")
            strict=ModuleLibrary(root/"strict",{"validation":"strict"}).scan([file]).compile()
            self.assertNotIn("AUDIT-MIB",strict.modules)
            compatibility=ModuleLibrary(root/"relaxed",{"validation":"compatibility"}).scan([file]).compile()
            self.assertIn("AUDIT-MIB",compatibility.modules)
            self.assertTrue(any(i["kind"]=="strict" for i in compatibility.doc["issues"]["AUDIT-MIB"]))


class RepairTransportTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)
        self.agents=[];self.clients=[];self.transports=[]

    async def asyncTearDown(self):
        for c in self.clients:c.close()
        for t in self.transports:t.close()
        for i,a in enumerate(self.agents):
            a.close(EVIDENCE/(self._testMethodName+f"-{i}.pcap"))
            self.assertFalse(a.errors)
        await asyncio.sleep(0)

    async def agent(self,handler,host="127.0.0.1"):
        a=await FaultAgent(handler).start(host);self.agents.append(a);return a

    def client(self,a,**params):
        c=Client(Device(port=a.port,timeout=.1,retries=2,**params));self.clients.append(c);return c

    async def test_set_retry_policy_and_cancellation_outcome(self):
        for retries in (0,2):
            applied=[]
            a=await self.agent(lambda a,m,p,d:applied.append(9))
            c=self.client(a,set_retries=retries)
            with self.assertRaises(RequestError) as error:
                await c.execute("SET",[BASE],lambda *_:None,[(BASE,"INTEGER","9")])
            self.assertEqual(c.last_outcome,"unknown")
            self.assertEqual(len(applied),1+retries)
            self.assertEqual(error.exception.args[0].key,"set.unknown")
        received=asyncio.Event()
        a=await self.agent(lambda *_:received.set());c=self.client(a)
        task=asyncio.create_task(c.execute("SET",[BASE],lambda *_:None,[(BASE,"INTEGER","9")]))
        await asyncio.wait_for(received.wait(),2);task.cancel()
        with self.assertRaises(RequestError):await task
        self.assertEqual(c.last_outcome,"unknown")
        self.assertIsNone(c.engine)

    async def test_zero_bulk_non_repeaters_and_walk_limits(self):
        a=await self.agent(lambda a,m,p,d:a.reply(m,p,d,[(BASE+(1,),smi.Integer32(1))]))
        c=self.client(a)
        self.assertEqual(await c.execute("GETBULK",[BASE],lambda *_:None,non_repeaters=5,repetitions=0),1)
        self.assertEqual(int(v2c.apiBulkPDU.get_max_repetitions(a.requests[0])),0)
        with self.assertRaises(ValueError):await c.execute("BULK WALK",[BASE],lambda *_:None,repetitions=0)
        def walking(a,m,p,d):
            start=len(a.requests)*2
            a.reply(m,p,d,[(BASE+(start,),smi.Integer32(start)),(BASE+(start+1,),smi.Integer32(start+1))])
        b=await self.agent(walking);rows=[]
        with self.assertRaises(IncompleteWalk) as error:
            await self.client(b).execute("BULK WALK",[BASE],lambda p,_:rows.extend(p),max_oids=3)
        self.assertEqual(error.exception.result.reason,"oid_limit")
        self.assertEqual(len(rows),3)
        stalled=await self.agent(lambda *_:None)
        with self.assertRaises(IncompleteWalk) as error:
            await self.client(stalled).execute("WALK",[BASE],lambda *_:None,max_seconds=.03)
        self.assertEqual(error.exception.result.reason,"time_limit")

    async def test_ipv6_unexpected_endpoint_and_wrong_pdu_version(self):
        transport,_=await asyncio.get_running_loop().create_datagram_endpoint(asyncio.DatagramProtocol,local_addr=("::1",0))
        self.transports.append(transport)
        def handle(a,m,p,d):
            a.reply(m,p,d,[(BASE,smi.Integer32(99))],transport=transport)
            a.reply(m,p,d,[(BASE,smi.Integer32(7))],delay=.02)
        a=await self.agent(handle,"::1");rows=[]
        await self.client(a,host="::1").execute("GET",[BASE],lambda p,_:rows.extend(p))
        self.assertEqual(rows[0].number,7)
        other_ip,_=await asyncio.get_running_loop().create_datagram_endpoint(asyncio.DatagramProtocol,local_addr=("127.0.0.2",0))
        self.transports.append(other_ip)
        def wrong_ip(a,m,p,d):
            a.reply(m,p,d,[(BASE,smi.Integer32(99))],transport=other_ip)
            a.reply(m,p,d,[(BASE,smi.Integer32(7))],delay=.02)
        different=await self.agent(wrong_ip);rows=[]
        await self.client(different).execute("GET",[BASE],lambda p,_:rows.extend(p))
        self.assertEqual(rows[0].number,7)
        def incorrect(a,m,p,d):
            from pyasn1.codec.ber.encoder import encode
            trap=v2c.SNMPv2TrapPDU();v2c.apiPDU.set_defaults(trap)
            v2c.apiPDU.set_request_id(trap,v2c.apiPDU.get_request_id(p))
            v2c.apiPDU.set_varbinds(trap,[(BASE,smi.Integer32(99))])
            message=v2c.Message();v2c.apiMessage.set_defaults(message);v2c.apiMessage.set_pdu(message,trap)
            a.send(encode(message),d)
            v2c.apiMessage.set_version(m,0)
            a.reply(m,p,d,[(BASE,smi.Integer32(98))])
            v2c.apiMessage.set_version(m,1)
            a.reply(m,p,d,[(BASE,smi.Integer32(7))],delay=.03)
        b=await self.agent(incorrect);rows=[]
        await self.client(b).execute("GET",[BASE],lambda p,_:rows.extend(p))
        self.assertEqual(rows[0].number,7)

    async def test_real_signed_set_and_notifications_all_versions(self):
        compile_peer();peer=Peer();frames=[]
        try:
            root=oid_parts("1.3.6.1.4.1.49791.200.0")
            for version in ("v1","v2c","v3"):
                device=Device(port=peer.port,version=version,username="priv1",level="authPriv",
                    auth_password="auth-test-only",priv_password="priv-test-only",timeout=.5,retries=1)
                client=Client(device,frames.append,lambda:True,identity="80001370050506070809",boots=6)
                self.clients.append(client)
                await client.execute("SET",[root],lambda *_:None,[(root,"INTEGER","-2147483648")])
                rows=[];await client.execute("GET",[root],lambda p,_:rows.extend(p))
                self.assertEqual(rows[0].number,-2147483648)
                for kind in (("Trap",) if version=="v1" else ("Trap","Inform")):
                    await client.notify(kind,oid_parts(COLD_START),123,[(root,"INTEGER","-2147483648")])
                    event=await asyncio.to_thread(peer.wait,"EVENT")
                    self.assertIn("LAST -2147483648",event)
        finally:
            peer.close();write_pcap(EVIDENCE/"signed-set-notifications.pcap",frames)
