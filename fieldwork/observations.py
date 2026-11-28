"""Typed observations shared by the browser, polling and snapshot comparison."""
from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
import time

from .domain import Binding, dotted, now, oid_parts
from .i18n import t
from .network import RequestError
from .storage import atomic_write, dpapi


UPTIME = oid_parts("1.3.6.1.2.1.1.3.0")
IF_ENTRY = oid_parts("1.3.6.1.2.1.2.2.1")
IFX_ENTRY = oid_parts("1.3.6.1.2.1.31.1.1.1")
COUNTERS = {"Counter32": 32, "Counter64": 64}
EXCEPTIONS = {"NoSuchObject", "NoSuchInstance", "EndOfMibView"}
SNAPSHOT_LIMIT = 100_000
SNAPSHOT_BYTES = 64 * 1024 * 1024
SNAPSHOT_MAGIC = b"FWSNAP1\0"


def endpoint(device):
    host = device.host.strip("[]")
    return f"[{host}]:{device.port}" if ":" in host else f"{host}:{device.port}"


def interface_discontinuity(oid):
    for entry in (IF_ENTRY, IFX_ENTRY):
        if oid[:len(entry)] == entry and len(oid) == len(entry) + 2:
            return IFX_ENTRY + (19, oid[-1])
    return None


@dataclass(slots=True)
class Sample:
    timestamp: str
    at: float
    binding: Binding | None
    uptime: int | None = None
    discontinuity: int | None = None
    error: object = ""


class OidSampler:
    def __init__(self, client, oid):
        self.client, self.oid = client, oid
        self.marker = interface_discontinuity(oid)
        self.roots = list(dict.fromkeys(o for o in (oid, UPTIME, self.marker) if o is not None))

    async def read(self):
        # SNMPv1 returns an error for the entire PDU when an auxiliary OID is absent.
        while True:
            page = []
            try:
                await self.client.execute("GET", self.roots, lambda values, _: page.extend(values))
                break
            except RequestError as exc:
                error = exc.args[0]
                if getattr(error, "key", "") != "error.pdu_index" or len(self.roots) == 1:
                    raise
                index = error.params["index"]
                if 1 < index <= len(self.roots):
                    del self.roots[index - 1]
                elif not index:
                    self.roots = [self.oid]
                else:
                    raise
        values = {b.oid:b for b in page}
        primary = values.get(self.oid)
        if primary is None or primary.type in EXCEPTIONS:
            return Sample(now(), time.monotonic(), None,
                          error=t("poll.no_value", detail=primary.type if primary else dotted(self.oid)))
        def tick_value(key):
            item = values.get(key)
            return item.number if item and item.type == "TimeTicks" else None
        sample = Sample(now(), time.monotonic(), primary, tick_value(UPTIME), tick_value(self.marker))
        if primary.type not in COUNTERS:
            self.roots = [self.oid]
        return sample


def counter_rate(previous, sample):
    """Subtract exact integers first, and divide by the measured monotonic interval."""
    binding = sample.binding
    if not binding or binding.type not in COUNTERS:
        return None, ""
    if previous is None or previous.binding is None or previous.binding.type != binding.type:
        return None, "poll.baseline"
    elapsed = sample.at - previous.at
    if elapsed <= 0 or previous.binding.oid != binding.oid:
        return None, "poll.baseline"
    if ((sample.uptime is None) != (previous.uptime is None)
            or (sample.uptime is not None and sample.uptime < previous.uptime)
            or sample.discontinuity != previous.discontinuity):
        return None, "poll.discontinuity"
    delta = binding.number - previous.binding.number
    if delta < 0:
        if sample.discontinuity is None or sample.uptime is None:
            return None, "poll.decreased"
        delta += 1 << COUNTERS[binding.type]
        return delta / elapsed, "poll.wrap"
    return delta / elapsed, ""


