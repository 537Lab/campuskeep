"""Gmail OAuth/read-only API. No send/modify/delete operations. Secrets in Keychain."""
import json,sys,time,base64,secrets,hashlib,argparse,os,re,getpass
from pathlib import Path
from urllib.parse import urlencode,parse_qs,urlsplit
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from http.server import HTTPServer,BaseHTTPRequestHandler
from keychain_setup import read,save
from settings import data_root, load_config, GMAIL_CLIENT_SERVICE, GMAIL_TOKEN_SERVICE
SERVICE=GMAIL_TOKEN_SERVICE;SCOPE='https://www.googleapis.com/auth/gmail.readonly'
DATA=data_root();STATUS=DATA/'GMAIL_STATUS.json'
def status(s,**kw):
 DATA.mkdir(parents=True,exist_ok=True)
 t=STATUS.with_suffix('.tmp');t.write_text(json.dumps({'at':time.time(),'status':s,**kw}));os.replace(t,STATUS)
def post(form):
 try:
  with urlopen(Request('https://oauth2.googleapis.com/token',data=urlencode(form).encode(),method='POST'),timeout=30) as r:return json.load(r)
 except HTTPError as e:raise RuntimeError('oauth_http_'+str(e.code)) from None
client=lambda:json.loads(read(GMAIL_CLIENT_SERVICE))
def access():
 c=client();d=json.loads(read(SERVICE))
 if d.get('expires_at',0)<time.time()+60:
  fresh=post({'client_id':c['client_id'],'client_secret':c['client_secret'],'refresh_token':d['refresh_token'],'grant_type':'refresh_token'})
  d.update(fresh);d['expires_at']=time.time()+fresh.get('expires_in',3600);save(json.dumps(d),SERVICE)
 return d['access_token']
def get(path,params=None):
 if not re.fullmatch(r'(profile|messages|messages/[A-Za-z0-9]+(?:/attachments/[A-Za-z0-9_-]+)?)',path):raise ValueError('unsupported_read_path')
 url='https://gmail.googleapis.com/gmail/v1/users/me/'+path
 if params:url+='?'+urlencode(params,doseq=True)
 try:
  with urlopen(Request(url,headers={'Authorization':'Bearer '+access()}),timeout=30) as r:return json.load(r)
 except HTTPError as e:
  code=e.code
  # Inspect provider error reason only; never emit response bodies.
  try:d=json.load(e);reasons=[v.get('reason','') for v in d.get('error',{}).get('errors',[])]
  except Exception:reasons=[]
  raise RuntimeError('gmail_http_'+str(code)+'_'+','.join(reasons)) from None

def authorize():
 c=client();state=secrets.token_urlsafe(32);verifier=secrets.token_urlsafe(48);challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=');result={}
 class Handler(BaseHTTPRequestHandler):
  def log_message(self,*args):pass
  def do_GET(self):
   q=parse_qs(urlsplit(self.path).query)
   if urlsplit(self.path).path!='/callback' or q.get('state',[''])[0]!=state:
    self.send_response(400);self.end_headers();return
   result.update(q);self.send_response(200);self.send_header('Content-Type','text/plain; charset=utf-8');self.end_headers();self.wfile.write('授权响应已收到。可以关闭此页，程序将验证连接。'.encode())
 server=HTTPServer(('127.0.0.1',0),Handler);server.timeout=1
 redirect='http://127.0.0.1:'+str(server.server_port)+'/callback'
 url='https://accounts.google.com/o/oauth2/v2/auth?'+urlencode({'client_id':c['client_id'],'redirect_uri':redirect,'response_type':'code','scope':SCOPE,'access_type':'offline','prompt':'consent','state':state,'code_challenge':challenge,'code_challenge_method':'S256','include_granted_scopes':'false'})
 # Local ephemeral start page avoids exposing OAuth URL/state in chat or command output.
 DATA.mkdir(parents=True,exist_ok=True)
 start=DATA/'gmail_authorize.html';start.write_text('<meta charset="utf-8"><meta name="referrer" content="no-referrer"><a href="'+url.replace('&','&amp;')+'">连接 Gmail（只读）</a>');start.chmod(0o600)
 status('waiting_for_user_consent');print('LOCAL_AUTH_PAGE_READY',flush=True)
 end=time.time()+900
 while not result and time.time()<end:server.handle_request()
 server.server_close()
 if 'code' not in result:status('consent_not_completed');return
 d=post({'client_id':c['client_id'],'client_secret':c['client_secret'],'code':result['code'][0],'code_verifier':verifier,'redirect_uri':redirect,'grant_type':'authorization_code'})
 if SCOPE not in d.get('scope','').split() or not d.get('refresh_token'):raise RuntimeError('required_readonly_refresh_grant_missing')
 d['expires_at']=time.time()+d.get('expires_in',3600);save(json.dumps(d),SERVICE)
 status('oauth_saved_api_check_pending')
 get('profile');status('connected_readonly');print('CONNECTED_READONLY',flush=True)

def decode(s):return base64.urlsafe_b64decode(s+'='*(-len(s)%4)).decode('utf-8',errors='replace')
def message(mid):
 d=get('messages/'+mid,{'format':'full'});p=d.get('payload',{});headers={h['name'].lower():h['value'] for h in p.get('headers',[])}
 texts=[];attachments=[]
 def walk(part):
  b=part.get('body',{});mime=part.get('mimeType','')
  if part.get('filename'):attachments.append({'filename':part['filename'],'id':b.get('attachmentId'),'mime':mime,'size':b.get('size')})
  elif mime in ('text/plain','text/html') and b.get('data'):texts.append((mime,decode(b['data'])))
  for child in part.get('parts',[]):walk(child)
 walk(p);preferred=[v for k,v in texts if k=='text/plain'] or [v for k,v in texts]
 return {'id':d['id'],'thread_id':d.get('threadId'),'from':headers.get('from'),'subject':headers.get('subject'),'date':headers.get('date'),'internal_date':d.get('internalDate'),'body':'\n'.join(preferred),'attachments':attachments,'labels':d.get('labelIds',[])}
def configure_client():
 if not sys.stdin.isatty():raise ValueError('local_terminal_required')
 client_id=getpass.getpass('Google OAuth client ID (hidden): ').strip()
 client_secret=getpass.getpass('Google OAuth client secret (hidden): ').strip()
 if not client_id.endswith('.apps.googleusercontent.com') or not client_secret or any(c.isspace() for c in client_id+client_secret):
  raise ValueError('invalid_oauth_client_values')
 save(json.dumps({'client_id':client_id,'client_secret':client_secret}),GMAIL_CLIENT_SERVICE)
 client_id=client_secret=None
 print('GMAIL_CLIENT_SAVED_IN_KEYCHAIN')
if __name__=='__main__':
 os.umask(0o077);p=argparse.ArgumentParser();p.add_argument('action',choices=['configure-client','authorize','check','search','read']);p.add_argument('value',nargs='?');a=p.parse_args()
 try:
  if a.action=='configure-client':configure_client()
  elif a.action=='authorize':authorize()
  elif a.action=='check':get('profile');status('connected_readonly');print('CONNECTED_READONLY')
  elif a.action=='search':print(json.dumps(get('messages',{'q':a.value or load_config().get('mail',{}).get('query','newer_than:14d'),'maxResults':50}),ensure_ascii=False))
  else:
   if not a.value or not a.value.isalnum():raise ValueError('invalid_message_id')
   print(json.dumps(message(a.value),ensure_ascii=False))
 except Exception as e:
  code=str(e) if isinstance(e,RuntimeError) else type(e).__name__;status('failed',reason=code);print(code);sys.exit(1)
