import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import ui_preferences as prefs
from workbench_server import Handler


class Preferences(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir='/private/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.addCleanup(patch.stopall)
        patch('ui_preferences.base_dir', return_value=self.root).start()
        self.path = self.root / prefs.FILE
        self.values = dict(prefs.DEFAULTS, news_initial_count=20, timeline_initial_count=10, timeline_highlights_only=True)

    def save(self, values=None, revision=None):
        return prefs.save({'values': self.values if values is None else values,
                           'revision': prefs.snapshot()['revision'] if revision is None else revision})

    def test_defaults_read_has_no_writes(self):
        self.assertEqual(prefs.snapshot()['values'], prefs.DEFAULTS)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_legacy_read_normalizes_without_migrating_or_writing(self):
        legacy = {k: v for k, v in self.values.items() if k != 'module_visibility'}
        raw = json.dumps({'schema_version': 1, 'values': legacy})
        self.path.write_text(raw)
        self.assertEqual(prefs.snapshot()['values']['module_visibility'], prefs.MODULE_DEFAULTS)
        self.assertEqual(self.path.read_text(), raw)

    def test_legacy_client_save_preserves_explicit_module_choices(self):
        modules = dict(prefs.MODULE_DEFAULTS, classroom=True, files=False)
        self.save(dict(self.values, module_visibility=modules))
        legacy = {k: v for k, v in self.values.items() if k != 'module_visibility'}
        legacy['news_initial_count'] = 30
        self.save(legacy)
        self.assertEqual(prefs.snapshot()['values']['module_visibility'], modules)

    def test_module_shape_and_bool_validation_preserve_previous_file(self):
        self.save(); before = self.path.read_bytes()
        for modules in ({}, dict(prefs.MODULE_DEFAULTS, files=1),
                        dict(prefs.MODULE_DEFAULTS, plugin=True), None):
            with self.assertRaises(ValueError): self.save(dict(self.values, module_visibility=modules))
            self.assertEqual(self.path.read_bytes(), before)

    def test_atomic_save_reloads_and_private_permissions(self):
        result = self.save()
        self.assertEqual(result, prefs.snapshot())
        self.assertEqual(result['values'], self.values)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual({p.name for p in self.root.iterdir()}, {prefs.FILE,prefs.FILE+'.lock'})

    def test_missing_app_directory_save_creates_one_root(self):
        with patch('ui_preferences.base_dir',return_value=self.root/'application'):
            self.assertEqual(prefs.snapshot()['status'],'DEFAULT')
            self.assertFalse((self.root/'application').exists())
            self.save()
            self.assertEqual(prefs.snapshot()['values'],self.values)

    def test_each_type_range_and_unknown_key_rejected_preserving_bytes(self):
        self.save();before=self.path.read_bytes()
        bad=[None,[],{},dict(self.values,secret='SECRET-CANARY')]
        for key in ('news_initial_count','timeline_initial_count'):
            bad.extend(dict(self.values,**{key:v}) for v in (True,False,'20',20.5,9,101,None))
        bad.extend(dict(self.values,timeline_highlights_only=v) for v in (0,1,'false',None))
        for values in bad:
            with self.subTest(values=values),self.assertRaises(ValueError):prefs.save({'values':values,'revision':prefs.snapshot()['revision']})
            self.assertEqual(self.path.read_bytes(),before)

    def test_payload_shape_and_revision_required(self):
        for value in ([],None,{}, {'values':self.values}, {'values':self.values,'revision':False}, {'values':self.values,'revision':'missing','path':'/etc/passwd'}):
            with self.subTest(value=value),self.assertRaises(ValueError):prefs.save(value)
        self.assertFalse(self.path.exists())

    def test_stale_browser_revision_rejected(self):
        self.save(revision='missing');before=self.path.read_bytes()
        with self.assertRaisesRegex(ValueError,'preferences_conflict'):self.save(prefs.DEFAULTS,'missing')
        self.assertEqual(self.path.read_bytes(),before)

    def test_replace_failure_rolls_back_and_cleans_temp(self):
        self.save();before=self.path.read_bytes()
        with patch('ui_preferences.os.replace',side_effect=OSError('PRIVATE-ERROR')):
            with self.assertRaisesRegex(ValueError,'^preferences_unavailable$'):self.save(prefs.DEFAULTS)
        self.assertEqual(self.path.read_bytes(),before)
        self.assertFalse(any(p.name.startswith('.') for p in self.root.iterdir()))

    def test_flush_failure_rolls_back(self):
        self.save();before=self.path.read_bytes()
        with patch('ui_preferences.os.fsync',side_effect=OSError('PRIVATE-ERROR')):
            with self.assertRaises(ValueError):self.save(prefs.DEFAULTS)
        self.assertEqual(self.path.read_bytes(),before)

    def test_corrupt_wrong_shape_and_secret_canary_never_returned_or_overwritten(self):
        for raw in ('not json SECRET-CANARY','[]','null','{"secret":"SECRET-CANARY"}',json.dumps({'schema_version':True,'values':self.values}),json.dumps({'schema_version':1,'values':dict(self.values,secret='SECRET-CANARY')}),'x'*4097):
            self.path.write_text(raw)
            result=prefs.snapshot()
            self.assertEqual(result['status'],'UNKNOWN');self.assertFalse(result['writable'])
            self.assertNotIn('SECRET-CANARY',json.dumps(result))
            with self.assertRaises(ValueError):self.save(revision='missing')
            self.assertEqual(self.path.read_text(),raw)

    def test_nonregular_and_alias_destinations_fail_closed(self):
        target=self.root/'target';target.write_text('SECRET-CANARY')
        for kind in ('symlink','hardlink','directory','fifo'):
            if kind=='symlink':self.path.symlink_to(target)
            elif kind=='hardlink':os.link(target,self.path)
            elif kind=='directory':self.path.mkdir()
            else:os.mkfifo(self.path)
            self.assertEqual(prefs.snapshot()['status'],'UNKNOWN')
            with self.assertRaises(ValueError):self.save(revision='missing')
            self.path.rmdir() if kind=='directory' else self.path.unlink()
        self.assertEqual(target.read_text(),'SECRET-CANARY')

    def test_aliased_and_writable_app_root_rejected(self):
        alias=self.root/'alias';alias.symlink_to(self.root,target_is_directory=True)
        with patch('ui_preferences.base_dir',return_value=alias):
            self.assertEqual(prefs.snapshot()['status'],'UNKNOWN')
            with self.assertRaises(ValueError):self.save(revision='missing')
        self.root.chmod(0o777)
        self.assertEqual(prefs.snapshot()['status'],'UNKNOWN')
        with self.assertRaises(ValueError):self.save(revision='missing')

    def test_lock_alias_rejected(self):
        target=self.root/'secret';target.write_text('SECRET-CANARY')
        (self.root/(prefs.FILE+'.lock')).symlink_to(target)
        with self.assertRaises(ValueError):self.save()
        self.assertEqual(target.read_text(),'SECRET-CANARY')
        self.assertFalse(self.path.exists())

    def test_integrations_config_and_credentials_never_opened(self):
        config=self.root/'config.json';config.write_text('SECRET-CANARY')
        with patch('settings.load_config',side_effect=AssertionError('no config')),patch('subprocess.run',side_effect=AssertionError('no process')),patch('socket.create_connection',side_effect=AssertionError('no network')):
            self.save();result=prefs.snapshot()
        self.assertNotIn('SECRET-CANARY',json.dumps(result));self.assertNotIn(str(self.root),json.dumps(result))
        self.assertEqual(config.read_text(),'SECRET-CANARY')

    def request(self, payload=None, origin='http://127.0.0.1:18474', token='synthetic-nonce', valid=True, path='/api/preferences', raw=None):
        h=Handler.__new__(Handler);h.path=path
        h.server=SimpleNamespace(wb=SimpleNamespace(token='synthetic-nonce'))
        raw=json.dumps(payload).encode() if raw is None else raw
        h.headers={'Host':'127.0.0.1:18474','Origin':origin,'X-Canvas-Study-Token':token,'Content-Length':str(len(raw))}
        h.rfile=io.BytesIO(raw);h.reply=lambda *args:args;h.valid_host=lambda:valid
        return Handler.do_POST(h)

    def test_router_authenticated_write_and_reload(self):
        code,result=self.request({'values':self.values,'revision':'missing'})
        self.assertEqual(code,200);self.assertEqual(result,prefs.snapshot())
        h=Handler.__new__(Handler);h.path='/api/preferences';h.server=SimpleNamespace(wb=None);h.valid_host=lambda:True;h.reply=lambda *args:args
        self.assertEqual(Handler.do_GET(h),(200,result))

    def test_router_host_origin_and_nonce_block_writes(self):
        payload={'values':self.values,'revision':'missing'}
        for options in ({'valid':False},{'origin':'https://elsewhere.example'},{'token':'wrong'}):
            self.assertEqual(self.request(payload,**options)[0],403)
        self.assertFalse(self.path.exists())

    def test_router_invalid_json_shape_and_utf8_sanitized(self):
        for raw in (b'[]',b'null',b'{SECRET-CANARY',b'\xff\xff',b'x'*4097):
            code,result=self.request(raw=raw)
            self.assertEqual(code,400)
            self.assertNotIn('SECRET-CANARY',json.dumps(result))
        self.assertFalse(self.path.exists())

    def test_two_concurrent_writers_one_conflicts(self):
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            def attempt(count):
                try:self.save(dict(self.values,news_initial_count=count),'missing');return 'saved'
                except ValueError as e:return str(e)
            results=list(pool.map(attempt,(20,40)))
        self.assertEqual(sorted(results),['preferences_conflict','saved'])
        self.assertIn(prefs.snapshot()['values']['news_initial_count'],(20,40))
