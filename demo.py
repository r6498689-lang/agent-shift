"""Run a temporary synthetic shift without reading the desktop or sending messages."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from contextlib import closing
import json
from tempfile import TemporaryDirectory

import board
import night
import pc


def main():
    with TemporaryDirectory() as tmp:
        roles = {r:[r] for r in ('主控','执行','复核')}
        cfg = dict(name='Demo', root=tmp, roles=roles, silent=True, daily=0, tokens=0)
        t = pc.resolve({'demo':cfg}, Path(tmp))
        with closing(pc.connect(t)) as db:
            reg = pc.roster(t,db,[(r,r,tmp,'') for r in roles])

            def act(role,*args):
                return board.run(db,reg,role,list(args))

            act('主控','create','A1','Check sample','执行','P1','-','10m','Evidence','复核')
            end = datetime.now(timezone.utc) + timedelta(hours=1)
            night.command(t,db,['start',end.isoformat(),'0','Demo only','A1'])
            act('主控','handoff','执行','A1','请核对样本')
            for item in act('执行','inbox'):
                print('收到',item['id'],item['body'])
                act('执行','read',str(item['id']))
            act('执行','start','A1')
            act('执行','submit','A1','模拟数据核对完成','sample.txt')
            act('复核','review','A1','通过','模拟技术复核')
            with db:
                report = night.refresh(db,end.timestamp())
            print(json.dumps(report,ensure_ascii=False,indent=2))
            assert report['tasks'][0]['status']=='待负责人验收'


if __name__=='__main__':
    main()
