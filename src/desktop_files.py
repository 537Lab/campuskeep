"""Explicit file/folder metadata read via the existing bounded desktop client."""
import threading
import uuid
from desktop_sync import now, DesktopSync
from sync import Store, atomic, packed

class DesktopFiles:
    def __init__(self, wb, desktop):
        self.wb, self.desktop = wb, desktop
        self.path = wb.root/'DESKTOP_FILES.json'
        self.guard = threading.Lock()
        self.thread = None
        state = self.state()
        if state.get('status') == 'running':
            self.save(dict(state,status='interrupted',message='上次目录更新中断，已保存的资料仍在。'))
    def state(self):
        import json
        try:return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError,ValueError):return {'status':'idle','course_results':{}}
    def save(self, state):atomic(self.path, packed(state))
    def start(self, body):
        courses=body.get('courses')
        if body.get('consent') is not True or not isinstance(courses,list) or not courses or any(type(c) is not int for c in courses) or len(set(courses))!=len(courses) or not set(courses)<=set(self.desktop.state()['course_scope']):
            raise ValueError('file_consent_required')
        with self.guard:
            if self.thread and self.thread.is_alive() or self.desktop.state().get('status')=='running':raise ValueError('sync_already_running')
            state=dict(self.state(),status='running',requests=0,started_at=now(),selected_courses=courses,message='正在读取课程目录…')
            self.save(state)
            self.thread=threading.Thread(target=self.run,args=(courses,),daemon=True);self.thread.start()
        return {'ok':True}
    def run(self,courses,client=None):
        from c1_live import DesktopReadClient
        state=self.state();results=state.setdefault('course_results',{})
        client=client or self.desktop.read_client(budget=140,max_pages=50)
        batches=[]
        def publish(text):
            state.update(message=text,requests=client.used);self.save(state)
        try:
            principal=client.get('/api/v1/users/self/profile')['data'].get('id')
            self.desktop.check_principal(principal)
            for cid in courses:
                result={'status':'reading','previous_success_at':results.get(str(cid),{}).get('last_success_at')}
                results[str(cid)]=result
                try:
                    batch={}
                    for family,label in (('folders','文件夹'),('files','文件')):
                        client.progress=lambda page,count:publish(f'{self.desktop.label(cid)} · {label}第 {page} 页 · {count} 项')
                        rows=client.list(f'/api/v1/courses/{cid}/{family}?per_page=100')
                        for row in rows:
                            if type(row) is not dict or type(row.get('id')) is not int:raise ValueError('invalid_metadata')
                            if row.get('course_id') not in (None,cid) or row.get('context_type') not in (None,'Course') or row.get('context_id') not in (None,cid):raise ValueError('course_scope_mismatch')
                        batch[family]=rows
                    batches.append((cid,batch,now()));result['status']='collected'
                except Exception as e:
                    result.update(status='forbidden' if str(e)=='canvas_permission_failed' else 'failed',message=DesktopSync.failure(e))
                    if client.terminal:raise
            profile=client.get('/api/v1/users/self/profile')['data']
            if profile.get('id')!=principal:raise ValueError('account_changed')
            for cid,batch,at in batches:
                with self.wb.lock:
                    store=Store(self.wb.root)
                    try:
                        store.db.execute('BEGIN IMMEDIATE')
                        for family,rows in batch.items():
                            store.ingest('course_'+str(cid),family,rows,'files-'+uuid.uuid4().hex,observed_at=at,complete=True,commit=False)
                            store.endpoint('course_'+str(cid),family,'ok',at,commit=False)
                        store.db.commit()
                    except BaseException:
                        store.db.rollback();raise
                    finally:store.db.close()
                results[str(cid)].update(status='success',last_success_at=at,folders=len(batch['folders']),files=len(batch['files']),complete=True)
            state.update(status='success' if len(batches)==len(courses) else 'partial',finished_at=now())
            publish('课程目录已更新。' if state['status']=='success' else '部分课程目录未更新，已有资料保留。')
        except Exception as e:
            for cid,_,_ in batches:
                results[str(cid)].update(status='failed',message=DesktopSync.failure(e))
            state.update(status='failed',finished_at=now());publish(DesktopSync.failure(e))
        finally:client.close()


