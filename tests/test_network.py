import asyncio
from dataclasses import replace
import unittest

from fieldwork.domain import AUTH, PRIV, COLD_START, Device, SYS_DESCR, dotted, oid_parts
from fieldwork.network import Client, Receiver, ReceiverUser, RequestError
from tests.peer import Peer, compile_peer, IDENTITY, RECEIVER_ID

SYS = oid_parts("1.3.6.1.2.1.1")
LAB = oid_parts("1.3.6.1.4.1.8072.9999")
HASHES = ["MD5 (legacy)", "SHA-1 (legacy)", "SHA-224", "SHA-256", "SHA-384", "SHA-512"]
CIPHERS = ["DES (legacy)", "AES-128", "AES-192 (Blumenthal)", "AES-256 (Blumenthal)", "AES-192 (Cisco)", "AES-256 (Cisco)"]


class NetworkTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        compile_peer()
        cls.peer = Peer(count=20000)

    @classmethod
    def tearDownClass(cls):
        cls.peer.close()

    def setUp(self):
        self.trace = []
        self.device = Device(port=self.peer.port, timeout=0.5, retries=1)
        self.clients = []

    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)

    def client(self, device=None, **changes):
        client = Client(replace(device or self.device, **changes), self.trace.append)
        self.clients.append(client)
        return client

    def tearDown(self):
        for c in self.clients:
            c.close()

    async def test_v1_v2_commands_and_atomic_set(self):
        for version in ("v1", "v2c"):
            with self.subTest(version=version):
                c = self.client(version=version)
                rows = []
                emit = lambda page, ms: rows.extend(page)
                await c.execute("GET",[oid_parts(SYS_DESCR)],emit)
                self.assertIn("SNMP4J", rows[-1].value)
                await c.execute("GETNEXT",[SYS],emit)
                self.assertEqual(rows[-1].oid, oid_parts(SYS_DESCR))
                values = [(SYS+(5,0), "OCTET STRING", "lab-test"), (SYS+(6,0), "OCTET STRING", "bench")]
                await c.execute("SET",[SYS],emit,values)
                await c.execute("GET",[v[0] for v in values],emit)
                self.assertEqual([x.value for x in rows[-2:]], ["lab-test","bench"])
                with self.assertRaisesRegex(RequestError,"VarBind 2"):
                    await c.execute("SET",[SYS],emit,[(SYS+(5,0),"OCTET STRING","should-not-commit"),
                                                       (SYS+(1,0),"OCTET STRING","read-only")])
                await c.execute("GET",[SYS+(5,0)],emit)
                self.assertEqual(rows[-1].value,"lab-test")
                self.assertEqual(7, await c.execute("WALK",[SYS],emit))
                if version == "v2c":
                    self.assertEqual(4, await c.execute("GETBULK",[SYS,SYS],emit,non_repeaters=1,repetitions=3))
                    self.assertEqual(7, await c.execute("BULK WALK",[SYS],emit))
                else:
                    with self.assertRaises(ValueError):
                        await c.execute("GETBULK", [SYS], emit)

    async def test_all_usm_modes_and_algorithms(self):
        self.assertEqual(set(HASHES), set(AUTH))
        self.assertEqual(set(CIPHERS), set(PRIV))
        cases = [("reader", "noAuthNoPriv", "SHA-256", "AES-128")]
        cases += [(f"auth{i}", "authNoPriv", name, "AES-128") for i,name in enumerate(HASHES)]
        cases += [(f"priv{i}", "authPriv", "SHA-256", name) for i,name in enumerate(CIPHERS)]
        cases += [(f"short{i}", "authPriv", "SHA-1 (legacy)", name) for i,name in enumerate(CIPHERS) if i>=2]
        for user, level, auth, priv in cases:
            with self.subTest(auth=auth, privacy=priv, level=level):
                c = self.client(version="v3", username=user, level=level, auth=auth, privacy=priv,
                                auth_password="auth-test-only", priv_password="priv-test-only")
                rows = []
                self.assertEqual(await c.execute("GET",[oid_parts(SYS_DESCR)],lambda p,_: rows.extend(p)), 1)
                self.assertIn("SNMP4J", rows[0].value)
                self.assertTrue(any(f.get("engine_id") == IDENTITY for f in self.trace))
                c.close()

    async def test_v3_commands_and_context(self):
        c = self.client(version="v3",username="priv1",level="authPriv",auth_password="auth-test-only",
                        priv_password="priv-test-only",context="bench",context_engine=IDENTITY)
        emit = lambda page, ms: None
        self.assertEqual(await c.execute("GETNEXT",[SYS],emit),1)
        self.assertEqual(await c.execute("GETBULK",[SYS],emit,repetitions=3),3)
        self.assertEqual(await c.execute("WALK",[SYS],emit),7)
        self.assertEqual(await c.execute("BULK WALK",[SYS],emit),7)
        values=[(SYS+(5,0),"OCTET STRING","v3-lab"),(SYS+(6,0),"OCTET STRING","v3-bench")]
        self.assertEqual(await c.execute("SET",[SYS],emit,values=values),2)
        rows=[]
        await c.execute("GET",[v[0] for v in values],lambda page,ms:rows.extend(page))
        self.assertEqual([b.value for b in rows],["v3-lab","v3-bench"])
        for direction in ("TX","RX"):
            self.assertTrue(any(f["direction"]==direction and f.get("level")=="authPriv" and
                                "request_id" in f and "message_id" in f for f in self.trace))

    async def test_ipv6_inform_and_v1_value_limit(self):
        queue=asyncio.Queue()
        receiver=Receiver("::1",0,"loopback-only",[],RECEIVER_ID,queue.put_nowait,self.trace.append,boots=3)
        self.addCleanup(receiver.close)
        port=(await receiver.listen())[1]
        client=self.client(host="::1",port=port,community="loopback-only")
        await client.notify("Inform",oid_parts(COLD_START),123)
        notice=await asyncio.wait_for(queue.get(),2)
        self.assertTrue(notice["acknowledged"])
        self.assertEqual(notice["source"][0],"::1")
        v1=self.client(version="v1")
        with self.assertRaisesRegex(ValueError,"Counter64"):
            await v1.execute("SET",[SYS],lambda *_:None,[(SYS+(5,0),"Counter64","7")])

    async def test_wrong_credentials_and_timeout_retries(self):
        for c in (self.client(community="wrong-test",timeout=.2), self.client(version="v3",username="missing-user"),
                  self.client(version="v3",username="auth3",level="authNoPriv",auth_password="wrong-test-key"),
                  self.client(version="v3",username="priv1",level="authPriv",auth_password="auth-test-only",priv_password="wrong-test-cipher"),
                  self.client(port=1, timeout=.2)):
            self.trace.clear()
            with self.assertRaises(RequestError):
                await c.execute("GET",[SYS],lambda *_: None)
            self.assertGreaterEqual(sum(f["direction"]=="TX" for f in self.trace), 2 if c.device.version!="v3" else 1)
            if c.device.version != "v3":
                self.assertEqual([f["retry"] for f in self.trace if f["direction"]=="TX"], [0,1])
            self.assertNotIn("wrong-test", str(self.trace))
            c.close()

    async def test_engine_boots_time_change_and_rediscovery(self):
        from fieldwork.window import EngineBook
        peer=Peer(boots=9,engine_time=20)
        restart=None
        try:
            c=self.client(port=peer.port,version="v3",username="priv1",level="authPriv",
                          auth_password="auth-test-only",priv_password="priv-test-only")
            async def read():
                return await c.execute("GET",[oid_parts(SYS_DESCR)],lambda *_:None)
            await read()
            self.trace.clear()
            peer.proc.stdin.write("clock 9 3600\n")
            peer.proc.stdin.flush()
            await asyncio.to_thread(peer.wait,"CLOCK")
            self.assertEqual(await read(),1)
            self.assertTrue(any(f.get("report")=="Not In Time Window" for f in self.trace),str(self.trace[-2:]))
            port=peer.port
            peer.close()
            restart=Peer(boots=10,engine_time=4,port=port)
            self.trace.clear()
            self.assertEqual(await read(),1)
            self.assertTrue(any(f.get("boots")==10 for f in self.trace))
            restart.close()
            new_id="80001370050A0B0C0D0E"
            restart=Peer(boots=1,identity=new_id,port=port)
            # Same action as the UI's force-discovery control.
            c.close()
            self.trace.clear()
            self.assertEqual(await read(),1)
            self.assertTrue(any(f.get("discovery") for f in self.trace))
            self.assertTrue(any(f.get("engine_id")==new_id for f in self.trace))
        finally:
            if peer.proc.poll() is None: peer.close()
            if restart and restart.proc.poll() is None: restart.close()

    async def test_two_agents_with_duplicate_engine_id(self):
        from fieldwork.window import EngineBook
        peer=Peer()
        try:
            a=self.client(version="v3",username="reader")
            b=self.client(port=peer.port,version="v3",username="reader")
            result=await asyncio.gather(*[c.execute("GET",[oid_parts(SYS_DESCR)],lambda *_:None) for c in (a,b)])
            self.assertEqual(result,[1,1])
            book=EngineBook()
            for frame in self.trace:
                book.observe(frame)
            self.assertEqual([r["Status"] for r in book.rows()],["Duplicate engine ID"]*2)
        finally:
            peer.close()

    async def test_bounds_cancel_concurrency_large_walk(self):
        c = self.client()
        with self.assertRaisesRegex(RequestError, "non-increasing"):
            await c.execute("WALK",[LAB+(2,)],lambda *_: None)
        self.trace.clear()
        counts = []
        task = asyncio.create_task(c.execute("BULK WALK",[LAB+(1,)],lambda page,ms: counts.append(len(page)),repetitions=100))
        other = self.client()
        await other.execute("GET",[oid_parts(SYS_DESCR)],lambda *_: None)
        self.assertEqual(await task, 20000)
        self.assertEqual(sum(counts), 20000)
        self.assertGreater(len(counts), 1)
        hits = asyncio.Event()
        task = asyncio.create_task(c.execute("WALK", [LAB+(1,)], lambda *_: hits.set()))
        await asyncio.wait_for(hits.wait(), 3)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertIsNone(c.engine)
        self.assertEqual(await c.execute("GET",[oid_parts(SYS_DESCR)],lambda *_:None), 1)

    async def test_traps_and_acknowledged_informs_both_directions(self):
        v3 = replace(self.device, version="v3", username="priv1", level="authPriv",
                     auth_password="auth-test-only", priv_password="priv-test-only")
        received = asyncio.Queue()
        r = Receiver("127.0.0.1",0,"public",[ReceiverUser(v3),ReceiverUser(v3,IDENTITY)],RECEIVER_ID,
                     received.put_nowait, self.trace.append, boots=7)
        self.addCleanup(r.close)
        port = (await r.listen())[1]
        for version, kind in (("v1","Trap"),("v2c","Trap"),("v2c","Inform"),("v3","Trap"),("v3","Inform")):
            with self.subTest(version=version,kind=kind):
                c = Client(replace(v3,version=version), self.trace.append, identity="80001370050403020100",boots=6)
                self.clients.append(c)
                await c.notify(kind,oid_parts(COLD_START),123,[(SYS+(5,0),"OCTET STRING","notification")])
                self.assertIn(kind.upper(), await asyncio.to_thread(self.peer.wait,"EVENT"))
                self.peer.send(version,kind,port)
                try:
                    notice = await asyncio.wait_for(received.get(), 6)
                except TimeoutError:
                    self.fail(str([{k:f.get(k) for k in ("direction","pdu","engine_id","issue","report","discovery")} for f in self.trace[-8:]]))
                self.assertEqual((notice["version"],notice["kind"]), (version,kind))
                self.assertEqual(notice["bindings"][-1].value, "peer-notification")
                if version == "v1":
                    self.assertEqual((notice["generic"],notice["specific"],notice["agent"]), (6,9,"127.0.0.1"))
                if version == "v3":
                    self.assertEqual(notice["engine_id"], RECEIVER_ID if kind=="Inform" else IDENTITY)
                self.assertEqual(notice["acknowledged"], True if kind=="Inform" else None)
                if kind=="Inform":
                    exchange=[f for f in self.trace if f.get("request_id")==notice["request_id"] and
                              ((f["direction"]=="RX" and f["destination"][1]==port) or
                               (f["direction"]=="TX" and f["source"][1]==port))]
                    self.assertEqual([f["direction"] for f in exchange],["RX","TX"])
                self.assertIn("ACK" if kind=="Inform" else "TRAP", await asyncio.to_thread(self.peer.wait,"SENT"))
                c.close()

