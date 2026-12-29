"""Start a missing project listener only from a registered desktop session."""
import sys,os,json,subprocess,time
from pathlib import Path
from contextlib import closing
import pc,board
def entry():
    base=pc.BASE
    t=pc.resolve(json.loads((base/'projects.json').read_text('utf-8-sig')),Path.cwd())
    with closing(pc.connect(t)) as db:
        reg=pc.roster(t,db,pc.desktop())
        if (not reg['silent'] and os.getenv('CODEX_THREAD_ID') in reg['agents'] and
            not (t.home/'STOP').exists() and board.service_health(db) not in ('正常','监听器已暂停','监听器已停止')):
            exe=Path(sys.executable).with_name('pythonw.exe')
            if not exe.exists():exe=Path(sys.executable)
            subprocess.Popen([str(exe),'-B','-X','utf8',str(base/'pc.py'),'--watch'],cwd=t.project,
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW)
            for _ in range(10):
                time.sleep(.15)
                if board.service_health(db)=='正常':break
    pc.main(sys.argv[1:])
if __name__=='__main__':
    try:entry()
    except Exception as err:sys.exit(str(err))
