"""Offline integration tests. No desktop, network or real identities required."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import time
import unittest
from unittest.mock import patch
from contextlib import contextmanager
from types import SimpleNamespace
import worker

import board
import night
import pc


class Project(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        roles = {k: [k] for k in ['主控', '甲', '乙']}
        settings = dict(root=str(root), name='Demo', roles=roles, daily=4,
                        tokens=800000, silent=False)
        self.t = pc.resolve({'sample': settings}, root)
        self.db = pc.connect(self.t)
        self.addCleanup(self.db.close)
        records = [(r, r, str(root), '') for r in roles]
        self.reg = pc.roster(self.t, self.db, records)
        for jid, role in [('T1','甲'), ('T2','乙')]:
            self.call('主控','create',jid,'Review',role,'P1','-','15m','Evidence','主控')
        self.end = datetime.now(timezone.utc) + timedelta(hours=2)
        self.start = ['start', self.end.isoformat(), '1', 'Demo approval', 'T1']

    def call(self, role, *args):
        return board.run(self.db, self.reg, role, list(args))

    def shift(self, args):
        return night.command(self.t, self.db, args)

    def message(self, jid='T1', target='甲'):
        self.call('主控','handoff',target,jid,'Demo')
        return self.db.execute('SELECT w.*,m.target FROM wake_queue w JOIN mail m ON m.id=w.mid ORDER BY mid DESC LIMIT 1').fetchone()

    def test_window_and_budget(self):
        old = self.message()
        self.assertFalse(night.allowed(self.t,self.db,old,time.time()))
        self.shift(self.start)
        self.assertFalse(night.allowed(self.t,self.db,old,time.time()))
        self.assertFalse(night.allowed(self.t,self.db,self.message('T2','乙'),time.time()))
        self.assertFalse(night.allowed(self.t,self.db,self.message('T1','乙'),time.time()))
        row = self.message()
        self.assertTrue(night.allowed(self.t,self.db,row,time.time()))
        with self.db:
            self.db.execute('INSERT INTO attempts VALUES(?,?,?,?)',(row['mid'],time.time(),200000,'甲'))
        self.assertFalse(night.allowed(self.t,self.db,row,time.time()))
        self.assertTrue(night.allowed(self.t,self.db,row,time.time(),True))
        self.assertFalse(night.allowed(self.t,self.db,row,self.end.timestamp(),True))
        with self.db:
            report = night.refresh(self.db,self.end.timestamp())
        self.assertEqual(report['attempts'],1)
        self.assertEqual(report['reason'],'截止')
        self.assertFalse(self.shift(['status'])['active'])
        self.assertTrue(self.call('甲','inbox'))

    def test_invalid_or_overlapping(self):
        for args in [self.start[:-1]+['unknown'],['start','2099-01-01','1','ok','T1'],
                     ['start',self.end.isoformat(),'5','ok','T1']]:
            with self.assertRaises(ValueError):
                self.shift(args)
        self.shift(self.start)
        with self.assertRaises(ValueError):
            self.shift(self.start)
        self.shift(['stop'])
        self.assertFalse(night.allowed(self.t,self.db,self.message(),time.time()))

    def test_completion_requires_owner(self):
        self.shift(self.start)
        self.call('甲','start','T1')
        self.call('甲','submit','T1','ready','evidence.txt')
        self.call('主控','review','T1','通过','tested')
        self.assertTrue(self.shift(['status'])['active'])
        self.call('主控','decide','T1','完成','confirmed')
        self.assertFalse(self.shift(['status'])['active'])

    def test_dispatch_in_window_only(self):
        self.t.exe = "mock"
        self.shift(self.start)
        row = self.message()
        records = [(r,r,str(self.t.project),'') for r in self.t.roles]
        sent = []

        @contextmanager
        def fake(recipient,exe,sid,gate):
            gate()
            def send(exe,target,body):
                gate()
                sent.append(target)
            yield SimpleNamespace(send=send)

        with self.db:
            self.db.execute('UPDATE wake_queue SET changed=0')
        with patch.object(worker,'desktop',return_value=records), patch.object(
            worker,'verified_cli',return_value='mock'), patch.object(
            worker.transport,'history',return_value=SimpleNamespace(stat=lambda:SimpleNamespace(st_mtime=0))), patch.object(
            worker,'completed_at',return_value=0), patch.object(worker.quiet,'prepare',fake):
            worker.tick(self.t,self.db,self.reg)
            worker.tick(self.t,self.db,self.reg)
        self.assertEqual(sent,['甲'])
        self.assertEqual(pc.budget(self.db),(1,200000))
        self.call('甲','read',str(row['mid']))
        worker.reconcile(self.db)
        state = self.db.execute('SELECT state FROM wake_queue WHERE mid=?',(row['mid'],)).fetchone()[0]
        self.assertEqual(state,'done')

    def test_conflict(self):
        self.call('主控','grant','T1','A','ok','dir:art')
        self.call('主控','grant','T2','B','ok','file:art/item.txt')
        self.call('甲','start','T1','A','ok')
        with self.assertRaises((ValueError,sqlite3.IntegrityError)):
            self.call('乙','start','T2','B','ok')
        self.assertEqual(len(self.call('主控','locks')),1)

    def test_parallel(self):
        for jid, role in [('T1','甲'), ('T2','乙')]:
            self.call('主控','grant',jid,role,'ok','dir:'+jid)
            self.call(role,'start',jid,role,'ok')
        self.assertEqual(len(self.call('主控','locks')),2)


if __name__ == '__main__':
    unittest.main()
