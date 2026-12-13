"""Fixed-path, nonsecret integration settings. Saving never calls a provider."""
import contextlib
import copy
import hashlib
import json
import math
import os
import re
import stat
import sys
import threading
import uuid
from pathlib import Path
from platform_compat import lock_file, unlock_file, verify_safe_tree_windows
from settings import config_path, KEYCHAIN_PREFIX, TOKEN_SERVICE

MAX_BYTES = 131072
AI_ID = 'openai_gui'
AI_SERVICE = KEYCHAIN_PREFIX + 'openai-api'
AI_BASE = 'https://api.openai.com/v1'
LOCK = threading.RLock()
AI_DEFAULTS = {'enabled': False, 'consented': False, 'adapter': 'responses', 'model': '',
               'max_items_per_day': 40, 'max_calls_per_day': 20,
               'max_total_tokens_per_day': 80000, 'max_output_tokens_per_call': 9000}


def unsafe_secret(value):
    if isinstance(value, dict):
        return any(str(k).lower() in {'api_key','apikey','token','access_token','refresh_token','password','secret','authorization','credential'}
                   or unsafe_secret(v) for k,v in value.items())
    return isinstance(value,list) and any(unsafe_secret(v) for v in value)


@contextlib.contextmanager
def directory(path):
    # Freeze the server-selected path; never accept filenames from HTTP payloads.
    path = Path(path).absolute()
    if sys.platform=='win32':
        path=verify_safe_tree_windows(path)
        yield path.parent, path.name
        return
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parent.parts[1:]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd); fd = child
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ValueError('integration_unavailable')
        yield fd, path.name
    finally: os.close(fd)


