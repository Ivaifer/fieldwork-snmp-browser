"""Compare the shipped definitions with the independent libsmi parser used by SnmpB."""
import argparse
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from fieldwork.mibs import Catalog, MIB_DIR


def normalize_type(name):
    return {"INTEGER":"Integer32","OCTET STRING":"OctetString","OBJECT IDENTIFIER":"ObjectIdentifier",
            "BITS":"Bits","Enumeration":"Integer32","NetworkAddress":"IpAddress"}.get(name,name)


def compare(executable):
    catalog=Catalog.standard()
    results=[]
    env={**os.environ,"SMIPATH":"assets/mibs"}
    scratch=ROOT/".qa"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as directory:
        config=Path(directory)/"empty.conf"
        config.write_text("",encoding="utf-8")
        for name in sorted(catalog.modules):
            result=subprocess.run([str(executable),"-c",config.relative_to(ROOT).as_posix(),"-k","-l","3","-f","python",f"assets/mibs/{name}.txt"],
                                  env=env,cwd=ROOT,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=30)
            record={"module":name,"returncode":result.returncode,"oids":0,"types":0,"indices":0,"differences":[],"diagnostic":result.stderr.strip()}
            try:
                tree=ast.parse(result.stdout)
                # Parse data literals only. Vendor descriptions are never executed.
                reference=next(ast.literal_eval(x.value) for x in tree.body if isinstance(x,ast.Assign)
                               and any(isinstance(t,ast.Name) and t.id=="MIB" for t in x.targets))
            except (SyntaxError,ValueError,StopIteration):
                record["skipped"]=True
                results.append(record)
                continue
            ours=catalog.doc["modules"][name]
            for section in ("nodes","groups","compliances"):
                for symbol,definition in reference.get(section,{}).items():
                    actual=ours.get(symbol,{})
                    if not actual.get("oid") or not definition.get("oid"):
                        continue
                    record["oids"]+=1
                    if definition["oid"]!=actual["oid"]:
                        record["differences"].append({"symbol":symbol,"field":"oid","libsmi":definition["oid"],"fieldwork":actual["oid"]})
                    syntax=definition.get("syntax",{}).get("type")
                    if syntax and actual.get("syntax",{}).get("type"):
                        wanted=(syntax.get("name") or syntax.get("parent module",{}).get("type") or syntax.get("basetype")) if isinstance(syntax,dict) else syntax
                        found=actual["syntax"]["type"]
                        if isinstance(syntax,dict) and not syntax.get("name") and not syntax.get("parent module"):
                            found=catalog.syntax(catalog.by_name[f"{name}::{symbol}"])[0]
                        record["types"]+=1
                        if normalize_type(wanted)!=normalize_type(found):
                            record["differences"].append({"symbol":symbol,"field":"syntax","libsmi":wanted,"fieldwork":found})
                    if definition.get("nodetype")=="row" and actual.get("indices"):
                        wanted=definition.get("linkage",[])
                        found=[idx["object"] for idx in actual["indices"]]
                        record["indices"]+=1
                        if wanted!=found:
                            record["differences"].append({"symbol":symbol,"field":"index","libsmi":wanted,"fieldwork":found})
            results.append(record)
    report={"reference":"libsmi 0.5.0 / smidump","modules":len(results),
            "compared":sum(not r.get("skipped",False) for r in results),
            "oids":sum(r["oids"] for r in results),"types":sum(r["types"] for r in results),
            "indices":sum(r["indices"] for r in results),
            "reference_diagnostics":sum(bool(r["diagnostic"]) for r in results),
            "differences":sum(len(r["differences"]) for r in results),"results":results}
    output=ROOT/".qa"/"mib-reference.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print({k:v for k,v in report.items() if k!="results"})
    return report


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--smidump",type=Path,default=ROOT/".tools/libsmi/mingw64/bin/smidump.exe")
    args=parser.parse_args()
    report=compare(args.smidump.resolve())
    sys.exit(bool(report["differences"]) or not report["compared"])
