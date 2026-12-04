"""Launch a separate SNMP4J JVM bound exclusively to loopback."""
import os
from pathlib import Path
import queue
import shutil
import subprocess
import threading
import tempfile

ROOT = Path(__file__).resolve().parents[1]
JAR = ROOT / ".tools" / "snmp4j-3.9.6.jar"
IDENTITY = "80001370050102030405"
RECEIVER_ID = "80001370050908070605"


def java_tool(name):
    if os.environ.get("JAVA_HOME"):
        exe = Path(os.environ["JAVA_HOME"]) / "bin" / (name + (".exe" if os.name == "nt" else ""))
        if exe.is_file():
            return str(exe)
    found = shutil.which(name)
    if found:
        return found
    options = sorted(Path("C:/Program Files/JetBrains").glob(f"*/jbr/bin/{name}.exe"))
    if options:
        return str(options[-1])
    raise RuntimeError("Install JDK 17+ or set JAVA_HOME to run independent integration tests.")


def compile_peer():
    if not JAR.exists():
        raise RuntimeError("Run python tools/get_test_peer.py to fetch SNMP4J first.")
    source=ROOT/"tests/LoopbackAgent.java"
    compiled=JAR.parent/"LoopbackAgent.class"
    if compiled.exists() and compiled.stat().st_mtime_ns >= max(source.stat().st_mtime_ns,JAR.stat().st_mtime_ns):
        return
    with tempfile.TemporaryDirectory(dir=JAR.parent) as stage:
        subprocess.run([java_tool("javac"),"-d",stage,"-cp",str(JAR),str(source)],check=True)
        os.replace(Path(stage)/compiled.name,compiled)


class Peer:
    def __init__(self, count=10, identity=IDENTITY, boots=4, engine_time=50, port=0):
        eid = ":".join(identity[i:i+2] for i in range(0,len(identity),2))
        self.proc = subprocess.Popen([java_tool("java"), "-cp", os.pathsep.join(map(str,(JAR,JAR.parent))),
            "LoopbackAgent", str(port), eid, str(boots), str(engine_time), str(count)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.lines = queue.Queue()
        def read():
            for line in self.proc.stdout:
                self.lines.put(line.strip())
            self.lines.put("<EOF>")
        threading.Thread(target=read, daemon=True).start()
        try:
            self.port = int(self.wait("READY").split()[-1])
        except BaseException:
            self.close()
            raise

    def wait(self, prefix, timeout=10):
        lines = []
        while True:
            line = self.lines.get(timeout=timeout)
            if line.startswith(prefix):
                return line
            lines.append(line)
            if line == "<EOF>":
                raise RuntimeError("\n".join(lines))

    def counter_reads(self):
        self.proc.stdin.write("reads\n")
        self.proc.stdin.flush()
        return int(self.wait("READS").split()[-1])

    def sample(self, counter, uptime, discontinuity):
        self.proc.stdin.write(f"sample {counter} {uptime} {discontinuity}\n")
        self.proc.stdin.flush()
        self.wait("SAMPLE")

    def send(self, version, kind, port, username=""):
        self.proc.stdin.write(f"send {version} {kind} {port} {username}\n")
        self.proc.stdin.flush()

    def close(self):
        if self.proc.poll() is None:
            self.proc.stdin.write("quit\n")
            self.proc.stdin.flush()
            self.proc.wait(timeout=10)
        self.proc.stdin.close()
        self.proc.stdout.close()

