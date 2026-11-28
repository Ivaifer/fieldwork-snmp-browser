"""Capture primary RFC metadata and errata; no project data is transmitted."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parents[1]
RFCS = (1155, 1157, 1212, 1215, 1901, 2578, 2579, 2580,
        3411, 3412, 3413, 3414, 3416, 3417, 3584, 3826, 7860, 5590, 5343, 4789)


def run():
    output = ROOT / "docs/audit/evidence"
    output.mkdir(parents=True, exist_ok=True)
    all_errata = requests.get("https://www.rfc-editor.org/api/v1/errata.json", timeout=60)
    all_errata.raise_for_status()
    errata = all_errata.json()

    def fetch(number):
        url = f"https://www.rfc-editor.org/rfc/rfc{number}.json"
        response = requests.get(url, timeout=40)
        response.raise_for_status()
        text = requests.get(f"https://www.rfc-editor.org/rfc/rfc{number}.txt", timeout=40)
        text.raise_for_status()
        # Full normative text is kept locally, not copied into the audit deliverable.
        local = ROOT / ".qa/rfc"
        local.mkdir(parents=True, exist_ok=True)
        (local / f"rfc{number}.txt").write_bytes(text.content)
        record = {"url": url, "metadata": response.json(),
                  "text_sha256": hashlib.sha256(text.content).hexdigest(),
                  "errata": [e for e in errata if e["doc-id"] == f"RFC{number}"]}
        return str(number), record

    with ThreadPoolExecutor(max_workers=2) as pool:
        records = dict(pool.map(fetch, RFCS))
    doc = {"retrieved_utc": datetime.now(timezone.utc).isoformat(),
           "errata_url": all_errata.url, "rfcs": records}
    (output / "rfc-sources.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    for number, record in records.items():
        m = record["metadata"]
        print(number, m.get("status"), "updated_by", m.get("updated_by"),
              "obsoleted_by", m.get("obsoleted_by"), "errata", len(record["errata"]))


if __name__ == "__main__":
    run()
