"""Rebuild the pinned upstream wheel with the documented integer-width correction.

No SNMP/BER encoder is implemented here. This changes only pyasn1's existing
Python integer-to-bytes helper; all BER processing stays in upstream pyasn1.
"""
import base64
import csv
import hashlib
import io
import json
from pathlib import Path
import zipfile

ROOT=Path(__file__).resolve().parents[1]
VERSION="0.6.5+fieldwork.1"


def run():
    directory=ROOT/"vendor"
    upstream=directory/"upstream/pyasn1-0.6.5-py3-none-any.whl"
    if not upstream.exists():
        import requests
        metadata=requests.get("https://pypi.org/pypi/pyasn1/0.6.5/json",timeout=30)
        metadata.raise_for_status()
        entry=next(e for e in metadata.json()["urls"] if e["filename"]==upstream.name)
        response=requests.get(entry["url"],timeout=30)
        response.raise_for_status()
        assert hashlib.sha256(response.content).hexdigest()==entry["digests"]["sha256"]
        upstream.parent.mkdir(parents=True,exist_ok=True)
        upstream.write_bytes(response.content)
        (directory/"upstream/provenance.json").write_text(json.dumps(entry,indent=2),encoding="utf-8")
    provenance=json.loads((directory/"upstream/provenance.json").read_text(encoding="utf-8"))
    assert hashlib.sha256(upstream.read_bytes()).hexdigest()==provenance["digests"]["sha256"]
    with zipfile.ZipFile(upstream) as archive:
        files={name:archive.read(name) for name in archive.namelist() if not name.endswith("/")}
    helper="pyasn1/compat/integer.py"
    original=files[helper].decode("utf-8")
    before="length = max(value.bit_length(), length)"
    after="length = max((~value if signed and value < 0 else value).bit_length(), length)"
    assert original.count(before)==1
    files[helper]=original.replace(before,after).encode("utf-8")
    files["pyasn1/__init__.py"]=files["pyasn1/__init__.py"].replace(b"0.6.5",VERSION.encode())
    renamed={}
    for name,data in files.items():
        name=name.replace("pyasn1-0.6.5.dist-info/",f"pyasn1-{VERSION}.dist-info/")
        if name.endswith("/RECORD"):
            continue
        if name.endswith("/METADATA"):
            data=data.replace(b"Version: 0.6.5",f"Version: {VERSION}".encode())
        renamed[name]=data
    record=io.StringIO(newline="")
    writer=csv.writer(record,lineterminator="\n")
    for name,data in sorted(renamed.items()):
        digest=base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        writer.writerow((name,"sha256="+digest,len(data)))
    record_name=f"pyasn1-{VERSION}.dist-info/RECORD"
    writer.writerow((record_name,"",""))
    renamed[record_name]=record.getvalue().encode()
    result=directory/f"pyasn1-{VERSION}-py3-none-any.whl"
    with zipfile.ZipFile(result,"w",zipfile.ZIP_DEFLATED) as archive:
        for name,data in sorted(renamed.items()):
            info=zipfile.ZipInfo(name,date_time=(2026,11,28,0,0,0))
            info.compress_type=zipfile.ZIP_DEFLATED
            info.external_attr=0o644<<16
            archive.writestr(info,data)
    print(result.name,hashlib.sha256(result.read_bytes()).hexdigest())


if __name__=="__main__":run()
