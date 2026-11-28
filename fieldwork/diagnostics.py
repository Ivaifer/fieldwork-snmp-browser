"""UDP observation and PCAP export. The SNMP and BER parsers belong to PySNMP/pyasn1."""
import ipaddress
import struct
import time
from pathlib import Path

from pyasn1.codec.ber import decoder
from pysnmp.proto import api
from pysnmp.proto.api import v1, v2c
from pysnmp.proto.mpmod.rfc3412 import SNMPv3Message
from pysnmp.proto.secmod.rfc3414.service import UsmSecurityParameters

from .domain import Binding, LEVELS, TRAP_COMMUNITY, dotted, now

REPORTS = dict(enumerate(("Unsupported Security Level", "Not In Time Window", "Unknown User Name",
                         "Unknown Engine ID", "Wrong Digest", "Decryption Error"), start=1))
USM_STATS = (1, 3, 6, 1, 6, 3, 15, 1, 1)
USM_USER = (1, 3, 6, 1, 6, 3, 15, 1, 2, 2, 1)
COMMUNITY_COLUMN = (1, 3, 6, 1, 6, 3, 18, 1, 1, 1, 2)


def describe_pdu(pdu, redact=str):
    kind = type(pdu).__name__
    result = {"pdu": kind}
    if pdu.tagSet == v1.TrapPDU.tagSet:
        trap = v1.apiTrapPDU
        result.update(enterprise=dotted(trap.get_enterprise(pdu)), generic=int(trap.get_generic_trap(pdu)),
                      specific=int(trap.get_specific_trap(pdu)), agent=trap.get_agent_address(pdu).prettyPrint(),
                      uptime=int(trap.get_timestamp(pdu)))
        bindings = trap.get_varbinds(pdu)
    else:
        result["request_id"] = int(v2c.apiPDU.get_request_id(pdu))
        if pdu.tagSet == v2c.GetBulkRequestPDU.tagSet:
            result.update(non_repeaters=int(v2c.apiBulkPDU.get_non_repeaters(pdu)),
                          max_repetitions=int(v2c.apiBulkPDU.get_max_repetitions(pdu)))
        else:
            status = v2c.apiPDU.get_error_status(pdu)
            result.update(error_status=status.prettyPrint(), error_index=int(v2c.apiPDU.get_error_index(pdu, muteErrors=True)))
        bindings = v2c.apiPDU.get_varbinds(pdu)
    values = []
    for oid, value in bindings:
        name = tuple(oid)
        secret = (dotted(name) == TRAP_COMMUNITY or name[:len(COMMUNITY_COLUMN)] == COMMUNITY_COLUMN or
                  (name[:len(USM_USER)] == USM_USER and name[len(USM_USER):len(USM_USER)+1] in ((6,), (7,), (9,), (10,))))
        binding = Binding.from_wire(name, value)
        values.append([dotted(name), binding.type, "[redacted]" if secret else redact(binding.value)])
        if kind == "ReportPDU" and name[:-2] == USM_STATS:
            result["report"] = REPORTS.get(name[-2], "USM report")
    result["varbinds"] = values
    return result


def inspect_datagram(data, redact=str):
    version = int(api.verdec.decode_message_version(data))
    if version in (0, 1):
        mod = api.PROTOCOL_MODULES[version]
        msg, extra = decoder.decode(data, asn1Spec=mod.Message())
        if extra:
            raise ValueError("Trailing bytes after the SNMP message.")
        return {"version": ("v1", "v2c")[version], **describe_pdu(mod.apiMessage.get_pdu(msg), redact)}
    if version != 3:
        raise ValueError("Unsupported SNMP version.")
    msg, extra = decoder.decode(data, asn1Spec=SNMPv3Message())
    if extra:
        raise ValueError("Trailing bytes after the SNMP message.")
    usm, _ = decoder.decode(bytes(msg["msgSecurityParameters"]), asn1Spec=UsmSecurityParameters())
    flags = bytes(msg["msgGlobalData"]["msgFlags"])[0] & 3
    info = {"version": "v3", "message_id": int(msg["msgGlobalData"]["msgID"]),
            "engine_id": bytes(usm[0]).hex().upper(), "boots": int(usm[1]), "engine_time": int(usm[2]),
            "username": bytes(usm[3]).decode("utf-8", "replace"), "level": {0:LEVELS[0],1:LEVELS[1],3:LEVELS[2]}.get(flags, "invalid")}
    if msg["msgData"].getName() == "plaintext":
        scoped = msg["msgData"].getComponent()
        info.update(describe_pdu(scoped["data"].getComponent(), redact))
    else:
        info["pdu"] = "Encrypted scoped PDU"
    if not info["engine_id"] and not info["username"]:
        info["discovery"] = "Engine discovery probe"
    return info


