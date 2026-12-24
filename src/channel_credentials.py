"""Explicit channel-scoped Canvas credential setup; no startup Keychain access."""
from app_channels import configured_channel
from settings import canvas_token_service, TOKEN_SERVICE

SETTING = 'channel_canvas_connection'


def setup(wb, desktop, body):
    """Initialize a fresh channel in App; no secret access or network call."""
    from urllib.parse import urlsplit
    import json, re
    from sync import atomic, packed
    allowed_keys = {'action', 'origin', 'confirm'}
    alt_keys = {'action', 'origin', 'consent'}
    edit_keys = {'action', 'origin', 'confirm', 'allow_edit_unverified'}
    alt_edit_keys = {'action', 'origin', 'consent', 'allow_edit_unverified'}
    approved = body.get('confirm') is True or body.get('consent') is True
    allow_edit = body.get('allow_edit_unverified') is True
    if (not configured_channel() or set(body) not in (allowed_keys, alt_keys, edit_keys, alt_edit_keys)
            or body.get('action') != 'setup_canvas' or not approved):
        raise ValueError('canvas_setup_consent_required')
    origin = body.get('origin')
    if not isinstance(origin, str) or not origin or len(origin) > 2048 or re.search(r'[\s\x00-\x1f\x7f]', origin):
        raise ValueError('canvas_origin_invalid')
    try:
        url = urlsplit(origin)
        if (url.scheme != 'https' or not url.hostname or url.username or url.password
                or url.path not in ('','/') or url.query or url.fragment or url.port not in (None,443)):
            raise ValueError('canvas_origin_invalid')
        norm_host = url.hostname.lower().rstrip('.')
        if ':' in norm_host: norm_host = f'[{norm_host}]'
        origin = f'https://{norm_host}'
    except ValueError:
        raise ValueError('canvas_origin_invalid') from None
    with desktop.guard, wb.lock:
        if desktop.state().get('status') == 'running': raise ValueError('sync_already_running')
        path = wb.root.parent / 'config.json'
        current = json.loads(path.read_text(encoding="utf-8"))
        cur_url = (current.get('canvas_url') or '').strip().rstrip('/')
        cur_norm = ''
        if cur_url:
            try:
                cu = urlsplit(cur_url)
                if cu.scheme == 'https' and cu.hostname:
                    host = cu.hostname.lower().rstrip('.')
                    cur_norm = f'https://[{host}]' if ':' in host else f'https://{host}'
                    if cu.port not in (None,443):cur_norm += f':{cu.port}'
            except ValueError:
                cur_norm = cur_url
        has_principal = bool(wb.store.setting('desktop_principal'))
        changing_origin = cur_norm not in ('', 'https://canvas.example.invalid', origin)
        if changing_origin:
            if has_principal or (current.get('rc2_desktop') is True and not allow_edit):
                raise ValueError('canvas_existing_workspace_origin_locked')
        updated = dict(current, canvas_url=origin, rc2_desktop=True)
        atomic(path, packed(updated))
        from platform_compat import safe_chmod
        safe_chmod(path, 0o600)
        desktop.config = updated
        desktop.configured = True
        if changing_origin:
            wb.store.set_setting('desktop_discovery', {})
            # 跨源改校时清除旧连接记录与内存授权缓存，防止误把 A 校 Token 发给 B 校
            wb.store.set_setting(SETTING, {})
            try:
                from keychain_setup import forget_canvas
                forget_canvas(canvas_token_service())
                forget_canvas(TOKEN_SERVICE)
            except Exception:
                pass
    return {'ok':True, 'network_requests':0, 'origin':origin}


def connection_ready(value, config):
    from app_channels import CHANNELS
    channel=config.get('app_channel')
    if channel not in CHANNELS:
        return True
    # Old reuse markers recorded only the target, never the credential's origin.
    if value.get('source_service') == TOKEN_SERVICE:
        from assignment_provenance import origin
        if not value.get('source_origin') or value['source_origin'] != origin(value.get('origin')):
            return False
    return (value.get('service') == CHANNELS[channel]['bundle_id']+'.canvas-token'
            and value.get('origin') == config.get('canvas_url')
            and value.get('status') == 'saved'
            and value.get('source_service', value.get('service')) in
                (value.get('service'), TOKEN_SERVICE))


