"""Local scheduling for individual videos, independent of any social platform."""
from contextlib import closing
from datetime import datetime
import hashlib
import json
import re
import sqlite3
import time

WINDOW = 300
SCHEMA = """
CREATE TABLE IF NOT EXISTS outbox (
    id TEXT PRIMARY KEY REFERENCES drafts(id), review TEXT UNIQUE NOT NULL,
    payload TEXT NOT NULL, due INTEGER NOT NULL, state TEXT NOT NULL,
    updated INTEGER NOT NULL, receipt TEXT
);
"""


class Hold(Exception):
    """A safe, actionable message with no provider response or local path."""


def encode(row):
    return json.dumps(dict(row), sort_keys=True, separators=(',',':'))


def digest(payload):
    return hashlib.sha256(payload.encode()).hexdigest()


def video(home, row):
    if not re.fullmatch('[a-f0-9]{64}',row['hash']):
        raise Hold('Invalid media reference.')
    path = home/(row['hash']+'.mp4')
    if not path.is_file() or path.is_symlink() or path.stat().st_size>300_000_000:
        raise Hold('Check the original video and refresh.')
    data = path.read_bytes()
    if not data or hashlib.sha256(data).hexdigest()!=row['hash']:
        raise Hold('Video changed. Review the original file.')
    return data


def describe(item, job):
    if not job:
        return dict(state='planned' if item['slot'] else 'draft', editable=True,
                    engineSlots=[item['slot']] if item['slot'] else [])
    state = job['state']
    if state=='queued' and time.time()>=job['due']+WINDOW:
        state='missed'
    notes = {
        'queued':'Scheduled locally. Delivery needs a separately authorized worker.',
        'missed':'The delivery window closed. Return to editing and choose a future time.',
        'sending':'Delivery started. Verify the provider receipt before taking further action.',
        'uncertain':'Delivery could not be confirmed. Check the provider. No automatic retry.',
        'posted':'Delivery confirmed by the provider.',
    }
    return dict(state=state, note=notes[state], reviewCode=job['review'],
                canRelease=state in ('queued','missed'))


def review(db, home, row, action, request, external, reviews):
    key, slot = row['id'], row['slot']
    previous = reviews.pop(key,None)
    if not slot or request['slot']!=slot:
        raise Hold('This time changed. Refresh the queue.')
    job = db.execute('SELECT * FROM outbox WHERE id=?',(key,)).fetchone()
    if action=='release':
        if not job or job['state']!='queued' or job['review']!=request['review']:
            raise Hold('The job is no longer available for editing.')
        db.execute('DELETE FROM outbox WHERE id=?',(key,))
        db.execute('UPDATE drafts SET revision=revision+1 WHERE id=?',(key,))
        return {'released':True}
    due = int(datetime.fromisoformat(slot).timestamp())
    if job or due<=time.time():
        raise Hold('Already scheduled or past due. Refresh and check the time.')
    for other in external:
        if other.get('hash')==row['hash'] or (
                other.get('account')==row['account'] and other.get('slot') and
                datetime.fromisoformat(other['slot'])==datetime.fromisoformat(slot)):
            raise Hold('A provider record already uses this video or time.')
    payload = encode(row)
    code = digest(payload)
    data = video(home,row)
    if action=='rehearse':
        reviews[key] = (slot,code)
        return dict(review=code,holds=[],account=row['account'],caption=row['caption'],
                    master=row['hash'],delivery=row['hash'],bytes=len(data))
    if action!='reserve' or previous!=(slot,code) or request['review']!=code:
        raise Hold('The plan changed. Run a fresh review before scheduling.')
    if due<=time.time():
        raise Hold('The release time passed while checking the file. Choose a future time.')
    db.execute("INSERT INTO outbox VALUES(?,?,?,?,'queued',?,NULL)",
               (key,code,payload,due,int(time.time())))
    return {'reserved':True}


def verify_job(db, job, code):
    """The stored job, approval and current draft must describe the same release."""
    if digest(job['payload'])!=code:
        raise Hold('Review code does not match the saved release.')
    row = json.loads(job['payload'])
    draft = db.execute('SELECT * FROM drafts WHERE id=?',(job['id'],)).fetchone()
    if (not draft or encode(draft)!=job['payload'] or
            datetime.fromisoformat(row['slot']).timestamp()!=job['due']):
        raise Hold('The draft or release time differs from the reviewed job.')
    return row


def preflight(library, code):
    """Validate offline without claiming, editing or connecting to a provider."""
    with closing(sqlite3.connect(library.db.as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        job = db.execute("SELECT * FROM outbox WHERE review=? AND state='queued'",(code,)).fetchone()
        if not job:
            raise Hold('No matching queued review.')
        row = verify_job(db,job,code)
        video(library.home,row)
        if time.time()>=job['due']+WINDOW:
            raise Hold('Delivery window closed. Return to editing and choose a future time.')
        return row,job['due']


def deliver(library, code, account, send, clock=time.time):
    """Deliver one authorized review. Call only from a trusted worker, never HTTP.

    Claim before calling the provider. Crashes leave the intent intact. A provider
    must verify the author, media and caption before returning a receipt ID.
    """
    with closing(sqlite3.connect(library.db)) as db:
        db.row_factory = sqlite3.Row
        with db:
            db.execute('BEGIN IMMEDIATE')
            job = db.execute('SELECT * FROM outbox WHERE review=?',(code,)).fetchone()
            if not job or job['state']!='queued':
                return 'idle'
            row = verify_job(db,job,code)
            if row['account']!=account:
                raise Hold('Check the account and reviewed release.')
            if clock()<job['due']:
                return 'early'
            data = video(library.home,row)
            now = int(clock())
            if now<job['due']:
                return 'early'
            if now>=job['due']+WINDOW:
                return 'missed'
            db.execute("UPDATE outbox SET state='sending',updated=? WHERE review=?",(now,code))
        try:
            receipt = send(row,data)
            if not isinstance(receipt,str) or not re.fullmatch('[a-zA-Z0-9_-]{1,128}',receipt):
                raise Hold('No verified receipt.')
            state = 'posted'
        except Exception:
            state,receipt = 'uncertain',None
        with db:
            db.execute("UPDATE outbox SET state=?,receipt=?,updated=? WHERE review=? AND state='sending'",
                       (state,receipt,int(clock()),code))
        return state
