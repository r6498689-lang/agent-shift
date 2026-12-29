from pc import *
import worker,flow,quiet
from unittest.mock import patch
from contextlib import contextmanager
from tempfile import TemporaryDirectory
def denied(f):
    try:f()
    except (ValueError,sqlite3.IntegrityError):return
    raise AssertionError('should be refused')
def run():
    with TemporaryDirectory() as tmp:
        base=Path(tmp)
        roots=[base/i for i in ('A','B')]
        for x in roots:x.mkdir()
        cfg={r.name:dict(root=str(r),name=r.name,roles={'主控':['主控'],'甲方':['甲方'],'乙方':['乙方']},night_only=False,silent=False,daily=1,tokens=200000,exe=str(Path(os.environ['ProgramFiles'])/'WindowsApps/OpenAI.Codex_test/app/resources/codex.exe')) for r in roots}
        denied(lambda:resolve(cfg,base))
        denied(lambda:resolve({**cfg,'copy':cfg['A']},roots[0]))
        a,b=[resolve(cfg,r) for r in roots]
        rows=[(t.key+r,r,str(t.project),'') for t in (a,b) for r in t.roles]
        with closing(connect(a)) as db,closing(connect(b)) as db2:
            board.HERE=a.home
            reg=roster(a,db,rows)
            assert reg['owner']=='A主控' and roster(b,db2,rows)['owner']=='B主控'
            assert not roster(a,db,rows+[('X','主控',str(a.project),'')])['owner']
            assert not roster(a,db,[('X','主控',str(a.project),'')])['owner']
            def cmd(role,*args):return board.run(db,reg,'A'+role,list(args))
            denied(lambda:board.run(db,reg,'B主控',['inbox']))
            cmd('甲方','send','乙方','确认')
            assert len(cmd('主控','inbox'))==1 and len(cmd('乙方','inbox'))==1
            assert db2.execute('select count(*) from mail').fetchone()[0]==0
            cmd('主控','delegate','T1','<清单>','甲方','P1','-','1h','附证据','资料')
            cmd('主控','delegate','T2','乙方','乙方','P1','T1','1h','附证据','候选')
            denied(lambda:cmd('乙方','start','T2'))
            cmd('甲方','start','T1')
            f,g,w=a.project/'a',a.project/'b',b.project/'a'
            for file in (f,g,w):file.write_text(file.name)
            denied(lambda:cmd('甲方','deliver','T1','1','result',str(w),str(g)))
            cmd('甲方','deliver','T1','1','result',str(f),str(g))
            denied(lambda:cmd('甲方','receive','T1','1','通过','ok'))
            cmd('主控','receive','T1','1','通过','ok')
            cmd('乙方','start','T2')
            cmd('甲方','meet','plan','M1','乙方','主题','结论')
            cmd('甲方','meet','start','M1')
            cmd('乙方','meet','say','M1','回复')
            denied(lambda:cmd('甲方','meet','end','M1','结论','证据','未决','下一步'))
            cmd('甲方','meet','say','M1','回复')
            cmd('甲方','meet','end','M1','结论','证据','未决','下一步')
            publish(a,db,reg)
            assert '&lt;清单&gt;' in (a.home/'制作看板.html').read_text('utf8')
            cmd('主控','handoff','乙方','Q1','测试')
            cmd('主控','handoff','乙方','Q1','测试')
            with db:db.execute('update wake_queue set changed=0')
            sent=[]
            @contextmanager
            def fake(t,exe,target,gate):
                gate()
                yield SimpleNamespace(send=lambda exe,sid,body:sent.append(sid))
            old=a.project/'old'
            old.write_text('fake')
            os.utime(old,(0,0))
            exe=Path(a.exe)
            pkg=exe.parents[2]
            relocated=base/'volume'/pkg.name
            orig=Path.resolve
            def routed(x,*args,**kw):
                if x.is_relative_to(pkg):return relocated/x.relative_to(pkg)
                return orig(x,*args,**kw)
            with patch.object(Path,'resolve',routed):
                assert worker.verified_cli(exe)==exe
                denied(lambda:worker.verified_cli(relocated/'app/resources/codex.exe'))
            with patch.object(Path,'resolve',lambda x,*a,**k:base/'elsewhere.exe' if x==exe else routed(x,*a,**k)):
                denied(lambda:worker.verified_cli(exe))
            old.write_text(json.dumps(dict(type='event_msg',timestamp='2026-01-01T00:00:00Z',payload=dict(type='task_complete'))))
            assert worker.completed_at(old)==1767225600
            os.utime(old,(0,0))
            with patch.object(worker,'verified_cli',return_value=exe),patch.object(worker,'desktop',return_value=rows),patch.object(worker.transport,'history',return_value=old),patch.object(quiet,'prepare',fake):
                with db:db.execute("update wake_queue set state='silent' where topic!='Q1'")
                with patch.object(worker.transport,'history',return_value=f):
                    worker.tick(a,db,reg)
                    assert not sent
                with db:db.execute('update wake_queue set changed=0')
                worker.tick(a,db,reg)
                worker.tick(a,db,reg)
                assert sent==['A乙方'],[sent,list(map(tuple,db.execute('select * from wake_queue')))]
                assert budget(db)==(1,200000) and budget(db2)==(0,0)
                cmd('乙方','read',str(db.execute('select mid from attempts').fetchone()[0]))
                worker.reconcile(db)
                assert db.execute("select state from wake_queue join attempts using(mid)").fetchone()[0]=='done'
            print('PASS isolation, identity, inbox, dependency, review, files, meeting, HTML, busy, dedupe, budget, receipt')
if __name__=='__main__':run()
