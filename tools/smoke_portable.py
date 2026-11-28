"""Run the shipped EXE, invoke Execute through Windows UI Automation, read its saved outcome."""
from dataclasses import asdict
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tests.peer import Peer,compile_peer
from tests.test_core import PARENT, CHILD
from fieldwork.domain import Device
from fieldwork.storage import StateStore

def run(exe):
    compile_peer()
    peer=Peer()
    try:
        with tempfile.TemporaryDirectory(prefix="Fieldwork QA ") as tmp:
            store=StateStore(tmp)
            child=Path(tmp)/"child.mib"
            child.write_text(CHILD)
            (Path(tmp)/"vendor-base.my").write_text(PARENT)
            device=Device(version="v3",port=peer.port,username="priv1",level="authPriv",
                          auth_password="auth-test-only",priv_password="priv-test-only")
            store.save({"language":"ru","sessions":[{"device":asdict(device),"oid":"1.3.6.1.2.1.1","op":"BULK WALK"}],
                        "sources":{str(child):str(child)}})
            env=dict(os.environ)
            for name in ("PYTHONHOME","PYTHONPATH","VIRTUAL_ENV","QT_PLUGIN_PATH","QT_QPA_PLATFORM"):
                env.pop(name,None)
            windows=os.environ["SystemRoot"]
            env["PATH"]=os.pathsep.join([os.path.join(windows,"System32"),windows])
            process=subprocess.Popen([str(exe),"--data-dir",tmp],env=env,cwd=tmp)
            try:
                powershell=shutil.which("powershell.exe")
                cmd=[powershell,"-NoProfile","-ExecutionPolicy","Bypass","-File",str(ROOT/"tools/Invoke-PortableButton.ps1"),
                     "-WindowProcessId",str(process.pid),"-Caption","Выполнить"]
                subprocess.run(cmd,check=True,timeout=40,creationflags=subprocess.CREATE_NO_WINDOW)
                deadline=time.monotonic()+20
                while time.monotonic()<deadline:
                    state=store.load()
                    if state.get("history") and len(state["sources"])==2:
                        break
                    time.sleep(.1)
                assert state.get("history"),"The EXE saved no completed request."
                result=state["history"][-1]
                assert result["count"]==7 and result["status"].get("message")=="status.completed",result["status"]
                assert len(state["sources"])==2,"Packaged offline SMI import failed."
                poll_cmd=[powershell,"-NoProfile","-ExecutionPolicy","Bypass","-File",str(ROOT/"tools/Invoke-PortablePoll.ps1"),
                          "-WindowProcessId",str(process.pid),"-Title","Опрос OID"]
                subprocess.run([*poll_cmd,"-Caption","Начать опрос","-Oid","1.3.6.1.2.1.2.2.1.10.1",
                                "-OidLabel","OID объекта"],check=True,timeout=25,creationflags=subprocess.CREATE_NO_WINDOW)
                deadline=time.monotonic()+12
                while peer.counter_reads()<2:
                    if time.monotonic()>deadline:
                        raise AssertionError("The packaged polling dialog made fewer than two real GETs.")
                    time.sleep(.1)
                subprocess.run([*poll_cmd,"-Caption","Остановить"],check=True,timeout=25,creationflags=subprocess.CREATE_NO_WINDOW)
                reads=peer.counter_reads()
                time.sleep(1)
                assert peer.counter_reads()==reads,"Polling continued after Stop."
                subprocess.run([*cmd[:-1],"Управление…"],check=True,timeout=40,creationflags=subprocess.CREATE_NO_WINDOW)
                inspected=subprocess.run([powershell,"-NoProfile","-ExecutionPolicy","Bypass","-File",str(ROOT/"tools/Inspect-PortableMib.ps1"),
                                "-WindowProcessId",str(process.pid)],capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=25,creationflags=subprocess.CREATE_NO_WINDOW)
                if inspected.returncode:
                    raise AssertionError(inspected.stdout+inspected.stderr)
                print(inspected.stdout.strip())
                print("PASS: native win-x64 EXE, Russian Execute, SNMPv3 authPriv BULK WALK, 7 OIDs, offline dependency import, DPAPI state, F8 polling dialog, repeated GET and Stop.")
            finally:
                subprocess.run([shutil.which("powershell.exe"),"-NoProfile","-Command",
                    f"(Get-Process -Id {process.pid}).CloseMainWindow()"],creationflags=subprocess.CREATE_NO_WINDOW,stdout=subprocess.DEVNULL)
                try: process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait()
    finally:
        peer.close()

if __name__=="__main__":
    run(Path(sys.argv[1]).resolve() if len(sys.argv)>1 else ROOT/"build/staging/Fieldwork/Fieldwork.exe")

