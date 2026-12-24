#!/usr/bin/python3
"""Hidden interactive input; macOS Security Framework writes bytes directly, never argv."""
import argparse, ctypes, ctypes.util, getpass, os, sys
import contextlib, functools, threading, time

_CANVAS_LOCK = threading.Lock()
_CANVAS_SESSION = {}  # Explicitly authorized, in-memory only; never persisted.
_CANVAS_STATUS = {}
_SECURITY_LOCK = threading.RLock()

def serialized(function):
    @functools.wraps(function)
    def call(*args, **kwargs):
        with _SECURITY_LOCK:
            return function(*args, **kwargs)
    return call

class KeychainAccessError(RuntimeError):
    """Safe, actionable status only; never include Keychain password bytes."""
    def __init__(self, status):
        self.security_status = status
        super().__init__({-25308:'credential_authorization_required',
                         -25293:'credential_access_denied', -128:'credential_access_cancelled',
                         -25300:'credential_missing'}.get(status, 'credential_unavailable'))

@contextlib.contextmanager
def interaction(allowed):
    if sys.platform!='darwin':
        yield
        return
    # Security's UI policy is process-wide, so all our Security calls serialize.
    with _SECURITY_LOCK:
        lib = ctypes.CDLL(ctypes.util.find_library('Security'))
        previous = ctypes.c_ubyte()
        lib.SecKeychainGetUserInteractionAllowed.argtypes = [ctypes.POINTER(ctypes.c_ubyte)]
        lib.SecKeychainSetUserInteractionAllowed.argtypes = [ctypes.c_ubyte]
        status = lib.SecKeychainGetUserInteractionAllowed(ctypes.byref(previous))
        if status: raise KeychainAccessError(status)
        status = lib.SecKeychainSetUserInteractionAllowed(bool(allowed))
        if status: raise KeychainAccessError(status)
        try: yield
        finally: lib.SecKeychainSetUserInteractionAllowed(previous.value)

def canvas_access_status(service_name):
    return _CANVAS_STATUS.get(service_name, 'not_checked')

def forget_canvas(service_name):
    with _CANVAS_LOCK:
        _CANVAS_SESSION.pop(service_name, None)
        _CANVAS_STATUS.pop(service_name, None)

def _canvas_read(service_name, interactive):
    if not _CANVAS_LOCK.acquire(blocking=False):
        raise RuntimeError('credential_authorization_pending')
    try:
        config = load_config() if service_name == TOKEN_SERVICE else None
        target = origin(config.get('canvas_url')) if config else None
        cached = _CANVAS_SESSION.pop(service_name, None)
        if not interactive and cached and cached[2] == target and time.monotonic() < cached[0]:
            _CANVAS_SESSION[service_name] = cached
            return cached[1]
        _CANVAS_STATUS[service_name] = 'authorizing' if interactive else 'checking'
        try:
            with interaction(interactive):
                token = read(service_name, config=config) if config else read(service_name)
            if not token: raise RuntimeError('credential_missing')
            # One normal "Allow" supports the original sync or file action in
            # this process. Always Allow remains solely the user's OS choice.
            if interactive: _CANVAS_SESSION[service_name] = (time.monotonic() + 600, token, target)
            _CANVAS_STATUS[service_name] = 'ready'
            return token
        except KeychainAccessError as error:
            _CANVAS_STATUS[service_name] = str(error)
            raise
        except Exception:
            _CANVAS_STATUS[service_name] = 'credential_unavailable'
            raise RuntimeError('credential_unavailable') from None
    finally: _CANVAS_LOCK.release()

def read_canvas(service_name):
    """Sync/download never open an unexpected authorization dialog."""
    return _canvas_read(service_name, False)

def authorize_canvas(service_name):
    token = _canvas_read(service_name, True)
    token = None
    return {'status':'ready', 'network_requests':0}

from settings import KEYCHAIN_PREFIX, TOKEN_SERVICE, base_dir, local_identity, canvas_token_service, load_config
from assignment_provenance import origin

def account_name():
    return local_identity().pw_name

def lookup_keychain(lib):
    """Use the owner's login Keychain if a launcher changed HOME/search context.

    Opening a Keychain returns a native reference, never password data. Nothing
    changes the user's persistent default/search list or existing item metadata.
    """
    home=local_identity().pw_dir
    if os.environ.get('HOME') in (None,home): return None
    path=os.path.join(home,'Library','Keychains','login.keychain-db')
    lib.SecKeychainOpen.argtypes=[ctypes.c_char_p,ctypes.POINTER(ctypes.c_void_p)]
    ref=ctypes.c_void_p()
    if lib.SecKeychainOpen(path.encode(),ctypes.byref(ref)):
        raise RuntimeError('Keychain unavailable')
    return ref

