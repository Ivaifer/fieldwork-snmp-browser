"""Publish a verified release, using GCM credentials only in process memory."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

import requests

ROOT = Path(__file__).resolve().parents[1]
OWNER = "Ivaifer"
REPO = "fieldwork-snmp-browser"
BASE = f"https://api.github.com/repos/{OWNER}/{REPO}"


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--linux", action="store_true", help="Include the verified Linux release assets.")
    args = parser.parse_args()
    info = json.loads((ROOT / "release/build-info.json").read_text("utf-8"))
    version = info["version"]
    tag = "v" + version
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    assert info["commit"] == head
    assert not subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT)
    names = [f"Fieldwork-{version}-{kind}.zip" for kind in ("windows-x64", "source", "verification")]
    names += [f"SHA256SUMS-{version}.txt", "build-info.json"]
    if args.linux:
        names += [f"Fieldwork-{version}-linux-x64.tar.gz", f"fieldwork_{version}_amd64.deb",
                  f"SHA256SUMS-{version}-linux.txt"]
    local = {}
    for name in names:
        path = ROOT / "release" / name
        with path.open("rb") as stream:
            local[name] = (path.stat().st_size, "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest())
    result = subprocess.run(["git", "credential", "fill"], cwd=ROOT,
        input=f"protocol=https\nhost=github.com\nusername={OWNER}\n\n", capture_output=True, text=True,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}, timeout=30)
    if result.returncode:
        raise RuntimeError("Git Credential Manager authentication is unavailable.")
    fields = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    token = fields.get("password")
    if not token:
        raise RuntimeError("No GCM credential available.")
    with requests.Session() as client:
        client.headers.update({"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
            "User-Agent": "Fieldwork-release", "X-GitHub-Api-Version": "2022-11-28"})

        def get(path):
            response = client.get(path if path.startswith("https:") else BASE + path, timeout=30)
            response.raise_for_status()
            return response.json()

        assert get("https://api.github.com/user")["login"].casefold() == OWNER.casefold()
        repository = get("")
        assert repository["private"] is False and repository["owner"]["login"] == OWNER
        assert get("/commits/main")["sha"] == head
        assert get(f"/commits/{tag}")["sha"] == head
        # Include drafts when resuming an interrupted upload.
        releases = get("/releases?per_page=100")
        release = next((item for item in releases if item["tag_name"] == tag), None)
        notes = (ROOT / f"docs/verification/v{version}/RELEASE_NOTES.md").read_text("utf-8")
        if release is None:
            response = client.post(BASE + "/releases", json={"tag_name": tag, "target_commitish": head,
                "name": f"Fieldwork SNMP Browser {version}", "body": notes, "draft": True,
                "prerelease": False}, timeout=30)
            response.raise_for_status()
            release = response.json()
        assets = {asset["name"]: asset for asset in release["assets"]}
        upload = release["upload_url"].split("{")[0]
        for name, expected in local.items():
            if name in assets:
                assert (assets[name]["size"], assets[name].get("digest")) == expected, "Existing asset differs: " + name
                continue
            assert release["draft"], "Refusing to add assets to an existing published release."
            with (ROOT / "release" / name).open("rb") as stream:
                response = client.post(upload, params={"name": name}, data=stream,
                    headers={"Content-Type": "application/octet-stream"}, timeout=(30, 600))
            response.raise_for_status()
            asset = response.json()
            assert (asset["size"], asset.get("digest")) == expected, "Uploaded digest differs: " + name
            print(json.dumps({"uploaded": name, "bytes": asset["size"], "digest": asset["digest"]}), flush=True)
        verified = get(f"/releases/{release['id']}")
        assets = {asset["name"]: asset for asset in verified["assets"]}
        assert all((assets[name]["size"], assets[name].get("digest")) == expected for name, expected in local.items())
        if verified["draft"]:
            response = client.patch(BASE + f"/releases/{release['id']}",
                json={"draft": False, "make_latest": "true"}, timeout=30)
            response.raise_for_status()
        # Verify the release without credentials, as a public visitor.
        response = requests.get(BASE + f"/releases/tags/{tag}", timeout=30)
        response.raise_for_status()
        public = response.json()
        assert not public["draft"] and not public["prerelease"]
        output = {"release": public["html_url"], "commit": head,
            "assets": [{key: asset.get(key) for key in ("name", "size", "digest", "browser_download_url")}
                for asset in public["assets"]]}
        (ROOT / ".qa").mkdir(exist_ok=True)
        (ROOT / f".qa/github-publication-{version}.json").write_text(json.dumps(output, indent=2), encoding="utf-8")
        print(json.dumps(output), flush=True)


if __name__ == "__main__":
    run()
