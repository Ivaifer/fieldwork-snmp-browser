"""Atomic state protected for the current OS account."""
from .i18n import t
import base64
import ctypes as ct
from ctypes import wintypes
import json
import os
from pathlib import Path
import tempfile
import sys
from .platform_support import linux_crypt, linux_key, LINUX_MAGIC

MAGIC = b"FWS1"
STATE_SCHEMA=2
class Blob(ct.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ct.POINTER(ct.c_ubyte))]


def dpapi(raw, protect):
    # Keep the public entry point and Windows wire format for existing files.
    if sys.platform == "linux":
        return linux_crypt(raw, protect)
    if sys.platform != "win32":
        raise OSError("Unsupported operating system")
    if not protect and raw.startswith(LINUX_MAGIC):
        raise ValueError(t("error.protection_platform"))
    crypt = ct.WinDLL("crypt32", use_last_error=True)
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    func = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    func.argtypes = [ct.POINTER(Blob), ct.c_void_p, ct.c_void_p, ct.c_void_p, ct.c_void_p,
                     wintypes.DWORD, ct.POINTER(Blob)]
    kernel.LocalFree.argtypes = [ct.c_void_p]
    kernel.LocalFree.restype = ct.c_void_p
    array = (ct.c_ubyte * len(raw)).from_buffer_copy(raw)
    source, dest = Blob(len(raw), array), Blob()
    if not func(ct.byref(source), None, None, None, None, 1, ct.byref(dest)):
        raise OSError(t('error.dpapi'))
    try:
        return ct.string_at(dest.data, dest.size)
    finally:
        kernel.LocalFree(dest.data)


def atomic_write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


class StateStore:
    def __init__(self, root):
        self.root = Path(root)
        self.path = self.root / "workspace.dat"

    def load(self):
        if not self.path.exists():
            return {}
        blob = self.path.read_bytes()
        if not blob.startswith(MAGIC):
            raise ValueError(t('error.state'))
        data=json.loads(dpapi(blob[len(MAGIC):], False))
        if not isinstance(data,dict) or ("mib_library" in data and not isinstance(data["mib_library"],dict)):
            raise ValueError(t("error.state"))
        version=data.get("schema_version",0)
        if type(version) is not int or not 0<=version<=STATE_SCHEMA:
            raise ValueError(t("error.state_version"))
        if version<STATE_SCHEMA:
            backup=self.root/f"workspace.v{version}.backup.dat"
            if not backup.exists():atomic_write(backup,blob)
            def migrate(value):
                if isinstance(value,dict):
                    if "host" in value and "version" in value and "community" in value:
                        value.setdefault("set_retries",0)
                    for item in value.values():migrate(item)
                elif isinstance(value,list):
                    for item in value:migrate(item)
            migrate(data)
            if "mib_library" in data:data["mib_library"].setdefault("validation","compatibility")
            data["schema_version"]=STATE_SCHEMA
        return data

    def save(self, data):
        if sys.platform == "linux":
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.root.chmod(0o700)
            linux_key(create=not self.path.exists())
        atomic_write(self.path, MAGIC + dpapi(json.dumps({**data,"schema_version":STATE_SCHEMA}, ensure_ascii=False).encode("utf-8"), True))


def export_profiles(path, profiles, include_secrets):
    items = []
    for item in profiles:
        item = dict(item)
        device = dict(item["device"])
        secrets = {k: device.pop(k, "") for k in ("community", "auth_password", "priv_password")}
        item["device"] = device
        if include_secrets:
            item["protected"] = base64.b64encode(dpapi(json.dumps(secrets).encode(), True)).decode()
        items.append(item)
    atomic_write(path, json.dumps({"format": "fieldwork-profiles-1", "profiles": items}, indent=2).encode())


def import_profiles(path):
    from .domain import Device
    doc = json.loads(Path(path).read_text("utf-8-sig"))
    if doc.get("format") != "fieldwork-profiles-1" or not isinstance(doc.get("profiles"), list):
        raise ValueError(t('error.profile'))
    result = []
    for item in doc["profiles"]:
        device = dict(item["device"])
        for key in ("community", "auth_password", "priv_password"):
            device[key] = ""
        if item.get("protected"):
            device.update(json.loads(dpapi(base64.b64decode(item["protected"], validate=True), False)))
        Device(**device)
        result.append({"name": str(item["name"]), "favorite": bool(item.get("favorite")), "device": device})
    return result

