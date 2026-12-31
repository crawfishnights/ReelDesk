"""One supervised job per invocation. Never imported by the desktop server."""
import argparse
from contextlib import closing
from datetime import datetime
import getpass
import http.client
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from urllib.parse import urlencode

import desk
import outbox

VERSION = 'v27.0'


def require(ok):
    if not ok:
        raise outbox.Hold('Provider check failed. Inspect the queue and Instagram before proceeding.')


def numeric(value):
    require(isinstance(value,str) and re.fullmatch('[1-9][0-9]*',value))
    return value


class Graph:
    def __init__(self,token):
        self.token=token

    def __call__(self,method,path,**fields):
        headers={'Authorization':'Bearer '+self.token}
        host='graph.facebook.com'
        url='/'+VERSION+'/'+path
        body=None
        if method=='UPLOAD':
            host='rupload.facebook.com'
            url='/ig-api-upload/'+VERSION+'/'+numeric(path)
            body=fields['binary']
            headers={'Authorization':'OAuth '+self.token,'offset':'0','file_size':str(len(body)),
                     'Content-Type':'application/octet-stream'}
            method='POST'
        elif method=='GET':
            url+='?'+urlencode(fields)
        else:
            body=urlencode(fields).encode()
            headers['Content-Type']='application/x-www-form-urlencoded'
        conn=http.client.HTTPSConnection(host,timeout=40)
        try:
            conn.request(method,url,body=body,headers=headers)
            response=conn.getresponse()
            require(response.status==200)
            data=json.loads(response.read())
            require(isinstance(data,dict) and 'error' not in data)
            return data
        finally:
            conn.close()


class Instagram:
    def __init__(self,request,page,ig,handle,ai,clock=time.time,sleep=time.sleep):
        self.request,self.page,self.ig=request,numeric(page),numeric(ig)
        self.handle,self.ai,self.clock,self.sleep=handle,ai,clock,sleep

    def identify(self):
        page=self.request('GET','me',fields='id,instagram_business_account{id,username}')
        account=page['instagram_business_account']
        require(page['id']==self.page and account['id']==self.ig and
                account['username'].lower()==self.handle)

    def __call__(self,row,data):
        require(row['account']==self.handle)
        due=datetime.fromisoformat(row['slot']).timestamp()
        def in_window():
            require(due<=self.clock()<due+outbox.WINDOW)
        self.identify()
        in_window()
        options={'is_ai_generated':'true'} if self.ai else {}
        result=self.request('POST',self.ig+'/media',media_type='REELS',upload_type='resumable',
                            caption=row['caption'],**options)
        cid=numeric(result['id'])
        require(result['uri']=='https://rupload.facebook.com/ig-api-upload/'+VERSION+'/'+cid)
        in_window()
        require(self.request('UPLOAD',cid,binary=data)['success'] is True)
        while True:
            in_window()
            status=self.request('GET',cid,fields='id,status_code')
            require(status['id']==cid)
            if status['status_code']=='FINISHED':
                break
            require(status['status_code']=='IN_PROGRESS')
            self.sleep(60)
        self.identify()
        in_window()
        media=numeric(self.request('POST',self.ig+'/media_publish',creation_id=cid)['id'])
        proof=self.request('GET',media,fields='id,owner,username,caption,media_product_type,permalink,timestamp')
        require(proof['id']==media and proof['owner']['id']==self.ig and
                proof['username'].lower()==self.handle and proof['caption']==row['caption'] and
                proof['media_product_type']=='REELS' and
                re.fullmatch(r'https://(?:www\.)?instagram\.com/(?:p|reel)/[\w-]+/?',proof['permalink']) and
                due-5<=datetime.fromisoformat(proof['timestamp']).timestamp()<=self.clock()+60)
        return media


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--review',required=True)
    parser.add_argument('--live',action='store_true')
    parser.add_argument('--page')
    parser.add_argument('--ig')
    parser.add_argument('--ai',choices=['yes','no'])
    args=parser.parse_args()
    lib=desk.Library(Path(os.getenv('LOCALAPPDATA',Path.home()))/'ReelDesk')
    with closing(sqlite3.connect(lib.db)) as db:
        job=db.execute("SELECT payload,due FROM outbox WHERE review=? AND state='queued'",
                       (args.review,)).fetchone()
    if not job:
        raise outbox.Hold('No matching queued review.')
    payload,due=job
    row=json.loads(payload)
    require(outbox.digest(payload)==args.review)
    outbox.video(lib.home,row)
    print('Account @'+row['account'],datetime.fromtimestamp(due).astimezone(),flush=True)
    if not args.live:
        print('Local check passed. No connection or delivery.')
        return 0
    if not (sys.stdin.isatty() and args.page and args.ig and args.ai):
        parser.error('Live mode requires a terminal, --page, --ig and --ai yes/no.')
    require(time.time()<due+outbox.WINDOW)
    if input('Type @'+row['account']+' to authorize this single live release: ').strip()!='@'+row['account']:
        return 1
    api=Instagram(Graph(getpass.getpass('Page access token (hidden): ')),
                  args.page,args.ig,row['account'],args.ai=='yes')
    api.identify()
    print('Waiting for this job only. Keep this terminal open.',flush=True)
    while True:
        state=outbox.deliver(lib,args.review,row['account'],api)
        if state!='early':
            print(state)
            return int(state!='posted')
        time.sleep(min(20,max(0.1,due-time.time())))


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except outbox.Hold as exc:
        print(str(exc))
        raise SystemExit(1)
    except Exception:
        print('Stopped. Check the local job and provider status before continuing.')
        raise SystemExit(1)
