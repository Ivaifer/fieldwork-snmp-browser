"""Create portable and source archives from explicit inputs and verify the products."""
import argparse
import hashlib
from importlib.metadata import distribution
from pathlib import Path
import struct
import sys
import shutil
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from fieldwork import __version__
RELEASE = ROOT / "release"
DOCS = ("LICENSE", "README.md", "BUILD.md", "TESTING.md", "THIRD-PARTY.md", "LIMITATIONS.md")


def tree(directory):
    return sorted(p for p in directory.rglob("*") if p.is_file()
                  and "__pycache__" not in p.parts and p.suffix not in (".pyc", ".pyo"))


def package_notices():
    notices = [(Path(sys.base_prefix) / "LICENSE.txt", Path("legal/packages/CPython/LICENSE.txt"))]
    for requirement in (ROOT / "requirements-lock.txt").read_text("utf-8").splitlines():
        if requirement.endswith(".whl"):
            from packaging.utils import parse_wheel_filename
            name,version,_,_=parse_wheel_filename(Path(requirement).name)
            version=str(version)
        else:
            name, version = requirement.split("==")
        package = distribution(name)
        if package.version != version:
            raise ValueError(f"Expected {requirement}, found {package.version}")
        for entry in package.files or ():
            metadata = next((i for i, part in enumerate(entry.parts) if part.endswith(".dist-info")), None)
            if metadata is None:
                continue
            filename = entry.name.lower()
            if ("licenses" in entry.parts[metadata+1:] or filename.startswith(("license", "copying", "notice", "authors"))):
                notices.append((Path(package.locate_file(entry)), Path("legal/packages") / name / entry))
    return notices


def amd64(executable):
    with executable.open("rb") as stream:
        if stream.read(2) != b"MZ":
            return False
        stream.seek(0x3c)
        stream.seek(struct.unpack("<I", stream.read(4))[0])
        return stream.read(6) == b"PE\0\0\x64\x86"


def publish(path, folder, entries):
    # Keep a previous good release intact if writing or validating the archive fails.
    with NamedTemporaryFile(dir=RELEASE, suffix=".partial", delete=False) as stream:
        staging = Path(stream.name)
    try:
        with ZipFile(staging, "w", ZIP_DEFLATED, compresslevel=6) as archive:
            for source, target in sorted(entries, key=lambda pair:pair[1].as_posix()):
                mode = ZIP_STORED if source.name.endswith((".tar.gz", ".tar.xz")) else ZIP_DEFLATED
                archive.write(source, (Path(folder) / target).as_posix(), compress_type=mode)
        with ZipFile(staging) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)) or archive.testzip() is not None:
                raise ValueError(f"Archive integrity check failed for {path.name}")
        staging.replace(path)
        print(f"{path.name}   {path.stat().st_size:,} bytes   {len(entries)} files")
    finally:
        staging.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bundle", type=Path, default=ROOT / "build/staging/Fieldwork")
    args = parser.parse_args()
    bundle = args.bundle.resolve()
    executable = bundle / "Fieldwork.exe"
    if not amd64(executable) or not (bundle / "_internal/assets/catalog.json").is_file():
        raise ValueError("Expected a complete AMD64 PyInstaller directory with the offline MIB catalog.")
    RELEASE.mkdir(exist_ok=True)
    common = [(ROOT / name, Path(name)) for name in DOCS]
    for folder in ("docs", "legal"):
        common.extend((p, p.relative_to(ROOT)) for p in tree(ROOT / folder)
                      if not p.is_relative_to(ROOT / "legal/packages"))
    common.extend(package_notices())
    program = [(executable, Path(executable.name))]
    program.extend((p, p.relative_to(bundle)) for p in tree(bundle / "_internal"))
    binary_zip = RELEASE / f"Fieldwork-{__version__}-windows-x64.zip"
    publish(binary_zip, "Fieldwork", [*program, *common])
    source = [(ROOT / name, Path(name)) for name in
              ("run.py", "Fieldwork.spec", "build.ps1", "build-linux.sh", "requirements-lock.txt", "requirements-linux-lock.txt", ".gitignore", ".gitattributes")]
    for folder in ("fieldwork", "assets", "tests", "tools", "vendor", "packaging", ".github"):
        source.extend((p, p.relative_to(ROOT)) for p in tree(ROOT / folder))
    qt_source_dir = RELEASE / "qt-sources"
    if not qt_source_dir.is_dir():
        qt_source_dir = ROOT / "qt-sources"
    qt_inputs = sorted(qt_source_dir.glob("*.tar.*"))
    source.extend((p, Path("qt-sources") / p.name) for p in qt_inputs)
    source_zip = RELEASE / f"Fieldwork-{__version__}-source.zip"
    publish(source_zip, "Fieldwork-source", [*source, *common])
    verification_zip = RELEASE / f"Fieldwork-{__version__}-verification.zip"
    verification = [(p,p.relative_to(ROOT)) for p in tree(ROOT / f"docs/verification/v{__version__}")]
    verification.append((ROOT / "docs/REMEDIATION_SPEC.md",Path("docs/REMEDIATION_SPEC.md")))
    verification.append((ROOT / "assets/build-info.json",Path("build-info.json")))
    publish(verification_zip,"Fieldwork-verification",verification)
    shutil.copyfile(ROOT / "assets/build-info.json",RELEASE / "build-info.json")
    checksums = []
    for path in [binary_zip, source_zip, verification_zip, RELEASE / "build-info.json", *qt_inputs]:
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        relative = path.name if path.parent == RELEASE else "qt-sources/" + path.name
        checksums.append(f"{digest}  {relative}")
    (RELEASE / f"SHA256SUMS-{__version__}.txt").write_text("\n".join(checksums) + "\n", "utf-8", newline="\n")


if __name__ == "__main__":
    main()
