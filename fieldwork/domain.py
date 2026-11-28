"""Input validation and presentation of typed SNMP values."""
from .i18n import t
from dataclasses import dataclass, field
from datetime import datetime
import ipaddress

from pysnmp.hlapi.v3arch import asyncio as snmp
from pysnmp.proto import rfc1902 as smi, rfc1905 as errors

AUTH = {
    "SHA-256": snmp.USM_AUTH_HMAC192_SHA256, "SHA-224": snmp.USM_AUTH_HMAC128_SHA224,
    "SHA-384": snmp.USM_AUTH_HMAC256_SHA384, "SHA-512": snmp.USM_AUTH_HMAC384_SHA512,
    "SHA-1 (legacy)": snmp.USM_AUTH_HMAC96_SHA, "MD5 (legacy)": snmp.USM_AUTH_HMAC96_MD5,
}
PRIV = {
    "AES-128": snmp.USM_PRIV_CFB128_AES, "AES-192 (Cisco)": snmp.USM_PRIV_CFB192_AES,
    "AES-256 (Cisco)": snmp.USM_PRIV_CFB256_AES, "AES-192 (Blumenthal)": snmp.USM_PRIV_CFB192_AES_BLUMENTHAL,
    "AES-256 (Blumenthal)": snmp.USM_PRIV_CFB256_AES_BLUMENTHAL, "DES (legacy)": snmp.USM_PRIV_CBC56_DES,
}
LEVELS = ("noAuthNoPriv", "authNoPriv", "authPriv")
OPS = ("GET", "GETNEXT", "GETBULK", "SET", "WALK", "BULK WALK", "TABLE VIEW")
TYPES = ("OCTET STRING", "HEX", "INTEGER", "OBJECT IDENTIFIER", "IpAddress", "Gauge32",
         "Counter32", "Counter64", "TimeTicks", "BITS", "Opaque")
SYS_DESCR = "1.3.6.1.2.1.1.1.0"
UPTIME = "1.3.6.1.2.1.1.3.0"
TRAP_OID = "1.3.6.1.6.3.1.1.4.1.0"
TRAP_COMMUNITY = "1.3.6.1.6.3.18.1.4.0"
COLD_START = "1.3.6.1.6.3.1.1.5.1"


def dotted(parts):
    return ".".join(map(str, parts))


def oid_parts(value):
    try:
        oid = tuple(int(p) for p in value.strip().removeprefix(".").split("."))
    except (ValueError, AttributeError):
        raise ValueError(t('error.numeric')) from None
    if not 2 <= len(oid) <= 128 or oid[0] not in (0, 1, 2) or (oid[0] < 2 and oid[1] > 39) or any(n < 0 or n > 0xffffffff for n in oid):
        raise ValueError(t('error.oid_range'))
    return oid


def engine_bytes(value):
    if not value.strip():
        return None
    try:
        raw = bytes.fromhex(value.strip().removeprefix("0x").replace(":", ""))
    except ValueError:
        raise ValueError(t('error.engine_hex')) from None
    if not 5 <= len(raw) <= 32:
        raise ValueError(t('error.engine_len'))
    return smi.OctetString(raw)


@dataclass(frozen=True)
class Device:
    host: str = "127.0.0.1"
    port: int = 161
    version: str = "v2c"
    community: str = field(default="public", repr=False)
    timeout: float = 2.0
    retries: int = 1
    set_retries: int = 0
    username: str = ""
    level: str = "noAuthNoPriv"
    auth: str = "SHA-256"
    auth_password: str = field(default="", repr=False)
    privacy: str = "AES-128"
    priv_password: str = field(default="", repr=False)
    context: str = ""
    context_engine: str = ""

    def validate(self):
        if not self.host.strip() or any(c.isspace() for c in self.host):
            raise ValueError(t('error.host'))
        if not 1 <= self.port <= 65535 or not 0.1 <= self.timeout <= 120 or not 0 <= self.retries <= 10 or not 0 <= self.set_retries <= 10:
            raise ValueError(t('error.port'))
        if self.version not in ("v1", "v2c", "v3"):
            raise ValueError(t('error.version'))
        if self.version == "v3":
            if not 1 <= len(self.username.encode()) <= 32 or self.level not in LEVELS:
                raise ValueError(t('error.user'))
            if self.level != LEVELS[0] and (self.auth not in AUTH or len(self.auth_password.encode()) < 8):
                raise ValueError(t('error.auth'))
            if self.level == LEVELS[2] and (self.privacy not in PRIV or len(self.priv_password.encode()) < 8):
                raise ValueError(t('error.privacy'))
            engine_bytes(self.context_engine)
        elif not self.community:
            raise ValueError(t('error.community'))
        return self

    def credentials(self):
        self.validate()
        if self.version != "v3":
            return snmp.CommunityData(self.community, mpModel=int(self.version == "v2c"))
        auth = self.level != LEVELS[0]
        priv = self.level == LEVELS[2]
        return snmp.UsmUserData(
            self.username, self.auth_password if auth else None, self.priv_password if priv else None,
            authProtocol=AUTH[self.auth] if auth else snmp.USM_AUTH_NONE,
            privProtocol=PRIV[self.privacy] if priv else snmp.USM_PRIV_NONE,
        )

    def context_data(self):
        if self.version != "v3":
            return snmp.ContextData()
        return snmp.ContextData(engine_bytes(self.context_engine), self.context.encode())

    def redact(self, value):
        text = str(value)
        for secret in (self.auth_password, self.priv_password, self.community):
            if secret:
                text = text.replace(secret, "[redacted]")
        return text


