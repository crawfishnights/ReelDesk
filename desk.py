"""An offline release planner. No provider credentials or send operation."""
import base64
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import threading
import uuid
import webbrowser
from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import av
import outbox
from PIL import ImageOps

HERE = Path(__file__).resolve().parent
MAX_SIZE = 300_000_000


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def clean(meta):
    if not isinstance(meta, dict):
        raise ValueError('Invalid draft.')
    fields = {}
    for k, limit in [('title', 100), ('caption', 2200), ('account', 30), ('slot', 48)]:
        v = meta.get(k, '')
        if not isinstance(v, str) or len(v.strip()) > limit:
            raise ValueError(f'Check the {k} field.')
        fields[k] = v.strip()
    if not fields['title']:
        raise ValueError('Give this Reel a title.')
    handle = fields['account'].lower()
    if handle and not re.fullmatch(r'[a-z0-9_.]{1,30}', handle):
        raise ValueError('Check the Instagram handle.')
    fields['account'] = handle
    if fields['slot']:
        if not handle or not fields['caption']:
            raise ValueError('A time needs a handle and caption.')
        slot = datetime.fromisoformat(fields['slot'])
        if not slot.tzinfo or slot <= datetime.now(timezone.utc):
            raise ValueError('Choose a future time.')
        canonical = slot.astimezone(timezone.utc).replace(second=0, microsecond=0)
        if canonical <= datetime.now(timezone.utc):
            raise ValueError('Choose a future minute.')
        fields['slot'] = canonical.isoformat()
    return fields


def duration(path):
    try:
        with av.open(str(path), format='mp4', options={'protocol_whitelist': 'file'}) as movie:
            frame = next(movie.decode(video=0))
            if not frame.width or not movie.duration:
                raise ValueError
            return round(movie.duration / av.time_base, 2)
    except Exception as exc:
        raise ValueError('Choose a playable MP4 with a video track.') from exc


def still(path):
    with av.open(str(path), format='mp4', options={'protocol_whitelist': 'file'}) as movie:
        for n, frame in enumerate(movie.decode(video=0)):
            if n >= 12:
                break
        image = ImageOps.contain(frame.to_image(), (540, 960))
        out = io.BytesIO()
        image.save(out, 'JPEG', quality=87)
        return out.getvalue()


EngineHold = outbox.Hold


