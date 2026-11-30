"""Exercise a packaged GUI over X11/Xvfb using the independent SNMP4J peer."""
from dataclasses import asdict
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.peer import Peer, compile_peer
from tests.test_core import PARENT, CHILD
from fieldwork.domain import Device
from fieldwork.storage import StateStore


def run(executable):
    compile_peer()
    peer = Peer()
    try:
        with tempfile.TemporaryDirectory(prefix="Fieldwork Linux QA ") as directory:
            store = StateStore(directory)
            child = Path(directory) / "child.mib"
            child.write_text(CHILD, encoding="utf-8")
            (Path(directory) / "parent.mib").write_text(PARENT, encoding="utf-8")
            device = Device(version="v3", port=peer.port, username="priv1", level="authPriv",
                            auth_password="auth-test-only", priv_password="priv-test-only")
            store.save({"language": "ru", "sessions": [{"device": asdict(device),
                        "oid": "1.3.6.1.2.1.1", "op": "BULK WALK"}], "sources": {str(child): str(child)}})
            env = dict(os.environ, QT_QPA_PLATFORM="xcb")
            for name in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "QT_PLUGIN_PATH", "LD_LIBRARY_PATH"):
                env.pop(name, None)
            # Only system executables are available to the packaged process.
            env["PATH"] = "/usr/bin:/bin"
            process = subprocess.Popen([str(executable), "--data-dir", directory], cwd=directory, env=env)
            try:
                found = subprocess.check_output(["xdotool", "search", "--sync", "--onlyvisible",
                                                  "--name", "Fieldwork"], text=True, timeout=40)
                window = found.splitlines()[-1]
                subprocess.run(["xdotool", "windowfocus", "--sync", window], check=True, timeout=10)
                subprocess.run(["xdotool", "key", "--clearmodifiers", "F5"], check=True, timeout=10)
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        raise AssertionError(f"Packaged GUI exited: {process.returncode}")
                    state = store.load()
                    if state.get("history") and len(state.get("sources", {})) == 2:
                        break
                    time.sleep(.1)
                else:
                    raise AssertionError("No saved request / offline imported MIB from packaged GUI")
                result = state["history"][-1]
                assert result["count"] == 7 and result["status"].get("message") == "status.completed", result
                assert b"auth-test-only" not in store.path.read_bytes()
                print("PASS: packaged Linux GUI, ru, SNMPv3 authPriv BULK WALK, 7 OIDs, offline MIB import, encrypted state")
            finally:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
    finally:
        peer.close()


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
