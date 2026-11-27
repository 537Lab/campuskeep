import contextlib, hashlib, json, os, socket, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from workbench_server import writer_lease, service_identity, main

class P0Connection(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir='/private/tmp');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/'data'
    def test_second_writer_rejected_and_release_allows_reopen(self):
        with writer_lease(self.root):
            with self.assertRaisesRegex(RuntimeError,'already_running'):
                with writer_lease(self.root):pass
        with writer_lease(self.root):pass
    def test_symlink_parent_and_lock_rejected(self):
        target=Path(self.temp.name)/'target';target.mkdir()
        self.root.symlink_to(target,target_is_directory=True)
        with self.assertRaises(OSError):
            with writer_lease(self.root):pass
        self.root.unlink();self.root.mkdir()
        (self.root/'.workbench-writer.lock').symlink_to(target/'secret')
        with self.assertRaises(OSError):
            with writer_lease(self.root):pass
        self.assertFalse((target/'secret').exists())
    def test_hardlinked_and_public_locks_rejected(self):
        self.root.mkdir();lock=self.root/'.workbench-writer.lock';lock.write_text('unchanged');lock.chmod(0o600)
        os.link(lock,self.root/'alias')
        with self.assertRaisesRegex(ValueError,'unsafe_workbench_writer_lock'):
            with writer_lease(self.root):pass
        (self.root/'alias').unlink();lock.chmod(0o644)
        with self.assertRaisesRegex(ValueError,'unsafe_workbench_writer_lock'):
            with writer_lease(self.root):pass
        self.assertEqual(lock.read_text(),'unchanged')
    def test_world_writable_root_rejected(self):
        self.root.mkdir();self.root.chmod(0o777)
        with self.assertRaisesRegex(ValueError,'unsafe_workbench_root'):
            with writer_lease(self.root):pass
    def test_occupied_port_does_not_initialize_store(self):
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));sock.listen();port=sock.getsockname()[1]
            with patch('workbench_server.load_config',return_value={'recordings_root':str(self.root/'recordings')}),patch('workbench_server.data_root',return_value=self.root),patch('workbench_server.Workbench') as wb,patch.object(sys,'argv',['server','--root',str(self.root),'--port',str(port),'--no-background']):
                with self.assertRaises(OSError):main()
                wb.assert_not_called();self.assertFalse(self.root.exists())
    def test_identity_exposes_no_paths_tokens_or_config_contents(self):
        config=Path(self.temp.name)/'config.json'
        with patch('workbench_server.config_path',return_value=config),patch('pathlib.Path.read_text',side_effect=AssertionError('no content')):
            identity=service_identity(self.root,True)
        self.assertEqual(set(identity),{'application','protocol','server_sha256','code_resources_sha256','python_sha256','root_identity','config_identity','no_background'})
        self.assertTrue(identity['no_background']);self.assertNotIn(str(self.root),json.dumps(identity))
        self.assertEqual(identity['config_identity'],hashlib.sha256(str(config.resolve()).encode()).hexdigest())

if __name__=='__main__':unittest.main()
