"""Exercise both directions with synthetic identities and disposable mail only."""
import json
from contextlib import closing, ExitStack
from tempfile import TemporaryDirectory
from pathlib import Path
import board, pc
import worker
from unittest.mock import patch
from contextlib import contextmanager
from types import SimpleNamespace

def run():
    cfg={key:dict(name=key,roles={'主控':['主控'],'示例执行组':['示例执行'],'示例复查组':['示例复查']},
        daily=8,tokens=2000000,exe='mock',night_only=False,silent=False,aliases={'示例执行':'示例执行组','示例复查':'示例复查组'}) for key in ('alpha','beta')}
    cfg['beta']['guests']={'示例执行组':{'source':'alpha'}}
    with TemporaryDirectory() as tmp, ExitStack() as stack:
        records=[]
        for key in ('alpha','beta'):
            c=cfg[key]
            root=Path(tmp)/key
            root.mkdir()
            c['root']=str(root)
            for role,names in c['roles'].items():
                if role not in c.get('guests',{}):
                    records.append((key+role,names[0],str(root),''))
        cfg['beta']['guests']['示例执行组']['sid']='alpha示例执行组'
        cfg['beta']['silent']=True
        dbs={}
        for key in ('alpha','beta'):
            t=pc.resolve(cfg,cfg[key]['root'])
            db=dbs[key]=stack.enter_context(closing(pc.connect(t)))
            reg=pc.roster(t,db,records)
            ids={role:sid for sid,role in reg['agents'].items()}
            assert ids['示例执行组']=='alpha示例执行组' and ids['主控']==key+'主控'
            def cmd(role,*args):
                return board.run(db,reg,ids[role],list(args))
            for peer in ('主控','示例复查组'):
                for sender,target in [('示例执行组',peer),(peer,'示例执行组')]:
                    topic='TEST-'+str(db.execute('select count(*) from mail').fetchone()[0])
                    body=key+' '+topic
                    address=target
                    if key=='beta':
                        address={'示例执行组':'示例执行','示例复查组':'示例复查'}.get(target,target)
                    cmd(sender,'handoff',address,topic,body)
                    msg=cmd(target,'inbox')[-1]
                    assert msg['sender']==sender and body in msg['body']
                    cmd(target,'read',str(msg['id']))
                    cmd(target,'send',sender,'ACK '+body)
                    assert cmd(sender,'inbox')[-1]['body']=='ACK '+body
                    if peer!='主控':
                        assert any(body in m['body'] and '抄送' in m['body'] for m in cmd('主控','inbox'))
            assert not db.execute("select 1 from mail where instr(body,?)=0",(key,)).fetchone()
            if key=='beta':
                assert not db.execute("select 1 from wake_queue where state!='silent'").fetchone()
                for bad in [records+[('dup','示例执行',cfg['alpha']['root'],'')],
                            [r for r in records if r[0]!='alpha示例执行组']+[('new','示例执行',cfg['alpha']['root'],'')]]:
                    assert '示例执行组' not in pc.roster(t,db,bad)['agents'].values()
                assert 'alpha主控' not in reg['agents'] and 'alpha示例复查组' not in reg['agents']
        assert not dbs['alpha'].execute("select 1 from mail where instr(body,'beta')>0").fetchone()
        t.silent=False
        reg['silent']=False
        cmd('主控','handoff','示例执行','WAKE-TEST','guest')
        source=dbs['alpha']
        source.execute("update mail set seen=null where target='示例执行组'")
        source.execute("update wake_queue set state='waiting'")
        source.commit()
        def tick():
            with db:db.execute("update wake_queue set changed=0")
            worker.tick(t,db,reg)
        with patch.object(worker,"verified_cli",return_value="mock"):
            tick()
        assert 'source reminder pending' in db.execute("select note from wake_queue where topic='WAKE-TEST'").fetchone()[0]
        with source:source.execute("update wake_queue set state='done'")
        sent=[]
        @contextmanager
        def prepare(recipient,exe,target,gate):
            gate()
            assert recipient.project==Path(cfg['alpha']['root']) and target=='alpha示例执行组'
            yield SimpleNamespace(send=lambda exe,sid,body:sent.append(body))
        with patch.object(worker,'verified_cli',return_value='mock'),patch.object(worker,'desktop',return_value=records),patch.object(worker.transport,'history',return_value=SimpleNamespace(stat=lambda:SimpleNamespace(st_mtime=0))),patch.object(worker,'completed_at',return_value=0),patch.object(worker.quiet,'prepare',prepare):
            tick()
            tick()
        assert len(sent)==1 and str(t.project) in sent[0] and worker.budget(source)==(0,0)
        print('PASS guest source priority, correct reminder, single delivery, separate budget')
        print('PASS 8 handoffs, ACKs, owner copies, isolation, guest identity, silent mode')

if __name__=='__main__':run()
