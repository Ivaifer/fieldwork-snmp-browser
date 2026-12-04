"""One asyncio loop owns the sockets, engines, request caches and receiver."""
from .i18n import t
import asyncio
import copy
from collections import OrderedDict
from contextlib import contextmanager, nullcontext
import ipaddress
from dataclasses import dataclass
import socket
import time

from pysnmp.carrier.asyncio.dgram import udp, udp6
from pysnmp.entity import config
from pysnmp.entity.rfc3413 import cmdgen, ntforg, ntfrcv
from pysnmp.hlapi.v3arch import asyncio as snmp
from pysnmp.hlapi.v3arch.asyncio.lcd import CommandGeneratorLcdConfigurator
from pysnmp.proto.api import v2c
from pysnmp.proto import errind, rfc1902 as smi, rfc1905 as errors

from .diagnostics import Monitor, REPORTS
from .domain import (
    Binding, Device, END_TAGS, LEVELS, TRAP_COMMUNITY, TRAP_OID, UPTIME, dotted, engine_bytes,
    oid_parts, typed
)

class RequestError(Exception):
    pass


class OperationResult(int):
    def __new__(cls, count, complete=True, reason="response"):
        result=super().__new__(cls,count)
        result.complete,result.reason=complete,reason
        return result


class IncompleteWalk(RequestError):
    def __init__(self, count, reason, detail=""):
        self.result=OperationResult(count,False,reason)
        super().__init__(t("walk.incomplete",reason=t("walk.reason."+reason),detail=detail))


