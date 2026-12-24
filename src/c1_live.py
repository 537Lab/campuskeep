"""Bounded C1 GET adapter. No sync/Store, redirects, retries or pagination.

Authorization is trusted reviewer input, not an executable PASS file. Python
object tampering is checked at dispatch; arbitrary hostile same-process code is
outside this boundary (it could create its own socket).
"""
import json
import os
from pathlib import Path
import re
import sys
import threading
import datetime as dt
import hashlib
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler, HTTPSHandler
import ssl
import time
from urllib.error import HTTPError

import c1_preflight as gate
import sync as canvas
import keychain_setup as credentials

_LOADED_CODE = sys._getframe().f_code
_DEPENDENCIES = {m.__name__: (m, Path(m.__file__).absolute().read_bytes()
                               if (getattr(m, '__file__', None) and Path(m.__file__).is_file()) else b'')
                 for m in (canvas, credentials)}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise gate.Rejected('redirect_rejected')


class DesktopReadClient:
    """Consent-bound desktop run using C1-L's GET construction and opener.

    No retries, redirects, writes or downloads. Credential lookup is lazy and
    occurs only after per-run consent or an explicitly enabled RC5 schedule.
    """
    def __init__(self, origin, *, budget=20, max_pages=2, progress=None, credential_service=None):
        from urllib.parse import urlsplit
        parsed = urlsplit(origin)
        if parsed.scheme != 'https' or parsed.username or parsed.password or parsed.path not in ('', '/') or parsed.query or parsed.fragment:
            raise ValueError('https_origin_required')
        self.origin = origin.rstrip('/')
        from settings import canvas_token_service, TOKEN_SERVICE
        self.credential_service = credential_service or canvas_token_service()
        if self.credential_service not in (canvas_token_service(), TOKEN_SERVICE):
            raise ValueError('credential_source_invalid')
        self.budget = min(140, max(1, budget))
        self.max_pages = min(50, max(1, max_pages))
        self.progress = progress
        self.used = 0
        self.expires = time.monotonic() + 600
        self.last_pages = []
        self.receipts = []
        self.api = None
        # 允许常规系统 HTTP/HTTPS 代理（安全过滤不兼容的 SOCKS5 代理，防止 unknown url type 崩溃），
        # 同时保持无自动重定向与严格 TLS 证书校验，并支持网络/代理热切换自动刷新
        from platform_compat import safe_http_proxies, safe_proxy_handler
        self._proxy_snapshot = safe_http_proxies(self.origin)
        self.opener = build_opener(safe_proxy_handler(self.origin), HTTPSHandler(context=ssl.create_default_context()), NoRedirect())
        self.terminal = False
        self.last_http_status = 0
        self.failed_paths = set()

    def get(self, path):
        if self.terminal or path in self.failed_paths or time.monotonic() >= self.expires or self.used >= self.budget or not path.startswith('/api/v1/') or '://' in path or path.startswith('//'):
            raise ValueError('read_scope_exhausted')
        self.used += 1
        self.last_http_status = 0
        try:
            if self.api is None:
                token = credentials.read_canvas(self.credential_service)
                if not token:
                    raise ValueError('credential_unavailable')
                self.api = canvas.API(self.origin, token)
                token = None
            from rc_runtime import manual_network
            url = self.origin + path
            def dispatch(request):
                if request.get_method() != 'GET' or request.data is not None or request.full_url != url:
                    raise ValueError('get_required')
                # 运行期间若用户开启/关闭/切换 VPN 或 Clash 代理，自动热刷新 opener，无需重启应用
                try:
                    from platform_compat import safe_http_proxies, safe_proxy_handler
                    cur_proxies = safe_http_proxies(self.origin)
                    if cur_proxies != getattr(self, '_proxy_snapshot', None):
                        self._proxy_snapshot = cur_proxies
                        self.opener = build_opener(safe_proxy_handler(self.origin), HTTPSHandler(context=ssl.create_default_context()), NoRedirect())
                except Exception:
                    pass
                with manual_network():
                    return self.opener.open(request, timeout=20)
            with canvas.API.request(self.api, url, boundary=dispatch) as response:
                if response.status != 200 or response.geturl() != url:
                    raise ValueError('response_rejected')
                raw = response.read(4 * 1024 * 1024 + 1)
                if len(raw) > 4 * 1024 * 1024:
                    raise ValueError('response_too_large')
                payload = json.loads(raw)
                if type(payload) not in (dict, list) or type(payload) is dict and 'errors' in payload:
                    raise ValueError('response_shape')
                if time.monotonic() >= self.expires:
                    raise ValueError('sync_expired')
                wire = {'url': url, 'status': response.status,
                        'observed_at': dt.datetime.now(dt.timezone.utc).isoformat(),
                        'sha256': hashlib.sha256(raw).hexdigest()}
                self.receipts.append(wire)
                return {'data': payload, 'link': response.headers.get('Link', ''), 'wire': wire}
        except HTTPError as error:
            self.last_http_status = error.code
            self.failed_paths.add(path)
            # A course access/server failure must not block unrelated courses.
            # Authentication and boundary failures still stop the whole run.
            self.terminal = error.code == 401 or 300 <= error.code < 400
            if error.code == 401: credentials.forget_canvas(self.credential_service)
            code = ('canvas_auth_failed' if error.code == 401 else
                    'canvas_permission_failed' if error.code in (403, 404) else
                    'canvas_rate_limited' if error.code == 429 else 'canvas_read_failed')
            if error.code == 429:
                self.terminal = True
            error.close()
            raise ValueError(code) from None
        except TimeoutError:
            self.failed_paths.add(path)
            raise ValueError('canvas_timeout') from None
        except ssl.SSLError as error:
            self.failed_paths.add(path)
            if 'timed out' in str(error).lower():
                raise ValueError('canvas_timeout') from None
            self.terminal = True
            raise ValueError('canvas_tls_failed') from None
        except OSError as error:
            self.failed_paths.add(path)
            reason = getattr(error, 'reason', None)
            if isinstance(reason, TimeoutError):
                raise ValueError('canvas_timeout') from None
            if isinstance(reason, ssl.SSLError):
                if 'timed out' in str(reason).lower():
                    raise ValueError('canvas_timeout') from None
                self.terminal = True
                raise ValueError('canvas_tls_failed') from None
            raise ValueError('canvas_network_failed') from None
        except Exception as error:
            self.terminal = True
            code = str(error) if str(error) in ('credential_unavailable', 'credential_authorization_required',
                'credential_access_denied', 'credential_access_cancelled', 'credential_missing',
                'credential_authorization_pending', 'sync_expired') else 'canvas_read_failed'
            raise ValueError(code) from None

    def list(self, path):
        from urllib.parse import urlsplit
        rows = []
        self.last_pages = []
        self.row_observations = {}
        original = urlsplit(self.origin + path)
        seen = set()
        for page in range(self.max_pages):
            if path in seen:
                raise ValueError('pagination_loop')
            seen.add(path)
            result = self.get(path)
            self.last_pages.append(result['wire'])
            if type(result['data']) is not list:
                raise ValueError('list_required')
            rows.extend(result['data'])
            if self.progress:
                self.progress(page + 1, len(rows))
            for row in result['data']:
                if type(row) is dict and type(row.get('id')) is int:
                    self.row_observations[row['id']] = result['wire']['observed_at']
            matches = re.findall(r'<([^<>]+)>;\s*rel="next"', result['link'])
            if not matches:
                if re.search(r'rel=[\"\x27]?next', result['link']):
                    raise ValueError('pagination_link_invalid')
                return rows
            if len(matches) != 1 or page == self.max_pages - 1:
                raise ValueError('pagination_limit')
            next_url = urlsplit(matches[0])
            if (next_url.scheme, next_url.netloc, next_url.path) != (original.scheme, original.netloc, original.path) or next_url.fragment or next_url.username or len(matches[0]) > 8192:
                raise ValueError('pagination_scope')
            path = next_url.path + '?' + next_url.query
        raise ValueError('pagination_limit')

    def close(self):
        if self.api:
            self.api.token = ''
        self.api = None
        self.terminal = True


