"""Offline SMI compilation. Imported objects are data, never executable Python."""
from .i18n import t
from collections import defaultdict
from dataclasses import dataclass
import json
from pathlib import Path
import hashlib

from .domain import dotted, oid_parts

ASSETS = Path(__file__).resolve().parent.parent / "assets"
MIB_DIR = ASSETS / "mibs"
MIB_SUFFIXES = {"", ".mib", ".txt", ".asn", ".asn1", ".my", ".smi"}


def candidates(directory, recursive=False):
    iterator = directory.rglob("*") if recursive else directory.glob("*")
    return sorted(p for p in iterator if p.suffix.lower() in MIB_SUFFIXES and p.is_file())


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
        self.type_records={}
        self.all_by_oid=defaultdict(list)
        self.presentation_issues={}
        self.invalid_objects={f"{module}::{name}" for module,issues in self.doc.get("issues",{}).items()
            for issue in issues if issue.get("kind")=="semantic" and issue.get("digest")==self.doc.get("records",{}).get(module,{}).get("digest")
            for name in issue.get("symbols",[])}
        for module, entries in self.doc["modules"].items():
            for key, info in entries.items():
                if isinstance(info, dict) and isinstance(info.get("type"), dict):
                    self.types[module, info.get("name", key)] = info["type"]
                    self.type_records[module,info.get("name",key)]=info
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
                self.all_by_oid[oid].append(node)
                self.by_short[node.name].append(node)
                nodes.append(node)
            self.modules[module] = nodes
            self.nodes.extend(nodes)
        self.rebuild_providers()

    def type_owner(self,module,name):
        if (module,name) in self.types:
            return module
        imports=self.doc.get("records",{}).get(module,{}).get("imports",{})
        scope=[m for m,items in imports.items() if name in items] if imports else self.doc["imports"].get(module,[])
        return next((m for m in scope if (m,name) in self.types),None)

    def type_chain(self,node):
        current=node.info.get("syntax",node.info.get("type",{}))
        module=node.module
        chain=[]
        seen=set()
        while current:
            chain.append((module,current))
            name=current.get("type","")
            owner=self.type_owner(module,name)
            if owner is None or (owner,name) in seen:
                break
            seen.add((owner,name))
            if owner in ("SNMPv2-SMI","RFC1155-SMI") and name in {
                "Integer32","Unsigned32","Counter32","Counter64","Gauge32","TimeTicks","IpAddress","Opaque","Counter","Gauge","NetworkAddress"}:
                chain.append((owner,self.types[owner,name]))
                break
            module,current=owner,self.types[owner,name]
        return chain

    def effective_hint(self,node):
        for module,syntax in self.type_chain(node):
            owner=self.type_owner(module,syntax.get("type",""))
            if owner:
                hint=self.type_records.get((owner,syntax["type"]),{}).get("displayhint")
                if hint:
                    return hint
        return node.info.get("displayhint","")

    def provider_digest(self,node):
        return self.doc.get("fingerprints",{}).get(node.module) or self.doc.get("records",{}).get(node.module,{}).get("digest") or hashlib.sha256(
            json.dumps(node.info,sort_keys=True).encode()).hexdigest()

    def reference(self,module,name):
        direct=self.by_name.get(f"{module}::{name}")
        if direct:return direct
        imports=self.doc.get("records",{}).get(module,{}).get("imports",{})
        candidates=[self.by_name[f"{owner}::{name}"] for owner,items in imports.items()
                    if name in items and f"{owner}::{name}" in self.by_name]
        return candidates[0] if len(candidates)==1 else None

    def compatible(self,a,b):
        if a.info.get("syntax") and b.info.get("syntax"):
            normalize=lambda value:{"INTEGER":"Integer32","Bits":"BITS"}.get(value,value)
            if normalize(self.syntax(a)[0])!=normalize(self.syntax(b)[0]) or a.kind!=b.kind:
                return False
            ac,bc=self.syntax(a)[1],self.syntax(b)[1]
            for key in ("enumeration","bits"):
                x,y=ac.get(key,{}),bc.get(key,{})
                if any(x[k]!=y[k] for k in x.keys()&y.keys()):return False
            for key in ("range","size"):
                x,y=ac.get(key),bc.get(key)
                if x and y:
                    def subset(left,right):
                        return all(any(r["min"]<=v["min"] and v["max"]<=r["max"] for r in right) for v in left)
                    if not subset(x,y) and not subset(y,x):return False
        if a.kind==b.kind=="row":
            def indices(n):
                return [(self.by_name[f"{i['module']}::{i['object']}"].oid,i.get("implied",False)) for i in n.info.get("indices",[])
                        if f"{i['module']}::{i['object']}" in self.by_name]
            if indices(a)!=indices(b):return False
        return True

    def rebuild_providers(self):
        self.unresolved={}
        self.by_oid={}
        choices=self.doc.setdefault("providers",{})
        for oid,nodes in self.all_by_oid.items():
            key=dotted(oid)
            choice=choices.get(key)
            selected=next((n for n in nodes if choice and n.full_name==choice.get("name") and self.provider_digest(n)==choice.get("digest")),None)
            conflict=any(not self.compatible(a,b) for i,a in enumerate(nodes) for b in nodes[i+1:])
            if selected:
                self.by_oid[oid]=selected
            elif choice or conflict:
                self.unresolved[oid]=nodes
            else:
                self.by_oid[oid]=max(nodes,key=lambda n:(bool(n.info.get("syntax")),n.module not in ("RFC1155-SMI","RFC1213-MIB"),
                    self.doc.get("records",{}).get(n.module,{}).get("revision",""),n.module,n.name))
        for key in choices:
            oid=oid_parts(key)
            if oid not in self.all_by_oid:self.unresolved[oid]=[]
        old=set(self.doc.get("catalog_problem_texts",[]))
        self.doc["problems"]=[p for p in self.doc.get("problems",[]) if p not in old]
        problems=[t("mib.oid_conflict",oid=dotted(oid),objects=", ".join(n.full_name for n in nodes)) for oid,nodes in self.unresolved.items()]
        self.doc["catalog_problem_texts"]=problems
        self.doc["problems"].extend(problems)
        self.doc["oid_conflicts"]={dotted(oid):[n.full_name for n in nodes] for oid,nodes in self.unresolved.items()}

    def choose_provider(self,oid,full_name):
        node=next((n for n in self.all_by_oid.get(tuple(oid),[]) if n.full_name==full_name),None)
        if node is None:raise ValueError(t("mib.provider_missing"))
        self.doc.setdefault("providers",{})[dotted(oid)]={"name":full_name,"digest":self.provider_digest(node)}
        self.rebuild_providers()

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

    def lookup(self, oid, module=None):
        prefix = tuple(oid)
        while prefix:
            if module:
                selected=next((n for n in self.all_by_oid.get(prefix,[]) if n.module==module),None)
                if selected:return selected
            if prefix in self.unresolved:
                return None
            if prefix in self.by_oid:
                return self.by_oid[prefix]
            prefix = prefix[:-1]
        return None

    def label(self, oid,module=None):
        node = self.lookup(oid,module)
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
            owner = self.type_owner(module,name)
            if owner is None:
                break
            if owner in ("SNMPv2-SMI","RFC1155-SMI") and name in {
                    "Integer32","Unsigned32","Counter32","Counter64","Gauge32","TimeTicks","IpAddress","Opaque",
                    "Counter","Gauge","NetworkAddress"}:
                constraints={**self.types[owner,name].get("constraints",{}),**constraints}
                return {"Counter":"Counter32","Gauge":"Gauge32","NetworkAddress":"IpAddress"}.get(name,name),constraints
            module, current = owner, self.types[owner, name]
        return name if typ else "", constraints

    def present(self, binding, hex_mode=False,module=None):
        if hex_mode and binding.raw is not None:
            return binding.raw.hex(" ").upper()
        node = self.lookup(binding.oid,module)
        if node:
            if node.full_name in self.invalid_objects:
                return binding.raw.hex(" ").upper() if binding.raw is not None else binding.value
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
            hint=self.effective_hint(node)
            if hint:
                from .display import display_hint
                try:
                    value=display_hint(binding,hint,constraints)
                    self.presentation_issues.pop(node.full_name,None)
                    return value
                except Exception as exc:
                    self.presentation_issues[node.full_name]=t("mib.hint_error",object=node.full_name,
                        detail=exc.args[0] if exc.args and hasattr(exc.args[0],"key") else str(exc))
                    return binding.raw.hex(" ").upper() if binding.raw is not None else binding.value
        return binding.value

    def table(self, oid,module=None):
        node = self.lookup(oid,module)
        while node and node.kind != "table":
            node = self.lookup(node.oid[:-1],module)
        if not node:
            raise ValueError(t('error.table'))
        entries = self.modules[node.module]
        row = next((n for n in entries if n.kind == "row" and n.oid[:-1] == node.oid), None)
        if not row:
            raise ValueError(t('error.entry'))
        if row.full_name in self.invalid_objects:
            raise ValueError(t("mib.invalid_model"))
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

