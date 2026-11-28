"""RFC/profile audit of the unmodified v0.1.0 production code.

Expected failures are confirmed open findings, NOT successful conformance tests.
tools/run_rfc_audit.py reports them as FAIL in the evidence JSON.
"""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from pyasn1.codec.ber import decoder, encoder
from pysnmp.proto.api import v2c
from pysnmp.proto import rfc1902 as smi, rfc1905
from fieldwork.domain import Binding, Device, SYS_DESCR, oid_parts, typed
from fieldwork.mibs import Catalog, compile_catalog, Node
from fieldwork.network import Client, RequestError, Receiver, ReceiverUser
from fieldwork.diagnostics import write_pcap
from tests.audit_support import FaultAgent
from tests.peer import Peer, compile_peer, java_tool, JAR, ROOT, RECEIVER_ID

EVIDENCE = ROOT / "docs/audit/evidence"
BASE = oid_parts("1.3.6.1.4.1.49791.100")
SYS = oid_parts(SYS_DESCR)


class CodecAudit(unittest.TestCase):
    def test_ber_limits_and_binary(self):
        cases = [("INTEGER", "-2147483648", 2), ("INTEGER", "2147483647", 2),
                 ("Gauge32", "4294967295", 0x42), ("Counter32", "4294967295", 0x41),
                 ("Counter64", "18446744073709551615", 0x46), ("TimeTicks", "4294967295", 0x43),
                 ("HEX", "00 ff 80 00", 4)]
        for kind, value, tag in cases:
            with self.subTest(kind=kind, value=value):
                original = typed(kind, value)
                wire = encoder.encode(original)
                decoded, rest = decoder.decode(wire, asn1Spec=original.clone())
                self.assertFalse(rest)
                self.assertEqual(wire[0], tag)
                self.assertEqual(decoded, original)
                result = Binding.from_wire(SYS, decoded)
                if kind == "HEX":
                    self.assertEqual(result.raw, b"\0\xff\x80\0")
                    self.assertTrue(result.value.startswith("0x"))
                else:
                    self.assertEqual(result.number, int(value))
                if kind == "Counter64":
                    self.assertEqual(wire, bytes.fromhex("46 09 00 ff ff ff ff ff ff ff ff"))
        for kind, value in [("INTEGER", "2147483648"), ("INTEGER", "-2147483649"),
                            ("Counter64", "18446744073709551616"), ("Counter32", "-1")]:
            with self.assertRaises(ValueError):
                typed(kind, value)

    def test_oid_long_form_length_and_large_subidentifier(self):
        oid = (2, 4294967295) + (4294967295,) * 126
        wire = encoder.encode(smi.ObjectIdentifier(oid_parts(".".join(map(str, oid)))))
        decoded, rest = decoder.decode(wire, asn1Spec=smi.ObjectIdentifier())
        self.assertFalse(rest)
        self.assertEqual(tuple(decoded), oid)
        self.assertTrue(wire[1] & 0x80)
        with self.assertRaises(ValueError):
            oid_parts(".".join(map(str, oid + (1,))))

    @unittest.expectedFailure
    def test_F07_negative_integer_minimal_ber(self):
        for value, expected in ((-128,"020180"),(-32768,"02028000"),(-2147483648,"020480000000")):
            self.assertEqual(encoder.encode(typed("INTEGER",str(value))).hex(),expected)

    def test_mib_metadata_and_tc_base(self):
        c = Catalog.standard()
        required = {"moduleidentity", "objectidentity", "objecttype", "notificationtype",
                    "objectgroup", "notificationgroup", "modulecompliance"}
        classes = {i.get("class") for es in c.doc["modules"].values() for i in es.values() if isinstance(i, dict)}
        self.assertTrue(required <= classes)
        self.assertEqual(c.doc["modules"]["SNMPv2-TC"]["MacAddress"]["displayhint"], "1x:")
        node = Node("SNMPv2-TC", {"syntax": {"type": "MacAddress"}}, BASE)
        self.assertEqual(c.syntax(node), ("OCTET STRING", {"size": [{"min": 6, "max": 6}], "fixed": 6}))
        # Definition and scalar instance are intentionally distinct.
        self.assertNotEqual(c.resolve("sysDescr"), c.resolve("sysDescr.0"))
        self.assertEqual(c.lookup(c.resolve("sysDescr.0")).name, "sysDescr")

    def test_custom_mib_metadata_constraints_and_conformance_headers(self):
        c,_=compile_catalog([ROOT/"tests/fixtures/audit/AUDIT-MIB.mib"])
        self.assertFalse(c.doc["problems"])
        node=c.by_name["AUDIT-MIB::auditCount"]
        self.assertEqual(c.syntax(node),("INTEGER",{"range":[{"min":1,"max":10}]}))
        self.assertEqual(node.info["units"],"packets")
        self.assertEqual(node.info["maxaccess"],"read-write")
        self.assertEqual(node.info["status"],"current")
        self.assertEqual(node.info["default"]["default"]["value"],"5")
        entries=c.doc["modules"]["AUDIT-MIB"]
        for name,kind in (("auditModule","moduleidentity"),("auditIdentity","objectidentity"),
                          ("auditNotice","notificationtype"),("auditGroup","objectgroup"),
                          ("auditNoticeGroup","notificationgroup"),("auditCompliance","modulecompliance"),
                          ("auditCapabilities","agentcapabilities")):
            self.assertEqual(entries[name]["class"],kind)
        self.assertEqual(entries["auditCompliance"]["modulecompliance"][0]["object"],"auditGroup")
        (EVIDENCE/"mib-metadata.json").write_text(json.dumps(entries,ensure_ascii=False,indent=2),encoding="utf-8")

    @unittest.expectedFailure
    def test_F08_capabilities_supports_is_preserved(self):
        c,_=compile_catalog([ROOT/"tests/fixtures/audit/AUDIT-MIB.mib"])
        info=c.doc["modules"]["AUDIT-MIB"]["auditCapabilities"]
        # The parsed SUPPORTS / INCLUDES semantics must remain accessible.
        self.assertIn("auditGroup",json.dumps(info))

    @unittest.expectedFailure
    def test_F09_reversed_range_is_diagnosed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            source=ROOT/"tests/fixtures/audit"
            (root/"AUDIT-TYPES.mib").write_bytes((source/"AUDIT-TYPES.mib").read_bytes())
            (root/"BAD.mib").write_text((source/"AUDIT-MIB.mib").read_text(encoding="utf-8").replace(
                "AuditCount (1..10)","AuditCount (10..1)"),encoding="utf-8")
            c,_=compile_catalog([root/"BAD.mib"])
            self.assertTrue(c.doc["problems"],"Invalid descending SMI range is marked loaded without a diagnostic")

    @unittest.expectedFailure
    def test_F03_display_hint_is_applied(self):
        c = Catalog.standard()
        node = c.by_name["BRIDGE-MIB::dot1dBaseBridgeAddress"]
        binding = Binding(node.oid + (0,), "OCTET STRING", "ABCDEF", b"ABCDEF")
        self.assertEqual(c.present(binding), "41:42:43:44:45:46")

    @unittest.expectedFailure
    def test_F04_oid_conflict_has_diagnostic(self):
        # Both files are parsed, not just an artificial Catalog dictionary.
        with tempfile.TemporaryDirectory() as tmp:
            for module, syntax in (("AUDIT-A", "INTEGER"), ("AUDIT-B", "OCTET STRING")):
                (Path(tmp) / (module + ".mib")).write_text(f'''{module} DEFINITIONS ::= BEGIN
IMPORTS enterprises, OBJECT-TYPE FROM SNMPv2-SMI;
root OBJECT IDENTIFIER ::= {{ enterprises 49791 }}
conflict OBJECT-TYPE SYNTAX {syntax} MAX-ACCESS read-only STATUS current
DESCRIPTION "Conflicting audit object." ::= {{ root 101 }}
END''', encoding="utf-8")
            c, _ = compile_catalog([Path(tmp)])
            self.assertIn("AUDIT-A::conflict", c.by_name)
            self.assertIn("AUDIT-B::conflict", c.by_name)
            self.assertTrue(c.doc["problems"], "Conflicting types silently select AUDIT-B for numeric lookup")

    def test_ambiguous_names_are_rejected(self):
        doc = {"modules": {m: {"same": {"name": "same", "oid": f"1.3.6.1.4.1.{n}"}}
                           for m, n in (("A", 49791), ("B", 49792))}, "base": [], "imports": {}}
        c = Catalog(doc)
        with self.assertRaises(ValueError):
            c.resolve("same.0")
        self.assertEqual(c.resolve("A::same.0"), (1, 3, 6, 1, 4, 1, 49791, 0))


