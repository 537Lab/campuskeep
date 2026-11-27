"""Reporter-only regressions using real runner + controlled test assertion failure.
No product source patch, historical matrix, native App, real Canvas or credential access.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
OUT=None


class ReceiptReporterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global OUT
        OUT=None
        old_umask=os.umask(0o077)
        cls.addClassCleanup(os.umask,old_umask)
        configured=os.environ.get('CAMPUSKEEP_RECEIPT_QA_ROOT')
        if configured:
            candidate=Path(configured).resolve()
            candidate.mkdir(parents=True,exist_ok=False)
            OUT=candidate
        else:
            temporary=tempfile.TemporaryDirectory(prefix='ck-verify-receipts-')
            cls.addClassCleanup(temporary.cleanup)
            OUT=Path(temporary.name)

    def command(self, name, *, fail=False, selected=None, aggregate_failure=False):
        assert OUT is not None
        parent=OUT/name
        parent.mkdir()
        target=parent/'runner-output'
        env=dict(os.environ,
                 CAMPUSKEEP_QA_ROOT=str(target),PYTHONDONTWRITEBYTECODE='1')
        env.pop('CAMPUSKEEP_DEADLINE_CASE',None)
        if selected:
            env['CAMPUSKEEP_DEADLINE_CASE']=selected
        if fail:
            # Test-only assertion fault. It only forces failure; it cannot grant PASS.
            hook=parent/'controlled-assertion-failure.cjs'
            hook.write_text("const Module=require('module'),original=Module._load;\n"
                            "Module._load=function(name,...rest){const value=original.call(this,name,...rest);"
                            "if(name!=='assert')return value;return new Proxy(value,{apply(target,self,args){"
                            "if(args[1]==='single date group adds no redundant heading')throw new target.AssertionError({message:'controlled reporter failure',actual:false,expected:true});"
                            "return Reflect.apply(target,self,args)}})};\n")
            env['NODE_OPTIONS']='--require='+str(hook)
        elif aggregate_failure:
            hook=parent/'controlled-aggregate-io-failure.cjs'
            hook.write_text("const fs=require('fs'),original=fs.writeFileSync;let fired=false;\n"
                            "fs.writeFileSync=function(name,data,...rest){if(!fired&&String(name)===process.env.CAMPUSKEEP_QA_ROOT+'/result.json'&&JSON.parse(String(data)).status==='IN_PROGRESS'){fired=true;throw Error('controlled aggregate write failure')}return original.call(this,name,data,...rest)};\n")
            env['NODE_OPTIONS']='--require='+str(hook)
        else:
            env.pop('NODE_OPTIONS',None)
        return parent,target,env

    def execute(self,parent,env):
        run=subprocess.run(['node','tests/check_deadline_groups.cjs'],cwd=ROOT,env=env,
                           capture_output=True,text=True,timeout=60)
        (parent/'command.log').write_text(run.stdout+run.stderr)
        (parent/'command.json').write_text(json.dumps({'exit':run.returncode,'scope':'Reporter contract only; injected failure is expected when enabled'},indent=2))
        return run

    def test_assertion_failure_is_terminal_root_fail_with_current_hashes(self):
        parent,target,env=self.command('assertion-failure',fail=True)
        run=self.execute(parent,env)
        self.assertNotEqual(run.returncode,0)
        self.assertIn('controlled reporter failure',run.stderr)
        root=json.loads((target/'result.json').read_text())
        self.assertEqual(root['status'],'FAIL','root must not retain IN_PROGRESS after failure')
        self.assertEqual(root['failed_scenario'],'future')
        self.assertEqual(root['scenario_count'],len(root['results']))
        self.assertEqual(root['scenario_count'],2,'only mixed pass and controlled future failure may execute')
        self.assertEqual(root['check_count'],sum(len(x['checks']) for x in root['results']))
        failed=json.loads((target/'future/result.json').read_text())
        self.assertEqual(failed['status'],'FAIL')
        for report in (root,failed):
            self.assertEqual(report['source_hashes_start'],report['source_hashes_end'])
            for name,want in report['source_hashes_start'].items():
                self.assertEqual(hashlib.sha256((ROOT/name).read_bytes()).hexdigest(),want)

    def test_existing_output_is_rejected_without_rewriting_old_pass(self):
        parent,target,env=self.command('reuse-old-pass',selected='future')
        target.mkdir()
        sentinel=b'{"status":"PASS","sentinel":"old immutable evidence"}\n'
        (target/'result.json').write_bytes(sentinel)
        run=self.execute(parent,env)
        self.assertNotEqual(run.returncode,0,'existing root must be rejected before browser or fixture launch')
        self.assertIn('EEXIST',run.stderr)
        self.assertEqual((target/'result.json').read_bytes(),sentinel)
        self.assertFalse((target/'future').exists())

    def test_aggregate_write_failure_does_not_duplicate_the_scenario(self):
        parent,target,env=self.command('aggregate-io-failure',selected='future',aggregate_failure=True)
        run=self.execute(parent,env)
        self.assertNotEqual(run.returncode,0)
        self.assertIn('controlled aggregate write failure',run.stderr)
        root=json.loads((target/'result.json').read_text())
        self.assertEqual(root['status'],'FAIL')
        self.assertEqual(root['scenario_count'],1,'one attempted case must not be counted as pass plus failure')
        self.assertEqual(len(root['results']),1)
        self.assertEqual(root['results'][0]['scenario'],'future')
        self.assertEqual(root['results'][0]['status'],'FAIL')
        self.assertEqual(root['check_count'],len(root['results'][0]['checks']))

    def test_existing_verifier_root_is_rejected_without_rewriting_old_report(self):
        assert OUT is not None
        parent=OUT/'reuse-verifier-root'
        parent.mkdir()
        sentinel=b'{"status":"PASS","sentinel":"previous verifier evidence"}\n'
        (parent/'verification.json').write_bytes(sentinel)
        env=dict(os.environ,CAMPUSKEEP_RECEIPT_QA_ROOT=str(parent))
        run=subprocess.run([sys.executable,'-B',str(Path(__file__).resolve()),
                            'ReceiptReporterTests.test_success_reports_one_complete_current_scenario'],
                           cwd=ROOT,env=env,capture_output=True,text=True,timeout=20)
        (OUT/'reuse-verifier-command.log').write_text(run.stdout+run.stderr)
        self.assertNotEqual(run.returncode,0)
        self.assertEqual((parent/'verification.json').read_bytes(),sentinel)
        self.assertFalse((parent/'success').exists())

    def test_success_reports_one_complete_current_scenario(self):
        parent,target,env=self.command('success',selected='future')
        run=self.execute(parent,env)
        self.assertEqual(run.returncode,0,run.stderr)
        root=json.loads((target/'result.json').read_text())
        self.assertEqual(root['status'],'PASS')
        self.assertEqual(root['scenario_count'],1)
        self.assertEqual(len(root['results']),1)
        self.assertEqual(root['check_count'],len(root['results'][0]['checks']))
        self.assertNotIn('failed_scenario',root)
        self.assertEqual(root['source_hashes_start'],root['source_hashes_end'])


if __name__=='__main__':
    names=sys.argv[1:]
    suite=(unittest.defaultTestLoader.loadTestsFromNames(names,module=sys.modules[__name__])
           if names else unittest.defaultTestLoader.loadTestsFromTestCase(ReceiptReporterTests))
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    report={'status':'PASS_REPORTER_ONLY' if result.wasSuccessful() else 'FAIL_REPORTER_ONLY',
            'methods':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),
            'scope':'Controlled reporter negative/positive contracts; not new product/native/live acceptance'}
    if OUT is not None and OUT.exists():
        (OUT/'verification.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))
    raise SystemExit(0 if result.wasSuccessful() else 1)
