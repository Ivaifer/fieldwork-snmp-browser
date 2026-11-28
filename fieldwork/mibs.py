"""Offline SMI compilation. Imported objects are data, never executable Python."""
from .i18n import t
from collections import defaultdict
from dataclasses import dataclass
import json
from pathlib import Path

from .domain import dotted, oid_parts

ASSETS = Path(__file__).resolve().parent.parent / "assets"
MIB_DIR = ASSETS / "mibs"


def candidates(directory, recursive=False):
    iterator = directory.rglob("*") if recursive else directory.glob("*")
    return sorted(p for p in iterator if p.is_file())


def source_text(path):
    data = path.read_bytes()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def compile_catalog(files=(), excluded=(), standards=True, cache_dir=None):
    from .mib_library import ModuleLibrary
    previous=Catalog.standard().doc if (ASSETS/"catalog.json").exists() else None
    library=ModuleLibrary(cache_dir,{"excluded":list(excluded)},previous)
    catalog=library.scan(files,standards=standards).compile(standards)
    return catalog,{original:cached for cached,original in library.state["files"].items()}


@dataclass(slots=True)
class Node:
    module: str
    info: dict
    oid: tuple

    @property
    def name(self):
        return self.info["name"]

    @property
    def kind(self):
        return self.info.get("nodetype", self.info.get("class", "node"))

    @property
    def full_name(self):
        return f"{self.module}::{self.name}"