def release(lib,ref):
    if ref:
        lib.CFRelease.argtypes=[ctypes.c_void_p]
        lib.CFRelease(ref)

class _Attribute(ctypes.Structure):
    _fields_ = [('tag', ctypes.c_uint32), ('length', ctypes.c_uint32), ('data', ctypes.c_void_p)]

class _Attributes(ctypes.Structure):
    _fields_ = [('count', ctypes.c_uint32), ('attr', ctypes.POINTER(_Attribute))]

    def __init__(self, **values):
        items = (_Attribute * len(values))()
        buffers = []
        for i, (tag, value) in enumerate(values.items()):
            if value:
                buf = ctypes.c_char_p(value)
                buffers.append((value, buf))
                data = ctypes.cast(buf, ctypes.c_void_p)
            else:
                data = None
            items[i] = _Attribute(int.from_bytes(tag.encode(), 'big'), len(value), data)
        self._items = items
        self._buffers = buffers
        super().__init__(len(values), items)

def _mac_credential(service_name, *, password):
    """Read the origin and optional password from one item in a single copy."""
    lib = ctypes.CDLL(ctypes.util.find_library('Security'))
    service, account = service_name.encode(), account_name().encode()
    ptr = ctypes.c_void_p
    lib.SecKeychainFindGenericPassword.argtypes = [
        ptr, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_uint32, ctypes.c_char_p, ptr, ptr, ptr]
    lib.SecKeychainItemCopyContent.argtypes = [ptr, ptr, ptr, ptr, ptr]
    lib.SecKeychainItemFreeContent.argtypes = [ptr, ptr]
    item, data, length = ptr(), ptr(), ctypes.c_uint32()
    attrs = _Attributes(gena=b'') if service_name == TOKEN_SERVICE else None
    attr_list = ctypes.byref(attrs) if attrs else None
    ref = lookup_keychain(lib)
    try:
        status = lib.SecKeychainFindGenericPassword(
            ref, len(service), service, len(account), account, None, None, ctypes.byref(item))
        if status or not (attrs or password):
            return status, None, None
        status = lib.SecKeychainItemCopyContent(
            item, None, attr_list, ctypes.byref(length) if password else None,
            ctypes.byref(data) if password else None)
        if status:
            return status, None, None
        try:
            source = None
            if attrs and attrs.attr[0].length and attrs.attr[0].data:
                attr = attrs.attr[0]
                try:
                    source = ctypes.string_at(attr.data, attr.length).decode('utf-8')
                except UnicodeDecodeError:
                    source = None
            token = ctypes.string_at(data, length.value).decode().strip() if password else None
            return 0, source, token
        finally:
            lib.SecKeychainItemFreeContent(attr_list, data)
    finally:
        release(lib, item)
        release(lib, ref)

def _dpapi_credential(path, service_name):
    value = _dpapi_unprotect(path.read_bytes()).decode('utf-8')
    if service_name == TOKEN_SERVICE and '\0' in value:
        source, token = value.split('\0', 1)
        return source, token.strip()
    return None, value.strip()

@serialized
def credential_origin(service_name=None):
    """Metadata-only origin lookup for legacy TOKEN_SERVICE; never requests password bytes."""
    service_name = service_name or canvas_token_service()
    if sys.platform == 'win32':
        path = _dpapi_path(service_name)
        if not path.is_file():
            return None
        try:
            source, _ = _dpapi_credential(path, service_name)
            return source
        except (OSError, RuntimeError, UnicodeError):
            return None
    if sys.platform != 'darwin':
        return None
    status, source, _ = _mac_credential(service_name, password=False)
    return source if status == 0 else None

