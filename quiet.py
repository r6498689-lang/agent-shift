"""Keep one verified, unloaded project inbox alive just for the native queue."""
from pathlib import Path
from contextlib import contextmanager
import json, os, time, threading, queue
from board import require as check
import transport as c

ROOT=Path(__file__).resolve().parent
active=threading.Lock()

def audit(target, event, **fields):
    with (ROOT/'quiet-events.jsonl').open('a',encoding='utf8') as stream:
        stream.write(json.dumps(dict(at=time.time(),target=target,event=event,**fields))+'\n')

def context(path,offset):
    with path.open('rb') as f:
        f.seek(max(0,offset-4194304))
        if f.tell(): f.readline()
        for line in reversed(f.read(max(0,offset-f.tell())).splitlines()):
            if b'"turn_context"' in line:
                item=json.loads(line)
                if item.get('type')=='turn_context':return item['payload']
    raise ValueError('missing context')

def options(ctx,target,project):
    s=ctx['sandbox_policy']
    if (ctx.get('active_permission_profile') or {}).get('id')!=':workspace':return None
    check(s['type']=='workspace-write' and ctx['approval_policy']=='on-request'
          and ctx['approvals_reviewer'] in ('user','auto_review') and ctx['model']
          and not any(s.get(k) for k in ('network_access','exclude_tmpdir_env_var','exclude_slash_tmp'))
          and Path(ctx['cwd']).samefile(project),'unsupported workspace')
    roots=[Path(r).resolve() for r in s.get('writable_roots',[])]
    base=(Path.home()/'.codex/visualizations').resolve()
    check(all(p.is_relative_to(base) and p.name==target for p in roots),'unexpected roots')
    return dict(threadId=target,excludeTurns=True,permissions=':workspace',
                runtimeWorkspaceRoots=[str(project),*map(str,roots)])

def verify(res,ctx,opts):
    s=res['sandbox']
    check(res['model']==ctx['model'] and res['approvalPolicy']=='on-request'
          and res['approvalsReviewer']==ctx['approvals_reviewer']
          and (res.get('activePermissionProfile') or {}).get('id')==':workspace'
          and s['type']=='workspaceWrite' and not s['networkAccess']
          and not s['excludeTmpdirEnvVar'] and not s['excludeSlashTmp']
          and list(map(Path,s['writableRoots']))==list(map(Path,opts['runtimeWorkspaceRoots'][1:]))
          and list(map(Path,res['runtimeWorkspaceRoots']))==list(map(Path,opts['runtimeWorkspaceRoots'])),
          'changed settings')

def hold(pipe,target,timeout=1200):
    # Never cancel, interrupt or send another message. Close only our own stdio.
    try:
        deadline=time.monotonic()+90
        while True:
            try:event=pipe.receive(deadline)
            except queue.Empty:break
            params=event.get('params',{})
            if params.get('threadId')!=target:continue
            if event.get('method')=='turn/started':
                deadline=time.monotonic()+timeout
                audit(target,'started',turn=params['turn']['id'])
            if event.get('method')=='turn/completed':
                audit(target,'completed',turn=params['turn']['id'],status=params['turn']['status'])
                break
    except Exception as err:audit(target,'check_receipt',reason=type(err).__name__)
    finally:
        try:pipe.close()
        finally:active.release()

class Lease:
    def __init__(self,target,gate):
        self.target=target
        self.gate=gate
        self.sent=False
        self.pipe=None
    def send(self,exe,target,body):
        check(self.target==target and not self.sent,'duplicate or wrong recipient')
        self.gate()
        self.sent=True
        qid=c.send(exe,target,body)
        audit(target,'queued',qid=qid,hidden=bool(self.pipe))
        return qid

@contextmanager
def prepare(t,exe,target,gate,strict=False):
    path=c.history(t,target)
    offset=c.idle(path,target)
    def verify_idle():
        gate()
        check(c.history(t,target)==path and c.idle(path,target)==offset,'changed session')
    lease=Lease(target,verify_idle)
    ctx=context(path,offset)
    opts=options(ctx,target,t.project)
    if not opts or time.time()-path.stat().st_mtime<120 or (ROOT/'QUIET_OFF').exists():
        check(not strict,'not eligible for silent test')
        yield lease
        return
    check(active.acquire(False),'silent worker in use')
    try:
        verify_idle()
        pipe=lease.pipe=c.Pipe(exe)
        pipe.request('initialize',dict(clientInfo=dict(name='project_quiet_mail',version='1.0'),capabilities=dict(experimentalApi=True)))
        pipe.send(dict(method='initialized'))
        def state():
            th=pipe.request('thread/read',dict(threadId=target,includeTurns=False))['thread']
            c.verify_session(t,target,th)
            return th['status']['type']
        check(state()=='notLoaded','already loaded')
        verify_idle()
        try:res=pipe.request('thread/resume',opts)
        except RuntimeError as err:
            if str(err)!=f'thread/resume: thread {target} already has an active writer':raise
            pipe.close()
            lease.pipe=None
            check(pipe.proc.poll() is not None and not strict,'existing writer')
            audit(target,'existing_writer')
        else:
            c.verify_session(t,target,res['thread'])
            verify(res,ctx,opts)
            check(state()=='idle','not idle')
            audit(target,'loaded',pid=pipe.proc.pid)
        verify_idle()
        yield lease
    finally:
        if lease.pipe and lease.sent:
            threading.Thread(target=hold,args=(lease.pipe,target,86400 if strict else 1200),daemon=False).start()
        else:
            try:
                if lease.pipe:lease.pipe.close()
            finally:active.release()