def checked(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid() or info.st_size > MAX_BYTES or info.st_mode & 0o077:
        raise ValueError('integration_unavailable')


def read_at(fd, name, missing=False):
    if sys.platform=='win32':
        path=verify_safe_tree_windows(fd/name)
        try:raw=path.read_bytes()
        except FileNotFoundError:
            if missing:return {}, 'missing'
            raise ValueError('integration_unavailable') from None
        if len(raw)>MAX_BYTES:raise ValueError('integration_unavailable')
        value=json.loads(raw)
        if not isinstance(value,dict) or unsafe_secret(value):raise ValueError('integration_legacy_secret_requires_manual_migration')
        return value, hashlib.sha256(raw).hexdigest()
    try: handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        if missing: return {}, 'missing'
        raise ValueError('integration_unavailable') from None
    try:
        checked(os.fstat(handle)); raw = os.read(handle, MAX_BYTES + 1)
        if len(raw) > MAX_BYTES: raise ValueError('integration_unavailable')
        value = json.loads(raw)
        if not isinstance(value,dict) or unsafe_secret(value): raise ValueError('integration_legacy_secret_requires_manual_migration')
        return value, hashlib.sha256(raw).hexdigest()
    finally: os.close(handle)


@contextlib.contextmanager
def lease(fd, name):
    if sys.platform=='win32':
        path=verify_safe_tree_windows(fd/(name+'.settings.lock'))
        with path.open('a+b') as stream:
            if not stream.tell():stream.write(b'\x00');stream.flush()
            try:lock_file(stream, exclusive=True, nonblocking=True)
            except BlockingIOError:raise ValueError('integration_busy') from None
            try:yield
            finally:unlock_file(stream)
        return
    lock=os.open(name+'.settings.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600,dir_fd=fd)
    try:
        checked(os.fstat(lock))
        try:lock_file(lock, exclusive=True, nonblocking=True)
        except BlockingIOError:raise ValueError('integration_busy') from None
        yield
    finally:os.close(lock)


def ai_values(config):
    providers = config.get('providers',[])
    if not isinstance(providers,list) or any(not isinstance(p,dict) for p in providers): raise ValueError('integration_unavailable')
    managed = [p for p in providers if p.get('id') == AI_ID]
    if len(managed)>1: raise ValueError('integration_unavailable')
    p=managed[0] if managed else {}
    if p and (p.get('base_url')!=AI_BASE or p.get('keychain_service')!=AI_SERVICE or p.get('adapter') not in ('responses','chat')):
        raise ValueError('integration_managed_provider_conflict')
    values={key:p.get(key,default) for key,default in AI_DEFAULTS.items()}
    values['enabled']=bool(config.get('enabled')) and bool(p.get('enabled'))
    other_enabled=any(x.get('id')!=AI_ID and x.get('enabled') and x.get('consented') for x in providers)
    return values, other_enabled


class Settings:
    def __init__(self, path=None, translation=None):
        self.config = Path(path if path is not None else config_path()).absolute()
        self.translation = Path(translation if translation is not None else self.config.parent/'translation_config.json').absolute()

    def snapshot(self):
        result = {'connection_status':'UNVERIFIED', 'credential_status':'NOT_CHECKED', 'saving_calls_network':False}
        for kind,path,missing in [('canvas',self.config,False),('openai',self.translation,True)]:
            try:
                if sys.platform=='win32':
                    safe_p=verify_safe_tree_windows(path)
                    if not safe_p.is_file():
                        if missing: record,revision={}, 'missing'
                        else: raise ValueError('integration_unavailable')
                    else:
                        raw=safe_p.read_bytes()
                        if len(raw)>MAX_BYTES: raise ValueError('integration_unavailable')
                        record=json.loads(raw)
                        if not isinstance(record,dict) or unsafe_secret(record): raise ValueError('integration_legacy_secret_requires_manual_migration')
                        revision=hashlib.sha256(raw).hexdigest()
                else:
                    with directory(path) as (fd,name): record,revision=read_at(fd,name,missing)
                if kind=='canvas':
                    origin=record.get('canvas_url')
                    from urllib.parse import urlsplit
                    parsed=urlsplit(origin) if isinstance(origin,str) else None
                    if not parsed or parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.path not in ('','/') or parsed.query or parsed.fragment:
                        raise ValueError('integration_unavailable')
                    values={'canvas_url':origin.rstrip('/'),'canvas_budget_seconds':record.get('canvas_budget_seconds',5400)}
                    result[kind]={'writable':True,'revision':revision,'values':values,'origin_read_only':True}
                else:
                    values,other=ai_values(record)
                    result[kind]={'writable':True,'revision':revision,'values':values,'other_active_providers':other,'configured':revision!='missing'}
            except (OSError,ValueError,UnicodeError,TypeError):
                result[kind]={'writable':False,'revision':None,'values':None,'status':'UNAVAILABLE_MANUAL_REVIEW'}
        return result

    def save(self,payload):
        if not isinstance(payload,dict) or set(payload)!={'kind','revision','values'} or payload['kind'] not in ('canvas','openai') or not isinstance(payload['revision'],str):
            raise ValueError('integration_invalid')
        kind=payload['kind']; values=payload['values']
        if not isinstance(values,dict):raise ValueError('integration_invalid')
        if kind=='canvas':
            if set(values)!={'canvas_budget_seconds'} or type(values['canvas_budget_seconds']) not in (int,float) or not math.isfinite(values['canvas_budget_seconds']) or not 60<=values['canvas_budget_seconds']<=21600:
                raise ValueError('integration_invalid')
        else:
            if set(values)!=set(AI_DEFAULTS):raise ValueError('integration_invalid')
            if any(type(values[k]) is not bool for k in ('enabled','consented')) or values['enabled'] and not values['consented']:
                raise ValueError('integration_consent_required')
            if values['adapter'] not in ('responses','chat') or not isinstance(values['model'],str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,99}',values['model']):
                raise ValueError('integration_invalid')
            for k,low,high in [('max_items_per_day',1,1000),('max_calls_per_day',1,1000),('max_total_tokens_per_day',1000,10000000),('max_output_tokens_per_call',100,14000)]:
                if type(values[k]) is not int or not low<=values[k]<=high:raise ValueError('integration_invalid')
        path=self.config if kind=='canvas' else self.translation
        with LOCK, directory(path) as (fd,name), lease(fd,name):
            current,revision=read_at(fd,name,kind=='openai')
            if revision!=payload['revision']:raise ValueError('integration_conflict')
            updated=copy.deepcopy(current)
            if kind=='canvas':updated.update(values)
            else:
                _,other=ai_values(current)
                if other and (values['enabled'] or values['enabled']!=bool(current.get('enabled'))):raise ValueError('integration_other_active_provider_requires_manual_review')
                providers=updated.setdefault('providers',[])
                provider=next((p for p in providers if p.get('id')==AI_ID),None)
                if provider is None:provider={'id':AI_ID};providers.append(provider)
                provider.update(values);provider.update(base_url=AI_BASE,keychain_service=AI_SERVICE)
                updated['enabled']=values['enabled']
            raw=(json.dumps(updated,sort_keys=True,ensure_ascii=False)+'\n').encode()
            if len(raw)>MAX_BYTES:raise ValueError('integration_invalid')
            if sys.platform=='win32':
                from platform_compat import atomic_replace_with_retry
                temporary=fd/('.'+name+'.'+uuid.uuid4().hex)
                try:
                    with temporary.open('xb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
                    if read_at(fd,name,kind=='openai')[1]!=revision:raise ValueError('integration_conflict')
                    atomic_replace_with_retry(temporary,fd/name)
                finally:
                    try:temporary.unlink()
                    except FileNotFoundError:pass
                return {'saved':True,'scope':'configuration_only','durability':'UNKNOWN','settings':self.snapshot()}
            temporary='.'+name+'.'+uuid.uuid4().hex
            try:
                out=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
                with os.fdopen(out,'wb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
                if read_at(fd,name,kind=='openai')[1]!=revision:raise ValueError('integration_conflict')
                os.replace(temporary,name,src_dir_fd=fd,dst_dir_fd=fd)
                # Replacement is the commit point; directory flush cannot imply rollback.
                try:os.fsync(fd);durability='FLUSHED'
                except OSError:durability='UNKNOWN'
            finally:
                try:os.unlink(temporary,dir_fd=fd)
                except FileNotFoundError:pass
        return {'saved':True,'scope':'configuration_only','durability':durability,'settings':self.snapshot()}

    def credential(self,payload):
        if not isinstance(payload,dict) or payload.get('kind') not in ('canvas','openai') or payload.get('operation') not in ('metadata','save'):
            raise ValueError('credential_invalid')
        operation=payload['operation'];expected={'kind','operation','revision'}|({'value'} if operation=='save' else set())
        if set(payload)!=expected:raise ValueError('credential_invalid')
        kind=payload['kind'];path=self.config if kind=='canvas' else self.translation
        secret=payload.get('value')
        if operation=='save' and (not isinstance(secret,str) or not 1<=len(secret)<=4096 or any(c.isspace() or ord(c)<32 for c in secret)):
            raise ValueError('credential_invalid')
        if not isinstance(payload['revision'],str):raise ValueError('credential_invalid')
        # Same lease as config save. It coordinates cooperating GUI writers only;
        # external CLI edits and Canvas instance migration require their own boundary.
        with LOCK, directory(path) as (fd,name), lease(fd,name):
            record,revision=read_at(fd,name,kind=='openai')
            if payload['revision']!=revision:raise ValueError('integration_conflict')
            if kind=='openai':ai_values(record)
            else:
                from urllib.parse import urlsplit
                origin=record.get('canvas_url');parsed=urlsplit(origin) if isinstance(origin,str) else None
                if not parsed or parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.path not in ('','/') or parsed.query or parsed.fragment:
                    raise ValueError('credential_configuration_unavailable')
            from keychain_setup import inspect_credential, save, forget_canvas
            from settings import canvas_token_service
            service=canvas_token_service() if kind=='canvas' else AI_SERVICE
            if operation=='metadata':
                try:status=inspect_credential(service).get('status','unavailable')
                except Exception:status='unavailable'
                return {'status':status if status in ('present','missing','unavailable') else 'unavailable','connection_status':'UNVERIFIED'}
            try:save(secret,service)
            except Exception:raise ValueError('credential_save_failed') from None
            if kind=='canvas':forget_canvas(service)
            return {'status':'saved','scope':'keychain_only','connection_status':'UNVERIFIED'}
