"""Bounded UDP fault fixture. Encoding/decoding is exclusively pyasn1/PySNMP.

This is deliberately not an independent protocol implementation. Interoperability
evidence comes separately from the SNMP4J peer and AuditClient.java.
"""
import asyncio
from pathlib import Path
import socket
import time
from pyasn1.codec.ber import decoder, encoder
from pysnmp.proto import api
from pysnmp.proto.api import v2c
from fieldwork.diagnostics import write_pcap
from fieldwork.domain import now


class FaultAgent(asyncio.DatagramProtocol):
    def __init__(self, handler):
        self.handler = handler
        self.frames = []
        self.requests = []
        self.timers = []
        self.errors = []

    async def start(self,host="127.0.0.1"):
        self.transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
            lambda: self, local_addr=(host, 0), family=socket.AF_INET6 if ":" in host else socket.AF_INET)
        self.local = self.transport.get_extra_info("sockname")
        self.port = self.local[1]
        return self

    def record(self, data, source, destination):
        if len(self.frames) >= 512:
            raise RuntimeError("Audit fixture frame limit exceeded")
        self.frames.append({"epoch": time.time(), "timestamp": now(),
                            "source": source[:2], "destination": destination[:2], "_raw": data})

    def datagram_received(self, data, address):
        try:
            self.record(data, address, self.local)
            mod=api.PROTOCOL_MODULES[int(api.verdec.decode_message_version(data))]
            msg, rest = decoder.decode(data, asn1Spec=mod.Message())
            if rest:
                raise ValueError("Unexpected request tail")
            pdu = mod.apiMessage.get_pdu(msg)
            self.requests.append(pdu)
            self.handler(self, msg, pdu, address)
        except Exception as exc:
            self.errors.append(repr(exc))

    def send(self, data, address, delay=0, transport=None):
        transport = transport or self.transport
        def deliver():
            self.record(data, transport.get_extra_info("sockname"), address)
            transport.sendto(data, address)
        if delay:
            self.timers.append(asyncio.get_running_loop().call_later(delay, deliver))
        else:
            deliver()

    def reply(self, msg, pdu, address, bindings=None, status=0, index=0,
              request_id=None, community=None, delay=0, transport=None):
        mod=api.PROTOCOL_MODULES[int(v2c.apiMessage.get_version(msg))]
        response = mod.apiPDU.get_response(pdu)
        mod.apiPDU.set_error_status(response, status)
        mod.apiPDU.set_error_index(response, index)
        mod.apiPDU.set_varbinds(response, mod.apiPDU.get_varbinds(pdu) if bindings is None else bindings)
        if request_id is not None:
            mod.apiPDU.set_request_id(response, request_id)
        result = mod.Message()
        mod.apiMessage.set_defaults(result)
        mod.apiMessage.set_community(result, community if community is not None else mod.apiMessage.get_community(msg))
        mod.apiMessage.set_pdu(result, response)
        self.send(encoder.encode(result), address, delay, transport)

    def close(self, path=None):
        for timer in self.timers:
            timer.cancel()
        self.transport.close()
        if path:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            write_pcap(path, self.frames)
