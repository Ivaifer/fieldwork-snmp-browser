"""Package a native onedir ELF bundle; never copy a developer workspace."""
import argparse
import gzip
import hashlib
from importlib.metadata import distribution
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fieldwork import __version__

# Bundles built on Ubuntu 24.04 use a glibc 2.39 baseline. Check on Debian 13 too.
DEPENDS = ("libc6 (>= 2.39), libstdc++6, libgcc-s1, libglib2.0-0t64, libgl1, "
           "libegl1, libdbus-1-3, libfontconfig1, libfreetype6, libx11-6, libx11-xcb1, "
           "libxext6, libxrender1, libxi6, libsm6, libice6, libxkbcommon0, "
           "libxkbcommon-x11-0, libxcb1, libxcb-cursor0, libxcb-icccm4, libxcb-image0, "
           "libxcb-keysyms1, libxcb-randr0, libxcb-render0, libxcb-render-util0, "
           "libxcb-shape0, libxcb-shm0, libxcb-sync1, libxcb-xfixes0, "
           "libxcb-xkb1, libwayland-client0, libwayland-cursor0, libwayland-egl1")


def notices(destination):
    for line in (ROOT / "requirements-linux-lock.txt").read_text().splitlines():
        name = "pyasn1" if line.endswith(".whl") else line.split("==")[0]
        package = distribution(name)
        for entry in package.files or ():
            if ".dist-info" not in str(entry) or not any(
                    part.lower().startswith(("license", "copying", "notice", "authors")) for part in entry.parts):
                continue
            target = destination / "packages" / name / Path(*entry.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(package.locate_file(entry), target)
    # Include the interpreter's license, in addition to the checked-in notices.
    candidates = [Path(sys.base_prefix) / "LICENSE.txt", Path(sys.base_prefix) / "lib" /
                  f"python{sys.version_info.major}.{sys.version_info.minor}" / "LICENSE.txt",
                  Path(f"/usr/share/doc/python{sys.version_info.major}.{sys.version_info.minor}/copyright")]
    license_file = next((path for path in candidates if path.is_file()), None)
    if license_file is None:
        raise ValueError("CPython LICENSE.txt missing; supply it before redistribution")
    shutil.copyfile(license_file, destination / "CPython-LICENSE.txt")


def validate_bundle(bundle):
    executable = bundle / "Fieldwork"
    header = executable.read_bytes()[:20]
    if len(header) < 20 or header[:6] != b"\x7fELF\x02\x01" or header[18:20] != b"\x3e\x00":
        raise ValueError("Expected a native Linux x86_64 ELF executable")
    for resource in ("assets/catalog.json", "assets/i18n/en.json", "assets/i18n/ru.json", "assets/fieldwork.png"):
        if not (bundle / "_internal" / resource).is_file():
            raise ValueError(f"Missing bundled resource: {resource}")
    if not os.access(executable, os.X_OK):
        raise ValueError("Bundle executable is not executable")
    forbidden = {"FieldworkData", "workspace.dat", ".git", ".venv", ".venv-linux", ".qa"}
    if any(p.name in forbidden or p.suffix == ".fwsnap" for p in bundle.rglob("*")):
        raise ValueError("Developer or user data found inside bundle")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bundle", type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "linux":
        parser.error("Linux packaging must run on Linux")
    bundle = args.bundle.resolve()
    validate_bundle(bundle)
    release = ROOT / "release"
    release.mkdir(exist_ok=True)
    epoch = int(os.environ.get("SOURCE_DATE_EPOCH", "0"))
    with tempfile.TemporaryDirectory(prefix="fieldwork-package-") as temporary:
        stage = Path(temporary)
        portable = stage / "Fieldwork"
        shutil.copytree(bundle, portable, symlinks=True)
        for doc in ("LICENSE", "README.md", "BUILD.md", "TESTING.md", "THIRD-PARTY.md", "LIMITATIONS.md"):
            shutil.copyfile(ROOT / doc, portable / doc)
        shutil.copytree(ROOT / "legal", portable / "legal")
        shutil.copytree(ROOT / "docs", portable / "docs")
        shutil.copyfile(ROOT / "docs/LINUX.md", portable / "LINUX.md")
        notices(portable / "legal")
        archive = release / f"Fieldwork-{__version__}-linux-x64.tar.gz"
        def normalized(info):
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            info.mtime = epoch
            return info
        with archive.open("wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=epoch) as compressed:
            with tarfile.open(fileobj=compressed, mode="w") as tar:
                tar.add(portable, arcname="Fieldwork", filter=normalized)
        with tarfile.open(archive) as tar:
            for member in tar.getmembers():
                if member.isfile():
                    relative = Path(member.name).relative_to("Fieldwork")
                    if hashlib.sha256(tar.extractfile(member).read()).digest() != hashlib.sha256((portable / relative).read_bytes()).digest():
                        raise ValueError(f"Archive verification failed: {relative}")
        package = stage / "deb"
        shutil.copytree(portable, package / "opt/fieldwork", symlinks=True)
        applications = package / "usr/share/applications"
        applications.mkdir(parents=True)
        shutil.copyfile(ROOT / "packaging/linux/fieldwork.desktop", applications / "fieldwork.desktop")
        icons = package / "usr/share/icons/hicolor/256x256/apps"
        icons.mkdir(parents=True)
        shutil.copyfile(ROOT / "assets/fieldwork.png", icons / "fieldwork.png")
        binary = package / "usr/bin"
        binary.mkdir(parents=True)
        (binary / "fieldwork").symlink_to("/opt/fieldwork/Fieldwork")
        control = package / "DEBIAN"
        control.mkdir()
        size = sum(p.stat().st_size for p in package.rglob("*") if p.is_file() and not p.is_symlink()) // 1024
        (control / "control").write_text(
            f"Package: fieldwork\nVersion: {__version__}\nArchitecture: amd64\n"
            "Maintainer: Fieldwork project <fieldwork@users.noreply.github.com>\n"
            f"Installed-Size: {size}\nSection: net\nPriority: optional\nDepends: {DEPENDS}\n"
            "Recommends: gnome-keyring | kwallet6 | keepassxc\n"
            "Description: Fieldwork SNMP Browser\n"
            " Offline MIB browser and SNMPv1/v2c/v3 diagnostics for network devices.\n", encoding="utf-8")
        deb = release / f"fieldwork_{__version__}_amd64.deb"
        subprocess.run(["dpkg-deb", "--root-owner-group", "--build", str(package), str(deb)], check=True)
        subprocess.run(["dpkg-deb", "--info", str(deb)], check=True)
        checksum = release / f"SHA256SUMS-{__version__}-linux.txt"
        checksum.write_text("".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in (archive, deb)), encoding="utf-8")
        print(f"Created {archive}\nCreated {deb}\nCreated {checksum}")


if __name__ == "__main__":
    main()