@serialized
def inspect_credential(service_name=None):
    """Metadata-only presence check: password length/data/item pointers are NULL."""
    service_name=service_name or canvas_token_service()
    if sys.platform=='win32':
        path=_dpapi_path(service_name)
        if not path.is_file():
            return {'service':service_name,'account':account_name(),'label_match':'dpapi_user',
                    'status':'missing','security_status':0}
        try:
            source, val = _dpapi_credential(path, service_name)
            st='present' if val else 'unavailable'
        except (OSError, RuntimeError, UnicodeError):
            source, st = None, 'unavailable'
        return {'service':service_name,'account':account_name(),'label_match':'dpapi_user','origin':source,
                'status':st,'security_status':0 if st=='present' else -25293}
    if sys.platform!='darwin':
        return {'service':service_name,'account':account_name(),'label_match':'unsupported',
                'status':'unavailable','security_status':-1}
    lib=ctypes.CDLL(ctypes.util.find_library('Security'))
    service=service_name.encode(); account=account_name().encode()
    lib.SecKeychainFindGenericPassword.argtypes=[ctypes.c_void_p,ctypes.c_uint32,ctypes.c_char_p,ctypes.c_uint32,ctypes.c_char_p,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p]
    ref=lookup_keychain(lib)
    try: status=lib.SecKeychainFindGenericPassword(ref,len(service),service,len(account),account,None,None,None)
    finally: release(lib,ref)
    return {'service':service_name,'account':account_name(),'label_match':'unconstrained',
            'status':'present' if status==0 else 'missing' if status==-25300 else 'unavailable',
            'security_status':status}

def _dpapi_path(service_name):
    import hashlib
    from platform_compat import verify_safe_tree_windows
    digest=hashlib.sha256(service_name.encode('utf-8')).hexdigest()
    root=base_dir()
    cred_dir=root/'credentials'
    target=cred_dir/(digest+'.dpapi')
    if sys.platform=='win32':
        verify_safe_tree_windows(root)
        if cred_dir.exists():
            verify_safe_tree_windows(cred_dir)
        if target.exists():
            verify_safe_tree_windows(target)
    return target

def _dpapi_protect(plaintext_bytes):
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_ubyte))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(DATA_BLOB), wintypes.LPCWSTR, ctypes.POINTER(DATA_BLOB),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel32.LocalFree.restype = wintypes.HLOCAL

    raw = bytes(plaintext_bytes)
    buf = (ctypes.c_ubyte * max(1, len(raw))).from_buffer_copy(raw if raw else b'\x00')
    in_blob = DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    out_blob = DATA_BLOB()
    if not crypt32.CryptProtectData(ctypes.byref(in_blob), 'CampusKeep', None, None, None, 0x01, ctypes.byref(out_blob)):
        raise RuntimeError('dpapi_protect_failed')
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))


def _dpapi_unprotect(cipher_bytes):
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_ubyte))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(DATA_BLOB), ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(DATA_BLOB),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel32.LocalFree.restype = wintypes.HLOCAL

    raw = bytes(cipher_bytes)
    buf = (ctypes.c_ubyte * max(1, len(raw))).from_buffer_copy(raw if raw else b'\x00')
    in_blob = DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    out_blob = DATA_BLOB()
    if not crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None, 0x01, ctypes.byref(out_blob)):
        raise KeychainAccessError('dpapi_decrypt_failed')
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))

@serialized
def read(service_name=None, *, config=None):
    service_name=service_name or canvas_token_service()
    if sys.platform=='win32':
        path=_dpapi_path(service_name)
        if not path.is_file(): raise KeychainAccessError(-25300)
        source, token = _dpapi_credential(path, service_name)
    elif sys.platform=='darwin':
        if service_name == TOKEN_SERVICE:
            status, source, token = _mac_credential(service_name, password=True)
            if status: raise KeychainAccessError(status)
        else:
            lib=ctypes.CDLL(ctypes.util.find_library('Security'))
            service=service_name.encode(); account=account_name().encode()
            length=ctypes.c_uint32(); data=ctypes.c_void_p()
            lib.SecKeychainFindGenericPassword.argtypes=[ctypes.c_void_p,ctypes.c_uint32,ctypes.c_char_p,ctypes.c_uint32,ctypes.c_char_p,ctypes.POINTER(ctypes.c_uint32),ctypes.POINTER(ctypes.c_void_p),ctypes.c_void_p]
            lib.SecKeychainItemFreeContent.argtypes=[ctypes.c_void_p,ctypes.c_void_p]
            ref=lookup_keychain(lib)
            try: status=lib.SecKeychainFindGenericPassword(ref,len(service),service,len(account),account,ctypes.byref(length),ctypes.byref(data),None)
            finally: release(lib,ref)
            if status: raise KeychainAccessError(status)
            try: source, token = None, ctypes.string_at(data,length.value).decode().strip()
            finally: lib.SecKeychainItemFreeContent(None,data)
    else:
        raise KeychainAccessError(-25300)
    if service_name == TOKEN_SERVICE:
        config = config or load_config()
        if (source or config.get('app_channel')) and origin(source) != origin(config.get('canvas_url')):
            raise KeychainAccessError(-25300)
    return token

