import base64
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
import io
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

import av
from PIL import Image
import desk


def sample():
    stream = io.BytesIO()
    with av.open(stream,mode='w',format='mp4') as output:
        video = output.add_stream('mpeg4', rate=24)
        video.cctx.width, video.cctx.height, video.cctx.pix_fmt = 96,160,'yuv420p'
        for i in range(24):
            frame = av.VideoFrame.from_image(Image.new('RGB',(96,160),(60,100,10*i)))
            for packet in video.encode(frame):
                output.mux(packet)
        for packet in video.encode():
            output.mux(packet)
    return stream.getvalue()


class Desk(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clip = sample()

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.lib = desk.Library(self.path)
        self.meta = dict(title='A test Reel',caption='Café • test',account='example',
                         slot=(datetime.now(timezone.utc)+timedelta(days=2)).replace(second=0,microsecond=0).isoformat())

    def add(self):
        return self.lib.save(self.meta,io.BytesIO(self.clip),len(self.clip))

    def test_round_trip_and_safe_metadata(self):
        key = self.add()
        row, = desk.Library(self.path).snapshot()
        self.assertEqual((row['id'],row['caption'],row['seconds'],row['state']),(key,'Café • test',1,'planned'))
        self.assertNotIn('path',row)
        self.assertTrue(row['available'])

    def test_edit_and_stale_save(self):
        self.add()
        row, = self.lib.snapshot()
        self.lib.save(dict(row,slot=''),None,0)
        self.assertEqual(self.lib.snapshot()[0]['state'],'draft')
        with self.assertRaisesRegex(ValueError,'Refresh'):
            self.lib.save(row,None,0)

    def test_local_duplicate_video_and_time(self):
        self.add()
        with self.assertRaises(sqlite3.IntegrityError):
            self.lib.save(dict(self.meta,slot=''),io.BytesIO(self.clip),len(self.clip))
        with self.assertRaises(sqlite3.IntegrityError):
            self.lib.save(self.meta,io.BytesIO(self.clip+b'padding'),len(self.clip)+7)
        self.assertEqual(len(self.lib.snapshot()),1)

    def test_provider_conflicts(self):
        self.lib.source = lambda:[dict(self.meta, hash=hashlib.sha256(self.clip).hexdigest())]
        with self.assertRaisesRegex(ValueError,'provider'):
            self.add()
        self.meta = dict(self.meta,slot='')
        with self.assertRaisesRegex(ValueError,'Already'):
            self.add()
        with self.assertRaisesRegex(ValueError,'read-only'):
            self.lib.save(dict(self.meta,id='external',revision=1),None,0)

    def test_required_fields(self):
        for bad in [dict(account=''),dict(caption=''),dict(title='  '),dict(account='../secret'),
                    dict(slot='2000-01-01T00:00:00Z'),dict(slot='2099-01-01T00:00:00'),dict(caption='a'*2201)]:
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                desk.clean(dict(self.meta,**bad))

    def test_bad_media(self):
        for size in (0,7,4000,desk.MAX_SIZE+1):
            with self.subTest(size=size),self.assertRaises(ValueError):
                self.lib.save(self.meta,io.BytesIO(b'invalid'),size)
        self.assertEqual(self.lib.snapshot(),[])

    def test_engine_requires_clear_single_use_review(self):
        req = dict(id='demo',slot=self.meta['slot'])
        calls=[]
        def run(action,key,slot,approved):
            calls.append(action)
            return dict(review='abc',holds=holds)
        self.lib.source=lambda:[dict(id='demo',account='example',engineSlots=[req['slot']])]
        self.lib.engine=run
        holds=['provider pending']
        reserve=dict(req,review='abc')
        self.lib.run_engine('rehearse',req)
        with self.assertRaises(desk.EngineHold):
            self.lib.run_engine('reserve',reserve)
        holds.clear()
        self.lib.run_engine('rehearse',req)
        with self.assertRaises(desk.EngineHold):
            self.lib.run_engine('reserve',dict(reserve,review='different'))
        self.lib.run_engine('rehearse',req)
        self.lib.run_engine('reserve',reserve)
        with self.assertRaises(desk.EngineHold):
            self.lib.run_engine('reserve',reserve)
        self.assertEqual(calls.count('reserve'),1)
        self.lib.run_engine('rehearse',req)
        self.lib.source=lambda:[dict(id='demo',account='example',engineSlots=[req['slot']],launchArmed=True)]
        with self.assertRaises(desk.EngineHold):
            self.lib.run_engine('reserve',reserve)
        self.assertEqual(calls.count('reserve'),1)

    def test_engine_rejects_local_conflicts_and_untrusted_fields(self):
        self.add()
        self.lib.source=lambda:[dict(id='demo',account='example',engineSlots=[self.meta['slot']])]
        self.lib.engine=lambda *args:self.fail('unexpected engine call')
        req=dict(id='demo',slot=self.meta['slot'])
        for data in (req,dict(req,id='other'),dict(req,slot='other'),dict(req,live=True),None):
            with self.assertRaises(desk.EngineHold):
                self.lib.run_engine('rehearse',data)

    def test_http_and_ranges(self):
        with desk.server(self.lib) as srv:
            thread = Thread(target=srv.serve_forever,daemon=True)
            thread.start()
            def call(uri, method='GET',body=None,**headers):
                with closing(http.client.HTTPConnection(srv.host,timeout=4)) as conn:
                    conn.request(method,srv.prefix+uri,body,headers)
                    r=conn.getresponse()
                    return r.status,r.read()
            try:
                self.assertEqual(call('queue',Host='untrusted.invalid')[0],403)
                self.assertEqual(call('queue',Origin='https://untrusted.invalid')[0],403)
                self.assertEqual(call('save','POST',self.clip)[0],403)
                self.assertEqual(call('save','POST',self.clip,Origin=srv.origin)[0],400)
                hdr={'Origin':srv.origin,'Content-Type':'application/json'}
                self.assertEqual(call('engine/live','POST',b'{}',**hdr)[0],403)
                self.assertEqual(call('engine/rehearse','POST',b'{}')[0],403)
                self.assertEqual(call('engine/reserve','POST',b'{}',**hdr)[0],409)
                self.assertEqual(call('engine/reserve','POST',b'invalid',**hdr)[0],400)
                self.assertEqual(call('engine/reserve','POST',b' '*1100,**hdr)[0],400)
                self.assertEqual(call('../desk.py')[0],404)
                self.assertEqual(call('video/../../secret')[0],404)
                headers={'Origin':srv.origin,'X-Draft':base64.b64encode(json.dumps(self.meta).encode()).decode()}
                status,body=call('save','POST',self.clip,**headers)
                self.assertEqual(status,200)
                key=json.loads(body)['id']
                self.assertEqual(json.loads(call('queue')[1])[0]['id'],key)
                self.assertEqual(call('video/'+key, Range='bytes=0-99'),(206,self.clip[:100]))
                self.assertEqual(call('video/'+key, Range='bytes=-15'),(206,self.clip[-15:]))
                self.assertEqual(call('video/'+key, Range='bytes=9999999-')[0],416)
                self.assertTrue(call('still/'+key)[1].startswith(b'\xff\xd8'))
            finally:
                srv.shutdown()
                thread.join()


if __name__=='__main__':
    unittest.main()
