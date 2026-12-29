"""Bounded night shifts. All times are stored as Unix seconds."""
from datetime import datetime, timezone
import json
import time

DDL = """
CREATE TABLE IF NOT EXISTS shifts (
    id INTEGER PRIMARY KEY, started REAL, deadline REAL, jobs TEXT, cap INTEGER,
    authorization TEXT, closed REAL, reason TEXT, summary TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS one_shift ON shifts((1)) WHERE closed IS NULL;
"""


def latest(db):
    return db.execute('SELECT * FROM shifts ORDER BY id DESC LIMIT 1').fetchone()


def progress(db, shift):
    tasks = []
    for jid in json.loads(shift['jobs']):
        row = db.execute('SELECT id,team,status,result,evidence FROM jobs WHERE id=?', (jid,)).fetchone()
        tasks.append(dict(row) if row else {'id': jid, 'status': '缺失'})
    used = db.execute('SELECT count(*) FROM attempts WHERE at>=?', (shift['started'],)).fetchone()[0]
    return {'tasks': tasks, 'attempts': used, 'limit': shift['cap'],
            'deadline': datetime.fromtimestamp(shift['deadline'], timezone.utc).isoformat()}


def finish(db, shift, now, reason):
    report = dict(progress(db, shift), reason=reason, closed=now)
    db.execute('UPDATE shifts SET closed=?,reason=?,summary=? WHERE id=? AND closed IS NULL',
               (now, reason, json.dumps(report, ensure_ascii=False), shift['id']))
    db.execute("""UPDATE wake_queue SET state='silent',note='夜班已结束，保留原信'
                  WHERE state IN ('waiting','deferred') AND submitted>=?""", (shift['started'],))
    return report


def refresh(db, now):
    shift = latest(db)
    if not shift or shift['closed'] is not None:
        return
    if now >= shift['deadline']:
        return finish(db, shift, now, '截止')
    if all(x['status'] in ('完成', '已交接', '取消') for x in progress(db, shift)['tasks']):
        return finish(db, shift, now, '任务已结束')


def allowed(t, db, row, now, reserved=False):
    if getattr(t, 'silent', True):
        return False
    shift = latest(db)
    if not shift:
        return not getattr(t, 'night_only', True)
    if shift['closed'] is not None or not (shift['started'] <= now < shift['deadline']):
        return False
    if row['submitted'] < shift['started'] or row['topic'] not in json.loads(shift['jobs']):
        return False
    job = db.execute('SELECT team, reviewer, status FROM jobs WHERE id=?',(row['topic'],)).fetchone()
    if not job or job['status'] in ('完成','已交接','取消'):
        return False
    if row['target'] not in (job['team'], job['reviewer'], '主控'):
        return False
    if reserved:
        return bool(db.execute('SELECT 1 FROM attempts WHERE mid=? AND at>=?', (row['mid'],shift['started'])).fetchone())
    return progress(db, shift)['attempts'] < shift['cap']


def command(t, db, args, now=None):
    now = time.time() if now is None else now
    with db:
        db.execute('BEGIN IMMEDIATE')
        refresh(db, now)
        shift = latest(db)
        if args == ['status']:
            if not shift:
                return {'active': False}
            if shift['closed'] is not None:
                return dict(json.loads(shift['summary']), active=False)
            return dict(progress(db, shift), active=True)
        if args == ['stop']:
            if shift and shift['closed'] is None:
                return finish(db, shift, now, '主控停止')
            raise ValueError('无运行中的夜班')
        if len(args) < 5 or args[0] != 'start':
            raise ValueError('night start 截止时间含时区 次数上限 授权依据 任务号 ... | status | stop')
        if shift and shift['closed'] is None:
            raise ValueError('已有夜班')
        deadline = datetime.fromisoformat(args[1])
        cap = int(args[2])
        ids = list(dict.fromkeys(args[4:]))
        if deadline.tzinfo is None or deadline.timestamp() <= now:
            raise ValueError('请提供未来的带时区截止时间')
        if getattr(t, 'silent',True) and cap:
            raise ValueError('静默模式只允许零次唤醒')
        if not args[3].strip() or not 0 <= cap <= t.daily:
            raise ValueError('核对授权记录和每日上限')
        for jid in ids:
            if not db.execute("SELECT 1 FROM jobs WHERE id=? AND status NOT IN ('完成','已交接','取消')", (jid,)).fetchone():
                raise ValueError('任务不存在或已结束')
        db.execute('INSERT INTO shifts(started,deadline,jobs,cap,authorization) VALUES(?,?,?,?,?)',
                   (now, deadline.timestamp(), json.dumps(ids), cap, args[3]))
        return dict(progress(db, latest(db)), active=True)
