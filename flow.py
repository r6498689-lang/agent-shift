"""Opt-in delivery contracts. State changes share the board transaction."""
import hashlib,json,re,time,os
from pathlib import Path
from html import escape
from difflib import SequenceMatcher
from unicodedata import normalize

DDL="""
CREATE TABLE IF NOT EXISTS flow_context(name TEXT PRIMARY KEY,value TEXT,source TEXT,changed TEXT);
CREATE TABLE IF NOT EXISTS flow_work(id TEXT PRIMARY KEY,kind TEXT,deps TEXT,ready INTEGER,
    attempts INTEGER DEFAULT 0,hold INTEGER DEFAULT 0,auto INTEGER DEFAULT 0,similar TEXT);
CREATE TABLE IF NOT EXISTS flow_packages(id TEXT,version TEXT,contents TEXT,offered TEXT,verdict TEXT,note TEXT,PRIMARY KEY(id,version));
"""
LEVELS={'L1':'子岗在组内执行与自检','L2':'组主会话可委托、收件及退回。新任务默认只读，不转授权',
'L3':'主控登记授权、协调冲突和重复、处理升级','L4':'负责人决定方向、费用、正式替换、美术及体验验收'}
GOAL='按负责人已明确的任务推进可验证候选，交付实物和同版本证据，保护正在使用的工程与编辑器'
TERMINAL=('完成','已交接','取消')

def need(ok,why):
    if not ok:raise ValueError(why)

def key(title):
    return ''.join(c for c in normalize('NFKC',title).casefold() if c.isalnum())

def stamp(raw,project):
    # Only local files in deliverable roots. No asset loading, commands or URLs.
    path=Path(raw)
    need(path.is_absolute() and not str(path).startswith(('//','\\\\')) and ':' not in str(path)[2:],'请给本机实物文件绝对路径')
    roots=[project.resolve()]
    need(path.resolve().is_relative_to(roots[0]) and not path.resolve().is_relative_to(roots[0]/"管理/本机"),"文件不在项目交付范围")
    need(not any(x.startswith('.') for x in path.parts) and any(path.is_relative_to(r) for r in roots),'超出本地交付目录')
    for x in [*reversed(path.parents),path]:
        need(not x.is_symlink() and not getattr(x,'is_junction',lambda:False)(),'不接收链接')
    need(path.is_file(),'实物或证据缺失')
    v=path.stat()
    need(v.st_size>0,'空文件不能交付')
    with path.open('rb') as f:
        digest=hashlib.file_digest(f,'sha256').hexdigest()
    need((v.st_size,v.st_mtime_ns)==(path.stat().st_size,path.stat().st_mtime_ns),'核对期间文件有变化')
    return dict(path=str(path),size=v.st_size,mtime=v.st_mtime_ns,sha256=digest)

def precheck(db,op,args,project,me,owner):
    # File IO happens before BEGIN IMMEDIATE, never while another team needs the write lock.
    if op=='start' and args:
        item=db.execute("SELECT deps FROM flow_work JOIN jobs USING(id) WHERE id=? AND team=? AND status IN ('待接手','待返工')",(args[0],me)).fetchone()
        if item:
            deps=json.loads(item[0])
            need(not missing(db,deps),'等待前置')
            verified=[]
            for parent in deps:
                rec=db.execute("SELECT contents FROM flow_packages JOIN jobs USING(id) WHERE id=? AND version=evidence AND verdict='通过'",(parent,)).fetchone()
                if rec:
                    group=[stamp(f['path'],Path(project)) for f in json.loads(rec[0])]
                    validate(group,rec[0])
                    verified.extend(group)
            return verified
    paths=None
    if op=='deliver' and len(args)==5:
        need(db.execute("SELECT 1 FROM jobs JOIN flow_work USING(id) WHERE id=? AND team=? AND status='进行中'",(args[0],me)).fetchone(),'非执行组或未开始')
        paths=args[-2:]
    elif op in ('receive','decide') and len(args)>=3 and args[-2] in ('通过','完成'):
        row=db.execute("SELECT reviewer,contents FROM jobs JOIN flow_packages ON jobs.id=flow_packages.id AND jobs.evidence=flow_packages.version WHERE jobs.id=?",(args[0],)).fetchone()
        if row:
            need((op=='receive' and row[0]==me) or (op=='decide' and owner),'非接收方或主控')
            paths=[f['path'] for f in json.loads(row[1])]
    return [stamp(x,Path(project)) for x in paths] if paths else None

def validate(files,record=None):
    need(files and (not record or files==json.loads(record)),'实物或证据版本已变化，退回后重新提交')
    for f in files:
        st=Path(f['path']).stat()
        need((st.st_size,st.st_mtime_ns)==(f['size'],f['mtime']),'版本已变化')

def missing(db,deps):
    return [i for i in deps if not db.execute("SELECT 1 FROM jobs WHERE id=? AND status IN ('已交接','完成')",(i,)).fetchone()]

def silence(db,jid):
    db.execute("""UPDATE wake_queue SET state='silent',note='原委托已接手或终止，撤回未投递提醒'
        WHERE topic=? AND state IN ('waiting','deferred') AND mid IN
        (SELECT mid FROM coordination WHERE action='自动接续')""",(jid,))