class Catalog:
    def __init__(self, doc=None, excluded=(), standards=True):
        self.doc = doc or {"modules": {}, "imports": {}, "base": [], "locations": {}, "problems": []}
        self.by_oid, self.by_name, self.nodes = {}, {}, []
        self.by_short = defaultdict(list)
        self.modules = {}
        self.types = {}
        for module, entries in self.doc["modules"].items():
            for key, info in entries.items():
                if isinstance(info, dict) and isinstance(info.get("type"), dict):
                    self.types[module, info.get("name", key)] = info["type"]
        # Contemporary definitions take precedence over MIB-II when OIDs overlap.
        order = sorted(self.doc["modules"], key=lambda m: (m not in ("RFC1155-SMI", "RFC1213-MIB"), m))
        for module in order:
            if module in excluded or (not standards and module in self.doc["base"]):
                continue
            nodes = []
            for info in self.doc["modules"][module].values():
                if not isinstance(info, dict) or not isinstance(info.get("oid"), str) or not info.get("name"):
                    continue
                oid = tuple(map(int, info["oid"].split(".")))
                node = Node(module, info, oid)
                self.by_oid[oid] = self.by_name[node.full_name] = node
                self.by_short[node.name].append(node)
                nodes.append(node)
            self.modules[module] = nodes
            self.nodes.extend(nodes)

    @classmethod
    def standard(cls, excluded=(), standards=True):
        doc = json.loads((ASSETS / "catalog.json").read_text("utf-8"))
        doc["locations"] = {name: str(MIB_DIR / Path(path).name) for name, path in doc["locations"].items()}
        for name,record in doc.get("records",{}).items():
            if name in doc["base"]:
                record["path"]=record["original"]=doc["locations"][name]
        return cls(doc, excluded, standards)

    def resolve(self, value):
        value = value.strip()
        if not value or value[0] in ".0123456789":
            return oid_parts(value)
        name, _, suffix = value.partition(".")
        node = self.by_name.get(name)
        if not node:
            matches = self.by_short.get(name, [])
            if len({n.oid for n in matches}) > 1:
                raise ValueError(t('error.ambiguous'))
            if not matches:
                raise ValueError(t("error.mib_name",name=name))
            node = matches[-1]
        return oid_parts(node.info["oid"] + ("." + suffix if suffix else ""))

    def lookup(self, oid):
        prefix = tuple(oid)
        while prefix:
            if prefix in self.by_oid:
                return self.by_oid[prefix]
            prefix = prefix[:-1]
        return None

    def label(self, oid):
        node = self.lookup(oid)
        if not node:
            return ""
        suffix = dotted(oid[len(node.oid):])
        return node.full_name + ("." + suffix if suffix else "")

    def syntax(self, node):
        typ = node.info.get("syntax", {})
        current = typ
        module = node.module
        seen = set()
        constraints = {}
        while current:
            constraints = {**current.get("constraints", {}), **constraints}
            name = current.get("type", "")
            if (module, name) in seen:
                break
            seen.add((module, name))
            candidates_ = [module, *self.doc["imports"].get(module, [])]
            owner = next((m for m in candidates_ if (m, name) in self.types), None)
            if owner is None:
                break
            if owner in ("SNMPv2-SMI","RFC1155-SMI") and name in {
                    "Integer32","Unsigned32","Counter32","Counter64","Gauge32","TimeTicks","IpAddress","Opaque",
                    "Counter","Gauge","NetworkAddress"}:
                constraints={**self.types[owner,name].get("constraints",{}),**constraints}
                return {"Counter":"Counter32","Gauge":"Gauge32","NetworkAddress":"IpAddress"}.get(name,name),constraints
            module, current = owner, self.types[owner, name]
        return name if typ else "", constraints

    def present(self, binding, hex_mode=False):
        if hex_mode and binding.raw is not None:
            return binding.raw.hex(" ").upper()
        node = self.lookup(binding.oid)
        if node:
            base, constraints = self.syntax(node)
            for name, number in constraints.get("enumeration", {}).items():
                if number == binding.number:
                    return f"{name} ({number})"
            bits = node.info.get("syntax", {}).get("bits", {}) or constraints.get("bits", {})
            if binding.raw is not None and (base.lower() == "bits" or bits):
                bits = bits if isinstance(bits, dict) else {}
                positions = [i for i in range(len(binding.raw)*8) if binding.raw[i//8] & (0x80 >> i%8)]
                labels = {v: k for k, v in bits.items()}
                return ", ".join(f"{labels[i]}({i})" if i in labels else str(i) for i in positions) or "∅"
        return binding.value

    def table(self, oid):
        node = self.lookup(oid)
        while node and node.kind != "table":
            node = self.lookup(node.oid[:-1])
        if not node:
            raise ValueError(t('error.table'))
        entries = self.modules[node.module]
        row = next((n for n in entries if n.kind == "row" and n.oid[:-1] == node.oid), None)
        if not row:
            raise ValueError(t('error.entry'))
        columns = sorted((n for n in entries if n.kind == "column" and n.oid[:-1] == row.oid), key=lambda n: n.oid)
        if not columns:
            raise ValueError(t('error.columns'))
        return node, row, columns

    def index_label(self, row, suffix):
        info = row.info
        if "augmention" in info:
            aug = info["augmention"]
            ref = self.by_name.get(f"{aug['module']}::{aug['object']}")
            if ref:
                info = ref.info
        parts, labels = list(suffix), []
        try:
            for idx in info.get("indices", []):
                name = idx["object"]
                node = self.by_name[f"{idx['module']}::{name}"]
                syntax, constraints = self.syntax(node)
                if syntax in ("OCTET STRING", "OBJECT IDENTIFIER", "Bits", "IpAddress"):
                    sizes = constraints.get("size", [])
                    fixed = sizes[0]["min"] if len(sizes) == 1 and sizes[0]["min"] == sizes[0]["max"] else None
                    if syntax == "IpAddress":
                        width = 4
                    elif fixed is not None:
                        width = fixed
                    else:
                        width = len(parts) if idx.get("implied") else parts.pop(0)
                    if width > len(parts):
                        raise ValueError()
                    value, parts = parts[:width], parts[width:]
                    if syntax == "OCTET STRING":
                        raw = bytes(value)
                        decoded = raw.decode("utf-8", errors="replace")
                        value = decoded if decoded.isprintable() and "�" not in decoded else raw.hex()
                    else:
                        value = dotted(value)
                else:
                    value = parts.pop(0)
                labels.append(f"{name}={value}")
            if labels and not parts:
                return ", ".join(labels)
        except (KeyError, IndexError, ValueError):
            pass
        return dotted(suffix)

