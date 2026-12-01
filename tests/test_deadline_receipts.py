"""独立报告器合约与产品矩阵门禁；报告器成功绝不代表产品通过。"""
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
EXPECTED_SCENARIOS=['mixed','future','past','empty','boundary','authority','midnight','dst-fold','dst-spring']
PRODUCT_STATUS='NOT_RUN'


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
                 CAMPUSKEEP_QA_ROOT=str(target),PYTHONDONTWRITEBYTECODE='1',
                 CAMPUSKEEP_QA_PYTHON=sys.executable)
        env.pop('CAMPUSKEEP_DEADLINE_CASE',None)
        env.pop('CAMPUSKEEP_DEADLINE_FAIL_FAST',None)
        env.pop('NODE_PATH',None)
        if selected:
            env['CAMPUSKEEP_DEADLINE_CASE']=selected
        if fail:
            # 先执行一个真实成功场景，再强制下一场景失败；注入绝不能授予 PASS。
            env['CAMPUSKEEP_DEADLINE_CASE']='future,past'
            env['CAMPUSKEEP_DEADLINE_FAIL_FAST']='1'
            hook=parent/'controlled-assertion-failure.cjs'
            hook.write_text("const Module=require('node:module'),original=Module._load;let matched=0;\n"
                            "Module._load=function(name,...rest){const value=original.call(this,name,...rest);"
                            "if(name!=='node:assert')return value;return new Proxy(value,{apply(target,self,args){"
                            "if(args[1]==='single date group adds no redundant heading'&&++matched===2)throw new target.AssertionError({message:'controlled reporter failure',actual:false,expected:true});"
                            "return Reflect.apply(target,self,args)}})};\n")
            env['NODE_OPTIONS']='--require='+str(hook)
        elif aggregate_failure:
            hook=parent/'controlled-aggregate-io-failure.cjs'
            hook.write_text("const fs=require('node:fs'),original=fs.writeFileSync;let fired=false;\n"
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
        self.assertEqual(root['product_matrix_status'],'FAIL')
        self.assertEqual(root['failed_scenario'],'past')
        self.assertEqual(root['scenario_count'],len(root['results']))
        self.assertEqual(root['scenario_count'],2,'只执行 future 成功和受控 past 失败')
        self.assertEqual(root['check_count'],sum(len(x['checks']) for x in root['results']))
        self.assertEqual(root['results'][0]['status'],'PASS')
        failed=json.loads((target/'past/result.json').read_text())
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
        self.assertNotEqual(run.returncode,0,'旧目录必须在 fixture 或 VM 执行前拒绝')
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

    def test_persistent_final_write_failure_removes_in_progress_root(self):
        parent,target,env=self.command('persistent-aggregate-io-failure',selected='future')
        hook=parent/'persistent-io-failure.cjs'
        hook.write_text("const fs=require('node:fs'),original=fs.writeFileSync;\n"
                        "fs.writeFileSync=function(name,data,...rest){if(String(name)===process.env.CAMPUSKEEP_QA_ROOT+'/result.json'&&JSON.parse(String(data)).status!=='IN_PROGRESS')throw Error('persistent final write failure');return original.call(this,name,data,...rest)};\n")
        env['NODE_OPTIONS']='--require='+str(hook)
        run=self.execute(parent,env)
        self.assertNotEqual(run.returncode,0)
        self.assertIn('persistent final write failure',run.stderr)
        self.assertFalse((target/'result.json').exists(),'持续拒写时不能留下 IN_PROGRESS')
        self.assertEqual(json.loads((target/'future/result.json').read_text())['status'],'PASS')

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
        self.assertEqual(root['product_matrix_status'],'FAIL','单场景成功不代表全矩阵通过')
        self.assertEqual(root['scenario_count'],1)
        self.assertEqual(len(root['results']),1)
        self.assertEqual(root['check_count'],len(root['results'][0]['checks']))
        self.assertNotIn('failed_scenario',root)
        self.assertEqual(root['source_hashes_start'],root['source_hashes_end'])
        for field in ('native_display','real_browser_layout','first_screen_visibility','screenshots'):
            self.assertEqual(root['scope'][field],'NOT_COVERED')
        self.assertEqual(root['results'][0]['check_results'],[
            {'label':label,'status':'PASS'} for label in root['results'][0]['checks']])

    def test_full_matrix_reports_actual_counts_and_preserves_product_failures(self):
        parent,target,env=self.command('full-matrix')
        run=self.execute(parent,env)
        root=json.loads((target/'result.json').read_text())
        expected=['mixed','future','past','empty','boundary','authority','midnight','dst-fold','dst-spring']
        self.assertEqual([r['scenario'] for r in root['results']],expected)
        self.assertEqual(root['scenario_count'],len(expected))
        self.assertEqual(root['check_count'],sum(len(r['checks']) for r in root['results']))
        failures=[r['scenario'] for r in root['results'] if r['status']=='FAIL']
        self.assertEqual(root['status'],'FAIL' if failures else 'PASS')
        self.assertEqual(run.returncode!=0,bool(failures))
        if failures:
            self.assertEqual(root['failed_scenarios'],failures)
        for result in root['results']:
            self.assertEqual(result,json.loads((target/result['scenario']/'result.json').read_text()))
            self.assertEqual(result['source_hashes_start'],result['source_hashes_end'])
            self.assertEqual(len(result['checks']),len(result['check_results']))
        self.assertEqual(root['source_hashes_start'],root['source_hashes_end'])


class DeadlineProductMatrixTests(unittest.TestCase):
    def test_all_nine_product_scenarios_must_pass(self):
        global PRODUCT_STATUS
        PRODUCT_STATUS='FAIL'
        configured=os.environ.get('CAMPUSKEEP_PRODUCT_QA_ROOT')
        if configured:
            parent=Path(configured).resolve()
            parent.mkdir(parents=True,exist_ok=False)
        else:
            temporary=tempfile.TemporaryDirectory(prefix='ck-verify-deadline-product-')
            self.addCleanup(temporary.cleanup)
            parent=Path(temporary.name)
        env=dict(os.environ,CAMPUSKEEP_QA_ROOT=str(parent/'matrix'),
                 CAMPUSKEEP_QA_PYTHON=sys.executable,PYTHONDONTWRITEBYTECODE='1')
        for key in ('CAMPUSKEEP_DEADLINE_CASE','CAMPUSKEEP_DEADLINE_FAIL_FAST','NODE_OPTIONS','NODE_PATH'):
            env.pop(key,None)
        run=subprocess.run(['node','tests/check_deadline_groups.cjs'],cwd=ROOT,env=env,
                           capture_output=True,text=True,timeout=90)
        (parent/'command.log').write_text(run.stdout+run.stderr)
        root=json.loads((parent/'matrix/result.json').read_text())
        failures=[r['scenario'] for r in root['results'] if r['status']!='PASS']
        complete=[r['scenario'] for r in root['results']]==EXPECTED_SCENARIOS
        passed=run.returncode==0 and complete and not failures and root['product_matrix_status']=='PASS'
        PRODUCT_STATUS='PASS' if passed else 'FAIL'
        (parent/'verification.json').write_text(json.dumps({
            'product_matrix_status':PRODUCT_STATUS,'reporter_contract_status':'NOT_EVALUATED',
            'exit':run.returncode,'complete':complete,'failed_scenarios':failures},indent=2)+'\n')
        self.assertTrue(complete,'产品验收不得漏跑、重复或替换场景')
        self.assertEqual(root['scenario_count'],len(EXPECTED_SCENARIOS))
        self.assertEqual(root['check_count'],sum(len(r['checks']) for r in root['results']))
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertEqual(failures,[])
        self.assertEqual(root['status'],'PASS')
        self.assertEqual(root['source_hashes_start'],root['source_hashes_end'])
        for scenario in root['results']:
            self.assertFalse(scenario.get('error'),scenario['scenario'])
            self.assertEqual(scenario['script_errors'],[],scenario['scenario'])
            self.assertTrue(scenario['check_results'],scenario['scenario'])
            self.assertTrue(all(check['status']=='PASS' for check in scenario['check_results']),scenario['scenario'])
        self.assertEqual(root['product_matrix_status'],'PASS')


if __name__=='__main__':
    names=sys.argv[1:]
    suite=(unittest.defaultTestLoader.loadTestsFromNames(names,module=sys.modules[__name__])
           if names else unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__]))
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    reporter_failed=any('ReceiptReporterTests' in test.id() for test,_ in result.failures+result.errors)
    reporter_ran=not names or any('ReceiptReporterTests' in name for name in names)
    report={'status':'PASS' if result.wasSuccessful() else 'FAIL',
            'reporter_contract_status':('FAIL' if reporter_failed else 'PASS') if reporter_ran else 'NOT_RUN',
            'product_matrix_status':PRODUCT_STATUS,
            'methods':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),
            'scope':'Independent reporter and nine-scenario VM product gates; not native/live acceptance'}
    if OUT is not None and OUT.exists():
        (OUT/'verification.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))
    raise SystemExit(0 if result.wasSuccessful() else 1)
