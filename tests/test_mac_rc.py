"""Small acceptance checks for the new RC boundary, no provider or native calls."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SRC = Path(__file__).resolve().parents[1]/'src'

class RCBoundary(unittest.TestCase):
    def probe(self, code):
        with tempfile.TemporaryDirectory(prefix='campuskeep-rc-check-', dir=os.path.realpath(tempfile.gettempdir())) as tmp:
            private=Path(tmp);(private/'data').mkdir(mode=0o700)
            config=private/'config.json'
            config.write_text(json.dumps({'rc_offline':True,'data_root':str(private/'data')}));config.chmod(0o600)
            prefix = f"import sys,os;sys.path.insert(0,{str(SRC)!r});sys.argv=['rc','--root',{str(private/'data')!r}];os.environ['CAMPUSKEEP_CONFIG']={str(config)!r}\nfrom rc_runtime import activate\nprivate=activate()\n"
            result=subprocess.run([sys.executable,'-I','-B','-c',prefix+code],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            return result.stdout.strip()

    def test_external_socket_denied_before_wire(self):
        self.assertEqual(self.probe("import socket\ntry: socket.socket().connect(('192.0.2.1',443))\nexcept PermissionError: print('DENIED')"),'DENIED')

    def test_credential_process_denied(self):
        self.assertEqual(self.probe("import subprocess\ntry: subprocess.run(['/usr/bin/security','help'])\nexcept PermissionError: print('DENIED')"),'DENIED')

    def test_database_escape_denied(self):
        outside = os.path.realpath(tempfile.gettempdir()) + '/not-rc.sqlite3'
        self.assertEqual(self.probe(f"import sqlite3\ntry: sqlite3.connect({outside!r})\nexcept PermissionError: print('DENIED')"),'DENIED')

    def test_absolute_write_denied(self):
        outside = os.path.realpath(tempfile.gettempdir()) + '/not-rc-output'
        self.assertEqual(self.probe(f"try: open({outside!r},'w')\nexcept PermissionError: print('DENIED')"),'DENIED')

    def test_dirfd_escape_denied(self):
        outside_dir = os.path.realpath(tempfile.gettempdir())
        self.assertEqual(self.probe(f"fd=os.open({outside_dir!r},os.O_RDONLY|os.O_DIRECTORY)\ntry: os.open('not-rc-output',os.O_WRONLY|os.O_CREAT,0o600,dir_fd=fd)\nexcept PermissionError: print('DENIED')\nfinally: os.close(fd)"),'DENIED')

    def test_existing_atomic_preferences_work(self):
        self.assertEqual(self.probe("import ui_preferences\np=ui_preferences.snapshot()\nv=p['values'];v['module_visibility']['news']=False\nui_preferences.save({'revision':p['revision'],'values':v})\nprint(ui_preferences.snapshot()['values']['module_visibility']['news'])"),'False')

    def test_production_read_denied(self):
        self.assertEqual(self.probe("try: open(os.path.expanduser('~/Library/Application Support/CampusKeep/config.json'))\nexcept PermissionError: print('DENIED')"),'DENIED')

    def test_unindexed_pdf_inside_rc_root_denied(self):
        self.assertEqual(self.probe("import subprocess\np=private/'data/courses/orphan.pdf';p.parent.mkdir();p.write_bytes(b'%PDF-fixture')\ntry: subprocess.run(['/usr/bin/open',str(p)])\nexcept PermissionError: print('DENIED')"),'DENIED')

    def test_non_pdf_native_dispatch_denied(self):
        self.assertEqual(self.probe("import subprocess\ntry: subprocess.run(['/usr/bin/open','https://example.invalid'])\nexcept PermissionError: print('DENIED')"),'DENIED')

# Reuse the established Catalog fixture rather than invent a second index model.
from test_local_files import LocalFiles as _LocalFiles
from unittest.mock import patch
from types import SimpleNamespace
import threading

class RCLocalDispatch(unittest.TestCase):
    setUp = _LocalFiles.setUp
    object = _LocalFiles.object
    download = _LocalFiles.download
    catalog = _LocalFiles.catalog

    def workbench(self):
        from rc_runtime import configure
        wb = SimpleNamespace(root=self.root, lock=threading.RLock(), overview=lambda:{},
            settings_overview=lambda:{}, action=lambda body:{'original':True})
        configure(wb)
        return wb

    def test_reveal_and_parent_use_exact_verified_file(self):
        from rc_runtime import check_launch, _launch
        key=self.catalog().entries[0]['key'];wb=self.workbench();seen=[]
        def run(argv, **kw):
            check_launch(argv[0], argv)
            outside_dir = os.path.realpath(tempfile.gettempdir())
            with self.assertRaises(PermissionError):check_launch(argv[0], [argv[0], outside_dir])
            seen.append(argv);return SimpleNamespace(returncode=0)
        with patch('rc_runtime.subprocess.run', side_effect=run):
            for action in ('reveal_local_file','open_local_folder'):
                self.assertEqual(wb.action({'action':action,'key':key})['status'],'OPEN_REQUESTED')
        self.assertEqual(seen, [['/usr/bin/open','-R',str(self.path)], ['/usr/bin/open',str(self.path.parent)]])
        self.assertIsNone(_launch.capability)

    def test_missing_changed_unknown_extra_path_and_executable_refused(self):
        wb=self.workbench();key=self.catalog().entries[0]['key']
        with patch('rc_runtime.subprocess.run') as run:
            for body in ({'action':'open_local_file','key':key},
                         {'action':'open_local_folder','key':'unknown'},
                         {'action':'reveal_local_file','key':key,'path':os.path.realpath(tempfile.gettempdir())},
                         {'action':'open','kind':'recordings'}, {'action':'sync'}):
                with self.assertRaises(ValueError):wb.action(body)
            self.path.write_bytes(b'changed')
            with self.assertRaises(ValueError):wb.action({'action':'reveal_local_file','key':key})
            self.path.unlink()
            with self.assertRaises(ValueError):wb.action({'action':'open_local_folder','key':key})
            run.assert_not_called()

    def test_pdf_and_deck_dispatch_holds_verified_descriptor(self):
        wb=self.workbench();key=self.catalog().entries[0]['key']
        # The fixture filename is renamed and its metadata/version rebuilt exactly.
        self.db.execute('DELETE FROM objects');self.db.execute('DELETE FROM downloads');self.db.commit()
        self.body['filename']='lab.pdf';self.body['display_name']='lab.pdf'
        from local_files import version
        self.revision=version(self.body);self.path=self.root/'courses/course_42/files/7'/self.revision/'lab.pdf'
        self.path.parent.mkdir(parents=True);self.path.write_bytes(b'fixture')
        self.object('course_42','files','7',self.body);self.download();key=self.catalog().entries[0]['key']
        wb.deck_file=lambda key:self.catalog().open_verified(key)
        def run(argv, **kw):
            from rc_runtime import check_launch
            check_launch(argv[0],argv);return SimpleNamespace(returncode=0)
        with patch('rc_runtime.subprocess.run',side_effect=run):
            self.assertEqual(wb.action({'action':'open_local_file','key':key})['status'],'OPEN_REQUESTED')
            self.assertEqual(wb.action({'action':'open','kind':'deck','key':key})['status'],'OPEN_REQUESTED')

    def test_replaced_path_rejected_at_dispatch(self):
        from rc_runtime import dispatch_verified
        key=self.catalog().entries[0]['key']
        with self.catalog().open_verified(key) as verified:
            self.path.rename(self.path.with_suffix('.old'));self.path.write_bytes(b'fixture')
            with patch('rc_runtime.subprocess.run') as run:
                with self.assertRaises(ValueError):dispatch_verified(verified,'reveal_local_file')
                run.assert_not_called()

del _LocalFiles

if __name__=='__main__':unittest.main()
