"""Run the repeatable v0.1.0 audit; preserve open findings as FAIL, not PASS."""
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import subprocess
import sys
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class Result(unittest.TextTestResult):
    known = {
        "test_F01_bulk_zero_repetitions": "max-repetitions.",
        "test_F02_set_lost_reply_has_unknown_outcome": "Regex didn't match",
        "test_F03_display_hint_is_applied": "'ABCDEF' != '41:42:43:44:45:46'",
        "test_F04_oid_conflict_has_diagnostic": "Conflicting types silently",
        "test_F05_empty_walk_is_not_reported_complete": "RequestError not raised",
        "test_F06_unexpected_source_is_discarded": "Lists differ: [99] != [7]",
        "test_F07_negative_integer_minimal_ber": "'0202ff80' != '020180'",
        "test_F07_negative_integer_independent_decoder": "IllegalStateException: timeout",
        "test_F08_capabilities_supports_is_preserved": "'auditGroup' not found",
        "test_F09_reversed_range_is_diagnosed": "Invalid descending SMI range",
    }
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.records = []

    def startTest(self, test):
        self.started = time.monotonic()
        super().startTest(test)

    def record(self, test, status, detail=""):
        self.records.append({"test": test.id(), "result": status,
                             "seconds": round(time.monotonic()-self.started, 3), "detail": detail})

    def addSuccess(self, test):
        super().addSuccess(test)
        self.record(test, "PASS")

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        detail=self._exc_info_to_string(err,test)
        signature=self.known.get(test._testMethodName)
        # A missing JDK or unrelated setup failure is never counted as a
        # reproduction of a conformance defect just because it was expected.
        self.record(test, "FAIL" if signature and signature in detail else "ERROR", detail)

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.record(test, "FAIL", self._exc_info_to_string(err, test))

    def addError(self, test, err):
        super().addError(test, err)
        self.record(test, "ERROR", self._exc_info_to_string(err, test))

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.record(test, "REVIEW", "Known finding no longer reproduced; revise baseline and report.")


def run():
    from tests.peer import compile_peer
    compile_peer()  # Fail preflight if the independent peer/JDK is unavailable.
    dest = ROOT / "docs/audit/evidence"
    dest.mkdir(parents=True, exist_ok=True)
    version = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    production = sorted((ROOT/"fieldwork").rglob("*.py")) + sorted((ROOT/"fieldwork").rglob("*.json"))
    production += [ROOT/"assets/catalog.json", ROOT/"requirements-lock.txt", ROOT/"release/Fieldwork/Fieldwork.exe"]
    manifest = {"commit": version, "audit_utc": datetime.now(timezone.utc).isoformat(),
                "os": platform.platform(), "python": platform.python_version(), "architecture": platform.machine(),
                "dependencies": {n: importlib.metadata.version(n) for n in ("pysnmp", "pyasn1", "pysmi", "PySide6-Essentials", "cryptography")},
                "files": {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in production}}
    (dest/"environment.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    suite = unittest.defaultTestLoader.loadTestsFromName("tests.audit_protocol")
    with (dest/"audit-tests.txt").open("w", encoding="utf-8") as stream:
        result = unittest.TextTestRunner(stream=stream, verbosity=2, resultclass=Result).run(suite)
    (dest/"audit-results.json").write_text(json.dumps(result.records, ensure_ascii=False, indent=2), encoding="utf-8")
    counts = {s: sum(r["result"]==s for r in result.records) for s in ("PASS", "FAIL", "ERROR", "REVIEW")}
    print(json.dumps(counts))
    # An audit with confirmed findings is a completed audit, but not a passing conformance gate.
    return 1 if any(counts[s] for s in ("FAIL", "ERROR", "REVIEW")) else 0


if __name__ == "__main__":
    raise SystemExit(run())