class LiveSession(gate.Session):
    """One reserved run, maximum20 dispatches, terminal on any failure.

Explicit endpoints are immutable. Discovery may authorize a bounded template
for ONE course selected from the successful course response, never pagination.
"""
    def __init__(self, authorization, binding, *, budget=20):
        super().__init__(authorization, binding, gate.MockHTTP())
        gate.require(type(budget) is int and 1 <= budget <= 20, 'budget_invalid')
        self._budget = budget
        self._root_id = None
        self._selected = None
        self._courses = frozenset()
        self._files = frozenset()
        self._api = None
        self._tls = ssl.create_default_context()
        self._opener = build_opener(ProxyHandler({}), HTTPSHandler(context=self._tls), NoRedirect())
        self._seal = (authorization, binding, budget, self._opener, canvas.API.request,
                      self._opener.open.__func__, NoRedirect.redirect_request)
        self._terminal_reason = None
        self._scope_seal = (self._selected, self._courses, self._files)
        self._used_endpoints = set()

    def _policy_check(self):
        a = self._auth
        gate.require(a.mode == 'live' and a.method == 'GET' and not a.formal_writes,
                     'scope_invalid')
        self._authorization_scope_check()
        gate.require(self._seal == (self._auth, self._binding, self._budget, self._opener,
                     canvas.API.request, self._opener.open.__func__, NoRedirect.redirect_request),
                     'execution_replaced')
        for module, raw in _DEPENDENCIES.values():
            gate.require(Path(module.__file__).absolute() == Path(a.repo)/'src'/Path(module.__file__).name
                         and gate.regular_bytes(Path(module.__file__).absolute()) == raw,
                         'loaded_client_changed')
        gate.require(compile(gate.regular_bytes(Path(__file__).absolute()), str(Path(__file__).absolute()),
                     'exec', dont_inherit=True, optimize=sys.flags.optimize) == _LOADED_CODE,
                     'loaded_adapter_changed')
        gate.require(Path(__file__).absolute() == Path(a.repo)/'src/c1_live.py', 'loaded_adapter_identity')

    def _authorization_scope_check(self):
        gate.require(self._auth.endpoints == (gate.PROFILE, '/api/v1/courses?per_page=20'), 'scope_invalid')

    def _endpoint_fresh(self, endpoint):
        return endpoint not in self._used_endpoints

    def _reserve_wire(self):
        pass

    def _config_identity_check(self, cfg, raw):
        # Existing configs have no config_id. Bind the actual full file rather
        # than inventing/writing a second configuration system.
        gate.require(self._auth.config_id == gate.digest(raw), 'config_identity_changed')

    def _credential_check(self):
        gate.require(self._auth.credential_service == gate.SERVICE
                     and self._auth.credential_account == credentials.account_name()
                     and self._binding.secret == 'KEYCHAIN', 'credential_source_invalid')

    def _target_check(self, target):
        if self._root_id is None:
            super()._target_check(target)
        else:
            gate.require(gate.directory(target, private=True) == self._root_id, 'isolation_changed')

    def select_course(self, course_id):
        with self._lock:
            ready = self._state == 'ready'
            self._state = 'failed'
            try:
                gate.require(ready and self._selected is None
                             and str(course_id) in self._courses, 'course_selection_rejected')
                gate.require(self._check() == self._snapshot, 'authorization_state_changed')
                gate.require((self._selected, self._courses, self._files) == self._scope_seal,
                             'scope_replaced')
                self._selected = str(course_id)
                self._scope_seal = (self._selected, self._courses, self._files)
                self._state = 'ready'
            except Exception:
                self._terminal_reason = 'course_selection_rejected'
                raise gate.Rejected(self._terminal_reason) from None

    def _scope(self, endpoint):
        if self._requests == 0:
            return endpoint == gate.PROFILE
        if endpoint == '/api/v1/courses?per_page=20':
            return self._requests == 1
        gate.require((self._selected, self._courses, self._files) == self._scope_seal,
                     'scope_replaced')
        c = self._selected
        if not c:
            return False
        allowed = {f'/api/v1/courses/{c}/assignments?per_page=10',
                   f'/api/v1/courses/{c}/discussion_topics?only_announcements=true&per_page=10',
                   f'/api/v1/courses/{c}?include[]=syllabus_body'}
        allowed |= {f'/api/v1/courses/{c}/files/{f}' for f in self._files}
        return endpoint in allowed

    def request(self, endpoint=gate.PROFILE, method='GET', data=None):
        with self._lock:
            gate.require(self._state == 'ready', 'attempt_terminal')
            self._state = 'failed'
            try:
                gate.require(self._check() == self._snapshot, 'authorization_state_changed')
                gate.require(method == 'GET' and data is None and type(endpoint) is str
                             and self._scope(endpoint) and self._endpoint_fresh(endpoint), 'request_scope_rejected')
                gate.require(self._requests < self._budget, 'request_budget_exhausted')
                if self._api is None:
                    # Read once through the existing Security Framework path;
                    # never print/cache/serialize the secret.
                    meta = credentials.inspect_credential(gate.SERVICE)
                    gate.require(meta['status'] == 'present' and meta['account'] == self._auth.credential_account,
                                 'credential_unavailable')
                    token = credentials.read(gate.SERVICE)
                    gate.require(bool(token), 'credential_unavailable')
                    self._api = canvas.API(self._auth.instance, token)
                    self._api_identity = (self._api, self._api.base, self._api.token)
                    token = None
                gate.require((self._api, self._api.base, self._api.token) == self._api_identity
                             and 'request' not in self._api.__dict__, 'client_replaced')
                url = self._auth.instance + endpoint

                def dispatch(req):
                    # Validate the actual urllib Request immediately before open.
                    gate.require(self._check() == self._snapshot, 'authorization_state_changed')
                    gate.require(req.get_method() == 'GET' and req.data is None
                                 and req.full_url == url and self._scope(endpoint), 'wire_scope_rejected')
                    gate.require(self._requests < self._budget, 'request_budget_exhausted')
                    self._requests += 1  # failed attempts consume budget too
                    self._used_endpoints.add(endpoint)
                    self._reserve_wire()
                    gate.require(time.monotonic() < self._auth.expires_monotonic, 'authorization_expired')
                    return self._opener.open(req, timeout=10)

                with canvas.API.request(self._api, url, boundary=dispatch) as response:
                    gate.require(response.status == 200 and response.geturl() == url, 'response_rejected')
                    raw = response.read(4*1024*1024+1)
                    gate.require(len(raw) <= 4*1024*1024, 'response_too_large')
                    payload = json.loads(raw)
                    gate.require(type(payload) in (dict, list) and not
                                 (isinstance(payload, dict) and 'errors' in payload), 'response_shape')
                    has_next = bool(re.search(r'rel=["\']?next', response.headers.get('Link', '')))
                    wire = {'url': response.geturl(), 'status': response.status,
                            'sha256': hashlib.sha256(raw).hexdigest(),
                            'observed_at': dt.datetime.now(dt.timezone.utc).isoformat(),
                            'link': response.headers.get('Link', '')}
                # No use of Link URLs; first-page samples are explicitly partial.
                if endpoint == '/api/v1/courses?per_page=20':
                    gate.require(type(payload) is list, 'course_shape')
                    self._courses = frozenset(str(x['id']) for x in payload
                        if isinstance(x, dict) and str(x.get('id','')).isdigit())
                if self._selected:
                    self._files |= frozenset(canvas.canvas_file_references(payload, self._selected,
                                                                           self._auth.instance))
                self._scope_seal = (self._selected, self._courses, self._files)
                self._store(raw)
                self._state = 'ready'
                return {'data': payload, 'partial': has_next, 'requests': self._requests, 'wire': wire}
            except HTTPError as error:
                self._terminal_reason = 'HTTP_' + str(error.code)
                error.close()
                raise gate.Rejected(self._terminal_reason) from None
            except gate.Rejected as error:
                self._terminal_reason = str(error)
                raise gate.Rejected(self._terminal_reason) from None
            except Exception:
                self._terminal_reason = 'network_or_response_failure'
                raise gate.Rejected(self._terminal_reason) from None

    def _store(self, raw):
        parent = Path(self._auth.isolated_parent)
        gate.require(gate.directory(parent, private=True) == self._snapshot[1], 'isolation_changed')
        parent_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(parent_fd)
            gate.require((info.st_dev, info.st_ino) == self._snapshot[1], 'isolation_changed')
            name = Path(self._auth.isolated_root).name
            if self._root_id is None:
                os.mkdir(name, mode=0o700, dir_fd=parent_fd)
                self._root_id = gate.directory(self._auth.isolated_root, private=True)
            root_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
            try:
                info = os.fstat(root_fd)
                gate.require((info.st_dev, info.st_ino) == self._root_id, 'isolation_changed')
                fd = os.open(f'response-{self._requests:02d}.json', os.O_WRONLY | os.O_CREAT |
                             os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=root_fd)
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(raw)
            finally:
                os.close(root_fd)
        finally:
            os.close(parent_fd)