@dataclass(eq=False, slots=True)
class Snapshot:
    timestamp: str
    device: str
    version: str
    operation: str
    roots: tuple
    values: dict
    complete: bool = True
    reason: str = "response"

    @classmethod
    def capture(cls, device, operation, roots, values, timestamp=None,complete=True,reason="response"):
        return cls(timestamp or now(), endpoint(device), device.version, operation,
                   tuple(roots), {b.oid:b for b in values},complete,reason)

    def caption(self):
        root = ", ".join(dotted(oid) for oid in self.roots)
        return f"{self.timestamp}   {self.device}   {self.version}   {self.operation}   {root}"+(
            "   ["+str(t("walk.partial"))+": "+str(t("walk.reason."+self.reason))+"]" if not self.complete else "")


def diff_snapshots(left, right):
    if not left.complete or not right.complete:
        raise ValueError(t("diff.incomplete"))
    rows, counts = [], Counter()
    labels = {kind:t("diff."+kind) for kind in ("changed","equal","removed","added")}
    for oid in sorted(left.values.keys() | right.values.keys()):
        a, b = left.values.get(oid), right.values.get(oid)
        if a is None:
            kind = "added"
        elif b is None:
            kind = "removed"
        else:
            # Binding contains wire type, original bytes and the exact integer value.
            kind = "equal" if a == b else "changed"
        counts[kind] += 1
        rows.append({"OID":dotted(oid), "Left type":a.type if a else "", "Left value":a.value if a else "",
                     "Right type":b.type if b else "", "Right value":b.value if b else "",
                     "Status":labels[kind], "_kind":kind,
                     "_sort":{"OID":oid, "Left value":a.number if a and a.number is not None else a.value if a else "",
                              "Right value":b.number if b and b.number is not None else b.value if b else ""}})
    return rows, counts


def save_snapshot(path, snapshot):
    doc = {"version":2, "timestamp":snapshot.timestamp, "device":snapshot.device, "snmp":snapshot.version,
           "complete":snapshot.complete,"reason":snapshot.reason,
           "operation":snapshot.operation, "roots":[dotted(o) for o in snapshot.roots],
           "values":[[dotted(b.oid), b.type, b.value, b.raw.hex() if b.raw is not None else None, b.number]
                     for b in snapshot.values.values()]}
    raw = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > SNAPSHOT_BYTES:
        raise ValueError(t("diff.large_file"))
    atomic_write(path, SNAPSHOT_MAGIC + dpapi(raw, True))


def load_snapshot(path):
    path = Path(path)
    if path.stat().st_size > SNAPSHOT_BYTES + 65536:
        raise ValueError(t("diff.large_file"))
    raw = path.read_bytes()
    if not raw.startswith(SNAPSHOT_MAGIC):
        raise ValueError(t("diff.invalid_file"))
    try:
        doc = json.loads(dpapi(raw[len(SNAPSHOT_MAGIC):], False))
        if (doc["version"] not in (1,2) or doc["snmp"] not in ("v1","v2c","v3")
                or doc["operation"] not in ("GET","WALK","BULK WALK")
                or not isinstance(doc["values"], list) or len(doc["values"]) > SNAPSHOT_LIMIT):
            raise ValueError()
        bindings = {}
        for oid, kind, value, octets, number in doc["values"]:
            oid = oid_parts(oid)
            if (oid in bindings or not isinstance(value, str) or not isinstance(kind, str)
                    or (number is not None and type(number) is not int)):
                raise ValueError()
            bindings[oid] = Binding(oid, kind, value, bytes.fromhex(octets) if octets is not None else None, number)
        roots = tuple(oid_parts(o) for o in doc["roots"])
        if not roots or not all(isinstance(doc[k], str) for k in ("timestamp", "device")):
            raise ValueError()
        if ((doc["version"]==2 and not {"complete","reason"}<=doc.keys()) or
                type(doc.get("complete",True)) is not bool or doc.get("reason","response") not in {
                    "response","subtree","end_of_mib","v1_end","empty","exception","time_limit","oid_limit","cancelled","error","legacy_unknown"}):
            raise ValueError()
        return Snapshot(doc["timestamp"], doc["device"], doc["snmp"], doc["operation"], roots, bindings,
                        doc.get("complete",doc["operation"]=="GET"),doc.get("reason","response" if doc["operation"]=="GET" else "legacy_unknown"))
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(t("diff.invalid_file")) from exc