class Monitor:
    def __init__(self, emit, capture, redact=str):
        self.emit, self.capture, self.redact = emit, capture, redact
        self.incoming = None
        self.pending_responses = []
        self.outgoing_pdu = None
        self.sends = 0
        self.started = 0
        self.repeats = 0
        self.accepted = False
        self.ack = False
        self.last_problem = ""
        self.last_key = None
        self.tracking_request = False
        self.set_attempts = 0

    def begin_exchange(self):
        self.tracking_request = True
        self.last_problem = ""
        self.last_key = None
        self.repeats = 0
        self.set_attempts = 0

    def frame(self, data, local, remote, outgoing):
        src, dst = (local, remote) if outgoing else (remote, local)
        frame = {"timestamp": now(), "epoch": time.time(), "direction": "TX" if outgoing else "RX",
                 "source": list(src[:2]), "destination": list(dst[:2]), "bytes": len(data)}
        try:
            frame.update(inspect_datagram(data, self.redact))
        except Exception:
            frame.update(pdu="Malformed datagram", issue="Invalid SNMP message or BER encoding")
        if self.capture():
            frame["_raw"] = bytes(data)
        return frame

    def observe(self, engine, point, data, context):
        if "receiveMessage" in point:
            if self.incoming is not None:
                self.accepted = True
                if self.incoming.get("pdu") == "Encrypted scoped PDU":
                    self.incoming.update(describe_pdu(data["pdu"], self.redact))
        else:
            self.outgoing_pdu = data["pdu"]

    def attach(self, engine):
        engine.observer.register_observer(self.observe, "rfc3412.sendPdu", "rfc3412.returnResponsePdu",
                                          "rfc3412.receiveMessage:request", "rfc3412.receiveMessage:response")

    def sent(self, data, local, remote):
        self.sends += 1
        frame = self.frame(data, local, remote, True)
        if frame.get("pdu") == "Encrypted scoped PDU" and self.outgoing_pdu is not None:
            frame.update(describe_pdu(self.outgoing_pdu, self.redact))
        self.outgoing_pdu = None
        if frame.get("pdu") == "SetRequestPDU" and not frame.get("discovery"):
            self.set_attempts += 1
        if self.incoming is not None and frame.get("pdu") in ("ResponsePDU", "GetResponsePDU"):
            self.ack = True
        if self.tracking_request:
            # Libraries may allocate fresh wire IDs on retry. Each client sends one
            # application PDU at a time, with a separate discovery exchange for v3.
            key = (frame.get("pdu"), bool(frame.get("discovery")))
            self.repeats = self.repeats + 1 if key == self.last_key else 0
            self.last_key = key
            frame["retry"] = self.repeats
        self.started = time.monotonic()
        if self.incoming is None:
            self.emit(frame)
        else:
            # A response can be sent inside the receive callback, before the
            # incoming frame has its decrypted metadata and acknowledgement.
            self.pending_responses.append(frame)

    def finish_receive(self, frame):
        self.incoming = None
        self.emit(frame)
        for response in self.pending_responses:
            self.emit(response)
        self.pending_responses.clear()


def checksum(data):
    if len(data) % 2:
        data += b"\x00"
    total = sum(struct.unpack(f"!{len(data)//2}H", data))
    while total >> 16:
        total = (total & 65535) + (total >> 16)
    return (~total) & 65535


def write_pcap(path, frames):
    """DLT_RAW; preserve UDP payloads and times, synthesize valid IP/UDP headers."""
    count = 0
    with Path(path).open("wb") as out:
        out.write(struct.pack("<IHHIIII", 0xa1b2c3d4, 2, 4, 0, 0, 65535+40, 101))
        for frame in frames:
            if "_raw" not in frame:
                continue
            data = frame["_raw"]
            (s, sp), (d, dp) = frame["source"], frame["destination"]
            src, dst = ipaddress.ip_address(s.split("%")[0]), ipaddress.ip_address(d.split("%")[0])
            size = len(data) + 8
            udp = struct.pack("!HHHH", sp, dp, size, 0)
            if src.version == 4:
                header = struct.pack("!BBHHHBBH4s4s", 0x45, 0, size+20, 0, 0, 64, 17, 0, src.packed, dst.packed)
                header = header[:10] + struct.pack("!H", checksum(header)) + header[12:]
                pseudo = src.packed + dst.packed + struct.pack("!BBH", 0, 17, size)
            else:
                header = struct.pack("!IHBB16s16s", 6<<28, size, 17, 64, src.packed, dst.packed)
                pseudo = src.packed + dst.packed + struct.pack("!I3xB", size, 17)
            packet = header + udp[:6] + struct.pack("!H", checksum(pseudo+udp+data) or 65535) + data
            stamp = int(frame["epoch"] * 1_000_000)
            out.write(struct.pack("<IIII", stamp//1_000_000, stamp%1_000_000, len(packet), len(packet)))
            out.write(packet)
            count += 1
    return count

