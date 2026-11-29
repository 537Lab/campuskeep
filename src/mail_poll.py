"""Bounded read-only school mail cache; no cloud mirroring or model calls."""
import sys,json,time,concurrent.futures,os
from platform_compat import lock_file
from pathlib import Path
from settings import data_root, load_config
from gmail_readonly import get,message,access
ROOT=data_root();CACHE=ROOT/'school_mail';CACHE.mkdir(parents=True,exist_ok=True)
def write(name,d):
 p=CACHE/name;t=p.with_suffix('.tmp');t.write_text(json.dumps(d,ensure_ascii=False),encoding='utf-8');os.replace(t,p)
def main():
 os.umask(0o077)
 mail=load_config().get('mail',{})
 if not mail.get('enabled'):return
 query=mail.get('query','newer_than:14d')
 with open(CACHE/'poll.lock','w') as lock:
  try:lock_file(lock,exclusive=True,nonblocking=True)
  except (BlockingIOError,OSError):return
  errors=[];ids=[];page=None
  try:
   write('progress.json',{'at':time.time(),'stage':'credential'})
   access()
   for _ in range(4):
    q={'q':query,'maxResults':50}
    if page:q['pageToken']=page
    write('progress.json',{'at':time.time(),'stage':'list_messages','page':_+1})
    r=get('messages',q);ids.extend(x['id'] for x in r.get('messages',[]));page=r.get('nextPageToken')
    if not page:break
   def fetch(mid):
    p=CACHE/(mid+'.json')
    if p.exists():return json.loads(p.read_text(encoding='utf-8'))
    try:
     d=message(mid);write(mid+'.json',d);return d
    except Exception as e:errors.append(type(e).__name__);return None
   write('progress.json',{'at':time.time(),'stage':'fetch_messages','matched':len(ids)})
   with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:messages=[m for m in pool.map(fetch,ids) if m]
   messages.sort(key=lambda m:int(m.get('internal_date') or 0),reverse=True)
   write('index.json',{'at':time.time(),'query':query,'status':'partial_failure' if errors or page else 'ok','limited':bool(page),'count':len(messages),'errors':len(errors),'messages':[{k:m.get(k) for k in ['id','thread_id','subject','from','date','internal_date']} for m in messages]})
  except Exception as e:
   # Keep successful index/cache but record live failure separately.
   write('health.json',{'at':time.time(),'status':'failed','reason':str(e) if isinstance(e,RuntimeError) else type(e).__name__});return
  write('health.json',{'at':time.time(),'status':'partial_failure' if errors or page else 'ok','errors':len(errors),'limited':bool(page)})
if __name__=='__main__':main()
