"""Package the audit overlay, exact evidence and replay scripts, without a new app release."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import struct
import zipfile

ROOT = Path(__file__).resolve().parents[1]
AUDIT = ROOT / "docs/audit"


def summarize_pcaps():
    summary={}
    for path in sorted((AUDIT/"evidence").glob("*.pcap")):
        with path.open("rb") as stream:
            header=stream.read(24)
            assert len(header)==24 and struct.unpack("<I",header[:4])[0]==0xa1b2c3d4,path
            assert struct.unpack("<I",header[20:24])[0]==101,path
            count=size=0
            while item:=stream.read(16):
                assert len(item)==16,path
                sec,usec,included,original=struct.unpack("<IIII",item)
                packet=stream.read(included)
                assert len(packet)==included==original and 0<=usec<1000000,path
                assert packet[0]>>4 in (4,6),path
                count+=1
                size+=included
        summary[path.name]={"packets":count,"network_bytes":size,"sha256":hashlib.sha256(path.read_bytes()).hexdigest()}
    (AUDIT/"evidence/pcap-index.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
    return summary


def run():
    results=json.loads((AUDIT/"evidence/audit-results.json").read_text(encoding="utf-8"))
    counts=Counter(r["result"] for r in results)
    assert dict(counts)=={"FAIL":10,"PASS":15},counts
    assert "Ran 51 tests" in (AUDIT/"evidence/baseline-tests.txt").read_text(encoding="utf-8",errors="replace")
    matrix=json.loads((AUDIT/"matrix.json").read_text(encoding="utf-8"))
    assert len(matrix)==70
    pcaps=summarize_pcaps()
    files=[ROOT/"LICENSE",ROOT/"requirements-lock.txt",ROOT/"BUILD.md",ROOT/"THIRD-PARTY.md"]
    files+=[ROOT/"legal/Net-SNMP-COPYING.txt"]  # Original vendor MIB fixture in tests/fixtures.
    files+=sorted(p for p in AUDIT.rglob("*") if p.is_file())
    files+=sorted(p for p in (ROOT/"tests").rglob("*") if p.suffix in (".py",".java",".mib",".txt",".my"))
    files+=sorted((ROOT/"tools").glob("audit_*.py"))
    files+=[ROOT/"tools/run_rfc_audit.py",ROOT/"tools/package_audit.py"]
    for name in ("Get-TestPeer.ps1","Get-MibReference.ps1","check_mib_reference.py","check_layout.py","smoke_portable.py",
                 "Invoke-PortableButton.ps1","Invoke-PortablePoll.ps1","Inspect-PortableMib.ps1"):
        files.append(ROOT/"tools"/name)
    files=sorted(set(files))
    output=ROOT/"release/Fieldwork-v0.1.0-RFC-audit.zip"
    output.parent.mkdir(exist_ok=True)
    hashes={p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    with zipfile.ZipFile(output,"w",zipfile.ZIP_DEFLATED,compresslevel=9) as archive:
        for p in files:
            archive.write(p,"Fieldwork-audit/"+p.relative_to(ROOT).as_posix())
        archive.writestr("Fieldwork-audit/SHA256FILES.json",json.dumps(hashes,ensure_ascii=False,indent=2))
    with zipfile.ZipFile(output) as archive:
        assert archive.testzip() is None
        for name,digest in hashes.items():
            assert hashlib.sha256(archive.read("Fieldwork-audit/"+name)).hexdigest()==digest,name
    digest=hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_suffix(".sha256").write_text(f"{digest}  {output.name}\n",encoding="ascii")
    print(json.dumps({"archive":str(output),"bytes":output.stat().st_size,"files":len(files),
                      "pcaps":len(pcaps),"packets":sum(v["packets"] for v in pcaps.values()),"sha256":digest}))


if __name__=="__main__":
    run()
