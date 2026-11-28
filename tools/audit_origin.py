"""Verify exact production origin and portable archive before attributing results."""
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def run():
    commit = subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip()
    tracked = subprocess.check_output(["git","ls-tree","-r","--name-only","HEAD","--",
        "fieldwork","assets","requirements-lock.txt","Fieldwork.spec","build.ps1"],cwd=ROOT,text=True).splitlines()
    mismatches=[]
    for name in tracked:
        original=subprocess.check_output(["git","show",f"HEAD:{name}"],cwd=ROOT)
        # Git-normalized LF text and Windows working files may differ only by CRLF.
        current=(ROOT/name).read_bytes()
        binary=name.startswith("assets/mibs/") or name.endswith((".png",".ico"))
        if (current if binary else current.replace(b"\r\n",b"\n")) != (original if binary else original.replace(b"\r\n",b"\n")):
            mismatches.append(name)
    archive=ROOT/"release/Fieldwork-windows-x64.zip"
    checked=0
    with zipfile.ZipFile(archive) as bundle:
        assert bundle.testzip() is None
        for name in bundle.namelist():
            if name.endswith("/"):
                continue
            relative=Path(name).relative_to("Fieldwork")
            actual=ROOT/"release/Fieldwork"/relative
            if not actual.exists() or actual.read_bytes()!=bundle.read(name):
                mismatches.append(name)
            checked+=1
    # The published manifest's schema is kept as data; exact source identity was
    # already checked against HEAD above, with no newline conversion for MIB.
    report={"commit":commit,"git_tag":"v0.1.0","internal_python_version":"1.0.0",
            "production_files_checked":len(tracked),"portable_files_checked":checked,
            "portable_zip_sha256":hashlib.sha256(archive.read_bytes()).hexdigest(),
            "mismatches":mismatches}
    (ROOT/"docs/audit/evidence/origin.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(report)
    assert not mismatches,mismatches


if __name__=="__main__":
    run()
