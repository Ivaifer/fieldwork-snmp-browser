"""Native EXE SET dialog, independent readback and actual UDP payload capture."""
from dataclasses import asdict
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from fieldwork.domain import Device
from fieldwork.storage import StateStore
from fieldwork.diagnostics import write_pcap,inspect_datagram
from fieldwork.i18n import CATALOGS
from tests.peer import Peer,compile_peer,java_tool,JAR


def run(executable):
    compile_peer();peer=Peer();frames=[];stop=threading.Event()
    proxy=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);proxy.bind(("127.0.0.1",0));proxy.settimeout(.1)
    local=proxy.getsockname();remote=("127.0.0.1",peer.port)
    def forward():
        client=None
        while not stop.is_set():
            try:data,source=proxy.recvfrom(65535)
            except socket.timeout:continue
            if source==remote:
                if client is None:continue
                destination=client
            else:client=source;destination=remote
            frames.append({"epoch":time.time(),"source":source,"destination":local,"_raw":data})
            proxy.sendto(data,destination)
            frames.append({"epoch":time.time(),"source":local,"destination":destination,"_raw":data})
    thread=threading.Thread(target=forward,daemon=True);thread.start()
    evidence=ROOT/"docs/verification/v0.1.1/evidence"
    try:
        with tempfile.TemporaryDirectory(prefix="Fieldwork signed QA ") as tmp:
            oid="1.3.6.1.4.1.49791.200.0";store=StateStore(tmp)
            store.save({"language":"en","sessions":[{"device":asdict(Device(port=local[1],timeout=.5)),
                "oid":oid,"op":"SET","bindings":[[oid,"INTEGER","-2147483648"]]}]})
            env=dict(os.environ)
            for name in ("PYTHONHOME","PYTHONPATH","VIRTUAL_ENV","QT_PLUGIN_PATH","QT_QPA_PLATFORM"):env.pop(name,None)
            windows=os.environ["SystemRoot"];env["PATH"]=os.pathsep.join((str(Path(windows)/"System32"),windows))
            process=subprocess.Popen([str(executable),"--data-dir",tmp],cwd=tmp,env=env)
            try:
                for key in ("action.execute","action.execute_set"):
                    subprocess.run([shutil.which("powershell.exe"),"-NoProfile","-ExecutionPolicy","Bypass","-File",
                        str(ROOT/"tools/Invoke-PortableButton.ps1"),"-WindowProcessId",str(process.pid),"-Caption",CATALOGS["en"][key]],
                        check=True,timeout=40,creationflags=subprocess.CREATE_NO_WINDOW)
                deadline=time.monotonic()+15
                while not store.load().get("history"):
                    if time.monotonic()>deadline:raise AssertionError("Native SET produced no history")
                    time.sleep(.1)
                record=store.load()["history"][-1]
                assert record["count"]==1 and record["outcome"]=="confirmed" and record["attempts"]==1,record
                subprocess.run([java_tool("javac"),"-cp",str(JAR),"-d",str(JAR.parent),str(ROOT/"tests/AuditClient.java")],check=True)
                read=subprocess.run([java_tool("java"),"-cp",os.pathsep.join(map(str,(JAR,JAR.parent))),"AuditClient",str(peer.port),oid],
                    capture_output=True,text=True,timeout=10,check=True)
                assert "Integer32|-2147483648" in read.stdout,read.stdout
                requests=[f for f in frames if inspect_datagram(f["_raw"]).get("pdu")=="SetRequestPDU"]
                assert requests and all(bytes.fromhex("02 04 80 00 00 00") in f["_raw"] for f in requests)
                assert all(bytes.fromhex("02 05 ff 80 00 00 00") not in f["_raw"] for f in requests)
                (evidence/"native-signed-readback.txt").write_text(read.stdout,encoding="utf-8")
                print("PASS: native 0.1.1 EXE, actual SET dialog, Integer32 minimum, one SET attempt, independent SNMP4J readback, minimal BER in PCAP.")
            finally:
                subprocess.run([shutil.which("powershell.exe"),"-NoProfile","-Command",f"(Get-Process -Id {process.pid}).CloseMainWindow()"],
                    creationflags=subprocess.CREATE_NO_WINDOW,stdout=subprocess.DEVNULL)
                try:process.wait(timeout=8)
                except subprocess.TimeoutExpired:process.terminate();process.wait()
    finally:
        stop.set();thread.join(timeout=2);proxy.close();peer.close()
        write_pcap(evidence/"native-signed-set.pcap",frames)


if __name__=="__main__":run(Path(sys.argv[1]).resolve())
