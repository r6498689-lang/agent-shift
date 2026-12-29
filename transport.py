import json,os,queue,re,subprocess,time,threading
from pathlib import Path
from board import require as check
class Pipe:
    def __init__(self, exe):
        self.events = []
        self.messages = queue.Queue()
        self.seq = 0
        self.proc = subprocess.Popen([exe, "app-server", "--stdio"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        try:
            for line in self.proc.stdout:
                self.messages.put(json.loads(line))
        finally:
            self.messages.put(None)

    def send(self, obj):
        self.proc.stdin.write(json.dumps(obj).encode()+b"\n")
        self.proc.stdin.flush()

    def receive(self, deadline):
        msg = self.messages.get(timeout=max(0, deadline-time.monotonic()))
        if msg is None:
            raise EOFError("stdio closed")
        if "method" in msg and "id" in msg:
            self.send({"id":msg["id"],"error":{"code":-32601,"message":"No interactive requests in pilot"}})
        if msg.get("method") in ("turn/started","turn/completed","item/completed"):
            self.events.append(msg)
        return msg

    def request(self, method, params):
        self.seq += 1
        self.send({"id":self.seq,"method":method,"params":params})
        deadline = time.monotonic()+90
        while True:
            msg = self.receive(deadline)
            if "method" in msg or msg.get("id") != self.seq:
                continue
            if "error" in msg:
                raise RuntimeError(method+": "+msg["error"]["message"][:230])
            return msg["result"]

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            print("stdio still draining",self.proc.pid)
def verify_session(t,target,th):
    check(th["id"]==target and th["source"]=="vscode" and th.get("parentThreadId") is None
          and Path(th["cwd"]).samefile(t.project),"wrong thread")
def send(exe,target,body):
    proc=subprocess.run([exe,"queue","--thread",target,"--message",body],
                        capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW,timeout=65)
    m=re.search(rb"Queued message ([0-9a-f-]+) for thread "+target.encode(),proc.stdout)
    check(proc.returncode==0 and m,"dispatch unclear")
    return m.group(1).decode()
def idle(path, target):
    check(not readonly("queue_1.sqlite","SELECT 1 FROM queued_items WHERE thread_id=?",(target,)),"queue busy")
    with path.open("rb") as f:
        f.seek(max(0,path.stat().st_size-2**20))
        if f.tell():
            f.readline()
        events=[json.loads(line)["payload"].get("type") for line in f if b'"event_msg"' in line]
        last=next((x for x in reversed(events) if x in ("task_started","task_complete","turn_aborted")),None)
        check(last=="task_complete","no completed turn at tail")
        return f.tell()
import sqlite3
from contextlib import closing
def readonly(file,sql,params):
    with closing(sqlite3.connect((Path.home()/'.codex'/file).as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
        return db.execute(sql,params).fetchone()
def history(t,target):
    row=readonly('state_5.sqlite',"""SELECT name,cwd,rollout_path FROM threads WHERE id=? AND source='vscode'
        AND archived=0 AND agent_path IS NULL AND attached_thread_parent_id IS NULL""",(target,))
    check(row and row[0] in t.roles[t.role] and Path(row[1]).samefile(t.project),'wrong session')
    f=Path(row[2]).resolve(strict=True)
    base=(Path.home()/'.codex/sessions').resolve(strict=True)
    check(any(parent.samefile(base) for parent in f.parents if parent.name=='sessions')
          and re.fullmatch(r'rollout-.*-'+re.escape(target)+r'(?:_[0-9a-f-]{36})?\.jsonl',f.name),'wrong history')
    with f.open('rb') as stream:
        meta=json.loads(stream.readline())
    check(meta.get('type')=='session_meta' and meta['payload']['id']==target,'wrong history owner')
    return f