def advance(db,jid,notify,me):
    for item in db.execute("SELECT j.id,j.team,f.deps,f.auto FROM jobs j JOIN flow_work f ON f.id=j.id WHERE f.ready=0 AND j.status='待接手'").fetchall():
        child,team,raw,auto=item
        deps=json.loads(raw)
        if jid not in deps:continue
        if db.execute("SELECT status FROM jobs WHERE id=?",(jid,)).fetchone()[0]=='取消':
            notify('主控',f'{child} 前置 {jid} 取消，需重新安排','依赖阻塞',child)
            notify(team,f'{child} 前置取消，暂停接续','依赖阻塞',child)
            continue
        if missing(db,deps):continue
        db.execute('UPDATE flow_work SET ready=1 WHERE id=?',(child,))
        mid=notify(team,f'{child} 前置已齐。用 flow {child} 核对实物和范围，未授权不得写入。','自动接续',child)
        if auto and team!=me and not db.execute('SELECT hold FROM flow_work WHERE id=?',(child,)).fetchone()[0]:
            now=time.time()
            quiet=db.execute("""SELECT 1 FROM wake_queue w JOIN mail m ON w.mid=m.id WHERE
                (m.target=? AND w.state IN ('running','unknown')) OR
                (w.topic=? AND m.target=? AND w.state IN ('waiting','deferred','running','unknown','done') AND w.changed>?)""",
                (me,child,team,now-86400)).fetchone()
            db.execute('INSERT INTO wake_queue(mid,topic,urgent,submitted,state,changed,note) VALUES(?,?,0,?,?,?,?)',
              (mid,child,now,'silent' if quiet else 'waiting',now,'去重或禁止连锁，仅留信' if quiet else '已授权接续，等待空闲核查'))

def facts(db):
    return [dict(r) for r in db.execute("SELECT * FROM flow_context ORDER BY changed DESC")]

