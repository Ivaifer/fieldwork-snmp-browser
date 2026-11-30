"""Time-bounded loopback endurance run with independent agents and a live receiver."""
import argparse
import asyncio
from collections import deque
from dataclasses import replace
import json
from pathlib import Path
import sys
import time
import os
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tests.peer import Peer,compile_peer,RECEIVER_ID
from fieldwork.domain import COLD_START,Device,oid_parts
from fieldwork.network import Client,Receiver

async def run(seconds,a,b,trace_to=None):
    counts={"requests":0,"bindings":0,"informs":0,"acknowledged":0}
    trace=deque(maxlen=1500)
    def emit(frame):
        trace.append(frame)
        if trace_to:trace_to(frame,"Soak")
    def notice(event):
        counts["acknowledged"]+=int(event["acknowledged"] is True)
    r=Receiver("127.0.0.1",0,"public",[],RECEIVER_ID,notice,emit,boots=2)
    port=(await r.listen())[1]
    v3=Device(port=a.port,version="v3",username="priv1",level="authPriv",auth_password="auth-test-only",priv_password="priv-test-only")
    clients=[Client(v3,emit),Client(Device(port=b.port),emit),Client(Device(port=port),emit)]
    start=time.monotonic()
    async def query(c):
        while time.monotonic()-start<seconds:
            n=await c.execute("BULK WALK",[oid_parts("1.3.6.1.2.1.1")],lambda *_:None)
            if n!=7:raise AssertionError(n)
            counts["requests"]+=1
            counts["bindings"]+=n
            await asyncio.sleep(.08)
    async def inform():
        while time.monotonic()-start<seconds:
            await clients[2].notify("Inform",oid_parts(COLD_START),123)
            counts["informs"]+=1
            await asyncio.sleep(.4)
    try:
        await asyncio.gather(query(clients[0]),query(clients[1]),inform())
        assert counts["informs"]==counts["acknowledged"]
        return {**counts,"elapsed_seconds":round(time.monotonic()-start,2),"retained_frames":len(trace)}
    finally:
        for c in clients:c.close()
        r.close()

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--seconds",type=int,default=120)
    parser.add_argument("--ui",action="store_true")
    parser.add_argument("--output",type=Path,default=ROOT/".qa/soak.json")
    args=parser.parse_args();seconds=args.seconds
    compile_peer()
    a=Peer()
    b=Peer(identity="80001370050A0B0C0D0E")
    try:
        if args.ui:
            import tempfile
            if os.name == "nt":
                os.environ.setdefault("QT_QPA_PLATFORM", "windows")
            from tests.test_ui import application
            from fieldwork.storage import StateStore
            from fieldwork.window import Window
            from PySide6.QtCore import Qt
            if os.name == "nt":
                import ctypes
                from ctypes import wintypes
                class Memory(ctypes.Structure):
                    _fields_=[("cb",wintypes.DWORD),("faults",wintypes.DWORD)]+[(n,ctypes.c_size_t) for n in (
                        "peak","working","quota_peak_paged","quota_paged","quota_peak_nonpaged","quota_nonpaged","pagefile","peak_pagefile","private")]
                kernel=ctypes.WinDLL("kernel32");kernel.GetCurrentProcess.restype=wintypes.HANDLE
                query=ctypes.WinDLL("psapi").GetProcessMemoryInfo
                query.argtypes=[wintypes.HANDLE,ctypes.POINTER(Memory),wintypes.DWORD]
                def memory_sample():
                    info=Memory();info.cb=ctypes.sizeof(info)
                    if not query(kernel.GetCurrentProcess(),ctypes.byref(info),info.cb):raise ctypes.WinError()
                    return {"working_bytes":info.working,"private_bytes":info.private}
            else:
                def memory_sample():
                    fields={}
                    for record in Path("/proc/self/smaps_rollup").read_text().splitlines():
                        if ":" in record:
                            key,value=record.split(":",1)
                            fields[key]=int(value.split()[0])*1024
                    return {"working_bytes":fields["Rss"],
                            "private_bytes":fields["Private_Clean"]+fields["Private_Dirty"]}
            app=application();samples=[]
            with tempfile.TemporaryDirectory() as tmp:
                window=Window(StateStore(tmp),{"language":"en"})
                window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen,True)
                window.resize(1650,1050);window.show();window.navigate(4);window.diag.pages.setCurrentIndex(1)
                future=window.bridge.submit(run(seconds,a,b,window.trace_from_worker))
                start=last=sample_at=time.monotonic();maximum_gap=0
                try:
                    while not future.done():
                        app.processEvents();now=time.monotonic();maximum_gap=max(maximum_gap,now-last);last=now
                        if now-sample_at>=2:
                            samples.append({"seconds":round(now-start,2),**memory_sample()})
                            sample_at=now
                        time.sleep(.02)
                    result=future.result()
                    result.update(ui=True,qt_platform=app.platformName(),retained_ui_frames=len(window.diag.packets.model.rows),
                        max_ui_heartbeat_gap_seconds=round(maximum_gap,3),memory_samples=samples)
                finally:
                    window.close();app.processEvents()
        else:result=asyncio.run(run(seconds,a,b))
        path=args.output
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(result,indent=2))
        print(result)
    finally:
        a.close()
        b.close()

