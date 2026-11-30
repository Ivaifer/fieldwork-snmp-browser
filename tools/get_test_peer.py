"""Download the pinned independent test agent on any supported OS."""
import hashlib
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
SHA256 = "9da8ce9700330be9c873adfa8706ae31182423e17ff071ff2a0ec0d4ba72631c"


def main():
    target = ROOT / ".tools/snmp4j-3.9.6.jar"
    if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == SHA256:
        return
    with urlopen("https://repo.maven.apache.org/maven2/org/snmp4j/snmp4j/3.9.6/snmp4j-3.9.6.jar", timeout=60) as response:
        raw = response.read()
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("SNMP4J checksum mismatch")
    target.parent.mkdir(parents=True, exist_ok=True)
    stage = target.with_suffix(".partial")
    stage.write_bytes(raw)
    stage.replace(target)


if __name__ == "__main__":
    main()
