'use strict';
// 纯内置模块；实际产品分类/排序/渲染由 VM 执行，绝不启动浏览器或本机服务。
const fs=require('node:fs'),path=require('node:path'),cp=require('node:child_process');
const assert=require('node:assert'),crypto=require('node:crypto');
const {createHarness}=require('./deadline_groups_dom_harness.cjs');
const root=path.resolve(__dirname,'..'),out=path.resolve(process.env.CAMPUSKEEP_QA_ROOT);
fs.mkdirSync(path.dirname(out),{recursive:true});fs.mkdirSync(out);
const inputs=[...fs.readdirSync(path.join(root,'src')).filter(n=>n.endsWith('.py')).map(n=>'src/'+n),
 'src/web/app.js','tests/astra_fixture.py','tests/fixtures/astra/state-matrix.json',
 'tests/deadline_group_fixture.py','tests/check_deadline_groups.cjs',
 'tests/deadline_groups_dom_harness.cjs','tests/test_deadline_receipts.py',
 'tests/test_starfleet_r3_deadline_fixture.py'].sort();
const hashes=()=>Object.fromEntries(inputs.map(file=>[file,crypto.createHash('sha256').update(fs.readFileSync(path.join(root,file))).digest('hex')]));
const sourceHashes=hashes();
const endHashes=()=>{try{return hashes()}catch(e){return {error:String(e)}}};
const scope={runtime:'Node.js vm; actual current app.js plus project()/disposable Store; synthetic fixture only',
 native_display:'NOT_COVERED',real_browser_layout:'NOT_COVERED',first_screen_visibility:'NOT_COVERED',
 screenshots:'NOT_COVERED',pointer_navigation_and_detail:'NOT_COVERED',startup_and_real_timers:'NOT_COVERED',
 legacy_source:'astra.js/daily-driver.js absent; retained policy assertions may FAIL against current app.js; no legacy implementation fabricated',
 legacy_navigation_detail:'NOT_COVERED: old hidden-entry, route and canvas-facts components absent'};
const matrixStatus=(status,results)=>status==='PASS'&&results.length===scenarios.length&&scenarios.every(s=>results.some(r=>r.scenario===s[0]&&r.status==='PASS'))?'PASS':status==='IN_PROGRESS'?'IN_PROGRESS':'FAIL';
const aggregate=(status,results,extra={})=>fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status,
 reporter_contract_status:'NOT_EVALUATED',product_matrix_status:matrixStatus(status,results),
 scenario_count:results.length,check_count:results.reduce((n,r)=>n+r.checks.length,0),results,
 source_hashes_start:sourceHashes,source_hashes_end:endHashes(),scope,...extra},null,2));
const scenarios=[['mixed'],['future'],['past'],['empty'],['boundary'],['authority'],
 ['midnight','boundary','Asia/Hong_Kong','2026-10-29T23:59:59.999+08:00'],
 ['dst-fold','boundary','America/New_York','2026-11-01T01:59:59.999-04:00'],
 ['dst-spring','boundary','America/New_York','2026-03-08T01:59:59.999-05:00']];
