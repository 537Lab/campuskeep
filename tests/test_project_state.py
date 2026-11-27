"""Schema and scoped staleness checks using isolated synthetic files."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from validate_project_state import validate, STATE_PATH
ROOT=Path(__file__).resolve().parents[1]

class ProjectState(unittest.TestCase):
    def test_live_state_shape_and_scoped_hash_drift(self):
        state=json.loads((ROOT/STATE_PATH).read_text())
        fact=copy.deepcopy(state['capabilities'][0])
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            for evidence in fact['evidence']:
                target=root/evidence['path'];target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes((ROOT/evidence['path']).read_bytes())
            state['project']['repo_path']=str(root);state['capabilities']=[fact]
            target=root/STATE_PATH;target.parent.mkdir(parents=True,exist_ok=True)
            target.write_text(json.dumps(state))
            out=validate(root)
            self.assertEqual(out['schema'],'PASS')
            (root/fact['evidence'][0]['path']).write_text('changed')
            self.assertEqual(validate(root)['facts'][fact['id']]['status'],'STALE')
            self.assertEqual(json.loads(target.read_text())['capabilities'][0]['status'],fact['status'])

    def test_invalid_status_missing_evidence_and_non_object_rejected(self):
        template=json.loads((ROOT/STATE_PATH).read_text())
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);p=root/STATE_PATH;p.parent.mkdir(parents=True)
            for value in ([],dict(template,schema_version=99)):
                p.write_text(json.dumps(value))
                with self.assertRaises(ValueError):validate(root)
            for change in ({'status':'ok'},{'status':'VERIFIED','evidence':[]},{'verified_at':'2026-01-01'}):
                state=copy.deepcopy(template);state['capabilities'][0].update(change);p.write_text(json.dumps(state))
                with self.assertRaises(ValueError):validate(root)