def typed(kind, text, version=None):
    if version == "v1" and kind == "Counter64":
        raise ValueError(t("error.counter64_v1"))
    try:
        if kind == "OCTET STRING":
            return smi.OctetString(text.encode("utf-8"))
        if kind in ("HEX", "Opaque"):
            raw = bytes.fromhex(text.replace(":", " "))
            return (smi.Opaque if kind == "Opaque" else smi.OctetString)(raw)
        if kind == "OBJECT IDENTIFIER":
            return smi.ObjectIdentifier(oid_parts(text))
        if kind == "IpAddress":
            return smi.IpAddress(str(ipaddress.IPv4Address(text)))
        if kind == "BITS":
            numbers = [int(n) for n in text.replace(",", " ").split()]
            if any(n < 0 or n > 65535 for n in numbers):
                raise ValueError()
            data = bytearray(max(numbers, default=-1) // 8 + 1)
            for n in numbers:
                data[n // 8] |= 0x80 >> (n % 8)
            return smi.OctetString(bytes(data))
        constructors = {"INTEGER": smi.Integer32, "Gauge32": smi.Gauge32, "Counter32": smi.Counter32,
                        "Counter64": smi.Counter64, "TimeTicks": smi.TimeTicks}
        return constructors[kind](int(text.strip(), 10))
    except Exception:
        raise ValueError(t("error.type",kind=kind)) from None


@dataclass(slots=True)
class Binding:
    oid: tuple
    type: str
    value: str
    raw: bytes | None = None
    number: int | None = None

    @classmethod
    def from_wire(cls, name, val):
        oid = tuple(name)
        if val.tagSet == smi.IpAddress.tagSet:
            return cls(oid, "IpAddress", val.prettyPrint())
        if val.tagSet in (smi.OctetString.tagSet, smi.Opaque.tagSet):
            raw = bytes(val)
            try:
                content = raw.decode("utf-8")
                if not all(ch.isprintable() or ch in "\r\n\t" for ch in content):
                    raise UnicodeError()
            except UnicodeError:
                content = "0x" + raw.hex(" ").upper()
            return cls(oid, "Opaque" if val.tagSet == smi.Opaque.tagSet else "OCTET STRING", content, raw)
        if val.tagSet == smi.ObjectIdentifier.tagSet:
            return cls(oid, "OBJECT IDENTIFIER", dotted(val))
        if val.tagSet in INTEGER_TAGS:
            number = int(val)
            kind = INTEGER_TAGS[val.tagSet]
            if kind == "TimeTicks":
                sec, hundredths = divmod(number, 100)
                days, sec = divmod(sec, 86400)
                value = f"{number} ({days}d {sec//3600:02}:{sec//60%60:02}:{sec%60:02}.{hundredths:02})"
            else:
                value = str(number)
            return cls(oid, kind, value, number=number)
        return cls(oid, type(val).__name__, val.prettyPrint())


INTEGER_TAGS = {t.tagSet: label for t, label in [(smi.Integer32, "INTEGER"), (smi.Gauge32, "Gauge32"),
                 (smi.Counter32, "Counter32"), (smi.Counter64, "Counter64"), (smi.TimeTicks, "TimeTicks")]}
END_TAGS = {x.tagSet for x in (errors.EndOfMibView, errors.NoSuchInstance, errors.NoSuchObject)}


def now():
    return datetime.now().astimezone().isoformat(timespec="milliseconds")

