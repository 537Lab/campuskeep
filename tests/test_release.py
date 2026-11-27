"""Publication preparation stays local and excludes development-only evidence."""
import subprocess,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from release_audit import scan_bytes,public_path,audit
from prepare_public_source import prepare

class ReleaseTests(unittest.TestCase):
    def test_risk_scanner_reports_categories_without_values(self):
        data=('/Users/'+'private-person/Documents/secret\n'+'sk-'+'A'*40+'\nstudent@'+'private.edu').encode()
        result=scan_bytes(data)
        self.assertEqual(set(result),{'personal_absolute_path','credential_signature','private_email'})
        self.assertNotIn('private-person',str(result))
        self.assertFalse(scan_bytes(b'/Users/example/Documents notifications@example.edu'))

    def test_public_paths_exclude_runtime_data_and_migration_evidence(self):
        for path in ('data/state.json','raw/response.json','docs/migration/provenance.json','config.json','src/token.key'):
            self.assertFalse(public_path(path))
        self.assertTrue(public_path('src/sync.py'))
        self.assertTrue(public_path('config.example.json'))

    def test_public_repository_has_clean_history_without_rewriting_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            base=Path(temporary);source=base/'source';source.mkdir()
            def git(*args):return subprocess.check_output(['git','-C',str(source),*args],stderr=subprocess.DEVNULL)
            git('init','--initial-branch=main')
            (source/'README.md').write_text('Synthetic product\n')
            (source/'docs/migration').mkdir(parents=True)
            (source/'docs/migration/provenance.json').write_text('{"source":"/Users/'+'private-person/archive"}\n')
            git('add','.')
            git('-c','user.name=Example','-c','user.email=example@example.invalid','commit','-m','Synthetic source')
            original=git('rev-parse','HEAD')
            self.assertFalse(audit(source)['passed'])
            public=base/'public';result=prepare(source,public)
            self.assertTrue(result['history_audit_passed'])
            self.assertFalse((public/'docs/migration').exists())
            self.assertEqual(git('rev-parse','HEAD'),original)
            self.assertFalse(subprocess.check_output(['git','-C',str(public),'remote']))
            with self.assertRaisesRegex(ValueError,'destination_must_be_new'):prepare(source,public)