def endpoint_key(address):
    host=str(address[0])
    host,_,zone=host.partition("%")
    ip=ipaddress.ip_address(host)
    scope=address[3] if len(address)>3 else 0
    if zone and not scope:
        scope=int(zone) if zone.isdecimal() else socket.if_nametoindex(zone)
    if isinstance(ip,ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip=ip.ipv4_mapped
    return ip,int(address[1]),scope if ip.version==6 and (ip.is_link_local or ip.is_multicast) else 0


class ObservedTransport:
    """Bracket dispatcher delivery so the decrypted PDU and its UDP frame stay paired."""
    def send_message(self, data, address):
        super().send_message(data, address)
        self.monitor.sent(data, self.local, address)

    def datagram_received(self, data, address):
        monitor = self.monitor
        frame = monitor.frame(data, self.local, address, False)
        if getattr(self,"peer",None) is not None and endpoint_key(address)!=self.peer:
            frame["issue"]="Discarded response from an unexpected UDP endpoint."
            monitor.emit(frame)
            return
        last_tx = monitor.started
        monitor.incoming, monitor.accepted, monitor.ack = frame, False, False
        before = [int(node.syntax) for node in self.usm_stats]
        try:
            if self._callback_function is not None:
                with self.prepare_packet(frame):
                    self._callback_function(self, address, data)
        except Exception as exc:
            frame["issue"] = f"SNMP processing failed ({type(exc).__name__})."
        finally:
            if frame.get("version") == "v3":
                for idx, node in enumerate(self.usm_stats):
                    if int(node.syntax) != before[idx] and not (idx == 3 and frame.get("discovery")):
                        frame["issue"] = REPORTS[idx+1]
            if self.listening and not monitor.accepted and not frame.get("discovery") and not frame.get("issue"):
                frame["issue"] = "Dropped by the SNMP engine. Check community, user and security level."
            if last_tx and not self.listening:
                # Based on the last datagram transmit, including retransmissions.
                frame["rtt_ms"] = round((time.monotonic()-last_tx)*1000, 2)
            if frame.get("issue"):
                monitor.last_problem = frame["issue"]
            monitor.finish_receive(frame)


class Udp4(ObservedTransport, udp.UdpAsyncioTransport):
    pass


class Udp6(ObservedTransport, udp6.Udp6AsyncioTransport):
    pass


async def bind_engine(engine, family, address, monitor, listening=False, prepare_packet=nullcontext):
    cls, domain = (Udp6, udp6.DOMAIN_NAME) if family == socket.AF_INET6 else (Udp4, udp.DOMAIN_NAME)
    sock = socket.socket(family, socket.SOCK_DGRAM)
    transport = cls()
    try:
        if listening and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(address)
        sock.setblocking(False)
        transport.local = sock.getsockname()
        transport.listening = listening
        transport.monitor = monitor
        transport.prepare_packet = prepare_packet
        transport.usm_stats = engine.get_mib_builder().import_symbols("__SNMP-USER-BASED-SM-MIB",
            "usmStatsUnsupportedSecLevels", "usmStatsNotInTimeWindows", "usmStatsUnknownUserNames",
            "usmStatsUnknownEngineIDs", "usmStatsWrongDigests", "usmStatsDecryptionErrors")
        config.add_transport(engine, domain, transport)
        monitor.attach(engine)
        await asyncio.get_running_loop().create_datagram_endpoint(lambda: transport, sock=sock)
        return transport
    except BaseException:
        sock.close()
        engine.close_dispatcher()
        raise


def authoritative_engine(identity=None, boots=None):
    if identity and boots is not None:
        # The portable workspace owns the monotonic boots counter. Initialize
        # the library's public engine identity and its corresponding MIB scalar.
        engine = snmp.SnmpEngine()
        name, = engine.get_mib_builder().import_symbols("__SNMP-FRAMEWORK-MIB", "snmpEngineID")
        name.syntax = name.syntax.clone(engine_bytes(identity))
        engine.snmpEngineID = name.syntax
        node, = engine.get_mib_builder().import_symbols("__SNMP-FRAMEWORK-MIB", "snmpEngineBoots")
        node.syntax = node.syntax.clone(boots)
        return engine
    return snmp.SnmpEngine(engine_bytes(identity) if identity else None)


class Client:
    def __init__(self, device, trace=lambda _: None, capture=lambda: False, identity=None, boots=None):
        self.device = device.validate()
        self.monitor = Monitor(trace, capture, device.redact)
        self.identity, self.boots = identity, boots
        self.engine = None
        self.last_outcome="not_sent"

    async def open(self):
        if self.engine is not None:
            return self
        loop = asyncio.get_running_loop()
        try:
            infos = await loop.getaddrinfo(self.device.host.strip("[]"), self.device.port, type=socket.SOCK_DGRAM)
            family, _, _, _, remote = infos[0]
            # Bind to the interface selected by the OS, so PCAP has the actual local address.
            with socket.socket(family, socket.SOCK_DGRAM) as route:
                route.connect(remote)
                local = list(route.getsockname())
                local[1] = 0
            engine = authoritative_engine(self.identity, self.boots)
            try:
                transport=await bind_engine(engine, family, tuple(local), self.monitor)
                transport.peer=endpoint_key(remote)
                target_cls = snmp.Udp6TransportTarget if family == socket.AF_INET6 else snmp.UdpTransportTarget
                host=remote[0]
                if family==socket.AF_INET6 and remote[3] and "%" not in host:
                    host=f"{host}%{remote[3]}"
                target = await target_cls.create((host,remote[1]), timeout=self.device.timeout, retries=self.device.retries)
                self.context = self.device.context_data()
                self.target_name, _ = CommandGeneratorLcdConfigurator().configure(
                    engine, self.device.credentials(), target, self.context.contextName)
                write_target=copy.copy(target)
                write_target.retries=self.device.set_retries
                self.set_target_name,_=CommandGeneratorLcdConfigurator().configure(
                    engine,self.device.credentials(),write_target,self.context.contextName)
            except BaseException:
                engine.close_dispatcher()
                raise
            self.engine = engine
        except OSError as exc:
            raise RequestError(t("error.reach",host=self.device.host,port=self.device.port,detail=str(exc))) from None
        except Exception as exc:
            raise RequestError(t("error.protocol",detail=self.device.redact(str(exc)))) from None
        return self

    def close(self):
        if self.engine is not None:
            self.engine.close_dispatcher()
            self.engine = None

    async def exchange(self, pdu, notification=False):
        is_set=pdu.tagSet==v2c.SetRequestPDU.tagSet
        self.last_outcome="not_sent"
        await self.open()
        future = asyncio.get_running_loop().create_future()
        self.monitor.begin_exchange()

        def complete(engine, handle, error, reply, context):
            if not future.done():
                future.set_result((error, reply))

        sender = ntforg.NotificationOriginator() if notification else cmdgen.CommandGenerator()
        try:
            handle = sender.send_pdu(self.engine, self.set_target_name if is_set else self.target_name, self.context.contextEngineId, self.context.contextName,
                                     pdu, complete, None)
            if notification and handle is None:
                return None
            retries=self.device.set_retries if is_set else self.device.retries
            deadline = 5 + (retries+1) * self.device.timeout * (4 if self.device.version == "v3" else 1)
            error, reply = await asyncio.wait_for(future, deadline)
        except TimeoutError:
            self.close()
            if is_set and self.monitor.set_attempts:
                raise self.unknown_set(t('error.deadline')) from None
            raise RequestError(t('error.deadline')) from None
        except asyncio.CancelledError:
            # Terminate the library's pending retry timers as well as our awaiter.
            self.close()
            if is_set and self.monitor.set_attempts:
                raise self.unknown_set(t("status.stopped")) from None
            raise
        except Exception as exc:
            if is_set and self.monitor.set_attempts:
                raise self.unknown_set(self.device.redact(str(exc))) from None
            raise RequestError(t("error.protocol",detail=self.device.redact(str(exc)))) from None
        if error:
            if is_set and self.monitor.set_attempts:
                raise self.unknown_set(self.monitor.last_problem or self.device.redact(str(error)))
            if error == errind.requestTimedOut:
                detail = self.monitor.last_problem or t("error.check")
                raise RequestError(t("error.timeout",host=self.device.host,port=self.device.port,detail=detail))
            raise RequestError(t("error.protocol",detail=self.device.redact(str(error))))
        self.last_outcome="agent_error" if reply is not None and int(v2c.apiPDU.get_error_status(reply)) else "confirmed"
        return reply

    def unknown_set(self,detail):
        self.last_outcome="unknown"
        error=RequestError(t("set.unknown",attempts=self.monitor.set_attempts,detail=detail))
        error.outcome="unknown"
        return error

    async def request(self, operation, bindings, non_repeaters=0, repetitions=25):
        if operation == "GETBULK" and self.device.version == "v1":
            raise ValueError(t('error.bulk_v1'))
        if not bindings:
            raise ValueError(t('error.oid'))
        constructors = {"GET": v2c.GetRequestPDU, "GETNEXT": v2c.GetNextRequestPDU,
                        "SET": v2c.SetRequestPDU, "GETBULK": v2c.GetBulkRequestPDU}
        pdu = constructors[operation]()
        api = v2c.apiBulkPDU if operation == "GETBULK" else v2c.apiPDU
        api.set_defaults(pdu)
        if operation == "GETBULK":
            if not 0 <= non_repeaters <= 65535 or not 0 <= repetitions <= 512:
                raise ValueError(t('error.bulk_range'))
            api.set_non_repeaters(pdu, non_repeaters)
            api.set_max_repetitions(pdu, repetitions)
        api.set_varbinds(pdu, bindings)
        start = time.monotonic()
        reply = await self.exchange(pdu)
        status = v2c.apiPDU.get_error_status(reply)
        index = int(v2c.apiPDU.get_error_index(reply, muteErrors=True))
        return int(status), status.prettyPrint(), index, v2c.apiPDU.get_varbinds(reply), (time.monotonic()-start)*1000

    async def execute(self, operation, roots, emit, values=(), non_repeaters=0, repetitions=25,
                      max_oids=100000,max_seconds=900):
        if operation=="SET":
            self.last_outcome="not_sent"
        walk = operation in ("WALK", "BULK WALK", "TABLE VIEW")
        if not roots or (walk and len(roots) != 1):
            raise ValueError(t('error.walk_root'))
        base = roots[0]
        cursor, total = base, 0
        op = operation
        if walk:
            op = "GETNEXT" if operation == "WALK" or (operation == "TABLE VIEW" and self.device.version == "v1") else "GETBULK"
            if op=="GETBULK" and repetitions<1:
                raise ValueError(t("walk.positive"))
            if max_oids<1 or max_seconds<=0:
                raise ValueError(t("walk.limits_invalid"))
        if operation == "SET":
            if not values:
                raise ValueError(t('error.at_least_set'))
            bindings = [(oid, typed(kind, text, self.device.version)) for oid, kind, text in values]
        else:
            bindings = [(oid, v2c.Null("")) for oid in roots]
        started=time.monotonic()
        reason="response"
        while True:
            try:
                call=self.request(op, bindings, 0 if walk else non_repeaters, repetitions)
                if walk:
                    remaining=max_seconds-(time.monotonic()-started)
                    status,message,index,response,elapsed=await asyncio.wait_for(call,max(.001,remaining))
                else:
                    status,message,index,response,elapsed=await call
            except TimeoutError:
                raise IncompleteWalk(total,"time_limit") from None
            if status:
                if walk and self.device.version == "v1" and status == 2:
                    reason="v1_end"
                    break
                if 0<index<=len(bindings):
                    raise RequestError(t("error.pdu_index",status=message,index=index,oid=f" ({dotted(bindings[index-1][0])})"))
                raise RequestError(t("error.pdu_general",status=message,index=index))
            page, ended = [], False
            for name, value in response:
                oid = tuple(name)
                if walk:
                    if value.tagSet==errors.EndOfMibView.tagSet or oid[:len(base)] != base:
                        ended = True
                        reason="end_of_mib" if value.tagSet in END_TAGS else "subtree"
                        break
                    if value.tagSet in END_TAGS:
                        if page:
                            emit(page,elapsed)
                            total+=len(page)
                        raise IncompleteWalk(total,"exception",value.prettyPrint())
                    if oid <= cursor:
                        if page:
                            emit(page, elapsed)
                        raise RequestError(t("error.order",oid=dotted(oid),previous=dotted(cursor)))
                    cursor = oid
                page.append(Binding.from_wire(name, value))
                if walk and total+len(page)>=max_oids:
                    emit(page,elapsed)
                    total+=len(page)
                    raise IncompleteWalk(total,"oid_limit")
            if page:
                emit(page, elapsed)
                total += len(page)
            if walk and not ended and not page:
                raise IncompleteWalk(total,"empty")
            if not walk or ended:
                break
            bindings = [(cursor, v2c.Null(""))]
            try:
                await asyncio.sleep(0)
            except asyncio.CancelledError:
                self.close()
                raise
        return OperationResult(total,True,reason)

    async def notify(self, kind, oid, uptime, values=(), agent="0.0.0.0", enterprise=""):
        if kind not in ("Trap", "Inform") or (self.device.version == "v1" and kind == "Inform"):
            raise ValueError(t('error.inform_v1'))
        pdu = v2c.InformRequestPDU() if kind == "Inform" else v2c.SNMPv2TrapPDU()
        v2c.apiPDU.set_defaults(pdu)
        bindings = [(oid_parts(UPTIME), typed("TimeTicks", str(uptime))), (oid_parts(TRAP_OID), smi.ObjectIdentifier(oid))]
        if self.device.version == "v1":
            bindings.append((v2c.apiTrapPDU.snmpTrapAddress, typed("IpAddress", agent)))
            if enterprise:
                bindings.append((v2c.apiTrapPDU.snmpTrapEnterprise, typed("OBJECT IDENTIFIER", enterprise)))
        reserved = {tuple(n) for n, _ in bindings}
        for name, typ, val in values:
            if tuple(name) in reserved:
                raise ValueError(t('error.duplicate_binding'))
            bindings.append((name, typed(typ, val, self.device.version)))
        v2c.apiPDU.set_varbinds(pdu, bindings)
        start = time.monotonic()
        reply = await self.exchange(pdu, notification=True)
        if reply is not None:
            status = v2c.apiPDU.get_error_status(reply)
            if int(status):
                raise RequestError(t("error.inform_reply",status=status.prettyPrint(),index=int(v2c.apiPDU.get_error_index(reply))))
        return (time.monotonic()-start)*1000


@dataclass
class ReceiverUser:
    device: Device
    peer_engine: str = ""


class CheckedReceiver(ntfrcv.NotificationReceiver):
    def __init__(self, owner):
        self.owner = owner
        super().__init__(owner.engine, owner.received)

    def process_pdu(self, engine, model, security_model, name, level, context_id, context, version, pdu, size, reference):
        frame = self.owner.monitor.incoming
        if int(model) == 3:
            is_inform = pdu.tagSet == v2c.InformRequestPDU.tagSet
            username = bytes(name).decode("utf-8", "replace")
            engine_id = frame.get("engine_id", "")
            default_level = self.owner.allowed.get((username, ""))
            expected = default_level if is_inform else self.owner.allowed.get((username, engine_id), default_level)
            if expected != LEVELS[int(level)-1] or (is_inform and engine_id != self.owner.identity):
                frame["issue"] = "Unconfigured authoritative engine, username or security level."
                return
        return super().process_pdu(engine, model, security_model, name, level, context_id, context, version, pdu, size, reference)


class Receiver:
    MAX_DYNAMIC_USERS = 256

    def __init__(self, host, port, community, users, identity, on_notice, trace=lambda _: None, capture=lambda: False, boots=None):
        self.host, self.port, self.community = host, port, community
        self.users, self.identity, self.boots = users, bytes(engine_bytes(identity)).hex().upper(), boots
        self.on_notice, self.engine, self.allowed = on_notice, None, {}
        self.templates = {}
        self.dynamic_users = OrderedDict()
        def redact(text):
            for profile in users:
                text = profile.device.redact(text)
            return text.replace(community, "[redacted]") if community else text
        self.monitor = Monitor(trace, capture, redact)

    async def listen(self):
        if self.engine:
            raise ValueError(t('error.already_listening'))
        if not self.community and not self.users:
            raise ValueError(t('error.receiver_auth'))
        self.engine = authoritative_engine(self.identity, self.boots)
        try:
            if self.community:
                config.add_v1_system(self.engine, "receiver-community", self.community)
            registered = {}
            for profile in self.users:
                device = profile.device
                user = device.credentials()
                eid = engine_bytes(profile.peer_engine)
                engine_id = bytes(eid).hex().upper() if eid is not None else ""
                if engine_id == "0000000000":
                    raise ValueError(t("error.reserved_sender_engine"))
                key = (device.username, engine_id)
                protocols = (user.authentication_protocol, user.authentication_key, user.privacy_protocol, user.privacy_key)
                if key in registered and registered[key] != protocols:
                    raise ValueError(t('error.conflict'))
                registered[key] = protocols
                self.allowed[key] = device.level
            for (username, engine_id), protocols in registered.items():
                if engine_id == self.identity and (username, "") in registered:
                    if protocols != registered[username, ""]:
                        raise ValueError(t("error.conflict"))
                    continue
                config.add_v3_user(self.engine, username, *protocols, securityEngineId=engine_bytes(engine_id))
                if not engine_id:
                    auth, auth_key, priv, priv_key = protocols
                    self.templates[username] = (
                        auth, config.AUTH_SERVICES[auth].hash_passphrase(smi.OctetString(auth_key or b"")),
                        priv, config.PRIV_SERVICES[priv].hash_passphrase(auth, smi.OctetString(priv_key or b"")),
                    )
            addr = (await asyncio.get_running_loop().getaddrinfo(self.host, self.port, type=socket.SOCK_DGRAM))[0]
            self.handler = CheckedReceiver(self)
            self.socket = await bind_engine(self.engine, addr[0], addr[4], self.monitor, True, self.prepare_packet)
            return self.socket.local
        except BaseException:
            self.close()
            raise

    @contextmanager
    def prepare_packet(self, frame):
        # USM validates the datagram after this hook. Localize credentials for
        # the claimed sender, then keep the row only for an accepted Trap.
        username, engine_id = frame.get("username"), frame.get("engine_id", "")
        key = (username, engine_id)
        if (frame.get("issue") or username not in self.templates or key in self.allowed or
                engine_id in ("", self.identity, "0000000000") or not 10 <= len(engine_id) <= 64 or
                frame.get("level") != self.allowed[username, ""]):
            yield
            return
        new = key not in self.dynamic_users
        if new:
            config.add_v3_user(self.engine, username, *self.templates[username], securityEngineId=engine_bytes(engine_id),
                               authKeyType=config.USM_KEY_TYPE_MASTER, privKeyType=config.USM_KEY_TYPE_MASTER)
        try:
            yield
        finally:
            if self.monitor.accepted and frame.get("pdu") == "SNMPv2TrapPDU" and not frame.get("issue"):
                self.dynamic_users[key] = None
                self.dynamic_users.move_to_end(key)
                if len(self.dynamic_users) > self.MAX_DYNAMIC_USERS:
                    old_user, old_engine = self.dynamic_users.popitem(last=False)[0]
                    config.delete_v3_user(self.engine, old_user, engine_bytes(old_engine))
            elif new:
                config.delete_v3_user(self.engine, username, engine_bytes(engine_id))

    def received(self, engine, reference, context_id, context_name, pairs, cb_ctx):
        frame = self.monitor.incoming
        bindings = [Binding.from_wire(n, v) for n, v in pairs if dotted(n) != TRAP_COMMUNITY]
        values = {dotted(b.oid): b for b in bindings}
        inform = frame.get("pdu") == "InformRequestPDU"
        record = {k: v for k, v in frame.items() if k not in ("_raw", "varbinds")}
        record.update(kind="Inform" if inform else "Trap", acknowledged=self.monitor.ack if inform else None,
                      notification=values[TRAP_OID].value if TRAP_OID in values else "",
                      uptime=values[UPTIME].value if UPTIME in values else "", bindings=bindings,
                      identity=frame.get("username") if frame["version"] == "v3" else self.community,
                      context=bytes(context_name).decode("utf-8", "replace"))
        self.on_notice(record)

    def close(self):
        if self.engine:
            self.engine.close_dispatcher()
            self.engine = None
        self.allowed.clear()
        self.templates.clear()
        self.dynamic_users.clear()

