"""Offline module index, dependency validation and managed source storage."""
from collections import defaultdict, deque
from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
import threading

from pysmi.codegen.intermediate import IntermediateCodeGen
from pysmi.codegen.symtable import SymtableCodeGen
from pysmi.parser.smiv1compat import SmiV1CompatParser
from pysmi.parser.smiv1 import SmiV1Parser
from pysmi.parser.smi import SmiV2Parser

from .i18n import t,pack,render
from .storage import atomic_write
from .mib_metadata import MetadataBuilder

VERSION = 9
HEADER = re.compile(r"\b([A-Za-z][\w-]*)\s*(?:\{[^}]*\}\s*)?DEFINITIONS\s*::=")
METADATA = re.compile(r'--[^\n]*|"(?:[^"]|"")*"', re.DOTALL)
MACROS = re.compile(r"\b([A-Za-z][\w-]*)\s+MACRO\s*::=")
ALIASES = re.compile(r"(?m)^\s*([A-Za-z][\w-]*)\s*::=")


class Cancelled(Exception):
    pass


def dependency_order(dependencies):
    reverse=defaultdict(set)
    for name,items in dependencies.items():
        for dependency in items:
            reverse[dependency].add(name)
    ready=deque(sorted(name for name,items in dependencies.items() if not items))
    remaining={name:set(items) for name,items in dependencies.items()}
    order=[]
    while ready:
        name=ready.popleft()
        order.append(name)
        for child in sorted(reverse[name]):
            remaining[child].discard(name)
            if not remaining[child]:
                ready.append(child)
    return order


def encode_ast(value):
    if isinstance(value, tuple):
        return {"$tuple":[encode_ast(x) for x in value]}
    if isinstance(value, list):
        return [encode_ast(x) for x in value]
    if isinstance(value, dict):
        return {k:encode_ast(v) for k,v in value.items()}
    return value


def decode_ast(value):
    if isinstance(value, dict):
        if set(value)=={"$tuple"}:
            return tuple(decode_ast(x) for x in value["$tuple"])
        return {k:decode_ast(v) for k,v in value.items()}
    if isinstance(value, list):
        return [decode_ast(x) for x in value]
    return value


@dataclass
class Module:
    name: str
    path: str
    original: str
    origin: str
    digest: str
    revision: str = ""
    imports: dict = field(default_factory=dict)
    exports: set = field(default_factory=set)
    ast: object = None
    line: int = 1
    error: object = ""
    details: dict = field(default_factory=dict)
    strict_error: str = ""

    def metadata(self):
        return {k:getattr(self,k) for k in ("name","path","original","origin","digest","revision","imports","line")}