def run(db,roster,me,owner,op,a,notify,files,addr):
    if op=='resolve':
        need(owner and len(a)==3 and a[1] in ('保留','重复'),'仅主控登记 保留或重复 及理由')
        rec=db.execute("SELECT j.team,j.status,f.similar FROM jobs j JOIN flow_work f USING(id) WHERE id=?",(a[0],)).fetchone()
        need(rec and rec[2],'无相似提示')
        if a[1]=='重复':
            need(rec[1] not in TERMINAL,'任务已结束')
            notify(rec[0],a[0]+' 仅暂停重复部分，停写后交回。'+a[2],'暂停重复',a[0])
            db.execute("UPDATE flow_work SET hold=1,auto=0 WHERE id=?",(a[0],))
            silence(db,a[0])
        db.execute("UPDATE flow_work SET similar='' WHERE id=?",(a[0],))
    elif op=='context':
        need(owner and len(a)==3,'仅主控登记 名称 结论 决策出处')
        db.execute("INSERT OR REPLACE INTO flow_context VALUES(?,?,?,CURRENT_TIMESTAMP)",a)
    elif op=='flow':
        need(len(a)<=1,'flow [编号]')
        jobs=[]
        for j in db.execute("""SELECT j.*,f.kind,f.deps,f.attempts,f.hold,f.auto,f.similar FROM jobs j LEFT JOIN flow_work f ON j.id=f.id
            WHERE (?='' OR j.id=?) ORDER BY priority,j.rowid DESC""",((a or [''])[0],)*2):
            rec=dict(j)
            deps=json.loads(j['deps']) if j['deps'] else ([] if j['dependency']=='-' else [j['dependency']])
            rec['等待']=missing(db,deps)
            if a and (owner or me in (j['team'],j['reviewer'])):
                rec['交付版本']=[dict(r) for r in db.execute("SELECT * FROM flow_packages WHERE id=? ORDER BY rowid DESC",(j['id'],))]
                rec['前置成果']=[dict(db.execute('SELECT id,status,result,evidence FROM jobs WHERE id=?',(i,)).fetchone()) for i in deps]
                rec['前置清单']=[dict(r) for i in deps for r in db.execute('SELECT id,version,contents FROM flow_packages JOIN jobs USING(id) WHERE id=? AND version=evidence AND verdict=?',(i,'通过'))]
            else:
                rec={k:rec[k] for k in ('id','title','team','reviewer','priority','status','等待','scope','kind','hold','attempts','similar','auto')}
            jobs.append(rec)
        return {'共同目标':GOAL,'决策':facts(db),'职责':LEVELS,'当前组':me,'任务':jobs}
    elif op=='delegate':
        need(len(a)==8,'delegate 编号 标题 交付组 优先级 前置1,前置2或- 预计 验收标准 资料或候选')
        jid,title,team,priority,dep,eta,criteria,kind=a
        team=addr(roster,team)
        need(re.fullmatch('[A-Za-z0-9_.-]{1,60}',jid) and jid!='-' and key(title),'编号或标题无效')
        need(team in roster['agents'].values() and team not in (me,'主控') and kind in ('资料','候选') and priority in ('P0','P1','P2','P3'),'组别、优先级或交付类型无效')
        deps=[] if dep=='-' else list(dict.fromkeys(dep.split(',')))
        for i in deps:
            need(i!=jid and db.execute("SELECT 1 FROM jobs WHERE id=? AND status!='取消'",(i,)).fetchone(),'前置不存在、已取消或指向自身')
        near=[]
        for old,name in db.execute("SELECT id,title FROM jobs WHERE status NOT IN ('完成','取消','已交接')"):
            if SequenceMatcher(None,key(title),key(name)).ratio()>=.82:near.append(old)
        wait=missing(db,deps)
        db.execute("INSERT INTO jobs(id,title,team,priority,dependency,estimate,acceptance,reviewer,scope,approval,status,result,evidence,review,decision) VALUES(?,?,?,?,?,?,?,?,'只读','','待接手','','','','')",(jid,title,team,priority,deps[0] if deps else '-',eta,criteria,me))
        db.execute('INSERT INTO flow_work(id,kind,deps,ready,similar) VALUES(?,?,?,?,?)',(jid,kind,json.dumps(deps),int(not wait),','.join(near)))
        msg=f'{jid} {title}，只读。'+('等待 '+','.join(wait) if wait else '可核对接手')+('。疑似重复 '+','.join(near) if near else '')
        notify(team,msg,'委托',jid)
        if not owner:notify('主控',msg,'委托抄送',jid)
    else:
        jid,*rest=a
        j=db.execute('SELECT j.*,f.* FROM jobs j JOIN flow_work f ON f.id=j.id WHERE j.id=?',(jid,)).fetchone()
        need(j,'无此协作委托')
        def update(sql,*v):db.execute('UPDATE jobs SET '+sql+' WHERE id=?',(*v,jid))
        need(not j['hold'] or op=='release','已暂停，先由主控核实')
        if op=='arm':
            need(owner and not j['ready'] and j['status']=='待接手' and len(rest)==2 and rest[0] in ('开','关'),'仅主控按授权登记尚未就绪的接续')
            db.execute('UPDATE flow_work SET auto=? WHERE id=?',(int(rest[0]=='开'),jid))
        elif op=='release':
            need(owner and len(rest)==1 and j['hold'] and j['attempts']<8 and j['status'] not in (*TERMINAL,'进行中'),'仅主控复查，八次后停止')
            db.execute('UPDATE flow_work SET hold=0 WHERE id=?',(jid,))
            notify(j['team'],f'{jid} 主控已复查，可重新核对原任务','复查',jid)
        elif op=='deliver':
            need(me==j['team'] and j['status']=='进行中' and len(rest)==4,'执行组提交 版本 结果 实物 证据')
            ver,result,asset,proof=rest
            validate(files)
            need(not os.path.samefile(asset,proof) and files[0]['sha256']!=files[1]['sha256'],'需要独立验证证据')
            db.execute("INSERT INTO flow_packages(id,version,contents,offered) VALUES(?,?,?,CURRENT_TIMESTAMP)",(jid,ver,json.dumps(files,ensure_ascii=False)))
            update("status='待复核',result=?,evidence=?,review=''",result,ver)
            notify(j['reviewer'],f'{jid} {ver} 待接收方核实实物与证据，使用 flow {jid}','交付',jid)
        elif op=='receive':
            need(me==j['reviewer'] and j['status']=='待复核' and len(rest)==3,'仅接收组确认 版本 通过或返工 理由')
            ver,verdict,note=rest
            need(j['evidence']==ver and verdict in ('通过','返工'),'仅核对当前版本')
            record=db.execute('SELECT contents FROM flow_packages WHERE id=? AND version=? AND verdict IS NULL',(jid,ver)).fetchone()
            need(record,'版本已处理')
            if verdict=='通过':
                validate(files,record[0])
                status='已交接' if j['kind']=='资料' and j['scope']=='只读' else '待负责人验收'
            else:
                status='待返工'
                reject(db,j,notify)
            db.execute('UPDATE flow_packages SET verdict=?,note=? WHERE id=? AND version=?',(verdict,note,jid,ver))
            update('status=?,review=?',status,note)
            notify(j['team'],f'{jid} {ver} {status}，{note}','收件复核',jid)
            if not owner:notify('主控',f'{jid} {ver} {status}，{note}','收件抄送',jid)
            if status=='已交接':advance(db,jid,notify,me)
    db.execute('INSERT INTO log(actor,job,action,detail) VALUES(?,?,?,?)',(me,a[0],op,json.dumps(a[1:],ensure_ascii=False)))
    return '已登记'

def reject(db,j,notify):
    n=j['attempts']+1
    db.execute('UPDATE flow_work SET attempts=?,hold=? WHERE id=?',(n,int(n in (4,8)),j['id']))
    if n in (4,8):
        msg=j['id']+f' 第{n}次退回，'+('暂停等待主控检查' if n==4 else '停止返工，另排任务，未通过')
        for team in ('主控',j['team']):notify(team,msg,'返工升级',j['id'])
