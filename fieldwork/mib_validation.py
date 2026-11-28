"""Semantic checks over the library-produced model, separate from SMI syntax parsing."""
from .i18n import t
from .mibs import Node


def intervals(items):
    output=[]
    for item in sorted(items,key=lambda v:v["min"]):
        lo,hi=item["min"],item["max"]
        if output and lo<=output[-1][1]+1:
            output[-1]=(output[-1][0],max(output[-1][1],hi))
        else:output.append((lo,hi))
    return output


def subset(child,parent):
    return all(any(c<=a and b<=d for c,d in intervals(parent)) for a,b in intervals(child))


def validate(catalog):
    problems=[]
    def issue(module,name,key,**params):
        problems.append((module,name,t("mib.check."+key,object=name,**params)))
    def refinement(module,name,owner,record):
        target=catalog.reference(owner,record["object"])
        if target is None:return
        base,limits=catalog.syntax(target)
        for key in ("SYNTAX","WRITE-SYNTAX"):
            syntax=record.get(key)
            if not isinstance(syntax,dict):continue
            child,child_limits=catalog.syntax(Node(module,{"syntax":syntax},()))
            normalize=lambda value:{"INTEGER":"Integer32"}.get(value,value)
            if normalize(child)!=normalize(base):
                issue(module,name,"base_type",reference=target.full_name)
            for constraint in ("range","size"):
                values=child_limits.get(constraint)
                parent=limits.get(constraint)
                if values and any(v["min"]>v["max"] or (constraint=="size" and v["min"]<0) for v in values):
                    issue(module,name,"bounds",constraint=constraint,values=str(values))
                elif values and parent and not subset(values,parent):
                    issue(module,name,"widening",constraint=constraint,values=str(values),parent=str(parent))
            if key=="SYNTAX":base,limits=child,child_limits
    for module,entries in catalog.doc["modules"].items():
        for name,info in entries.items():
            if not isinstance(info,dict):continue
            syntax=info.get("syntax",info.get("type"))
            if syntax and info.get("nodetype") not in ("row","table"):
                node=Node(module,{"name":name,"syntax":syntax},())
                chain=catalog.type_chain(node)
                base,_=catalog.syntax(node)
                if module in ("SNMPv2-SMI","RFC1155-SMI"):
                    base={"Counter":"Counter32","Gauge":"Gauge32"}.get(name,name) if name in {
                        "Integer32","Unsigned32","Counter32","Counter64","TimeTicks","Gauge32","Counter","Gauge"} else base
                native={"INTEGER":(-2147483648,2147483647),"Integer32":(-2147483648,2147483647),
                    "Unsigned32":(0,4294967295),"Gauge32":(0,4294967295),"Counter32":(0,4294967295),
                    "TimeTicks":(0,4294967295),"Counter64":(0,18446744073709551615)}
                for _,item in chain:
                    for key,values in item.get("constraints",{}).items():
                        if key=="range" and base in native:
                            lo,hi=native[base]
                            if any(v["min"]<lo or v["max"]>hi for v in values):
                                issue(module,name,"native",type=base)
                        if key=="size" and any(v["max"]>65535 for v in values):
                            issue(module,name,"native",type="OCTET STRING SIZE")
                        if key=="enumeration" and base in native:
                            lo,hi=native[base]
                            if any(v<lo or v>hi for v in values.values()):issue(module,name,"native",type=base)
                for key in ("range","size"):
                    parent=None
                    for _,item in reversed(chain):
                        values=item.get("constraints",{}).get(key)
                        if not values:continue
                        if any(v["min"]>v["max"] or (key=="size" and v["min"]<0) for v in values):
                            issue(module,name,"bounds",constraint=key,values=str(values))
                            break
                        if parent is not None and not subset(values,parent):
                            issue(module,name,"widening",constraint=key,values=str(values),parent=str(parent))
                        parent=values
                seen=set()
                owner,cur=module,syntax
                while cur:
                    typ=cur.get("type","")
                    found=catalog.type_owner(owner,typ)
                    if found is None:break
                    if found in ("SNMPv2-SMI","RFC1155-SMI") and typ in {"Integer32","Unsigned32","Counter32","Counter64","Gauge32","TimeTicks","IpAddress","Opaque","Counter","Gauge","NetworkAddress"}:
                        break
                    if (found,typ) in seen:
                        issue(module,name,"cycle",type=typ)
                        break
                    seen.add((found,typ))
                    owner,cur=found,catalog.types[found,typ]
                child_enums=syntax.get("constraints",{}).get("enumeration")
                if child_enums:
                    for _,base in chain[1:]:
                        enums=base.get("constraints",{}).get("enumeration")
                        if enums and any(enums.get(k)!=v for k,v in child_enums.items()):
                            issue(module,name,"enumeration")
            if info.get("nodetype")=="row":
                indices=info.get("indices",[])
                for i,index in enumerate(indices):
                    ref=f"{index['module']}::{index['object']}"
                    target=catalog.by_name.get(ref)
                    if target is None:
                        issue(module,name,"reference",reference=ref)
                    elif index.get("implied"):
                        base,constraints=catalog.syntax(target)
                        fixed=constraints.get("size",[])
                        if i!=len(indices)-1 or base not in ("OCTET STRING","OBJECT IDENTIFIER") or (
                            len(fixed)==1 and fixed[0]["min"]==fixed[0]["max"]):
                            issue(module,name,"implied",reference=ref)
                seen={f"{module}::{name}"}
                current=info
                while current.get("augmention"):
                    aug=current["augmention"]
                    ref=f"{aug['module']}::{aug['object']}"
                    target=catalog.by_name.get(ref)
                    if ref in seen:
                        issue(module,name,"cycle",type=ref);break
                    if target is None or target.kind!="row":
                        issue(module,name,"reference",reference=ref);break
                    seen.add(ref)
                    current=target.info
            for support in info.get("supports",[]):
                owner=support["module"]
                for ref in support.get("includes",[]):
                    target=catalog.reference(owner,ref)
                    if target is None or target.info.get("class") not in ("objectgroup","notificationgroup"):
                        issue(module,name,"reference",reference=f"{owner}::{ref}")
                for variation in support.get("variations",[]):
                    refinement(module,name,owner,variation)
                    for ref in [variation["object"],*variation.get("CREATION-REQUIRES",[])]:
                        if catalog.reference(owner,ref) is None:
                            issue(module,name,"reference",reference=f"{owner}::{ref}")
            for compliance in info.get("compliance",[]):
                owner=compliance.get("module") or module
                for record in compliance.get("refinements",[]):
                    if record["kind"]=="OBJECT":refinement(module,name,owner,record)
                for ref in [*compliance.get("mandatory_groups",[]),*[r["object"] for r in compliance.get("refinements",[])]]:
                    if catalog.reference(owner,ref) is None:
                        issue(module,name,"reference",reference=f"{owner}::{ref}")
            links=[]
            for support in info.get("supports",[]):
                for ref in support.get("includes",[])+[v["object"] for v in support.get("variations",[])]:
                    target=catalog.reference(support["module"],ref)
                    if target:links.append(target.full_name)
            for compliance in info.get("compliance",[]):
                for ref in compliance.get("mandatory_groups",[])+[r["object"] for r in compliance.get("refinements",[])]:
                    target=catalog.reference(compliance.get("module") or module,ref)
                    if target:links.append(target.full_name)
            if links:info["conformance_links"]=sorted(set(links))
    return problems
