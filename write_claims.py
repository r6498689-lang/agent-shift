"""Project cooperative write declarations. Only a running job owns its claims."""
from pathlib import Path
import re
import unicodedata

DDL="""
CREATE TABLE IF NOT EXISTS write_claims(
 job TEXT NOT NULL REFERENCES jobs(id), kind TEXT NOT NULL CHECK(kind IN ('dir','file','editor')),
 key TEXT NOT NULL, raw TEXT NOT NULL, PRIMARY KEY(job,kind,key));
CREATE VIEW IF NOT EXISTS running_writes AS
 SELECT j.id,j.team,coalesce(c.kind,'global') kind,coalesce(c.key,'*') path
 FROM jobs j LEFT JOIN write_claims c ON c.job=j.id
 WHERE j.status='进行中' AND j.scope!='只读';
"""
# The database guard covers legacy board clients as well as the current CLI.
CONFLICT="""SELECT a.id,a.team,a.kind,a.path FROM running_writes a
 LEFT JOIN write_claims b ON b.job=?
 WHERE a.id<>? AND (a.kind='global' OR b.job IS NULL OR
 (a.kind='editor' AND b.kind='editor' AND a.path=b.key) OR
 (a.kind!='editor' AND b.kind!='editor' AND
  (a.path=b.key OR instr(a.path,b.key||'/')=1 OR instr(b.key,a.path||'/')=1))) LIMIT 1"""
for action in ('INSERT','UPDATE OF status,scope,id'):
    DDL+=f"""
CREATE TRIGGER IF NOT EXISTS guard_write_{action.split()[0]} BEFORE {action} ON jobs
 WHEN NEW.status='进行中' AND NEW.scope!='只读'
 AND EXISTS({CONFLICT.replace('?','NEW.id')})
 BEGIN SELECT RAISE(ABORT,'写入资源冲突'); END;
"""
for action,ref in [('INSERT','NEW'),('DELETE','OLD'),('UPDATE','OLD')]:
    DDL+=f"""
CREATE TRIGGER IF NOT EXISTS freeze_write_{action} BEFORE {action} ON write_claims
 WHEN EXISTS(SELECT 1 FROM jobs WHERE id={ref}.job AND status='进行中')
 BEGIN SELECT RAISE(ABORT,'请先停写'); END;
"""

def normalize(raw,project):
    kind,_,value=raw.partition(':')
    if kind=='editor':
        name=value.casefold()
        if name not in ('ue','blender'):raise ValueError('编辑器请用 editor:UE 或 editor:Blender')
        return kind,name,raw
    value=value.replace('\\','/')
    if kind not in ('file','dir') or not value or value.startswith('//'):
        raise ValueError('仅接受本机 file:、dir: 或 editor: 资源')
    if value.casefold().startswith('/game/'):
        value='Content/'+value[6:]
        if kind=='file' and not value.lower().endswith(('.uasset','.umap')):
            raise ValueError('请带上 UE 资产扩展名')
    tail=re.sub(r'^[A-Za-z]:/','',value)
    if (not tail or any(c in tail for c in ':*?"<>|') or any(ord(c)<32 for c in tail)
        or any(x in ('.','..') or x.endswith((' ','.')) for x in tail.split('/') if x)):
        raise ValueError('资源路径不明确')
    path=(Path(project)/value).resolve()
    if (path==path.parent or getattr(__import__('os').path,'isreserved',lambda _:False)(str(path)) or
        (path.exists() and (path.is_dir()!=(kind=='dir') or (kind=='file' and path.stat().st_nlink>1)))):
        raise ValueError('资源类型不符、根目录或多重硬链接')
    return kind,unicodedata.normalize('NFC',path.as_posix()).casefold(),raw

def define(db,jid,specs,project):
    claims=[normalize(x,project) for x in specs]
    content=(Path(project)/'Content').resolve().as_posix().casefold()
    if any(k!='editor' and (v==content or v.startswith(content+'/')) for k,v,_ in claims) and not any(k=='editor' and v=='ue' for k,v,_ in claims):
        claims.append(normalize('editor:UE',project))
    if len({x[:2] for x in claims})!=len(claims):raise ValueError('重复的写入资源')
    db.execute('DELETE FROM write_claims WHERE job=?',(jid,))
    db.executemany('INSERT INTO write_claims(job,kind,key,raw) VALUES(?,?,?,?)',
                   [(jid,*c) for c in claims])

def check(db,jid,project):
    for kind,key,raw in db.execute('SELECT kind,key,raw FROM write_claims WHERE job=?',(jid,)):
        if normalize(raw,project)[:2]!=(kind,key):raise ValueError('资源路径变化，请主控重新核实')
    hit=db.execute(CONFLICT,(jid,jid)).fetchone()
    if hit:raise ValueError(f'写入冲突：{hit[0]} {hit[1]} 正占用 {hit[2]}:{hit[3]}。请等该组停写。')