@serialized
def save(token,service_name=None):
    service_name=service_name or canvas_token_service()
    source_origin = origin(load_config().get('canvas_url')) if service_name == TOKEN_SERVICE else ''
    source = source_origin.encode('utf-8') if source_origin else None
    if sys.platform=='win32':
        import uuid
        from platform_compat import atomic_replace_with_retry, verify_safe_tree_windows
        path=_dpapi_path(service_name)
        path.parent.mkdir(parents=True,exist_ok=True)
        verify_safe_tree_windows(path.parent)
        payload = (source + b'\0' if source else b'') + token.encode('utf-8')
        encrypted = _dpapi_protect(payload)
        tmp=path.with_name(f'.{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp')
        try:
            with open(tmp,'wb') as fh:
                fh.write(encrypted)
                fh.flush()
                os.fsync(fh.fileno())
            # Verify the staged bytes before committing over an existing credential.
            verify_safe_tree_windows(tmp)
            if _dpapi_unprotect(tmp.read_bytes()) != payload:
                raise RuntimeError('dpapi_verify_mismatch')
            atomic_replace_with_retry(tmp,path)
        except Exception:
            try:
                if tmp.exists(): tmp.unlink()
            except Exception:
                pass
            raise
        return
    lib=ctypes.CDLL(ctypes.util.find_library('Security'))
    service=service_name.encode(); account=account_name().encode(); value=token.encode()
    lib.SecKeychainFindGenericPassword.argtypes=[ctypes.c_void_p,ctypes.c_uint32,ctypes.c_char_p,ctypes.c_uint32,ctypes.c_char_p,ctypes.c_void_p,ctypes.c_void_p,ctypes.POINTER(ctypes.c_void_p)]
    lib.SecKeychainItemModifyAttributesAndData.argtypes=[ctypes.c_void_p,ctypes.c_void_p,ctypes.c_uint32,ctypes.c_char_p]
    lib.SecKeychainAddGenericPassword.argtypes=[ctypes.c_void_p,ctypes.c_uint32,ctypes.c_char_p,ctypes.c_uint32,ctypes.c_char_p,ctypes.c_uint32,ctypes.c_char_p,ctypes.c_void_p]
    item=ctypes.c_void_p()
    ref=lookup_keychain(lib)
    try:
        status=lib.SecKeychainFindGenericPassword(ref,len(service),service,len(account),account,None,None,ctypes.byref(item))
        if status==0:
            attrs = _Attributes(gena=source) if source else None
            result=lib.SecKeychainItemModifyAttributesAndData(item,ctypes.byref(attrs) if attrs else None,len(value),value)
        elif status==-25300 and source:
            attrs = _Attributes(svce=service, acct=account, gena=source)
            lib.SecKeychainItemCreateFromContent.argtypes = [
                ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_char_p,
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
            result = lib.SecKeychainItemCreateFromContent(
                int.from_bytes(b'genp', 'big'), ctypes.byref(attrs), len(value), value, ref, None, None)
        elif status==-25300: result=lib.SecKeychainAddGenericPassword(ref,len(service),service,len(account),account,len(value),value,None)
        else: raise RuntimeError('Keychain status '+str(status))
    finally:
        release(lib,item)
        release(lib,ref)
    if result: raise RuntimeError('Keychain status '+str(result))

if __name__=='__main__':
    parser=argparse.ArgumentParser(description='Save a secret to macOS Keychain using hidden input')
    parser.add_argument('--service',default=canvas_token_service(),help='Keychain service name; secret is entered at the hidden prompt')
    args=parser.parse_args()
    if not sys.stdin.isatty(): sys.exit('Run in a local Terminal; never enter a token in chat.')
    if not args.service.startswith(KEYCHAIN_PREFIX):
        sys.exit('Service must start with '+KEYCHAIN_PREFIX)
    print('请先复制凭证，再在下方按 Command+V，然后按回车。输入不会显示字符。')
    while True:
        try: token=getpass.getpass('凭证（输入隐藏，不会显示）：').strip()
        except (KeyboardInterrupt,EOFError): sys.exit('\n已取消，未更改凭证。')
        if not token:
            print('未收到任何内容，还没有保存。请先粘贴，再按回车；现在可以重试。'); continue
        if any(c.isspace() for c in token):
            token=None
            print('内容包含中间空格或换行，还没有保存。请只复制 token 本身，不要复制页面说明；现在可以重试。'); continue
        try: save(token,args.service)
        except RuntimeError as error:
            token=None; print(str(error)+'；保存未成功，请检查 macOS 钥匙串提示后重试。'); continue
        token=None; print('已安全存入 macOS Keychain。可以关闭这个窗口。'); break