class ModuleLibrary:
    def __init__(self, root=None, state=None, previous=None, cancel=None, progress=None):
        from .mibs import MIB_DIR
        self.base=MIB_DIR.resolve()
        self.root=Path(root).resolve() if root else None
        self.state=deepcopy(state or {})
        self.state.setdefault("validation","compatibility")
        self.state.setdefault("providers",{})
        for key,value in (("files",{}),("roots",[]),("excluded",[]),("search",[]),("hidden",[]),("pins",{})):
            self.state.setdefault(key,value)
        self.state["search"]=list(dict.fromkeys(str(Path(p).resolve()) for p in self.state["search"]))
        self.previous=previous or {}
        self.cancel=cancel or threading.Event()
        self.progress=progress or (lambda *_:None)
        self.records=defaultdict(list)
        self.selected={}
        self.issues=defaultdict(list)
        self.search_paths=[]
        self.doc={}
        self.parser=None
        self.strict_parsers={}
        self.parsed=0
        self.cached=0
        if previous:
            self.doc=previous
            for name,metadata in previous.get("records",{}).items():
                record=Module(**metadata)
                self.selected[name]=record
                self.records[name].append(record)

    def checkpoint(self, stage="", name="", count=0):
        if self.cancel.is_set():
            raise Cancelled()
        if stage:
            self.progress(stage,name,count)

    def issue(self, name, kind, dependency="", symbols=(), detail="", module=None, object_name=""):
        record=module or self.selected.get(name)
        line=record.line if record else 0
        if record and dependency:
            try:
                from .mibs import source_text
                source=source_text(Path(record.path))
                match=re.search(r"\bFROM\s+"+re.escape(dependency)+r"\b",source)
                if match:
                    line=source[:match.start()].count("\n")+1
            except OSError:
                pass
        if kind in ("syntax","strict") and (match:=re.search(r"\bline\s+(\d+)",str(detail))):
            line=int(match.group(1))
        if record and object_name:
            try:
                source=Path(record.path).read_text(encoding="utf-8-sig")
                match=re.search(r"(?m)^\s*"+re.escape(object_name)+r"\s",source)
                line=source[:match.start()].count("\n")+1 if match else 0
            except (OSError,UnicodeError):line=0
        item={"kind":kind,"module":name,"dependency":dependency,"symbols":list(symbols),
              "file":record.original if record else name,"line":line,
              "searched":list(self.search_paths),"detail":str(detail),"message":pack(detail),
              "digest":record.digest if record else ""}
        self.issues[name].append(item)
        return item

    def read(self, path, origin, original=None):
        path=Path(path).resolve()
        self.checkpoint("index",str(path),sum(map(len,self.records.values())))
        try:
            data=path.read_bytes()
            try:
                text=data.decode("utf-8-sig")
            except UnicodeDecodeError:
                text=data.decode("latin-1")
        except OSError as exc:
            name=Path(original or path).name
            self.issue(name,"io",detail=exc)
            return []
        # Ignore headings within comments and quoted DESCRIPTION text.
        clean=METADATA.sub(lambda m:re.sub(r"[^\n]"," ",m.group()),text)
        headers=list(HEADER.finditer(clean))
        if not headers:
            return []
        digest=hashlib.sha256(data).hexdigest()
        cache=self.root/"index"/f"{digest}-{VERSION}-{'builtin' if origin=='builtin' else 'user'}.json" if self.root else None
        parsed=None
        if cache and cache.exists():
            try:
                parsed=decode_ast(json.loads(cache.read_text("utf-8")))
                self.cached+=1
            except (OSError,ValueError,KeyError,TypeError):
                parsed=None
        if parsed is None:
            if self.parser is None:
                self.parser=SmiV1CompatParser()
                self.parser.transformer=MetadataBuilder(self.parser._grammarOptions)
            parsed=[]
            # Parse each module separately, retaining original line numbers on errors.
            for i,match in enumerate(headers):
                start=match.start() if i else 0
                end=headers[i+1].start() if i+1<len(headers) else len(text)
                line=clean[:start].count("\n")
                chunk="\n"*line+text[start:end]
                try:
                    self.parser.transformer.details={}
                    asts=self.parser.parse(chunk)
                    ast=next(a for a in asts if a[0]==match.group(1))
                    strict_error=""
                    if origin!="builtin":
                        legacy=any(d and d[0]=="trapTypeClause" for d in ast[3] or []) or (
                            "SNMPv2-SMI" not in (ast[2] or {}) and any(m in (ast[2] or {}) for m in ("RFC1155-SMI","RFC-1212","RFC1213-MIB","RFC-1215")))
                        dialect="v1" if legacy else "v2"
                        if dialect not in self.strict_parsers:self.strict_parsers[dialect]=(SmiV1Parser if legacy else SmiV2Parser)()
                        try:self.strict_parsers[dialect].parse(chunk)
                        except Exception as exc:strict_error=str(exc)
                    exports={d[1] for d in (ast[3] or []) if d is not None}
                    exports.update(MACROS.findall(METADATA.sub(" ",chunk)))
                    exports.update(ALIASES.findall(METADATA.sub(lambda m:re.sub(r"[^\n]"," ",m.group()),chunk)))
                    revisions=[]
                    for declaration in ast[3] or []:
                        if declaration and declaration[0]=="moduleIdentityClause":
                            for part in declaration[2:]:
                                if isinstance(part,tuple) and part[0]=="LAST-UPDATED":
                                    revisions.append(part[1])
                                elif isinstance(part,tuple) and part[0]=="Revisions":
                                    revisions.extend(revision[0] for revision in part[1])
                    parsed.append({"name":ast[0],"ast":ast,"imports":deepcopy(ast[2]),"exports":sorted(exports),
                                   "revision":max(revisions,default=""),"line":line+1,"error":"",
                                   "details":deepcopy(self.parser.transformer.details),"strict_error":strict_error})
                    extra=parsed[-1]["imports"]
                    for details in self.parser.transformer.details.values():
                        for support in details.get("supports",[]):
                            if support["module"]!=ast[0]:
                                extra.setdefault(support["module"],[]).extend(support["includes"])
                        for compliance in details.get("compliance",[]):
                            owner=compliance.get("module")
                            if owner and owner!=ast[0]:
                                extra.setdefault(owner,[]).extend(compliance["mandatory_groups"]+
                                    [v["object"] for v in compliance["refinements"]])
                except Exception as exc:
                    parsed.append({"name":match.group(1),"ast":None,"imports":{},"exports":[],
                                   "revision":"","line":line+1,"error":str(exc)})
            self.parsed+=1
            if cache:
                atomic_write(cache,json.dumps(encode_ast(parsed),ensure_ascii=False).encode("utf-8"))
        result=[]
        for info in parsed:
            name=info["name"]
            if origin=="builtin" and name in self.state["hidden"]:
                continue
            record=Module(name,str(path),str(original or path),origin,digest,info["revision"],info["imports"],
                          set(info["exports"]),info["ast"],info["line"],info["error"])
            record.details=info.get("details",{})
            record.strict_error=info.get("strict_error","")
            if not any(r.digest==digest and r.path==str(path) for r in self.records[name]):
                self.records[name].append(record)
            result.append(record)
        return result

    def scan(self, paths=(), recursive=True, standards=True):
        from .mibs import MIB_SUFFIXES, candidates
        self.records=defaultdict(list)
        self.selected={}
        explicit=[]
        folders=[]
        for value in paths:
            p=Path(value).resolve()
            if p.is_dir():
                explicit.extend(candidates(p,recursive))
                folders.append(p)
            else:
                explicit.append(p)
                folders.append(p.parent)
        folders.extend(Path(s).resolve() for s in self.state["search"])
        folders.extend(Path(original).resolve().parent for original in self.state["files"].values())
        self.search_paths=list(dict.fromkeys([str(self.base),str(self.root) if self.root else "",
                                              *(str(p) for p in folders)]))
        seen=set()
        def index(path,origin,original=None):
            key=str(Path(path).resolve())
            if key in seen:
                return []
            seen.add(key)
            return self.read(path,origin,original)
        for p in candidates(self.base):
            index(p,"builtin")
        files=self.state["files"]
        for cache,original in sorted(files.items()):
            if Path(original).is_file():
                index(Path(original),"user",original)
            cached_records=index(Path(cache),"user",original)
            if cached_records:
                self.state.setdefault("file_modules",{})[cache]=[r.name for r in cached_records]
        requested=[]
        requested_hashes=defaultdict(set)
        for p in sorted(set(explicit)):
            found=index(p,"user")
            if not found:
                found=[r for rs in self.records.values() for r in rs if r.path==str(p)]
            if not found:
                self.issue(p.name,"syntax",detail=t("error.mib_empty"))
            requested.extend(r.name for r in found)
            for record in found:
                requested_hashes[record.name].add(record.digest)
        self.state["removed"]=sorted(set(self.state.get("removed",[]))-set(requested))
        # A file import searches sibling sources only for unresolved imports.
        # Probe supported formats by header before paying for a full parse.
        removed=set(self.state["removed"])
        def missing_imports():
            return {dependency for name,versions in self.records.items() if name not in removed
                    for record in versions if record.origin!="builtin" or name in self.state["roots"] or name in requested
                    for dependency in record.imports
                    if dependency not in self.records and dependency not in removed}

        pending=missing_imports()
        folders=list(dict.fromkeys(folders))
        while pending:
            for name in sorted(pending):
                for folder in folders:
                    for suffix in sorted(MIB_SUFFIXES):
                        path=folder/(name+suffix)
                        if path.is_file() and any(record.name==name for record in index(path,"search")):
                            break
                    if name in self.records:
                        break
            remaining=missing_imports()
            if remaining==pending:
                break
            pending=remaining
        if pending:
            sources={}
            for folder in folders:
                deep=str(folder) in self.state["search"]
                for path in candidates(folder,deep):
                    self.checkpoint()
                    if str(path.resolve()) in seen or path in sources:
                        continue
                    try:
                        with path.open("rb") as stream:
                            prefix=stream.read(65536)
                    except OSError:
                        continue
                    if b"\0" in prefix:
                        continue
                    clean=METADATA.sub(" ",prefix.decode("latin-1"))
                    if names:=set(HEADER.findall(clean)):
                        sources[path]=names
                    if pending & sources.get(path,set()):
                        index(path,"search")
                        pending=missing_imports()
                        if not pending:
                            break
                if not pending:
                    break
            while pending:
                matching=[path for path,names in sources.items()
                          if pending & names and str(path.resolve()) not in seen]
                if not matching:
                    break
                for path in matching:
                    index(path,"search")
                pending=missing_imports()
        priority={"builtin":0,"user":1,"search":2}
        for name,versions in self.records.items():
            if name in self.state.get("removed",[]):
                continue
            versions.sort(key=lambda r:(str(r.original).casefold(),r.digest))
            versions.sort(key=lambda r:self.root is not None and Path(r.path).is_relative_to(self.root))
            versions.sort(key=lambda r:r.revision,reverse=True)
            versions.sort(key=lambda r:priority[r.origin])
            pinned=self.state["pins"].get(name) if name not in requested else None
            explicit_version=next((r for r in versions if r.digest in requested_hashes[name]),None)
            chosen=explicit_version or next((r for r in versions if r.digest==pinned),versions[0])
            self.selected[name]=chosen
            variants={r.digest for r in versions}
            if len(variants)>1:
                self.issue(name,"conflict",detail="\n".join(f"{r.revision or '—'}  {r.original}  {r.digest[:12]}" for r in versions))
        roots=set(self.state["roots"])|set(requested)
        self.state["roots"]=sorted(roots)
        self.state["excluded"]=sorted(set(self.state["excluded"])-set(requested))
        return self

    def compile(self, standards=True):
        from .mibs import Catalog
        blocked=set(self.state["excluded"])
        roots=set(self.state["roots"])-blocked
        if standards:
            roots.update(n for n,r in self.selected.items() if r.origin=="builtin" and n not in blocked)
        configurations=set()
        while True:
            signature=tuple(sorted((n,r.digest) for n,r in self.selected.items()))
            if signature in configurations:
                break
            configurations.add(signature)
            requirements=defaultdict(set)
            queue=list(roots)
            visited=set()
            while queue:
                name=queue.pop()
                if name in visited or name not in self.selected:
                    continue
                visited.add(name)
                for dep,syms in self.selected[name].imports.items():
                    requirements[dep].update(syms)
                    queue.append(dep)
            changed=False
            for dep,syms in requirements.items():
                chosen=self.selected.get(dep)
                if chosen and not syms.issubset(chosen.exports):
                    compatible=next((r for r in self.records[dep] if syms.issubset(r.exports) and not r.error),None)
                    if compatible and compatible is not chosen:
                        self.selected[dep]=compatible
                        changed=True
            if not changed:
                break
        wanted=set()
        pending=list(sorted(roots))
        failed=set()
        while pending:
            self.checkpoint()
            name=pending.pop()
            if name in wanted:
                continue
            wanted.add(name)
            record=self.selected.get(name)
            if not record:
                failed.add(name)
                self.issue(name,"missing",dependency=name)
                continue
            if record.error:
                failed.add(name)
                self.issue(name,"syntax",detail=record.error)
                continue
            for dep,syms in record.imports.items():
                provider=self.selected.get(dep)
                if provider is None:
                    failed.add(name)
                    self.issue(name,"missing",dep,syms)
                else:
                    missing=set(syms)-provider.exports
                    if missing:
                        failed.add(name)
                        kind="revision" if len({r.revision for r in self.records[dep]})>1 else "symbol"
                        self.issue(name,kind,dep,sorted(missing))
                    pending.append(dep)
        # Kahn ordering detects cycles without Python recursion limits.
        deps={n:set(self.selected[n].imports)&wanted for n in wanted if n in self.selected}
        order=dependency_order(deps)
        unresolved=set(deps)-set(order)
        cycle_paths={}
        visited=set()
        for start in sorted(unresolved):
            if start in visited:
                continue
            path=[start]
            positions={start:0}
            stack=[iter(sorted(deps[start]&unresolved))]
            visited.add(start)
            while stack:
                child=next(stack[-1],None)
                if child is None:
                    positions.pop(path.pop())
                    stack.pop()
                elif child in positions:
                    cycle=path[positions[child]:]+[child]
                    for member in cycle:
                        cycle_paths[member]=cycle
                elif child not in visited:
                    visited.add(child)
                    positions[child]=len(path)
                    path.append(child)
                    stack.append(iter(sorted(deps[child]&unresolved)))
        for name in sorted(unresolved):
            if name in cycle_paths:
                self.issue(name,"cycle",detail=" → ".join(cycle_paths[name]))
            else:
                self.issue(name,"dependency",detail=", ".join(sorted(deps[name]&unresolved)))
        failed.update(unresolved)
        symbols={}
        effective={}
        for name in order:
            self.checkpoint("symbols",name,len(symbols))
            record=self.selected[name]
            if record.strict_error:
                self.issue(name,"strict",detail=record.strict_error)
                if self.state["validation"]=="strict":failed.add(name)
            if failed.intersection(deps[name]):
                failed.add(name)
                self.issue(name,"dependency",detail=", ".join(sorted(failed.intersection(deps[name]))))
            if name in failed:
                continue
            try:
                info,symbols[name]=SymtableCodeGen().gen_code(deepcopy(self.selected[name].ast),{})
                effective[name]=set(info.imported)
            except Exception as exc:
                failed.add(name)
                self.issue(name,"parser",detail=exc)
        modules={}
        fingerprints={}
        for name in order:
            self.checkpoint("compile",name,len(modules))
            if failed.intersection(deps[name]):
                if name not in failed:
                    self.issue(name,"dependency",detail=", ".join(sorted(failed.intersection(deps[name]))))
                failed.add(name)
            if name in failed:
                continue
            try:
                closure={name,"SNMPv2-SMI","SNMPv2-TC","SNMPv2-CONF"}&symbols.keys()
                queue=list(closure)
                while queue:
                    parent=queue.pop()
                    for dep in (deps.get(parent,set())|effective.get(parent,set()))&symbols.keys()-closure:
                        closure.add(dep)
                        queue.append(dep)
                signature=json.dumps([(n,self.selected[n].digest) for n in sorted(closure)])+str(VERSION)+name
                fingerprint=hashlib.sha256(signature.encode()).hexdigest()
                fingerprints[name]=fingerprint
                cached=self.root/"compiled"/(fingerprint+".json") if self.root else None
                if name in self.previous.get("modules",{}) and self.previous.get("fingerprints",{}).get(name)==fingerprint:
                    modules[name]=self.previous["modules"][name]
                    continue
                if cached and cached.exists():
                    try:
                        items=json.loads(cached.read_text("utf-8"))
                        if not isinstance(items,dict):
                            raise ValueError()
                        modules[name]=items
                        continue
                    except (OSError,ValueError):
                        pass
                # PySMI resolves original symbols and numerical OIDs against real symbol tables.
                tables={n:deepcopy(symbols[n]) for n in closure}
                generator=IntermediateCodeGen()
                _,items=generator.gen_code(deepcopy(self.selected[name].ast),tables,genTexts=True)
                for symbol,details in self.selected[name].details.items():
                    if symbol in items:
                        items[symbol].update(details)
                def qualify(value):
                    if isinstance(value,dict):
                        for key in ("SYNTAX","WRITE-SYNTAX"):
                            if isinstance(value.get(key),tuple):
                                value[key]=generator.prep_data([value[key]])[0][1]
                        if value.get("module")==name and value.get("object") not in items:
                            owners=[m for m,syms in self.selected[name].imports.items() if value.get("object") in syms]
                            if len(owners)==1:value["module"]=owners[0]
                        for child in value.values():qualify(child)
                    elif isinstance(value,list):
                        for child in value:qualify(child)
                qualify(items)
                modules[name]=dict(items)
                if cached:
                    atomic_write(cached,json.dumps(items,ensure_ascii=False).encode("utf-8"))
            except Exception as exc:
                failed.add(name)
                self.issue(name,"parser",detail=exc)
        from .mib_validation import validate
        candidate=Catalog({"modules":modules,"imports":{n:list(r.imports) for n,r in self.selected.items()},
            "records":{n:r.metadata() for n,r in self.selected.items()},"base":[],"problems":[]})
        semantic=validate(candidate)
        for name,symbol,detail in semantic:
            self.issue(name,"semantic",symbols=(symbol,),detail=detail,object_name=symbol)
        if self.state["validation"]=="strict":
            rejected={name for name,_,_ in semantic if self.selected[name].origin!="builtin"}
            while True:
                expanded=rejected|{n for n in modules if self.selected[n].origin!="builtin" and set(self.selected[n].imports)&rejected}
                if expanded==rejected:break
                rejected=expanded
            failed.update(rejected)
            for name in rejected:modules.pop(name,None)
        # A failing replacement keeps the previously working definitions visible.
        for name in sorted(failed):
            if name not in blocked and name in self.previous.get("modules",{}):
                modules[name]=self.previous["modules"][name]
                if name in self.previous.get("records",{}):
                    old=Module(**self.previous["records"][name])
                    self.selected[name]=next((r for r in self.records[name] if r.digest==old.digest),old)
                self.issue(name,"retained")
        self.doc={"modules":modules,"imports":{n:list(r.imports) for n,r in self.selected.items()},
                  "base":sorted(n for n,r in self.selected.items() if r.origin=="builtin"),
                  "locations":{n:r.path for n,r in self.selected.items()},"issues":dict(self.issues),
                  "records":{n:r.metadata() for n,r in self.selected.items()},"roots":sorted(roots),
                  "order":dependency_order({n:set(self.selected[n].imports)&modules.keys() for n in modules}),"fingerprints":fingerprints,
                  "problems":[self.problem_text(i) for values in self.issues.values() for i in values if i["kind"]!="conflict"
                    and not (i["kind"]=="semantic" and self.selected[i["module"]].origin=="builtin")],
                  "warnings":[self.problem_text(i) for values in self.issues.values() for i in values
                    if i["kind"]=="semantic" and self.selected[i["module"]].origin=="builtin"]}
        self.doc["providers"]=deepcopy(self.state["providers"])
        self.doc["validation"]=self.state["validation"]
        self.checkpoint()
        self.state["excluded"]=sorted(blocked-wanted)
        if self.root:
            for name in sorted(wanted):
                record=self.selected.get(name)
                if record is None or record.origin=="builtin":
                    continue
                self.checkpoint()
                path=Path(record.path)
                dest=self.root/"files"/(record.digest+".mib")
                if not dest.exists() or hashlib.sha256(dest.read_bytes()).hexdigest()!=record.digest:
                    data=path.read_bytes()
                    if hashlib.sha256(data).hexdigest()!=record.digest:
                        raise OSError(t("mib.source_changed",file=record.original))
                    atomic_write(dest,data)
                self.state["files"][str(dest)]=record.original
                self.state.setdefault("file_modules",{})[str(dest)]=sorted(
                    n for n,versions in self.records.items() if any(r.digest==record.digest for r in versions))
                record.path=str(dest)
                record.origin="user"
                self.doc["locations"][name]=str(dest)
                self.doc["records"][name]=record.metadata()
            self.state["pins"]={n:self.selected[n].digest for n in modules if n in self.selected}
        return Catalog(self.doc)

    @staticmethod
    def problem_text(issue):
        return t("mib.problem",module=issue["module"],file=issue["file"],line=issue["line"],
                 reason=t("mib.reason."+issue["kind"]),dependency=issue["dependency"],
                 symbols=", ".join(issue["symbols"]),detail=render(issue.get("message",issue["detail"])))

    def dependents(self, names, active=True):
        selected=set(names)
        scope=set(self.doc.get("modules",{})) if active else set(self.selected)
        reverse=defaultdict(set)
        for name in scope:
            for dep in self.selected[name].imports:
                reverse[dep].add(name)
        pending=list(selected)
        while pending:
            dep=pending.pop()
            for name in sorted(reverse[dep]-selected):
                selected.add(name)
                pending.append(name)
        return selected-set(names)

    def unload(self, names):
        names=set(names)
        order=[n for n in reversed(self.doc.get("order",[])) if n in names]
        order.extend(sorted(names-set(order)))
        self.state["excluded"]=sorted(set(self.state["excluded"])|names)
        self.doc["modules"]={n:m for n,m in self.doc["modules"].items() if n not in names}
        return order

    def remove(self, names):
        names=set(names)
        order=self.unload(names)
        failures={}
        file_modules=self.state.setdefault("file_modules",{})
        for cached,original in list(self.state["files"].items()):
            path=Path(cached)
            members=set(file_modules.get(cached,[]))
            if not members and path.is_file():
                try:
                    from .mibs import source_text
                    clean=METADATA.sub(lambda m:re.sub(r"[^\n]"," ",m.group()),source_text(path))
                    members=set(HEADER.findall(clean))
                except OSError as exc:
                    failures.update({n:str(exc) for n,r in self.selected.items() if n in names and r.original==original})
                    continue
            affected=members&names
            if not affected or members-names-set(self.state.get("removed",[])):
                continue
            try:
                # References from an older portable location are unregistered, never deleted.
                if self.root and path.resolve().is_relative_to(self.root):
                    if path.is_symlink():
                        raise OSError(t("mib.managed_path"))
                    path.unlink(missing_ok=True)
                self.state["files"].pop(cached,None)
                file_modules.pop(cached,None)
            except OSError as exc:
                failures.update({name:str(exc) for name in affected})
        successes=[]
        for name in order:
            record=self.selected.get(name)
            if record is None or name in failures:
                continue
            if record.origin=="builtin":
                self.state["hidden"]=sorted(set(self.state["hidden"])|{name})
            self.state["roots"]=[n for n in self.state["roots"] if n!=name]
            self.state["removed"]=sorted(set(self.state.get("removed",[]))|{name})
            self.doc.get("records",{}).pop(name,None)
            self.doc.get("locations",{}).pop(name,None)
            self.selected.pop(name,None)
            self.records.pop(name,None)
            successes.append(name)
        return successes,failures