class ProtocolAudit(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)
        self.agents, self.clients, self.transports = [], [], []

    async def asyncTearDown(self):
        for client in self.clients:
            client.close()
        for transport in self.transports:
            transport.close()
        for n, agent in enumerate(self.agents):
            agent.close(EVIDENCE / (self._testMethodName + f"-{n}.pcap"))
            self.assertFalse(agent.errors, str(agent.errors))
        await asyncio.sleep(0)

    async def agent(self, handler):
        agent = await FaultAgent(handler).start()
        self.agents.append(agent)
        return agent

    def client(self, agent, **changes):
        client = Client(Device(port=agent.port, timeout=.2, retries=0, **changes))
        self.clients.append(client)
        return client

    async def test_get_exceptions_are_distinct(self):
        values = [rfc1905.NoSuchObject(""), rfc1905.NoSuchInstance(""), rfc1905.EndOfMibView("")]
        roots = [BASE + (i,) for i in range(3)]
        agent = await self.agent(lambda a,m,p,d: a.reply(m,p,d,list(zip(roots,values))))
        rows = []
        self.assertEqual(await self.client(agent).execute("GET",roots,lambda p,_: rows.extend(p)), 3)
        self.assertEqual([b.type for b in rows], ["NoSuchObject", "NoSuchInstance", "EndOfMibView"])

    async def test_v1_missing_is_pdu_error(self):
        agent=await self.agent(lambda a,m,p,d:a.reply(m,p,d,status=2,index=2))
        rows=[]
        with self.assertRaises(RequestError) as error:
            await self.client(agent,version="v1").execute("GET",[SYS,BASE],lambda p,_:rows.extend(p))
        self.assertFalse(rows)
        self.assertIn("noSuchName",str(error.exception))
        self.assertIn("VarBind 2",str(error.exception))

    async def test_short_bulk_multiple_columns(self):
        values = [(BASE+(1,1),smi.Integer32(1)), (BASE+(2,1),smi.Integer32(2)), (BASE+(1,2),smi.Integer32(3))]
        def handle(a,m,p,d):
            self.assertEqual(int(v2c.apiBulkPDU.get_non_repeaters(p)), 0)
            self.assertEqual(int(v2c.apiBulkPDU.get_max_repetitions(p)), 4)
            a.reply(m,p,d,values)
        agent = await self.agent(handle)
        rows = []
        self.assertEqual(await self.client(agent).execute("GETBULK",[BASE+(1,),BASE+(2,)],lambda p,_:rows.extend(p),repetitions=4),3)
        self.assertEqual([b.oid for b in rows],[x[0] for x in values])

    @unittest.expectedFailure
    async def test_F01_bulk_zero_repetitions(self):
        agent = await self.agent(lambda a,m,p,d:a.reply(m,p,d,[]))
        self.assertEqual(await self.client(agent).execute("GETBULK",[BASE],lambda *_:None,repetitions=0),0)

    async def test_error_status_index_and_too_big(self):
        for status, index in ((1,0),(7,2),(10,2),(17,2)):
            agent = await self.agent(lambda a,m,p,d,s=status,i=index:a.reply(m,p,d,[] if s==1 else None,s,i))
            rows = []
            with self.assertRaises(RequestError) as error:
                await self.client(agent).execute("SET",[BASE],lambda p,_:rows.extend(p),
                    [(BASE+(1,),"INTEGER","1"),(BASE+(2,),"INTEGER","2")])
            self.assertFalse(rows)
            self.assertIn(f"VarBind {index}",str(error.exception))
            if index:
                self.assertIn("1.3.6.1.4.1.49791.100.2",str(error.exception))

    async def test_walk_bounds_and_bad_order(self):
        for second, should_fail in ((BASE+(1,),True),(BASE+(0,),True),(BASE[:-1]+(101,),False)):
            agent = await self.agent(lambda a,m,p,d,s=second:a.reply(m,p,d,[(BASE+(1,),smi.Integer32(1)),(s,smi.Integer32(2))]))
            rows = []
            call = self.client(agent).execute("BULK WALK",[BASE],lambda p,_:rows.extend(p))
            if should_fail:
                with self.assertRaises(RequestError):
                    await asyncio.wait_for(call,2)
            else:
                self.assertEqual(await asyncio.wait_for(call,2),1)
            self.assertEqual([b.oid for b in rows],[BASE+(1,)])

    @unittest.expectedFailure
    async def test_F05_empty_walk_is_not_reported_complete(self):
        agent = await self.agent(lambda a,m,p,d:a.reply(m,p,d,[]))
        with self.assertRaises(RequestError):
            await self.client(agent).execute("BULK WALK",[BASE],lambda *_:None)

    @unittest.expectedFailure
    async def test_F02_set_lost_reply_has_unknown_outcome(self):
        # Fixture records the accepted write and drops every response.
        committed=[]
        def apply_without_reply(a,m,p,d):
            committed.append(int(v2c.apiPDU.get_varbinds(p)[0][1]))
        agent = await self.agent(apply_without_reply)
        with self.assertRaises(RequestError) as error:
            await self.client(agent).execute("SET",[BASE],lambda *_:None,[(BASE+(1,),"INTEGER","9")])
        self.assertEqual(len(agent.requests),1)
        self.assertEqual(committed,[9])
        self.assertRegex(str(error.exception).lower(),r"unknown|may have|неизвест|могл")

    async def test_wrong_ids_community_and_malformed_then_valid(self):
        def handle(a,m,p,d):
            a.send(b"\x30\x82\xff\xff\x02\x01\x01",d)
            a.send(b"\x30\x03\x02\x01",d)
            a.reply(m,p,d,[(BASE,smi.Integer32(99))],request_id=int(v2c.apiPDU.get_request_id(p))+1)
            a.reply(m,p,d,[(BASE,smi.Integer32(98))],community="unexpected")
            a.reply(m,p,d,[(BASE,smi.Integer32(7))],delay=.04)
        agent = await self.agent(handle)
        rows = []
        self.assertEqual(await self.client(agent).execute("GET",[BASE],lambda p,_:rows.extend(p)),1)
        self.assertEqual([b.number for b in rows],[7])

    @unittest.expectedFailure
    async def test_F06_unexpected_source_is_discarded(self):
        transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
            asyncio.DatagramProtocol,local_addr=("127.0.0.1",0))
        self.transports.append(transport)
        def handle(a,m,p,d):
            a.reply(m,p,d,[(BASE,smi.Integer32(99))],transport=transport)
            a.reply(m,p,d,[(BASE,smi.Integer32(7))],delay=.04)
        agent = await self.agent(handle)
        rows = []
        await self.client(agent).execute("GET",[BASE],lambda p,_:rows.extend(p))
        await asyncio.sleep(.06)
        self.assertEqual([b.number for b in rows],[7])

    async def test_loss_duplicate_reorder_late_and_parallel(self):
        def handle(a,m,p,d):
            # First datagram is lost. A late duplicate must not satisfy next GET.
            n = len(a.requests)
            if n==1:
                return
            a.reply(m,p,d,[(BASE,smi.Integer32(n))],delay=.01)
            a.reply(m,p,d,[(BASE,smi.Integer32(999))],delay=.07)
        agent = await self.agent(handle)
        client = Client(Device(port=agent.port, timeout=.2, retries=1))
        self.clients.append(client)
        rows = []
        await client.execute("GET",[BASE],lambda p,_:rows.extend(p))
        self.assertEqual(rows[-1].number,2)
        other = await self.agent(lambda a,m,p,d:a.reply(m,p,d,[(BASE,smi.Integer32(42))],delay=.12))
        async def read(c):
            values=[]
            await c.execute("GET",[BASE],lambda p,_:values.extend(p))
            return values[0].number
        self.assertEqual(await asyncio.gather(read(client),read(self.client(other))),[3,42])
        await asyncio.sleep(.1)
        self.assertEqual(await read(client),4)

    async def test_snmp4j_independent_client_and_counter64(self):
        compile_peer()
        source = ROOT / "tests/AuditClient.java"
        await asyncio.to_thread(subprocess.run,[java_tool("javac"),"-cp",str(JAR),"-d",str(JAR.parent),str(source)],check=True)
        values = [(BASE+(1,),smi.Counter64(2**64-1)),(BASE+(2,),smi.Integer32(-2**31+1)),
                  (BASE+(3,),smi.Gauge32(2**32-1)),(BASE+(4,),smi.OctetString(b"\0\xff\x80\0"))]
        agent = await self.agent(lambda a,m,p,d:a.reply(m,p,d,values))
        rows=[]
        await self.client(agent).execute("GET",[x[0] for x in values],lambda p,_:rows.extend(p))
        import os
        process = await asyncio.to_thread(subprocess.run,[java_tool("java"),"-cp",os.pathsep.join(map(str,(JAR,JAR.parent))),
            "AuditClient",str(agent.port),*[".".join(map(str,x[0])) for x in values]],capture_output=True,text=True,timeout=10)
        self.assertEqual(process.returncode,0,process.stdout+process.stderr)
        self.assertIn("Counter64|18446744073709551615",process.stdout)
        self.assertIn("Integer32|-2147483647",process.stdout)
        self.assertIn("Gauge32|4294967295",process.stdout)
        self.assertIn("OctetString|00:ff:80:00",process.stdout)
        self.assertEqual(rows[0].number,2**64-1)
        self.assertEqual(rows[3].raw,b"\0\xff\x80\0")
        EVIDENCE.mkdir(parents=True,exist_ok=True)
        (EVIDENCE/"independent-client.txt").write_text(process.stdout,encoding="utf-8")

    @unittest.expectedFailure
    async def test_F07_negative_integer_independent_decoder(self):
        # Execute first to retain an actual application SET packet, even though
        # the permissive fixture accepts its nonminimal BER.
        agent=await self.agent(lambda a,m,p,d:a.reply(m,p,d,[(BASE,smi.Integer32(0))]))
        await self.client(agent).execute("SET",[BASE],lambda *_:None,[(BASE,"INTEGER","-2147483648")])
        agent.handler=lambda a,m,p,d:a.reply(m,p,d,[(BASE,smi.Integer32(-2147483648))])
        import os
        await asyncio.to_thread(subprocess.run,[java_tool("javac"),"-cp",str(JAR),"-d",str(JAR.parent),str(ROOT/"tests/AuditClient.java")],check=True)
        result=await asyncio.to_thread(subprocess.run,[java_tool("java"),"-cp",os.pathsep.join(map(str,(JAR,JAR.parent))),
            "AuditClient",str(agent.port),".".join(map(str,BASE))],capture_output=True,text=True,timeout=10)
        (EVIDENCE/"F07-independent-rejection.txt").write_text(result.stdout+result.stderr,encoding="utf-8")
        self.assertEqual(result.returncode,0,result.stderr)

    async def test_notification_wire_order_ack_and_authority(self):
        from tests.peer import IDENTITY
        from fieldwork.domain import COLD_START, TRAP_OID, UPTIME
        compile_peer()
        peer=Peer()
        frames=[]
        notices=[]
        secure=Device(version="v3",port=peer.port,username="priv1",level="authPriv",
                      auth_password="auth-test-only",priv_password="priv-test-only",timeout=.5,retries=1)
        receiver=Receiver("127.0.0.1",0,"public",[ReceiverUser(secure),ReceiverUser(secure,IDENTITY)],
            RECEIVER_ID,notices.append,frames.append,lambda:True,boots=9)
        try:
            port=(await receiver.listen())[1]
            for version,kind in (("v1","Trap"),("v2c","Trap"),("v2c","Inform"),("v3","Trap"),("v3","Inform")):
                client=Client(replace(secure,version=version),frames.append,lambda:True,identity="80001370050302010100",boots=5)
                self.clients.append(client)
                await client.notify(kind,oid_parts(COLD_START),123,[(BASE,"INTEGER","72")])
                await asyncio.to_thread(peer.wait,"EVENT")
                peer.send(version,kind,port)
                deadline=asyncio.get_running_loop().time()+4
                while len(notices)<1:
                    if asyncio.get_running_loop().time()>deadline:
                        self.fail("Independent notification timed out")
                    await asyncio.sleep(.01)
                notice=notices.pop()
                await asyncio.to_thread(peer.wait,"SENT")
                received=[f for f in frames if f.get("direction")=="RX" and f.get("destination",[0,0])[1]==port and
                          f.get("request_id")==notice.get("request_id") and not f.get("discovery")]
                self.assertTrue(received)
                if version!="v1":
                    self.assertEqual([b[0] for b in received[-1]["varbinds"][:2]],[UPTIME,TRAP_OID])
                if version=="v3":
                    self.assertEqual(notice["engine_id"],RECEIVER_ID if kind=="Inform" else IDENTITY)
                replies=[f for f in frames if f.get("direction")=="TX" and f.get("source",[0,0])[1]==port and
                         f.get("request_id")==notice.get("request_id") and "Response" in f.get("pdu","")]
                self.assertEqual(bool(replies),kind=="Inform")
                client.close()
            sent=[f for f in frames if f.get("direction")=="TX" and f.get("destination",[0,0])[1]==peer.port and
                  f.get("pdu") in ("SNMPv2TrapPDU","InformRequestPDU") and not f.get("discovery")]
            self.assertEqual({(f["version"],f["pdu"]) for f in sent},
                {(version,pdu) for version in ("v2c","v3") for pdu in ("SNMPv2TrapPDU","InformRequestPDU")})
            for f in sent:
                self.assertEqual([b[0] for b in f["varbinds"][:2]],[UPTIME,TRAP_OID])
        finally:
            receiver.close()
            peer.close()
            write_pcap(EVIDENCE/"notifications-v1-v2c-v3.pcap",frames)
            # Decoded authPriv metadata for inspection without publishing test keys.
            (EVIDENCE/"notifications.json").write_text(json.dumps([{k:v for k,v in f.items() if k!="_raw"} for f in frames],
                ensure_ascii=False,indent=2),encoding="utf-8")

    async def test_malformed_receiver_flood_then_inform(self):
        notices=[]
        frames=[]
        receiver=Receiver("127.0.0.1",0,"public",[],RECEIVER_ID,notices.append,frames.append,lambda:True,boots=8)
        try:
            port=(await receiver.listen())[1]
            transport,_=await asyncio.get_running_loop().create_datagram_endpoint(asyncio.DatagramProtocol,
                remote_addr=("127.0.0.1",port))
            self.transports.append(transport)
            # Fixed, predeclared 128 packets, largest UDP payload 60,000 bytes.
            for i in range(128):
                transport.sendto(b"\x30\x82\xff\xff"+(b"\0"*59996 if i==127 else b"\x02"))
                await asyncio.sleep(.001)
            client=Client(Device(port=port,timeout=.3,retries=0))
            self.clients.append(client)
            await client.notify("Inform",oid_parts("1.3.6.1.6.3.1.1.5.1"),123)
            self.assertEqual(len(notices),1)
            self.assertTrue(notices[0]["acknowledged"])
        finally:
            receiver.close()
            write_pcap(EVIDENCE/"receiver-malformed.pcap",frames)
