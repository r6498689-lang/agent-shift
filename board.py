"""Project local team board. No network, process launching or editor access."""
import json
import os
from pathlib import Path
import sqlite3
import re
import time
import sys

HERE = Path(__file__).resolve().parent
MASTER = "主控"
ALIASES = {}
SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs(
 id TEXT PRIMARY KEY,title TEXT,team TEXT,priority TEXT,dependency TEXT,estimate TEXT,
 acceptance TEXT,reviewer TEXT,scope TEXT,approval TEXT,status TEXT,
 result TEXT DEFAULT '',evidence TEXT DEFAULT '',review TEXT DEFAULT '',decision TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS mail(
 id INTEGER PRIMARY KEY,sender TEXT,target TEXT,body TEXT,
 created TEXT DEFAULT CURRENT_TIMESTAMP, seen TEXT);
CREATE TABLE IF NOT EXISTS wake_queue(
 mid INTEGER PRIMARY KEY REFERENCES mail(id), topic TEXT NOT NULL, urgent INTEGER NOT NULL,
 submitted REAL NOT NULL, state TEXT NOT NULL DEFAULT 'waiting',
 batch TEXT, changed REAL NOT NULL, note TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS wake_state ON wake_queue(state,changed);
CREATE TABLE IF NOT EXISTS work_wake(
 mid INTEGER PRIMARY KEY REFERENCES wake_queue(mid), revision INTEGER NOT NULL REFERENCES log(id));
CREATE TABLE IF NOT EXISTS meetings(
 code TEXT PRIMARY KEY,lead TEXT,members TEXT,subject TEXT,output TEXT,state TEXT);
CREATE TABLE IF NOT EXISTS meeting_events(
 seq INTEGER PRIMARY KEY,code TEXT,phase TEXT,speaker TEXT,body TEXT,report INTEGER,
 created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS coordination(
 mid INTEGER PRIMARY KEY REFERENCES mail(id), action TEXT NOT NULL, topic TEXT,
 original INTEGER, normalized TEXT, similar INTEGER, decision TEXT);
CREATE INDEX IF NOT EXISTS coord_similar ON coordination(normalized,mid);
CREATE VIEW IF NOT EXISTS coordination_log AS
 SELECT m.id,m.created,m.sender,m.target,coalesce(c.action,'历史信件') AS action,
 coalesce(c.topic,w.topic) AS topic,c.original,m.body,m.seen,w.batch,w.state,w.note,
 c.similar,c.decision,j.status AS job_status,j.team AS assigned
 FROM mail m LEFT JOIN coordination c ON m.id=c.mid LEFT JOIN wake_queue w ON w.mid=m.id
 LEFT JOIN jobs j ON j.id=coalesce(c.topic,w.topic);
CREATE TABLE IF NOT EXISTS owner_events(mid INTEGER PRIMARY KEY REFERENCES mail(id), kind TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS owner_runs(batch TEXT PRIMARY KEY, path TEXT, offset INTEGER, prompt TEXT, queued TEXT, turn TEXT);
CREATE TABLE IF NOT EXISTS wake_control(id INTEGER PRIMARY KEY,mode TEXT NOT NULL);
INSERT OR IGNORE INTO wake_control VALUES(1,'run');
CREATE TABLE IF NOT EXISTS log(
 id INTEGER PRIMARY KEY,actor TEXT,job TEXT,action TEXT,detail TEXT,
 created TEXT DEFAULT CURRENT_TIMESTAMP);
"""

import flow
import write_claims as claims
import work_wake as work
SCHEMA+=flow.DDL+claims.DDL

def require(ok, message):
    if not ok:
        raise ValueError(message)

def desktop_labels(reg):return {}
def address(reg,name):
    if name in reg.get('aliases',{}):return reg['aliases'][name]
    if name in reg['agents'].values():return name
    if name in ALIASES:return ALIASES[name]
    return desktop_labels(reg).get(name,name)

def service_health(db):
    state=db.execute('SELECT mode FROM wake_control WHERE id=1').fetchone()[0]
    if state!='run':
        return '监听器已暂停' if state=='pause' else '监听器已停止'
    try:
        from datetime import datetime
        h=json.loads((HERE/'watch-status.json').read_text('utf8'))
        age=time.time()-datetime.fromisoformat(h['utc']).timestamp()
        if not -5<=age<=100:
            return '监听心跳超时，需核查'
        if h['status']=='error':return '监听异常，检查本机日志'
        if h['status']=='stopped':
            return '等待监听器启动'
        if os.name=='nt':
            import ctypes
            api=ctypes.WinDLL('kernel32')
            api.OpenProcess.restype=ctypes.c_void_p
            handle=api.OpenProcess(0x100000,0,int(h['pid']))
            if not handle:return '监听进程不可用'
            try:
                if api.WaitForSingleObject(ctypes.c_void_p(handle),0)!=258:return '监听进程已退出'
            finally: api.CloseHandle(ctypes.c_void_p(handle))
    except (OSError,ValueError,KeyError,TypeError):
        return '监听状态无法核实'
    return '正常'

def queue_info(db,mid):
    health=service_health(db)
    return f'，编号 #{mid}，待检查，未确认启动' + ('' if health=='正常' else f'。警告：{health}，请联系主控，勿重发')

def run(db, roster, caller, args):
    people = roster["agents"]
    require(caller in people and people.get(roster["owner"]) == MASTER
            and len(set(people.values())) == len(people), "名单或会话身份无效")
    me = people[caller]
    owner = caller == roster["owner"]
    require(args and all(x.strip() and len(x) <= 2000 for x in args), "参数缺失或过长")
    op, *a = args
    if op in ('send','handoff','block') and a:
        a[0]=address(roster,a[0])
    if op=='create' and len(a)==8:
        for i in (2,7):
            a[i]=address(roster,a[i])
    db.row_factory = sqlite3.Row
    def rows(sql, *params):
        return [dict(r) for r in db.execute(sql, params)]
    def request_owner(mid,topic,kind):
        now=time.time()
        require(not owner and topic.strip(),'主控回报编号无效')
        # Separate member -> owner reports from the outbound assignment.
        duplicate=rows("""SELECT 1 FROM wake_queue w JOIN mail m ON m.id=w.mid
          JOIN owner_events e ON e.mid=w.mid
          WHERE m.sender=? AND m.target=? AND w.topic=? AND e.kind=? AND w.submitted>?
          AND w.state IN ('waiting','running','done','unknown') LIMIT 1""",
          me,MASTER,topic,kind,now-86400)
        echo=kind in ('handoff','block') and rows("""SELECT 1 FROM wake_queue w JOIN mail m ON m.id=w.mid
          WHERE m.target=? AND w.state IN ('running','unknown')""",me)
        state='silent' if duplicate or echo or roster.get('silent') else 'waiting'
        db.execute("INSERT INTO wake_queue(mid,topic,urgent,submitted,state,changed,note) VALUES(?,?,?,?,?,?,?)",
                   (mid,topic,int(kind=='block'),now,state,now,'项目静默交接' if roster.get('silent') else '重复或自动回声，仅留信' if state=='silent' else '待检查，尚未确认主控状态'))
        db.execute('INSERT INTO owner_events(mid,kind) VALUES(?,?)',(mid,kind))
        return state
    def notify(to, text, action=None, topic=None, original=None, plain=None):
        action=action or op
        if topic is None and op in ('create','grant','start','pause','submit','review','decide','cancel'):
            topic=a[0]
        key=None
        similar=None
        if action in ('send','block','handoff'):
            raw=plain or text
            if not topic:
                m=re.match(r'^(?:资料交接 |资料补证 )?([A-Za-z0-9][A-Za-z0-9_.-]{1,59})(?=[\s｜:：])',raw)
                topic=m[1] if m and '-' in m[1] else None
            key=''.join(raw.split()).casefold()
            prior=db.execute("""SELECT m.id FROM coordination c JOIN mail m ON m.id=c.mid
                WHERE c.normalized=? AND m.created>=datetime('now','-24 hours')
                AND (m.sender=? OR m.target=?) ORDER BY m.id DESC LIMIT 1""",(key,me,to)).fetchone()
            similar=prior[0] if prior else None
        mid=db.execute("INSERT INTO mail(sender,target,body) VALUES(?,?,?)",(me,to,text)).lastrowid
        db.execute("INSERT INTO coordination(mid,action,topic,original,normalized,similar) VALUES(?,?,?,?,?,?)",
                   (mid,action,topic,original,key,similar))
        return mid
    files=flow.precheck(db,op,a,roster.get("project",Path.cwd()),me,owner)
    with db:
        db.execute("BEGIN IMMEDIATE")
        if op in ('context','flow','resolve','delegate','arm','release','deliver','receive'):
            return flow.run(db,roster,me,owner,op,a,notify,files,address)
        if op=='meet':
            phase,code,*data=a
            require(re.fullmatch('[A-Za-z0-9_.-]{1,60}',code),'请使用稳定的讨论编号')
            prior=rows('SELECT * FROM meetings WHERE code=?',code)
            if phase=='plan':
                require(not prior,'编号已登记，请查看原讨论')
                names,subject,output=data
                members={address(roster,v.strip()) for v in names.replace('，',',').split(',')}
                if not owner:members.add(me)
                require(len(members)>=2 and MASTER not in members and members<=set(people.values()),'至少两个已登记专业组，逗号分隔')
                roster_text=json.dumps(sorted(members),ensure_ascii=False)
                db.execute("INSERT INTO meetings VALUES(?,?,?,?,?,'已报备')",(code,me,roster_text,subject,output))
                info=f"召集 {me}，参加 {'、'.join(sorted(members))}，议题 {subject}，交付 {output}"
                label='会前报备'
            else:
                require(prior,'请先报备，尚未开场')
                rec=prior[0]
                members=set(json.loads(rec['members']))
                state=rec['state']
                require(owner or me in members,'非参会组')
                lead=owner or me==rec['lead']
                if phase=='show':
                    return dict(prior[0],records=rows('SELECT * FROM meeting_events WHERE code=? ORDER BY seq',code))
                require(state in ('已报备','讨论中'),'讨论已结束')
                if phase=='start':
                    require(lead and state=='已报备' and not data,'仅召集组或主控可开场一次')
                    label='讨论开始'
                    info=f"参加 {'、'.join(sorted(members))}，议题 {rec['subject']}，交付 {rec['output']}"
                    db.execute("UPDATE meetings SET state='讨论中' WHERE code=?",(code,))
                elif phase=='say':
                    require(state=='讨论中','开场后才能发言')
                    info,=data
                    label='讨论发言'
                elif phase in ('end','stop'):
                    require(lead and (state=='讨论中' or phase=='stop'),'仅召集组或主控可结会')
                    missing=members-{x['speaker'] for x in rows("SELECT speaker FROM meeting_events WHERE code=? AND phase='say'",code)}
                    if phase=='end':
                        require(not missing,'缺少实际发言：'+'、'.join(sorted(missing)))
                        summary,evidence,open_items,next_step=data
                        label='讨论结束'
                        info=f"说明 {summary}；证据 {evidence}；分歧和待决 {open_items}；下一步与责任组 {next_step}。不代表批准开工。"
                    else:
                        require(owner,'只有主控可中止讨论')
                        reason,=data
                        label='讨论中止'
                        info=f"原因 {reason}，未发言 {'、'.join(sorted(missing)) or '无'}，未形成正式结论。"
                    db.execute("UPDATE meetings SET state=? WHERE code=?",(label,code))
                else:
                    raise ValueError('未知讨论操作')
            body=f"【{label} {code}】{info}"
            report=None
            if phase!='say' and not owner:
                report=notify(MASTER,body,label,code)
                if phase=='end':request_owner(report,code,'meeting')
            db.execute("INSERT INTO meeting_events(code,phase,speaker,body,report) VALUES(?,?,?,?,?)",
                       (code,phase,me,body,report))
            db.execute("INSERT INTO log(actor,job,action,detail) VALUES(?,?,?,?)",(me,code,label,body))
            if phase!='plan':
                for person in sorted(members-{me}):
                    notify(person,body,label,code,report)
            return label+'已记录，编号 '+code
        if op=='coord':
            require(len(a)<=1,'coord 可选任务号')
            status=service_health(db)
            return [dict(item,watch=status) for item in rows("""SELECT * FROM coordination_log WHERE (? OR sender=? OR target=?)
                AND (?='' OR topic=?) ORDER BY id DESC LIMIT 100""",owner,me,me,*(a*2 if a else ['','']))]
        if op=='audit':
            require(owner and len(a)==3,'仅主控复核，填写原信编号、结论及依据')
            mid,decision,reason=a
            require(decision in ('保留','暂停重复','重派'),'无效结论')
            rec=rows("SELECT * FROM coordination_log WHERE id=? AND action IN ('send','handoff','block')",mid)
            require(rec,'仅复核协作原信')
            r=rec[0]
            require(not r['decision'] or (decision=='重派' and r['decision']=='暂停重复'),'已复核或顺序不符')
            if decision=='重派':
                require(r['decision']=='暂停重复','先确认停写')
                require(not rows("SELECT 1 FROM jobs WHERE id=? AND status='进行中'",r['topic']),'仍在执行')
            db.execute("UPDATE coordination SET decision=? WHERE mid=?",(decision,mid))
            db.execute("INSERT INTO log(actor,job,action,detail) VALUES(?,?,?,?)",
                       (me,r['topic'] or '',decision,json.dumps([mid,reason],ensure_ascii=False)))
            if decision=='暂停重复':
                db.execute("UPDATE wake_queue SET state='silent',note='主控核实重复，取消未投递提醒' WHERE mid=? AND state IN ('waiting','deferred')",(mid,))
                for who in sorted({r['sender'],r['target']}-{MASTER}):
                    notify(who,f"主控复核 #{mid}：{reason}。仅暂停重复部分，保留现有成果，安全停写后回报占用和版本，等待主控重新分配。",'暂停重复',r['topic'],int(mid))
            return '已记录复核。暂停通知为静默信，须核实停写。重派仍需单独派工。'
        if op == "stage":
            require(not a,'stage 无需参数')
            return "阶段检查完成"
        if op == "inbox":
            return rows("SELECT * FROM mail WHERE target=? AND seen IS NULL ORDER BY id",me)
        if op == "read":
            mid, = a
            require(db.execute("UPDATE mail SET seen=CURRENT_TIMESTAMP WHERE target=? AND id=? AND seen IS NULL",
                               (me,mid)).rowcount == 1, "不属于本会话或已读")
            return "已读"
        if op == 'wake':
            require(owner and len(a)==1 and a[0] in ('pause','run','stop','status'),'仅主控管理唤醒')
            if a[0]!='status':
                db.execute('UPDATE wake_control SET mode=? WHERE id=1',a)
            return {'health':service_health(db),'mode':db.execute('SELECT mode FROM wake_control WHERE id=1').fetchone()[0],
                    'queue':rows('SELECT mid,topic,target,state,note FROM wake_queue JOIN mail ON id=mid ORDER BY mid DESC LIMIT 20')}
        if op in ("send","handoff","block"):
            trigger=op!='send'
            if trigger:
                to,topic,text=a
                require(re.fullmatch('[A-Za-z0-9_.-]{1,60}',topic),'指定团队和稳定任务编号')
            else:
                to, text = a
            require(to in people.values() and to!=me,'仅限其他已登记团队')
            plain=text
            if trigger:
                text=f"【{'阻塞' if op=='block' else '交接'} {topic}】"+text
            mid=notify(to,text,topic=topic if trigger else None,plain=plain)
            if trigger and to==MASTER:
                state=request_owner(mid,topic,op)
                if roster.get('silent'):return "已静默交接主控，尚未确认阅读"
                return "已存入信箱，"+(queue_info(db,mid).lstrip("，") if state=='waiting' else "防循环仅留信")+"，尚未确认阅读"
            result="已存入信箱"
            if trigger:
                now=time.time()
                # An agent being woken may post data, but cannot wake the next agent.
                quiet=rows("""SELECT 1 FROM wake_queue q JOIN mail m ON m.id=q.mid
                    WHERE (m.target=? AND q.state IN ('running','unknown'))
                    OR (q.topic=? AND q.state IN ('running','unknown','done') AND q.changed>?
                        AND ((m.sender=? AND m.target=?) OR (m.sender=? AND m.target=?))) LIMIT 1""",
                    me,topic,now-86400,me,to,to,me)
                state='silent' if quiet or roster.get('silent') else 'waiting'
                db.execute("INSERT INTO wake_queue(mid,topic,urgent,submitted,state,changed) VALUES(?,?,?,?,?,?)",
                           (mid,topic,int(op=='block'),now,state,now))
                if owner and state=='waiting' and op=='handoff' and work.issue(db,roster.get('settings'),mid,topic,to):
                    result+='，已登记制作唤醒，等待主责 start'
                result+="，项目静默交接" if roster.get('silent') else "，防循环仅留信" if quiet else queue_info(db,mid)
            if not owner and to != MASTER:
                notify(MASTER, f"【抄送 #{mid} · {me} → {to}】{text}", "抄送",topic if trigger else db.execute("SELECT topic FROM coordination WHERE mid=?",(mid,)).fetchone()[0],mid)
                result+="，已抄送主控"
            return result+"，尚未确认阅读"
        if op == "locks":return rows("SELECT * FROM running_writes")
        if op == "report":
            return {"未结讨论":[r for r in rows("SELECT * FROM meetings WHERE state IN ('已报备','讨论中')") if owner or me in json.loads(r['members'])],
                    "任务":rows("SELECT * FROM jobs WHERE ? OR team=? OR reviewer=? ORDER BY priority,id",owner,me,me),
                    "未读数":rows("SELECT target,count(*) AS n FROM mail WHERE seen IS NULL AND (? OR target=?) GROUP BY target",owner,me),
                    "写入占用":rows("SELECT id,team,scope FROM jobs WHERE status='进行中' AND scope!='只读'")}
        if op == "history":
            require(owner,"仅主控")
            return rows("SELECT * FROM log ORDER BY id")
        jid, *rest = a
        if op == "create":
            title,team,priority,dep,estimate,criteria,reviewer = rest
            require(owner and team in people.values() and reviewer in people.values()
                    and reviewer != team and team != MASTER and priority in ('P0','P1','P2','P3'),"检查主控、组别、优先级和独立复核方")
            require(jid != '-' and (dep == '-' or rows("SELECT id FROM jobs WHERE id=?",dep)), "依赖任务不存在")
            db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,'只读','','待接手','','','','')",a)
            notify(team,f"{jid} 待接手，先核对范围和依赖")
        else:
            found = rows("SELECT * FROM jobs WHERE id=?",jid)
            require(found,"任务不存在")
            j = found[0]
            state = j["status"]
            assigned = j["team"] == me
            managed=db.execute("SELECT * FROM flow_work WHERE id=?",(jid,)).fetchone()
            require(state!='已交接','资料已交接')
            if managed:
                if op in ('start','cancel'):flow.silence(db,jid)
                if op=='start' and files:flow.validate(files)
                if managed['hold']:require(op in ('cancel','pause'),'等待主控复查')
                require(op not in ('review','submit'),'委托请用 deliver 和 receive')
                if op=='start':
                    require(not managed['hold'] and not flow.missing(db,json.loads(managed['deps'])),'等待前置或主控复查')
                if op=='decide' and rest and rest[0]=='完成':
                    flow.validate(files,db.execute("SELECT contents FROM flow_packages WHERE id=? AND version=?",(jid,j['evidence'])).fetchone()[0])
            def update(sql,*params):
                db.execute("UPDATE jobs SET "+sql+" WHERE id=?",(*params,jid))
            if op == "grant":
                require(j["team"] in people.values(),"未登记团队")
                scope,approval,*resources = rest
                require(owner and state in ("待接手","待返工") and scope != "只读","只能在开工前按负责人授权登记")
                claims.define(db,jid,resources,roster['project'])
                update("scope=?,approval=?",scope,approval)
                notify(j["team"],f"{jid} 范围已更新，核对负责人原始授权")
            elif op == "start":
                require(assigned and state in ("待接手","待返工"),"非主责或状态不符")
                if len(rest)==4 and rest[0]=='--wake':
                    work.validate_start(db,roster.get('settings'),rest[1],jid,me)
                    rest=rest[2:]
                elif rows("""SELECT 1 FROM work_wake x JOIN wake_queue w ON w.mid=x.mid
                             WHERE w.topic=? AND w.state='running'""",jid):
                    raise ValueError('制作唤醒处理中，须按原提示使用 --wake')
                require(j["dependency"] == '-' or rows("SELECT id FROM jobs WHERE id=? AND status IN ('完成','已交接')",j["dependency"]), "依赖未完成")
                require(j["scope"] == "只读" or rest == [j["scope"],j["approval"]],"请核对并逐字确认范围与授权出处")
                if j['scope']!='只读':claims.check(db,jid,roster['project'])
                update("status='进行中'")
                notify(MASTER,f"{jid} 已开始")
            elif op == "submit":
                result,evidence = rest
                require(assigned and state=="进行中","非主责或未开工")
                update("result=?,evidence=?,review='',status='待复核'",result,evidence)
                notify(j["reviewer"],f"{jid} 待独立复核")
                if j["reviewer"] == MASTER:
                    request_owner(db.execute('SELECT last_insert_rowid()').fetchone()[0],jid,'submit')
                else:
                    notify(MASTER,f"{jid} 已提交")
            elif op == "review":
                verdict,note = rest
                require(me==j["reviewer"] and state=="待复核" and verdict in ("通过","返工"),"复核方、状态或结论错误")
                update("status=?,review=?", "待负责人验收" if verdict=="通过" else "待返工", note)
                notify(MASTER if verdict=="通过" else j["team"],f"{jid} 复核{verdict}，请查看报告")
                if verdict=="通过" and not owner:
                    request_owner(db.execute('SELECT last_insert_rowid()').fetchone()[0],jid,'review')
            elif op == "decide":
                verdict,note = rest
                require(owner and state=="待负责人验收" and verdict in ("完成","返工"),"仅主控登记负责人的验收结论")
                update("status=?,decision=?", "完成" if verdict=="完成" else "待返工",note)
                notify(j["team"],f"{jid} 负责人验收{verdict}")
            elif op == "pause":
                note, = rest
                require(assigned and state=="进行中","仅主责停止写入后可交回")
                update("status='待接手'")
                notify(MASTER,f"{jid} 已停止，{note}")
            elif op == "cancel":
                note, = rest
                require(owner and state not in ("进行中","完成","取消"),"先由主责停止写入")
                update("status='取消',decision=?",note)
                notify(j["team"],f"{jid} 已取消")
            else:
                raise ValueError("未知操作")
        if op=='cancel' or (op=='decide' and rest[0]=='完成'):
            flow.advance(db,jid,notify,me)
        db.execute("INSERT INTO log(actor,job,action,detail) VALUES(?,?,?,?)",
                   (me,jid,op,json.dumps(rest,ensure_ascii=False)))
        return "已登记"