class Library:
    def __init__(self, home, source=None, engine=None):
        self.home = Path(home)
        self.home.mkdir(parents=True, exist_ok=True)
        self.source = source or (lambda: [])
        self.engine = engine
        self.reviews = {}
        self.db = self.home/'plans.sqlite'
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS drafts (
              id TEXT PRIMARY KEY, title TEXT, caption TEXT, account TEXT,
              slot TEXT, hash TEXT, seconds REAL, revision INTEGER,
              UNIQUE(account,hash)
            );
            CREATE UNIQUE INDEX IF NOT EXISTS times ON drafts(account,slot) WHERE slot!='';
            """ + outbox.SCHEMA)
        self.lock = threading.RLock()
        self.assets = {}
        self.thumbs = {}

    def snapshot(self):
        with self.lock:
            rows = self.source()
            with closing(sqlite3.connect(self.db)) as db:
                db.row_factory = sqlite3.Row
                for entry in db.execute('SELECT * FROM drafts ORDER BY rowid DESC'):
                    item = dict(entry)
                    job = db.execute('SELECT * FROM outbox WHERE id=?',(item['id'],)).fetchone()
                    rows.append(dict(item, **outbox.describe(item,job), provider='Local',
                                     path=self.home/(item['hash']+'.mp4')))
            assets = {}
            for row in rows:
                path = Path(row.pop('path'))
                if path.is_file():
                    assets[row['id']] = path
                row['available'] = row['id'] in assets
            self.assets = assets
            return rows

    def run_engine(self, action, data):
        if action not in ('rehearse','reserve','release'):
            raise EngineHold('No publishing engine available.')
        fields = {'id','slot'} if action == 'rehearse' else {'id','slot','review'}
        if (not isinstance(data,dict) or set(data)!=fields or
                not all(isinstance(v,str) and 0<len(v)<=128 for v in data.values())):
            raise EngineHold('Invalid request. Refresh the queue.')
        key, slot = data['id'], data['slot']
        with self.lock, closing(sqlite3.connect(self.db)) as db, db:
            # Exclude concurrent local plan edits, including from another window.
            db.execute('BEGIN IMMEDIATE')
            db.row_factory = sqlite3.Row
            local = db.execute('SELECT * FROM drafts WHERE id=?',(key,)).fetchone()
            if local:
                return outbox.review(db,self.home,local,action,data,
                                     [] if action=='release' else self.source(),self.reviews)
            if not self.engine or action=='release':
                raise EngineHold('No local plan available.')
            row = next((r for r in self.source() if r['id']==key),None)
            if not row or slot not in row.get('engineSlots',[]):
                raise EngineHold('This release or time is unavailable. Refresh the queue.')
            if action=='reserve' and row.get('launchArmed'):
                raise EngineHold('A separate launch already controls this release.')
            for (planned,) in db.execute("SELECT slot FROM drafts WHERE account=? AND slot!=''",(row['account'],)):
                if datetime.fromisoformat(planned)==datetime.fromisoformat(slot):
                    raise EngineHold('A local plan already uses this time. Choose another.')
            approved = self.reviews.pop(key,None)
            if action=='reserve' and approved != (slot,data['review']):
                raise EngineHold('Run a fresh rehearsal before reserving.')
            report = self.engine(action,key,slot,data.get('review'))
            if action=='rehearse' and not row.get('launchArmed') and not report['holds']:
                self.reviews[key] = (slot,report['review'])
            return report

    def save(self, meta, stream, size):
        data = clean(meta)
        with self.lock, closing(sqlite3.connect(self.db)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            key = meta.get('id')
            external = self.source()
            for item in external:
                if (data['slot'] and item['account'] == data['account'] and item.get('slot')
                        and datetime.fromisoformat(item['slot']) == datetime.fromisoformat(data['slot'])):
                    raise ValueError('That time already belongs to a provider record.')
            values = tuple(data[k] for k in ('title','caption','account','slot'))
            if key:
                if size or not isinstance(key,str) or not isinstance(meta.get('revision'),int):
                    raise ValueError('Invalid edit.')
                if db.execute('SELECT 1 FROM outbox WHERE id=?',(key,)).fetchone():
                    raise ValueError('This release is locked. Refresh the queue before editing.')
                result = db.execute('''UPDATE drafts SET title=?,caption=?,account=?,slot=?,
                    revision=revision+1 WHERE id=? AND revision=?''', (*values,key,meta['revision']))
                if result.rowcount != 1:
                    raise ValueError('Draft changed or read-only. Refresh the queue.')
            else:
                if not 0 < size <= MAX_SIZE:
                    raise ValueError('Select a video up to 300 MB.')
                with TemporaryDirectory(dir=self.home) as tmp:
                    path = Path(tmp)/'import.mp4'
                    with path.open('xb') as out:
                        while size:
                            chunk = stream.read(min(1024*1024, size))
                            if not chunk:
                                raise ValueError('Incomplete file. Try again.')
                            out.write(chunk)
                            size -= len(chunk)
                    length = duration(path)
                    sha = digest(path)
                    if any(sha == item.get('hash') for item in external):
                        raise ValueError('Already in the release queue. Review the existing Reel instead.')
                    key = uuid.uuid4().hex
                    db.execute('INSERT INTO drafts VALUES (?,?,?,?,?,?,?,1)',(key,*values,sha,length))
                    dest = self.home/(sha+'.mp4')
                    if dest.exists():
                        if digest(dest) != sha:
                            raise ValueError('Stored file changed. Check the local library.')
                    else:
                        path.replace(dest)
            return key

    def thumbnail(self, key, path):
        with self.lock:
            signature = (path, path.stat().st_mtime_ns)
            if self.thumbs.get(key,(None,))[0] != signature:
                self.thumbs[key] = (signature, still(path))
            return self.thumbs[key][1]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(45)

    def allowed(self):
        return (self.headers.get('Host') == self.server.host and
                self.headers.get('Sec-Fetch-Site','none') in ('same-origin','none') and
                self.headers.get('Origin',self.server.origin) == self.server.origin and
                self.path.startswith(self.server.prefix))

    def headers_for(self, status, mime, length, extra=None):
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(length))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Cross-Origin-Resource-Policy','same-origin')
        self.send_header('Content-Security-Policy', "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        for k,v in (extra or {}).items():
            self.send_header(k,v)
        self.end_headers()

    def reply(self, data, mime='application/json', status=200):
        if not isinstance(data,bytes):
            data = json.dumps(data).encode()
        self.headers_for(status,mime,len(data))
        self.wfile.write(data)

    def video(self, path):
        size = path.stat().st_size
        lo,hi = 0,size-1
        headers = {'Accept-Ranges':'bytes'}
        requested = self.headers.get('Range')
        if requested:
            m = re.fullmatch(r'bytes=(\d{0,16})-(\d{0,16})', requested)
            if m and m[1]:
                lo = int(m[1])
                if m[2]:
                    hi = min(hi,int(m[2]))
            elif m and m[2]:
                lo = max(0,size-int(m[2]))
            else:
                lo = size
            if lo>hi:
                return self.headers_for(416,'video/mp4',0,{'Content-Range':f'bytes */{size}'})
            headers['Content-Range'] = f'bytes {lo}-{hi}/{size}'
        left = hi-lo+1
        with path.open('rb') as f:
            f.seek(lo)
            self.headers_for(206 if requested else 200,'video/mp4',left,headers)
            while left:
                buf = f.read(min(left,256*1024))
                if not buf:
                    break
                self.wfile.write(buf)
                left -= len(buf)

    def do_GET(self):
        if not self.allowed():
            return self.reply({},status=403)
        uri = urlsplit(self.path).path[len(self.server.prefix):]
        lib = self.server.library
        try:
            static = {'':'text/html; charset=utf-8','app.js':'text/javascript','style.css':'text/css','mark.svg':'image/svg+xml'}
            if uri in static:
                return self.reply((HERE/(uri or 'index.html')).read_bytes(),static[uri])
            if uri=='queue':
                return self.reply(lib.snapshot())
            kind,_,key = uri.partition('/')
            path = lib.assets.get(key)
            if path and kind=='video':
                return self.video(path)
            if path and kind=='still':
                return self.reply(lib.thumbnail(key,path),'image/jpeg')
            return self.reply({},status=404)
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
            return
        except Exception:
            self.reply({'error':'Could not read the local files. Check the originals and refresh.'},status=500)

    def do_POST(self):
        if not self.allowed() or self.headers.get('Origin')!=self.server.origin:
            return self.reply({},status=403)
        route = self.path[len(self.server.prefix):]
        if route in ('engine/rehearse','engine/reserve','engine/release'):
            try:
                size = int(self.headers.get('Content-Length','0'))
                if not 0<size<=1024 or self.headers.get('Content-Type')!='application/json':
                    return self.reply({},status=400)
                result = self.server.library.run_engine(route.split('/')[1],json.loads(self.rfile.read(size)))
                return self.reply(result)
            except EngineHold as exc:
                return self.reply({'error':str(exc)},status=409)
            except (json.JSONDecodeError,UnicodeDecodeError):
                return self.reply({},status=400)
            except Exception:
                return self.reply({'error':'Could not verify engine state. Refresh before continuing.'},status=500)
        if route!='save':
            return self.reply({},status=403)
        try:
            size = int(self.headers['Content-Length'])
            if not 0<=size<=MAX_SIZE:
                raise ValueError
            data = json.loads(base64.b64decode(self.headers['X-Draft'],validate=True))
            return self.reply({'id':self.server.library.save(data,self.rfile,size)})
        except sqlite3.IntegrityError:
            return self.reply({'error':'That account already has this video or time. Check the queue.'},status=409)
        except (ValueError,TypeError,OverflowError) as e:
            return self.reply({'error':str(e) if type(e)==ValueError and str(e) else 'Invalid draft or video size.'},status=400)
        except Exception:
            return self.reply({'error':'Could not save. Check available disk space and retry.'},status=500)


def server(library):
    httpd = ThreadingHTTPServer(('127.0.0.1',0),Handler)
    httpd.library = library
    httpd.host = '127.0.0.1:'+str(httpd.server_port)
    httpd.origin = 'http://'+httpd.host
    httpd.prefix = '/'+secrets.token_urlsafe(24)+'/'
    return httpd


def launch(source=None, home=None, engine=None):
    home = home or Path(os.getenv('LOCALAPPDATA',Path.home()))/'ReelDesk'
    with server(Library(home,source,engine)) as httpd:
        url = httpd.origin+httpd.prefix
        if '--headless' in sys.argv:
            print(url,flush=True)
        else:
            edge = Path(os.getenv('ProgramFiles(x86)','C:/Program Files (x86)'))/'Microsoft/Edge/Application/msedge.exe'
            if edge.exists():
                subprocess.Popen([str(edge),'--app='+url,'--window-size=1330,860'])
            else:
                webbrowser.open(url)
            print('ReelDesk is running locally. Close this console to stop it.',flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    launch()