// 直接调用合成 fixture，禁止启动 HTTP 服务；配置和根路径全部隔离。
const fixtureCode=`import json,sys
from pathlib import Path
from unittest.mock import patch
sys.path[:0]=['src','tests']
import settings
store,mode,clock=sys.argv[1:]
sys.argv=['deadline_group_fixture.py',store,mode]+([clock] if clock else [])
config={'canvas_url':'https://canvas.invalid','timezone':'Asia/Hong_Kong','data_root':store,'recordings_root':store}
with settings.override_config(config), patch('storage_location.default_channel_root',return_value=Path(store)):
 import deadline_group_fixture as fixture
 instance=fixture.DeadlineGroupFixture(store)
 before=instance.store.task_states()
 state=instance.state()
 after=instance.store.task_states()
 print(json.dumps({'state':state,'input_tasks':instance.base['tasks'],'before':before,'after':after,'actions':instance.calls},ensure_ascii=False))
`;
function run(scenario){
 const [name,mode=name,timezone='Asia/Hong_Kong',clock='']=scenario,dir=path.join(out,name);
 fs.mkdirSync(dir);
 const result={status:'FAIL',scenario:name,timezone,checks:[],check_results:[],errors:[],actions:[],scope,
  source_hashes_start:sourceHashes};
 let harness;
 const check=(label,value)=>{
  result.checks.push(label);
  const record={label,status:'FAIL'};result.check_results.push(record);
  // 普通逻辑失败继续收集后续断言，不能让第一处差异遮住边界/时区检查。
  try{assert(value,label);record.status='PASS'}catch(e){record.error=String(e);result.errors.push(record.error)}
 };
 try{
  process.env.TZ=timezone;
  const data=cp.spawnSync(process.env.CAMPUSKEEP_QA_PYTHON||'python3',['-B','-c',fixtureCode,path.join(dir,'store'),mode,clock],
   {cwd:root,env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'},encoding:'utf8',timeout:15000,maxBuffer:8*1024*1024});
  result.stderr=data.stderr||'';
  if(data.error)throw data.error;
  assert.strictEqual(data.status,0,'synthetic fixture failed: '+data.stderr);
  const fixture=JSON.parse(data.stdout);result.clock=fixture.state.now;
  harness=createHarness(path.join(root,'src/web/app.js'),fixture.state,timezone);
  const before=harness.evaluate('JSON.stringify(deadlineQA.tasks())');
  result.observed=harness.read();
  const observed=result.observed,names=observed.keys.map(k=>k.split('group-')[1]);
  const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
  const undated=['no-date','null-date','missing-date','invalid-date'];
  for(const task of fixture.input_tasks.filter(t=>undated.includes(t.id))){
   const invalid=task.id==='invalid-date';
   check('fixture aliases contain no valid fallback: '+task.id,['source_due_at','recorded_source_due_at','source_due','due_at','due_epoch'].every(k=>task[k]==null||invalid&&k==='source_due_at'&&task[k]==='not-an-instant'));
   check('real projection and product retain no invented deadline: '+task.id,observed.classifications[task.id].dueMs===null&&fixture.state.tasks.find(t=>t.id===task.id).source_due==null&&!names.includes(task.id));
  }
  if(mode==='mixed'){
   check('unexpired dates precede old obligations without losing either',same(names,['next','later','past-old','past-recent']));
   check('mixed dates use neutral date-only headings',same(observed.groups.map(g=>g.label),['截止未过','截止已过']));
  }else if(mode==='future'||mode==='past'){
   check('single date group adds no redundant heading',!/<h3\b/.test(observed.html));
   check('single group preserves original chronological rows',same(names,mode==='future'?['first','second']:['second','first']));
  }else if(mode==='empty'){
   check('no deadline preserves original empty state and no group',!names.length&&observed.html.includes('暂无已核实的近期提交截止'));
  }else if(mode==='boundary'){
   const wallBefore=harness.evaluate('[new Date().getHours(),new Date().getTimezoneOffset()]');
   check('now equality and±1ms use exact instant;7day upper inclusive',same(names,['now-a','now-b','next-1ms','upper','past-1ms']));
   check('equal ISO instants retain key tie order across offsets/timezones',same(names.slice(0,2),['now-a','now-b']));
   check('null missing invalid and outside horizon never invent deadlines',!names.some(n=>['null-date','missing-date','invalid-date','over-upper'].includes(n)));
   harness.advance(2);const later=harness.read();
   check('rerender across midnight/DST/instant boundary reclassifies without losing obligations',same(later.keys.map(k=>k.split('group-')[1]),['upper','over-upper','past-1ms','now-a','now-b','next-1ms']));
   check('actual product classification crosses exact millisecond boundary',observed.classifications['past-1ms'].bucket==='overdue'&&observed.classifications['now-a'].bucket==='upcoming'&&later.classifications['now-a'].bucket==='overdue'&&later.classifications['next-1ms'].bucket==='overdue');
   const wallAfter=harness.evaluate('[new Date().getHours(),new Date().getTimezoneOffset()]');
   if(name==='midnight')check('Hong Kong local midnight actually crosses day',same(Array.from(wallBefore),[23,-480])&&same(Array.from(wallAfter),[0,-480]));
   if(name==='dst-fold')check('New York DST fold actually changes UTC offset',same(Array.from(wallBefore),[1,240])&&same(Array.from(wallAfter),[1,300]));
   if(name==='dst-spring')check('New York DST spring actually skips local hour',same(Array.from(wallBefore),[1,300])&&same(Array.from(wallAfter),[3,240]));
   harness.advance(-2);
  }else if(mode==='authority'){
   const tasks=Object.fromEntries(fixture.state.tasks.map(t=>[t.id,t]));
   check('received redo keeps receipt but is unresolved; ordinary submitted review is personal only',tasks.redo.task_view.received&&!tasks.redo.task_view.source_resolved&&tasks.redo.task_view.source_obligation&&!tasks['submitted-review'].task_view.source_obligation&&tasks['submitted-review'].task_view.personal_remaining);
   check('actual product keeps redo unresolved and never invents receipt from grade',!observed.classifications.redo.isSubmitted&&observed.classifications['submitted-review'].isSubmitted&&!observed.classifications['graded-no-receipt'].isSubmitted);
   check('actual official instant ignores later personal target',observed.classifications['personal-target-later'].dueMs===(fixture.state.now-120)*1000);
   check('graded without receipt and unknown never become pending submission accusations',!tasks['graded-no-receipt'].task_view.received&&tasks['graded-no-receipt'].task_view.source_resolved&&!tasks.unknown.task_view.source_obligation&&!tasks.external.task_view.source_obligation);
   const expected=['redo','done-unsubmitted','archived-unsubmitted','closed','scheduled','acceptance-unknown','fresh-limit','future-tolerance','preference-auto','preference-normal','preference-high','personal-target-later'];
   check('exact obligation membership retains redo/done/archive, excludes resolved unknown stale hidden',same([...names].sort(),expected.sort())&&new Set(names).size===names.length);
   check('freshness21600/21601 and future tolerance300/301 remain strict',names.includes('fresh-limit')&&!names.includes('stale-limit')&&names.includes('future-tolerance')&&!names.includes('too-future'));
   check('known closed submission window remains visible in future-date row',observed.html.includes('提交入口已关闭'));
   check('known future unlock remains visible without promising submission',observed.html.includes('尚未开放'));
   check('past/unknown acceptance is not promoted to late-submission permission',tasks['acceptance-unknown'].action_acceptance==='unknown'&&!/可补交|允许补交|立即提交|今日紧急/.test(observed.html));
   check('personal target never controls official group ordering',names.indexOf('personal-target-later')>=0&&names.indexOf('personal-target-later')<names.indexOf('acceptance-unknown'));
  }
  harness.evaluate('deadlineQA.tasks().reverse()');
  check('input order cannot change group/within-group order',same(harness.read().keys,observed.keys));
  check('rendering preserves every source/personal task field',harness.evaluate('JSON.stringify(deadlineQA.tasks().slice().reverse())')===before);
  result.actions=harness.actions;
  check('render emits zero actions and zero persisted task/source changes',!result.actions.length&&!fixture.actions.length&&same(fixture.before,fixture.after));
  check('no script errors',!harness.errors.length);
  check('source and test inputs stayed byte-identical during this case',same(hashes(),sourceHashes));
  result.status=result.check_results.some(r=>r.status==='FAIL')?'FAIL':'PASS';
  if(result.status==='FAIL')console.error(name+': '+result.errors.join('; '));
 }catch(e){result.error=e.stack;console.error(name+': '+e.message)}
 finally{result.script_errors=harness?harness.errors:[];if(harness)harness.dispose();result.source_hashes_end=endHashes();}
 fs.writeFileSync(path.join(dir,'result.json'),JSON.stringify(result,null,2));
 return result;
}
const results=[];let activeScenario=null;
try{
 const requested=process.env.CAMPUSKEEP_DEADLINE_CASE?.split(',');
 const selected=requested?requested.map(name=>{const s=scenarios.find(s=>s[0]===name);assert(s,'known scenario required: '+name);return s}):scenarios;
 assert(new Set(selected.map(s=>s[0])).size===selected.length,'duplicate scenario forbidden');
 for(const scenario of selected){
  activeScenario=scenario[0];const result=run(scenario);results.push(result);
  console.log(result.scenario+': '+result.checks.length+' '+result.status);aggregate('IN_PROGRESS',results);
  if(result.status==='FAIL'&&process.env.CAMPUSKEEP_DEADLINE_FAIL_FAST==='1')break;
 }
 activeScenario=null;
 const failures=results.filter(r=>r.status==='FAIL');
 aggregate(failures.length?'FAIL':'PASS',results,failures.length?{failed_scenario:failures[0].scenario,failed_scenarios:failures.map(r=>r.scenario),failed_phase:'scenario'}:{});
 if(failures.length)process.exitCode=1;
}catch(e){
 const prior=results.find(r=>r.scenario===activeScenario);
 if(prior){prior.status='FAIL';prior.error=e.stack;
  try{fs.writeFileSync(path.join(out,activeScenario,'result.json'),JSON.stringify(prior,null,2))}catch(receiptError){console.error(receiptError)}
 }
 // 聚合 I/O 失败只能更新同一记录，不追加重复场景。
 try{aggregate('FAIL',results,{failed_scenario:activeScenario,failed_phase:'aggregate',error:e.stack})}
 catch(writeError){
  // 若文件系统持续拒写，至少移除本次自有根回执，避免残留 PASS/IN_PROGRESS。
  try{fs.unlinkSync(path.join(out,'result.json'))}catch(unlinkError){if(unlinkError.code!=='ENOENT')console.error(unlinkError)}
  console.error(writeError);
 }
 console.error(e);process.exitCode=1;
}
