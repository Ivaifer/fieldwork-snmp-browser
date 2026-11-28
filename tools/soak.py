"""Time-bounded loopback endurance run with independent agents and a live receiver."""
import argparse
import asyncio
from collections import deque
from dataclasses import replace
import json
from pathlib import Path
import sys
import time
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tests.peer import Peer,compile_peer,RECEIVER_ID
from fieldwork.domain import COLD_START,Device,oid_parts
from fieldwork.network import Client,Receiver

async def run(seconds,a,b):
    counts={"requests":0,"bindings":0,"informs":0,"acknowledged":0}
    trace=deque(maxlen=1500)
    def notice(event):
        counts["acknowledged"]+=int(event["acknowledged"] is True)
    r=Receiver("127.0.0.1",0,"public",[],RECEIVER_ID,notice,trace.append,boots=2)
    port=(await r.listen())[1]
    v3=Device(port=a.port,version="v3",username="priv1",level="authPriv",auth_password="auth-test-only",priv_password="priv-test-only")
    clients=[Client(v3,trace.append),Client(Device(port=b.port),trace.append),Client(Device(port=port),trace.append)]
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
    seconds=parser.parse_args().seconds
    compile_peer()
    a=Peer()
    b=Peer(identity="80001370050A0B0C0D0E")
    try:
        result=asyncio.run(run(seconds,a,b))
        path=ROOT/".qa"/"soak.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(result,indent=2))
        print(result)
    finally:
        a.close()
        b.close()

