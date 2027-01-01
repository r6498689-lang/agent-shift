"""One project per CLI process. Root and active desktop identity must both match."""
from pathlib import Path
import json,os,sqlite3,sys,time,html,tempfile,subprocess
from contextlib import closing
from datetime import datetime,timezone
from types import SimpleNamespace
import board, night
from board import require as check
BASE=Path(__file__).resolve().parent
def desktop():
    with closing(sqlite3.connect((Path.home()/'.codex/state_5.sqlite').as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
        return db.execute("""SELECT id,name,cwd,rollout_path FROM threads WHERE source='vscode' AND archived=0
          AND agent_path IS NULL AND attached_thread_parent_id IS NULL""").fetchall()
def resolve(cfg,cwd):
    root=Path(cwd).resolve(strict=True)
    roots=[Path(c['root']).resolve() for c in cfg.values()]
    match=[(i,c) for i,c in cfg.items() if Path(c['root']).resolve()==root]
    check(len(match)==1 and sum(root.is_relative_to(r) or r.is_relative_to(root) for r in roots)==1,'未登记或根目录重叠')
    i,c=match[0]
    guests=c.get('guests',{})
    for role,g in guests.items():
        check(role!='主控' and role in c['roles'] and g['source']!=i
              and role in cfg[g['source']]['roles'] and g['sid'],'兼任配置无效')
    check('主控' in c['roles'] and len(set(sum(c['roles'].values(),[])))==sum(map(len,c['roles'].values())),'组名冲突')
    home=root/'管理/本机'
    for f in [home.parent,home]:
        check(not f.is_symlink() and not f.is_junction(),'不接受目录链接')
        f.mkdir(exist_ok=True)
    for f in home.iterdir():
        check(not f.is_symlink() and not f.is_junction() and f.stat().st_nlink==1,'本机目录存在链接')
    return SimpleNamespace(**c,key=i,project=root,home=home,
        guest_roots={r:Path(cfg[g['source']]['root']).resolve() for r,g in guests.items()})
def connect(t):
    db=sqlite3.connect(t.home/'board.sqlite3',timeout=5)
    db.row_factory=sqlite3.Row
    db.execute('CREATE TABLE IF NOT EXISTS origin(id INTEGER PRIMARY KEY,code,root)')
    with db:
        db.execute('INSERT OR IGNORE INTO origin VALUES(1,?,?)',(t.key,str(t.project)))
        check(tuple(db.execute('SELECT code,root FROM origin WHERE id=1').fetchone())==(t.key,str(t.project)),'数据库归属错误')
    db.executescript(board.SCHEMA+night.DDL+"""
    CREATE TABLE IF NOT EXISTS binding(role TEXT PRIMARY KEY,sid TEXT UNIQUE);
    CREATE TABLE IF NOT EXISTS attempts(mid INTEGER PRIMARY KEY,at REAL,tokens INTEGER,recipient TEXT);
    """)
    board.HERE=t.home
    return db
def guest_bound(t,role,sid):
    g=t.guests[role]
    if sid!=g['sid']:return False
    root=t.guest_roots[role]
    path=root/'管理/本机/board.sqlite3'
    try:
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=1)) as source:
            return bool(source.execute('SELECT 1 FROM origin,binding WHERE origin.id=1 AND code=? AND root=? AND role=? AND sid=?',
                (g['source'],str(root),role,sid)).fetchone())
    except sqlite3.Error:return False

def roster(t,db,records):
    options={r:[] for r in t.roles}
    for sid,name,cwd,path in records:
        if not cwd or not name or not any(name in names for names in t.roles.values()):continue
        for role,names in t.roles.items():
            if name not in names:continue
            root=getattr(t,'guest_roots',{}).get(role,t.project)
            try:
                if Path(cwd).samefile(root):options[role].append(sid)
            except OSError:continue
    agents={}
    states={}
    with db:
        for role,ids in options.items():
            if len(ids)!=1:
                states[role]='重名暂停' if ids else '待接入'
                continue
            sid=ids[0]
            if role in getattr(t,'guests',{}) and not guest_bound(t,role,sid):
                states[role]='兼任身份不符，暂停'
                continue
            db.execute('INSERT OR IGNORE INTO binding VALUES(?,?)',(role,sid))
            if db.execute('SELECT 1 FROM binding WHERE role=? AND sid=?',(role,sid)).fetchone():
                agents[sid]=role
                states[role]='已匹配'
            else:states[role]='身份变化，暂停'
    return dict(agents=agents,states=states,owner=next((i for i,r in agents.items() if r=='主控'),None),project=str(t.project),silent=getattr(t,'silent',True),aliases=getattr(t,'aliases',{}),settings=t)