class DesktopDownload:
    """One user-selected file, one fresh consent, existing client and Catalog.

    URLs and credentials stay in memory. No retries or automatic continuation.
    Successful bodies use the existing downloads table and versioned file tree.
    """
    MAX_BYTES = 256 * 1024 * 1024
    MAX_BATCH_FILES = 5000
    MAX_FILE_STATUS_ENTRIES = 250

    @staticmethod
    def _is_valid_pdf_prefix(prefix: bytes) -> bool:
        """校验 PDF 魔数：兼容合法的 UTF-8 BOM 与少量前导空白，但严格拒绝 HTML 错误页。"""
        raw = bytes(prefix or b'')
        if raw.startswith(b'\xef\xbb\xbf'):
            raw = raw[3:]
        stripped = raw.lstrip(b' \t\r\n')
        return stripped.startswith(b'%PDF-')

    @staticmethod
    def _recovered_target(target, fit_fn, stamp):
        """在保留原扩展名（如 .pdf）的前提下生成恢复副本文件名，避免破坏系统默认打开方式。"""
        stem = target.stem or target.name
        suffix = target.suffix
        return fit_fn(target.parent, f'{stem}.recovered-{stamp}{suffix}', reserve_suffix_units=0)

    def _trim_file_statuses(self, state):
        """对历史文件终态字典做有界裁剪，避免长期使用后 DESKTOP_DOWNLOAD.json 与 /api/state 无限膨胀。"""
        files_map = state.get('files')
        if not isinstance(files_map, dict) or len(files_map) <= self.MAX_FILE_STATUS_ENTRIES:
            return
        active = {k: v for k, v in files_map.items() if isinstance(v, dict) and v.get('status') in ('running', 'queued')}
        terminal = [(k, v) for k, v in files_map.items() if k not in active]
        keep_n = max(50, self.MAX_FILE_STATUS_ENTRIES - len(active))
        trimmed = dict(terminal[-keep_n:])
        trimmed.update(active)
        state['files'] = trimmed

    def _recover_stale_running(self):
        """若持久化状态仍为 running 但后台下载线程已意外退出，自动转为 interrupted 解除入口死锁。"""
        st = self.state()
        if st.get('status') == 'running' and not (self.thread and self.thread.is_alive()):
            st.update(status='interrupted', finished_at=now(), message='上次下载异常中断，已自动恢复，可重新点击获取。')
            try:
                self.save(st)
            except OSError:
                pass
            return st
        return st

    def __init__(self, wb, desktop, directories):
        self.wb, self.desktop, self.directories = wb, desktop, directories
        self.path = wb.root / 'DESKTOP_DOWNLOAD.json'
        self.guard = threading.Lock(); self.thread = None
        state = self.state()
        if state.get('status') == 'running':
            state.update(status='interrupted', message='上次获取中断，请重新确认后获取。')
            if state.get('key') in state.get('files', {}):
                state['files'][state['key']].update(status='interrupted', message=state['message'])
            self.save(state)

    def state(self):
        import json
        try: return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError): return {'status': 'idle', 'files': {}}

    def save(self, value): atomic(self.path, packed(value))

    def entry(self, key):
        from local_files import Catalog
        row = next((e for e in Catalog(self.wb.root, self.desktop.config['canvas_url']).entries if e['key'] == key), None)
        if not row or row['scope'] not in {'course_' + str(cid) for cid in self.desktop.state()['course_scope']} or row['status'] in ('AMBIGUOUS', 'UNSAFE_PATH'):
            raise ValueError('download_file_unavailable')
        return row

    def start(self, body):
        if set(body) != {'action', 'key', 'consent'} or body.get('consent') is not True or not isinstance(body.get('key'), str):
            raise ValueError('download_consent_required')
        with self.guard:
            cur_st = self._recover_stale_running()
            if cur_st.get('status') == 'running' or self.desktop.state().get('status') == 'running' or self.directories.state().get('status') == 'running':
                raise ValueError('sync_already_running')
            entry = self.entry(body['key'])
            if entry['status'] == 'AVAILABLE': return {'ok': True, 'status': 'available'}
            state = self.state()
            state.update(status='running', key=entry['key'], started_at=now(), requests=0, bytes=0, message='正在核对文件访问权限…')
            state.setdefault('files', {})[entry['key']] = {'status': 'running', 'message': state['message']}
            self.save(state)
            self.thread = threading.Thread(target=self.run, args=(entry,), daemon=True); self.thread.start()
        return {'ok': True, 'status': 'running'}

    def start_batch(self, body):
        """批量顺序获取当前已选课程内全部未下载的课件文件（需显式同意，自动轮换只读会话并优先专业课）。"""
        if set(body) - {'action', 'scope', 'folder_key', 'keys', 'consent'} or body.get('consent') is not True:
            raise ValueError('download_consent_required')
        with self.guard:
            cur_st = self._recover_stale_running()
            if cur_st.get('status') == 'running' or self.desktop.state().get('status') == 'running' or self.directories.state().get('status') == 'running':
                raise ValueError('sync_already_running')
            from local_files import Catalog
            allowed_scopes = {'course_' + str(cid) for cid in self.desktop.state()['course_scope']}
            catalog = Catalog(self.wb.root, self.desktop.config['canvas_url'])
            if catalog.status != 'READY':
                raise ValueError('local_files_unavailable')
            candidates = [
                e for e in catalog.entries
                if e['scope'] in allowed_scopes
                and e['status'] not in ('AVAILABLE', 'AMBIGUOUS', 'UNSAFE_PATH')
            ]
            if body.get('keys') is not None:
                req_keys = body.get('keys')
                if not isinstance(req_keys, list) or not req_keys or any(not isinstance(k, str) for k in req_keys):
                    raise ValueError('download_file_unavailable')
                want = set(req_keys)
                selected = [e for e in catalog.entries if e['key'] in want and e['scope'] in allowed_scopes]
                if ({e['key'] for e in selected} != want
                        or any(e['status'] in ('AMBIGUOUS', 'UNSAFE_PATH') for e in selected)):
                    raise ValueError('download_file_unavailable')
                candidates = [e for e in candidates if e['key'] in want]
            else:
                scope = body.get('scope')
                if scope:
                    if scope not in allowed_scopes:
                        raise ValueError('download_file_unavailable')
                    candidates = [e for e in candidates if e['scope'] == scope]
                folder_key = body.get('folder_key')
                if folder_key:
                    candidates = [e for e in candidates if e.get('folder_key') == folder_key]
            # 跨多门课全量下载时，优先下载文件数较少的常规专业课讲义，最后再拉取上千份文件的超大公共频道课程
            if len(candidates) > 1 and not body.get('scope') and not body.get('keys'):
                scope_counts = {}
                for e in candidates:
                    sc = e.get('scope') or ''
                    scope_counts[sc] = scope_counts.get(sc, 0) + 1
                candidates.sort(key=lambda e: (scope_counts.get(e.get('scope') or '', 0), e.get('scope') or ''))
            entries = candidates[:self.MAX_BATCH_FILES]
            if not entries:
                return {'ok': True, 'status': 'available', 'total': 0}
            state = self.state()
            state.update(
                status='running',
                key=entries[0]['key'],
                started_at=now(),
                requests=0,
                bytes=0,
                batch={'total': len(entries), 'done': 0, 'failed': 0, 'current_name': entries[0]['name']},
                message=f'准备批量获取 {len(entries)} 份文件…',
            )
            for e in entries:
                state.setdefault('files', {})[e['key']] = {'status': 'queued', 'message': '排队获取中'}
            self.save(state)
            self.thread = threading.Thread(target=self.run_batch, args=(entries,), daemon=True)
            self.thread.start()
        return {'ok': True, 'status': 'running', 'total': len(entries)}

    def _download_single(self, entry, client, transport, principal, publish, deadline, verify_principal=True):
        """使用既有客户端、PinnedTransport 与 SHA-256 校验安全下载单个文件。"""
        import hashlib, os, time
        from urllib.parse import urlsplit
        from urllib.request import Request
        from local_files import version, Catalog
        from sync import safe
        from c1_redirects import checked_url
        from rc_runtime import manual_network
        tmp = None
        def check():
            if time.monotonic() >= deadline:
                raise ValueError('download_expired')
        try:
            meta = client.get('/api/v1/courses/' + entry['scope'][7:] + '/files/' + entry['file_id'])['data']
            if (type(meta) is not dict or str(meta.get('id')) != entry['file_id'] or meta.get('locked_for_user') is True
                    or meta.get('hidden_for_user') is True and not entry.get('reference_sources')):
                raise ValueError('download_access_denied')
            if meta.get('course_id') not in (None, int(entry['scope'][7:])) or meta.get('context_id') not in (None, int(entry['scope'][7:])):
                raise ValueError('download_file_unavailable')
            size = meta.get('size')
            if type(size) is not int or size < 0:
                raise ValueError('download_file_unavailable')
            if size > self.MAX_BYTES:
                raise ValueError('download_too_large')
            revision = version(meta)
            if entry.get('version') is not None and entry['version'] != revision:
                raise ValueError('download_version_changed')
            from platform_compat import fit_path_for_windows, verify_safe_tree_windows
            parent_dir = self.wb.root / 'courses' / entry['scope'] / 'files' / entry['file_id'] / revision
            target = fit_path_for_windows(parent_dir, safe(meta.get('display_name') or meta.get('filename') or 'file'), reserve_suffix_units=44)
            verify_safe_tree_windows(parent_dir)
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
            except OSError:
                raise ValueError('download_disk_write_failed') from None
            verify_safe_tree_windows(parent_dir)
            tmp = target.with_name(target.name + '.part-' + uuid.uuid4().hex)
            url, host = checked_url(meta.get('url'))
            same_origin_first_hop = urlsplit(url).netloc.lower() == urlsplit(client.origin).netloc.lower()
            seen = set(); digest = hashlib.sha256(); count = 0; magic = b''
            publish('正在获取 ' + entry['name'] + '…')
            for hop in range(7):
                check()
                if url in seen:
                    raise ValueError('download_redirect_limit')
                seen.add(url)
                if client.used >= client.budget - 1:
                    raise ValueError('read_scope_exhausted')
                client.used += 1
                req = (client.api.request(url, boundary=lambda req: req)
                       if (hop == 0 and same_origin_first_hop)
                       else Request(url, headers={'User-Agent': 'CampusKeep/1.0'}))
                try:
                    with manual_network(), transport.open(req, timeout=30) as response:
                        if response.status in (301, 302, 303, 307, 308):
                            url, host = checked_url(response.headers.get('Location'), url)
                            continue
                        if response.status == 401:
                            raise ValueError('canvas_auth_failed')
                        if response.status in (403, 404):
                            raise ValueError('download_access_denied')
                        if response.status == 429:
                            raise ValueError('canvas_rate_limited')
                        if response.status != 200:
                            raise ValueError('canvas_read_failed')
                        if 'text/html' in response.headers.get('Content-Type', '').lower() and 'text/html' not in str(meta.get('content-type', '')):
                            raise ValueError('download_content_invalid')
                        try:
                            output = tmp.open('xb')
                        except OSError:
                            raise ValueError('download_disk_write_failed') from None
                        with output:
                            while True:
                                check(); block = response.read(65536)
                                if not block:
                                    break
                                count += len(block)
                                if count > size or count > self.MAX_BYTES:
                                    raise ValueError('download_size_mismatch')
                                magic = (magic + block)[:64]; digest.update(block)
                                try:
                                    output.write(block)
                                except OSError:
                                    raise ValueError('download_disk_write_failed') from None
                            try:
                                output.flush(); os.fsync(output.fileno())
                            except OSError:
                                raise ValueError('download_disk_write_failed') from None
                        if count != size:
                            raise ValueError('download_size_mismatch')
                        if str(meta.get('filename', '')).lower().endswith('.pdf') and not self._is_valid_pdf_prefix(magic):
                            raise ValueError('download_content_invalid')
                        break
                except TimeoutError:
                    raise ValueError('download_expired') from None
                except OSError as net_err:
                    import ssl as _ssl
                    if isinstance(net_err, _ssl.SSLError):
                        raise ValueError('download_ssl_error') from None
                    raise ValueError('canvas_network_failed') from None
                except Exception as net_err:
                    import http.client as _hc
                    if isinstance(net_err, _hc.HTTPException):
                        raise ValueError('canvas_network_failed') from None
                    raise
            else:
                raise ValueError('download_redirect_limit')
            check()
            if verify_principal:
                if client.get('/api/v1/users/self/profile')['data'].get('id') != principal:
                    raise ValueError('account_changed')
            with self.wb.lock:
                verify_safe_tree_windows(parent_dir)
                original_target = target
                while True:
                    try:
                        os.link(tmp, target)
                        break
                    except FileExistsError:
                        target = self._recovered_target(original_target, fit_path_for_windows, uuid.uuid4().hex)
                tmp.unlink(); tmp = None
                created_target = target
                store = Store(self.wb.root)
                try:
                    store.db.execute('BEGIN IMMEDIATE')
                    store.ingest(entry['scope'], 'files', [meta], 'file-' + uuid.uuid4().hex, observed_at=now(), complete=False, commit=False)
                    store.db.execute('INSERT OR REPLACE INTO downloads VALUES(?,?,?,?,?)', (entry['scope'], entry['file_id'], revision, str(target), digest.hexdigest()))
                    store.db.commit()
                except BaseException:
                    store.db.rollback()
                    try:
                        created_target.unlink(missing_ok=True)
                    except OSError:
                        pass
                    raise
                finally:
                    store.db.close()
                catalog = Catalog(self.wb.root, client.origin)
                if catalog.status != 'READY':
                    raise ValueError('local_files_unavailable')
                from local_files import opaque
                file_key = opaque(entry['scope'], entry['file_id'], revision)
                with catalog.open_verified(file_key, verify_fresh=False):
                    pass
            return file_key, count
        finally:
            if tmp is not None:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass

    def run_batch(self, entries, client=None, transport=None):
        """后台顺序执行批量文件下载，自动轮换只读会话、对瞬时网络抖动做有界重试，并节流持久化状态。"""
        import time
        from c1_redirects import PinnedTransport
        state = self.state()
        injected_client = client is not None
        done = 0; failed = 0; total_bytes = 0
        last_save_at = [0.0]

        def safe_save(force=False):
            now_m = time.monotonic()
            if not force and (now_m - last_save_at[0]) < 0.8:
                return
            self._trim_file_statuses(state)
            try:
                self.save(state)
                last_save_at[0] = now_m
            except OSError:
                pass

        try:
            client = client or self.desktop.read_client(budget=140)
            transport = transport or PinnedTransport()
            principal = client.get('/api/v1/users/self/profile')['data'].get('id')
            if type(principal) is not int:
                raise ValueError('invalid_profile')

            def rotate_client():
                nonlocal client
                try:
                    client.close()
                except Exception:
                    pass
                client = self.desktop.read_client(budget=140)
                if client.get('/api/v1/users/self/profile')['data'].get('id') != principal:
                    raise ValueError('account_changed')

            for idx, entry in enumerate(entries, 1):
                if getattr(self.wb, 'closed', False):
                    break
                if not injected_client and (
                    client.used >= max(10, client.budget - 12)
                    or time.monotonic() >= getattr(client, 'expires', float('inf')) - 60
                ):
                    rotate_client()
                state['key'] = entry['key']
                state['batch'] = {'total': len(entries), 'done': done, 'failed': failed, 'current_name': entry['name']}
                state.setdefault('files', {})[entry['key']] = {'status': 'running', 'message': f'正在获取 ({idx}/{len(entries)})'}

                def publish(msg, _idx=idx):
                    state.update(message=f'[{_idx}/{len(entries)}] {msg}', requests=client.used, bytes=total_bytes)
                    safe_save(force=False)

                publish(f'准备获取 {entry["name"]}…')
                succeeded = False
                last_err = None
                for attempt in range(3):
                    if getattr(self.wb, 'closed', False):
                        break
                    try:
                        should_verify = (idx % 20 == 0) or (idx == len(entries))
                        file_key, count = self._download_single(
                            entry, client, transport, principal, publish, time.monotonic() + 300,
                            verify_principal=should_verify,
                        )
                        done += 1; total_bytes += count
                        state['files'][entry['key']] = {'status': 'success', 'file_key': file_key, 'message': '已保存到本机'}
                        succeeded = True
                        break
                    except Exception as err:
                        last_err = err
                        code = str(err)
                        if code in ('canvas_auth_failed', 'canvas_rate_limited', 'account_changed'):
                            raise
                        if code == 'read_scope_exhausted':
                            if injected_client:
                                raise
                            rotate_client()
                            continue
                        if code in ('canvas_network_failed', 'download_expired', 'download_ssl_error') and attempt < 2:
                            time.sleep(1.5 * (attempt + 1))
                            continue
                        break
                if not succeeded and last_err is not None:
                    import sys as _sys
                    code = str(last_err)
                    print(f'[CampusKeep download_batch_error] type={type(last_err).__name__} code={code}', file=_sys.stderr, flush=True)
                    failed += 1
                    state['files'][entry['key']] = {'status': 'failed', 'message': self.failure(last_err)}
                state['batch'] = {'total': len(entries), 'done': done, 'failed': failed, 'current_name': entry['name']}
                safe_save(force=(idx % 5 == 0 or idx == len(entries) or not succeeded))
            if getattr(self.wb, 'closed', False):
                state.update(
                    status='interrupted',
                    bytes=total_bytes,
                    finished_at=now(),
                    batch={'total': len(entries), 'done': done, 'failed': failed, 'current_name': ''},
                    message=f'应用退出前已保存 {done} 份，下次打开可继续获取剩余课件。',
                )
            else:
                state.update(
                    status='success' if failed == 0 else ('partial' if done > 0 else 'failed'),
                    bytes=total_bytes,
                    finished_at=now(),
                    batch={'total': len(entries), 'done': done, 'failed': failed, 'current_name': ''},
                    message=f'批量下载完成：成功 {done} 份' + (f'，{failed} 份未获取' if failed else '，已全部可离线打开。'),
                )
            safe_save(force=True)
        except Exception as err:
            state.update(
                status='partial' if done > 0 else 'failed',
                bytes=total_bytes,
                finished_at=now(),
                batch={'total': len(entries), 'done': done, 'failed': failed, 'current_name': ''},
                message=f'已保存 {done} 份后中止：{self.failure(err)}' if done > 0 else self.failure(err),
            )
            safe_save(force=True)
        finally:
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass

    @staticmethod
    def failure(error):
        return {
            'download_too_large': '文件超过本次 256 MB 获取上限，请在 Canvas 获取。',
            'download_size_mismatch': '文件传输不完整，未保存为可用文件。请重新确认后获取。',
            'download_content_invalid': 'Canvas 返回的内容不是预期文件，未保存。请在 Canvas 确认访问权限。',
            'download_redirect_limit': '文件跳转次数超过本次上限，请在 Canvas 打开。',
            'download_version_changed': '文件版本已变化，本次未获取新版本。请返回资料列表重新核对并确认。',
            'download_file_unavailable': '当前文件信息无法确认，请更新课程目录或打开 Canvas。',
            'download_access_denied': 'Canvas 暂未允许获取这个文件，请在 Canvas 确认权限。',
            'download_expired': '本次获取超时，未保存为可用文件。请检查网络或代理后重试。',
            'download_ssl_error': '下载连接证书校验未通过，请检查网络代理或系统时间后重试。',
            'dns_non_public': '文件下载域名解析到了受限内网地址，请检查 VPN/代理设置后重试。',
            'redirect_url_invalid': 'Canvas 返回的下载地址格式异常，请在 Canvas 网页端直接下载。',
            'download_disk_write_failed': '本机磁盘写入失败（可能空间不足、目录权限受限或被杀毒软件占用），请检查后重试。',
            'local_path_too_long': '本机数据目录路径过长（超出 Windows 260 字符限制），请将数据目录移至较短路径后重试。',
            'local_files_unavailable': '本机文件目录暂不可读取，校验尚未完成；现有文件保留。请稍后重新查看本机状态。',
            'local_file_not_found': '本机文件身份暂无法确认，校验尚未完成；现有文件保留。请重新核对本机资料。',
            'local_file_changed': '本机文件或目录绑定在校验时发生变化；现有文件保留，暂未通过本机校验。请重新核对本机资料。',
        }.get(str(error), DesktopSync.failure(error))

    def run(self, entry, client=None, transport=None):
        import hashlib, http.client, os, ssl, sys, time
        from urllib.parse import urlsplit
        from urllib.request import Request
        from local_files import version, Catalog
        from sync import safe
        from c1_live import DesktopReadClient
        from c1_redirects import PinnedTransport, checked_url
        from rc_runtime import manual_network
        state = self.state(); tmp = None
        client = client or self.desktop.read_client(budget=10)
        transport = transport or PinnedTransport()
        deadline = time.monotonic() + 300
        def check():
            if time.monotonic() >= deadline: raise ValueError('download_expired')
        def publish(message):
            state.update(message=message, requests=client.used)
            state['files'][entry['key']].update(status=state['status'], message=message)
            self.save(state)
        try:
            principal = client.get('/api/v1/users/self/profile')['data'].get('id')
            if type(principal) is not int: raise ValueError('invalid_profile')
            meta = client.get('/api/v1/courses/' + entry['scope'][7:] + '/files/' + entry['file_id'])['data']
            if (type(meta) is not dict or str(meta.get('id')) != entry['file_id'] or meta.get('locked_for_user') is True
                    or meta.get('hidden_for_user') is True and not entry.get('reference_sources')):
                raise ValueError('download_access_denied')
            # Canvas permits "only available with a link" files: hidden in the
            # course directory, explicitly linked by the teacher. The exact
            # source association admits that path; locked files still refuse,
            # and the normal authenticated file response enforces access.
            if meta.get('course_id') not in (None, int(entry['scope'][7:])) or meta.get('context_id') not in (None, int(entry['scope'][7:])):
                raise ValueError('download_file_unavailable')
            size = meta.get('size')
            if type(size) is not int or size < 0: raise ValueError('download_file_unavailable')
            if size > self.MAX_BYTES: raise ValueError('download_too_large')
            revision = version(meta)
            if entry.get('version') is not None and entry['version'] != revision:
                raise ValueError('download_version_changed')
            from platform_compat import fit_path_for_windows, verify_safe_tree_windows
            parent_dir = self.wb.root / 'courses' / entry['scope'] / 'files' / entry['file_id'] / revision
            target = fit_path_for_windows(parent_dir, safe(meta.get('display_name') or meta.get('filename') or 'file'), reserve_suffix_units=44)
            verify_safe_tree_windows(parent_dir)
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
            except OSError:
                raise ValueError('download_disk_write_failed') from None
            verify_safe_tree_windows(parent_dir)
            tmp = target.with_name(target.name + '.part-' + uuid.uuid4().hex)
            # Start with the fresh exact-file URL from Canvas. Redirects carry
            # no Canvas credentials, even when they return to the same origin.
            url, host = checked_url(meta.get('url'))
            same_origin_first_hop = urlsplit(url).netloc.lower() == urlsplit(client.origin).netloc.lower()
            seen = set(); digest = hashlib.sha256(); count = 0; magic = b''
            publish('正在获取 ' + entry['name'] + '…')
            for hop in range(7):
                check()
                if url in seen: raise ValueError('download_redirect_limit')
                seen.add(url)
                if client.used >= client.budget - 1: raise ValueError('read_scope_exhausted')
                client.used += 1
                req = (client.api.request(url, boundary=lambda req: req)
                       if (hop == 0 and same_origin_first_hop)
                       else Request(url, headers={'User-Agent': 'CampusKeep/1.0'}))
                try:
                    with manual_network(), transport.open(req, timeout=30) as response:
                        if response.status in (301, 302, 303, 307, 308):
                            url, host = checked_url(response.headers.get('Location'), url)
                            continue
                        if response.status == 401: raise ValueError('canvas_auth_failed')
                        if response.status in (403, 404): raise ValueError('download_access_denied')
                        if response.status == 429: raise ValueError('canvas_rate_limited')
                        if response.status != 200: raise ValueError('canvas_read_failed')
                        if 'text/html' in response.headers.get('Content-Type', '').lower() and 'text/html' not in str(meta.get('content-type', '')):
                            raise ValueError('download_content_invalid')
                        try:
                            output = tmp.open('xb')
                        except OSError:
                            raise ValueError('download_disk_write_failed') from None
                        with output:
                            while True:
                                check(); block = response.read(65536)
                                if not block: break
                                count += len(block)
                                if count > size or count > self.MAX_BYTES: raise ValueError('download_size_mismatch')
                                magic = (magic + block)[:64]; digest.update(block)
                                try:
                                    output.write(block)
                                except OSError:
                                    raise ValueError('download_disk_write_failed') from None
                            try:
                                output.flush(); os.fsync(output.fileno())
                            except OSError:
                                raise ValueError('download_disk_write_failed') from None
                        if count != size: raise ValueError('download_size_mismatch')
                        if str(meta.get('filename', '')).lower().endswith('.pdf') and not self._is_valid_pdf_prefix(magic):
                            raise ValueError('download_content_invalid')
                        break
                except TimeoutError:
                    raise ValueError('download_expired') from None
                except ssl.SSLError:
                    raise ValueError('download_ssl_error') from None
                except (OSError, http.client.HTTPException):
                    raise ValueError('canvas_network_failed') from None
            else: raise ValueError('download_redirect_limit')
            check()
            if client.get('/api/v1/users/self/profile')['data'].get('id') != principal: raise ValueError('account_changed')
            with self.wb.lock:
                # Preserve local edits, following the existing sync downloader.
                verify_safe_tree_windows(parent_dir)
                original_target = target
                while True:
                    try:
                        os.link(tmp, target)
                        break
                    except FileExistsError:
                        target = self._recovered_target(original_target, fit_path_for_windows, uuid.uuid4().hex)
                tmp.unlink(); tmp = None
                created_target = target
                store = Store(self.wb.root)
                try:
                    store.db.execute('BEGIN IMMEDIATE')
                    store.ingest(entry['scope'], 'files', [meta], 'file-' + uuid.uuid4().hex, observed_at=now(), complete=False, commit=False)
                    store.db.execute('INSERT OR REPLACE INTO downloads VALUES(?,?,?,?,?)', (entry['scope'], entry['file_id'], revision, str(target), digest.hexdigest()))
                    store.db.commit()
                except BaseException:
                    store.db.rollback()
                    try:
                        created_target.unlink(missing_ok=True)
                    except OSError:
                        pass
                    raise
                finally: store.db.close()
                catalog = Catalog(self.wb.root, client.origin)
                if catalog.status != 'READY': raise ValueError('local_files_unavailable')
                current = next((e for e in catalog.entries if e['scope'] == entry['scope'] and e['file_id'] == entry['file_id']), None)
                if current is None: raise ValueError('local_file_not_found')
                with catalog.open_verified(current['key']): pass
            state.update(status='success', bytes=count, finished_at=now(), file_key=current['key'])
            state['files'][entry['key']].update(file_key=current['key'])
            publish('已保存到本机，可离线打开。')
        except Exception as error:
            print(f'[CampusKeep download_error] type={type(error).__name__} code={error}', file=sys.stderr, flush=True)
            state.update(status='failed', finished_at=now())
            try:
                publish(self.failure(error))
            except OSError:
                pass
        finally:
            if tmp is not None:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
            client.close()