def read_service(wb, config):
    value=wb.store.setting(SETTING,{})
    if not connection_ready(value,config):
        raise ValueError('credential_missing')
    if value.get('source_service') == TOKEN_SERVICE:
        return TOKEN_SERVICE
    return canvas_token_service()


def reuse(wb, config, body):
    """Explicit reference to the existing CampusKeep item; never copies a secret."""
    if (not configured_channel() or body != {'action':'reuse_canvas_connection','confirm':True}):
        raise ValueError('canvas_connection_consent_required')
    from assignment_provenance import origin
    from keychain_setup import credential_origin, inspect_credential
    try:
        metadata = inspect_credential(TOKEN_SERVICE)
    except (OSError, RuntimeError, ValueError):
        raise ValueError('existing_canvas_connection_unavailable') from None
    target = config.get('canvas_url')
    if metadata.get('status') != 'present':
        raise ValueError('existing_canvas_connection_unavailable')
    try:
        raw_origin = metadata['origin'] if 'origin' in metadata else credential_origin(TOKEN_SERVICE)
    except (OSError, RuntimeError, ValueError):
        raise ValueError('existing_canvas_connection_unavailable') from None
    source = origin(raw_origin)
    if not source or source != origin(target):
        raise ValueError('existing_canvas_connection_unavailable')
    with wb.lock:
        wb.store.set_setting(SETTING, {'service':canvas_token_service(),
            'source_service':TOKEN_SERVICE,'source_origin':source,'origin':target,'status':'saved'})
    return {'ok':True,'connection':snapshot(wb,config),'network_requests':0}


def prepare(wb, config, body):
    if not configured_channel() or body != {'action':'prepare_canvas_access', 'confirm':True}:
        raise ValueError('canvas_connection_consent_required')
    from keychain_setup import read_canvas
    try:
        token = read_canvas(read_service(wb, config))
        token = None
    except RuntimeError as error:
        raise ValueError(str(error)) from None
    return {'ok':True, 'network_requests':0}


def authorize(wb, config, body):
    """One user-initiated normal OS grant, not a Canvas request or token copy."""
    if not configured_channel() or body != {'action':'authorize_canvas_access', 'confirm':True}:
        raise ValueError('canvas_connection_consent_required')
    from keychain_setup import authorize_canvas, KeychainAccessError
    try:
        result = authorize_canvas(read_service(wb, config))
    except (KeychainAccessError, RuntimeError) as error:
        allowed = {'credential_authorization_required','credential_access_denied','credential_access_cancelled',
                   'credential_authorization_pending','credential_missing','credential_unavailable'}
        raise ValueError(str(error) if str(error) in allowed else 'credential_unavailable') from None
    return dict(result, ok=True, connection=snapshot(wb, config))


def snapshot(wb, config):
    if not configured_channel():
        return {'status': 'legacy', 'authentication': 'unverified'}
    from keychain_setup import canvas_access_status
    value = wb.store.setting(SETTING, {})
    saved = connection_ready(value,config)
    return {'status': 'saved' if saved else 'not_configured',
            'source':'existing_campuskeep' if saved and value.get('source_service') == TOKEN_SERVICE else 'channel',
            'authentication': 'unverified', 'keychain_checked_on_startup': False,
            'access': canvas_access_status(read_service(wb, config)) if saved else 'not_checked'}


def save(wb, config, body):
    if not configured_channel() or set(body) != {'action', 'token'} or body.get('action') != 'canvas_credential':
        raise ValueError('canvas_credential_invalid')
    raw_token = body.get('token')
    if not isinstance(raw_token, str):
        raise ValueError('canvas_credential_invalid')
    # 兼容 Canvas 网页超长 Token 折行复制时带入的换行符，并拒绝零宽字符、全角字符、控制符或内部空白
    token = raw_token.replace('\r', '').replace('\n', '').strip()
    if (not token or len(token) > 8192
            or any(c.isspace() or ord(c) < 0x21 or ord(c) > 0x7E for c in token)):
        raise ValueError('canvas_credential_invalid')
    from keychain_setup import save as keychain_save
    service = canvas_token_service()
    try:
        keychain_save(token, service)
        from keychain_setup import forget_canvas
        forget_canvas(service)
    except Exception:
        raise ValueError('canvas_credential_save_failed') from None
    finally:
        token = None
    with wb.lock:
        wb.store.set_setting(SETTING, {'service': service, 'origin': config.get('canvas_url'), 'status': 'saved'})
    return {'ok': True, 'connection': snapshot(wb, config), 'network_requests': 0}