def atomic(dest,body):
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf8',dir=dest.parent,delete=False) as out:out.write(body)
    os.replace(out.name,dest)
def budget(db):
    return tuple(db.execute('SELECT count(*),coalesce(sum(tokens),0) FROM attempts WHERE at>?',(time.time()-86400,)).fetchone())
def publish(t,db,reg):
    def esc(x):return html.escape(str(x))
    def table(label,headers,rows):
        cells=lambda row: '<tr>'+''.join('<td>'+esc(v)+'</td>' for v in row)+'</tr>'
        return '<h2>'+label+'</h2><table><thead>'+cells(headers.split())+'</thead><tbody>'+(''.join(map(cells,rows)) or '<tr><td colspan="8">暂无记录</td></tr>')+'</tbody></table>'
    with db:
        db.execute('BEGIN IMMEDIATE')
        count,total=budget(db)
        health='静默交接，需主动查信' if reg['silent'] else board.service_health(db)
        page='''<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'''+esc(t.name)+''' · 制作管理</title>
        <style>body{max-width:1080px;margin:auto;padding:4vw;background:#f7f2e8;color:#352e29;font:16px/1.6 "Microsoft YaHei",sans-serif}h1,h2{font-family:SimSun,serif;color:#862f24}h2{margin-top:28px;font-size:21px}table{width:100%;border-collapse:collapse;background:#fffdf8}td{padding:10px;border-bottom:1px solid #e2dac8;overflow-wrap:anywhere}thead{background:#413932;color:white}small{color:#675946}a{color:#862f24}</style><body>'''
        page+=f'<small>制作管理　/　{datetime.now():%Y-%m-%d %H:%M:%S}　刷新页面查看更新</small><h1>{esc(t.name)}</h1>'
        page+=f'<p>监听　{esc(health)}　·　24 小时唤醒尝试 {count} / {t.daily}　·　输入预留 {total:,} / {t.tokens:,}</p>'

        shift=night.latest(db)
        if shift:
            data=json.loads(shift['summary']) if shift['summary'] else night.progress(db,shift)
            page+=table('夜班','截止UTC 提醒尝试 上限 结果',[(data['deadline'],data['attempts'],data['limit'],data.get('reason','已登记'))])
        page+=table('团队与信箱','组别 身份 未读',[(role,state,db.execute('SELECT count(*) FROM mail WHERE target=? AND seen IS NULL',(role,)).fetchone()[0]) for role,state in reg['states'].items()])
        for title,cols,sql in [
            ('执行任务','编号 任务 负责组 优先级 前置 状态 复核组','select id,title,team,priority,dependency,status,reviewer from jobs order by rowid desc'),
            ('近期讨论','编号 召集组 议题 状态','select code,lead,subject,state from meetings order by rowid desc limit 15'),
            ('通信记录','编号 发件组 收件组 阅读 唤醒 备注',"""select id,sender,target,case when seen is null then '未读' else '已读' end,coalesce(state,'静默'),coalesce(note,'') from mail left join wake_queue on mid=id order by id desc limit 25""")]:
            page+=table(title,cols,db.execute(sql))
        atomic(t.home/'制作看板.html',page+'</body></html>')
def main(args):
    t=resolve(json.loads((BASE/'projects.json').read_text('utf-8-sig')),Path.cwd())
    with closing(connect(t)) as db:
        if args==['--watch']:
            check(not getattr(t,'silent',True),'静默模式')
            import worker
            return worker.watch(t,db)
        reg=roster(t,db,desktop())
        caller=os.getenv('CODEX_THREAD_ID')
        if args and args[0]=='night':
            import night
            check(caller and reg['owner']==caller,'仅主控可管理夜班')
            result=night.command(t,db,args[1:])
            if 'closed' in result:
                atomic(t.home/'shift-report.json',json.dumps(result,ensure_ascii=False,indent=2))
        elif args==['status']:
            result={'项目':t.name,'团队':reg['states'],'监听':'静默交接，需主动查信' if reg['silent'] else board.service_health(db),'看板':str(t.home/'制作看板.html')}
        else:
            check(caller in reg['agents'] and reg['owner'],'须匹配本项目主控和当前会话')
            result=board.run(db,reg,caller,args)
        print(json.dumps(result,ensure_ascii=False,indent=2),flush=True)
        try:publish(t,db,reg)
        except Exception as err:print('看板更新失败，勿重复投递',type(err).__name__,file=sys.stderr)
if __name__=='__main__':
    try:main(sys.argv[1:])
    except Exception as e:sys.exit(str(e))
