from contextlib import closing
from datetime import datetime,timedelta,timezone
import io
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import desk
import instagram_worker as ig
import outbox
from test_desk import sample


class Schedule(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        self.lib=desk.Library(self.home)
        self.clip=sample()
        self.slot=(datetime.now(timezone.utc)+timedelta(days=1)).replace(second=0,microsecond=0)
        data=dict(title='Original film',account='fixture',caption='A standalone clip',slot=self.slot.isoformat())
        self.key=self.lib.save(data,io.BytesIO(self.clip),len(self.clip))
        self.req=dict(id=self.key,slot=data['slot'])
        self.report=self.lib.run_engine('rehearse',self.req)
        self.code=self.report['review']
        self.approve=dict(self.req,review=self.code)

    def reserve(self):
        self.assertTrue(self.lib.run_engine('reserve',self.approve)['reserved'])

    def deliver(self,fn,offset=0,account='fixture'):
        return outbox.deliver(self.lib,self.code,account,fn,lambda:self.slot.timestamp()+offset)

    def test_frozen_restart_and_due(self):
        self.reserve()
        self.lib=desk.Library(self.home)
        row,=self.lib.snapshot()
        self.assertEqual(row['state'],'queued')
        with self.assertRaises(ValueError):
            self.lib.save(row,None,0)
        self.assertEqual(self.deliver(self.fail,-1),'early')
        with self.assertRaises(outbox.Hold):
            self.deliver(self.fail,account='other')
        sent=[]
        def send(item,data):
            sent.append((item['caption'],data,self.deliver(self.fail)))
            return '123'
        self.assertEqual(self.deliver(send),'posted')
        self.assertEqual(sent,[('A standalone clip',self.clip,'idle')])
        self.assertEqual(self.deliver(send),'idle')
        self.assertEqual(self.lib.snapshot()[0]['state'],'posted')

    def test_lost_reply_is_never_replayed(self):
        self.reserve()
        def lost(*args):
            raise TimeoutError('private detail')
        self.assertEqual(self.deliver(lost),'uncertain')
        self.assertEqual(self.deliver(self.fail),'idle')
        self.assertNotIn('private detail',json.dumps(self.lib.snapshot()))
        with self.assertRaises(outbox.Hold):
            self.lib.run_engine('release',self.approve)

    def test_missed_slot_and_replanning(self):
        self.reserve()
        self.assertEqual(self.deliver(self.fail,300),'missed')
        self.lib.run_engine('release',self.approve)
        self.assertEqual(self.deliver(self.fail),'idle')
        self.assertTrue(self.lib.snapshot()[0]['editable'])
        self.assertNotEqual(self.lib.run_engine('rehearse',self.req)['review'],self.code)

    def test_recheck_external_conflicts(self):
        self.lib.source=lambda:[dict(account='fixture',slot=self.req['slot'])]
        with self.assertRaises(outbox.Hold):
            self.reserve()

    def test_change_after_review(self):
        row,=self.lib.snapshot()
        self.lib.save(dict(row,caption='Changed'),None,0)
        with self.assertRaises(outbox.Hold):
            self.reserve()

    def test_replaced_file(self):
        self.reserve()
        (self.home/(self.report['master']+'.mp4')).write_bytes(b'wrong file')
        with self.assertRaises(outbox.Hold):
            self.deliver(self.fail)

    def test_integrity(self):
        self.reserve()
        with closing(sqlite3.connect(self.lib.db)) as db,db:
            db.execute('UPDATE outbox SET due=0')
        with self.assertRaises(outbox.Hold):
            self.deliver(self.fail)
        with self.assertRaises(outbox.Hold):
            outbox.preflight(self.lib,self.code)

    def test_offline_check_matches_delivery_deadline(self):
        self.reserve()
        deadline=self.slot.timestamp()+outbox.WINDOW
        with patch('outbox.time.time',return_value=deadline-1):
            row,stamp=outbox.preflight(self.lib,self.code)
            self.assertEqual((row['id'],stamp),(self.key,self.slot.timestamp()))
        with patch('outbox.time.time',return_value=deadline):
            with self.assertRaisesRegex(outbox.Hold,'window closed'):
                outbox.preflight(self.lib,self.code)
            self.assertEqual(self.lib.snapshot()[0]['state'],'missed')
            self.assertEqual(self.deliver(self.fail,outbox.WINDOW),'missed')

    def test_draft_drift_is_held_by_both_paths(self):
        self.reserve()
        with closing(sqlite3.connect(self.lib.db)) as db,db:
            db.execute("UPDATE drafts SET caption='Edited after approval'")
        with self.assertRaisesRegex(outbox.Hold,'differs'):
            outbox.preflight(self.lib,self.code)
        with self.assertRaisesRegex(outbox.Hold,'differs'):
            self.deliver(self.fail)
        self.assertEqual(self.lib.snapshot()[0]['state'],'queued')

    def test_clock_steps_back_during_read(self):
        self.reserve()
        times=iter([self.slot.timestamp(),self.slot.timestamp()-1])
        self.assertEqual(outbox.deliver(self.lib,self.code,'fixture',self.fail,lambda:next(times)),'early')
        self.assertEqual(self.lib.snapshot()[0]['state'],'queued')

    def test_reservation_does_not_finish_after_slot(self):
        times=[self.slot.timestamp()-1,self.slot.timestamp()]
        with patch('outbox.time.time',side_effect=times),self.assertRaisesRegex(outbox.Hold,'time passed'):
            self.reserve()
        self.assertTrue(self.lib.snapshot()[0]['editable'])

    def test_mock_instagram_with_processing(self):
        self.reserve()
        calls=[]
        def graph(method,path,**values):
            calls.append(path)
            if path=='me':
                return dict(id='20',instagram_business_account=dict(id='21',username='fixture'))
            if path=='21/media':
                return dict(id='22',uri='https://rupload.facebook.com/ig-api-upload/'+ig.VERSION+'/22')
            if method=='UPLOAD':
                return dict(success=values['binary']==self.clip)
            if path=='22':
                return dict(id='22',status_code='IN_PROGRESS' if calls.count('22')==2 else 'FINISHED')
            if path=='21/media_publish':
                return dict(id='23')
            if path=='23':
                return dict(id='23',owner=dict(id='21'),username='fixture',caption='A standalone clip',
                            media_product_type='REELS',permalink='https://www.instagram.com/reel/demo/',
                            timestamp=self.slot.isoformat())
            self.fail('unexpected request')
        api=ig.Instagram(graph,'20','21','fixture',False,lambda:self.slot.timestamp(),lambda n:None)
        self.assertEqual(self.deliver(api),'posted')
        self.assertEqual(calls.count('21/media_publish'),1)
        self.assertEqual(calls.count('me'),2)

    def test_identity_blocks_upload(self):
        self.reserve()
        calls=[]
        def graph(method,path,**values):
            calls.append(path)
            return dict(id='20',instagram_business_account=dict(id='24',username='other'))
        api=ig.Instagram(graph,'20','21','fixture',False,lambda:self.slot.timestamp())
        self.assertEqual(self.deliver(api),'uncertain')
        self.assertEqual(calls,['me'])
