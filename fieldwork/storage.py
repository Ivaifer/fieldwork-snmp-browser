"""Atomic portable state protected for the current Windows account."""
from .i18n import t
import base64
import ctypes as ct
from ctypes import wintypes
import json
import os
from pathlib import Path
import tempfile

MAGIC = b"FWS1"
class Blob(ct.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ct.POINTER(ct.c_ubyte))]


def dpapi(raw, protect):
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
        return json.loads(dpapi(blob[len(MAGIC):], False))

    def save(self, data):
        atomic_write(self.path, MAGIC + dpapi(json.dumps(data, ensure_ascii=False).encode("utf-8"), True))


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

