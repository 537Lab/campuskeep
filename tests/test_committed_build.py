"""Build from captured Git objects and distinguish evidence from build changes."""
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import develop


class CommittedBuild(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/'repo';self.root.mkdir()
        self.run_git('init','-q')
        self.original={
            'src/app.py':b'print("committed service")\n',
            'src/web/app.js':b'console.log("committed page");\n',
            'macos/main.swift':b'// committed host\n',
            'config/channels.json':b'{"version":"test"}\n',
            'tools/develop.py':b'# committed builder\n',
            'docs/development.md':b'Local developer instructions.\n',
            '.gitignore':b'*.sqlite3\n.DS_Store\n*.pyc\n',
        }
        self.original.update({'docs/'+name:('Packaged '+name+'\n').encode() for name in develop.SERVICE_DOCS})
        for name,data in self.original.items():
            target=self.root/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
        self.commit=self.commit_all('initial fixture')
        repository=patch.object(develop,'REPO',self.root)
        repository.start();self.addCleanup(repository.stop)

    def run_git(self,*args):
        return subprocess.check_output(['git',*args],cwd=self.root,text=True).strip()

    def commit_all(self,message):
        self.run_git('add','--all')
        self.run_git('-c','user.name=Build Test','-c','user.email=build-test@example.invalid',
                     '-c','commit.gpgsign=false','commit','-q','-m',message)
        return self.run_git('rev-parse','HEAD')

    def release_check(self):
        with patch.object(develop,'verify_app',return_value={'ok':True,'commit':self.commit}):
            return develop.release_check('beta')

    def test_staging_uses_captured_source_and_docs_without_local_files(self):
        (self.root/'src/app.py').write_text('local unfinished edit\n')
        (self.root/'docs/privacy.md').write_text('uncommitted document\n')
        (self.root/'src/personal.sqlite3').write_text('private ignored data')
        (self.root/'src/.DS_Store').write_text('local metadata')
        (self.root/'src/untracked.py').write_text('unfinished experiment')
        target=Path(self.tmp.name)/'service'
        inventory=develop.stage_service_sources(self.commit,target)
        expected={'app.py','web/app.js'}|{'docs/'+name for name in develop.SERVICE_DOCS}
        self.assertEqual({p.relative_to(target).as_posix() for p in target.rglob('*') if p.is_file()},expected)
        self.assertEqual((target/'app.py').read_bytes(),self.original['src/app.py'])
        self.assertEqual((target/'docs/privacy.md').read_bytes(),self.original['docs/privacy.md'])
        self.assertEqual(inventory,{name[4:]:hashlib.sha256(data).hexdigest()
                                    for name,data in self.original.items() if name.startswith('src/')})

    def test_documentation_checkpoint_preserves_build_equivalence(self):
        (self.root/'docs/development.md').write_text('Acceptance notes after building.\n')
        head=self.commit_all('record acceptance')
        result=self.release_check()
        self.assertEqual(result['head_commit'],head)
        self.assertTrue(result['source_matches_head'])
        self.assertTrue(result['working_tree_clean'])
        self.assertFalse(result['commit_matches_head'])
        self.assertEqual(result['changed_build_inputs'],[])

    def test_service_native_config_builder_and_packaged_doc_changes_need_rebuild(self):
        for name in ('src/app.py','macos/main.swift','config/channels.json','tools/develop.py','docs/privacy.md'):
            with self.subTest(name=name):
                path=self.root/name;path.write_bytes(path.read_bytes()+b'changed\n')
                self.commit_all('change '+name)
                result=self.release_check()
                self.assertFalse(result['source_matches_head'])
                self.assertIn(name,result['changed_build_inputs'])


if __name__=='__main__':unittest.main()
