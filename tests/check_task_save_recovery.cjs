/* Real product assets and normal controls; exact synthetic HTTP protocol seams.
 * Backend transaction/receipt persistence is covered separately with real Store tests.
 * This test never starts LocalService, Canvas, a provider, or an installed App.
 */
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),cp=require('node:child_process'),crypto=require('node:crypto');
const {chromium}=require('playwright');
assert(process.env.CAMPUSKEEP_QA_ROOT,'CAMPUSKEEP_QA_ROOT must name a fresh exclusive evidence directory');
const root=path.resolve(__dirname,'..'),out=path.resolve(process.env.CAMPUSKEEP_QA_ROOT);
fs.mkdirSync(out,{mode:0o700});
// A prior isolated run may leave an inherited TMPDIR pointing to a removed root.
// Keep browser scratch inside this run, without changing the user's environment.
const browserTmp=path.join(out,'tmp');fs.mkdirSync(browserTmp,{mode:0o700});process.env.TMPDIR=browserTmp;
const R0='0'.repeat(64),R1='1'.repeat(64),R2='2'.repeat(64),key='course_4/assignments/1002';
const otherKey='course_2/assignments/1001',base='http://127.0.0.1:18984';
const sourceNames=['src/web/app.js','src/web/daily-driver.js','src/web/astra.js','src/web/index.html','tests/check_task_save_recovery.cjs'];
const hashes=()=>Object.fromEntries(sourceNames.map(name=>[name,crypto.createHash('sha256').update(fs.readFileSync(path.join(root,name))).digest('hex')]));
const startHashes=hashes(),results=[];
const template=JSON.parse(cp.execFileSync('/usr/bin/python3',['-B','-c',
 "import json,sys;from pathlib import Path;sys.path.insert(0,'src');from action_priority import project;from assignment_workflow import actionable_requirements;s=json.loads(Path('tests/fixtures/astra/state-matrix.json').read_text());\nfor t in s['tasks']:\n t.update(project(t,s['now']));t['inbox_group']=t['task_view']['legacy_group'];e=t.get('work_entry') or {};e['actionable_requirements']=actionable_requirements(e.get('original_text',''));t['work_entry']=e\nprint(json.dumps(s))"
],{cwd:root,encoding:'utf8',env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}}));
const copy=x=>JSON.parse(JSON.stringify(x));
const deferred=()=>{let resolve;const promise=new Promise((r,reject)=>{const timer=setTimeout(()=>reject(Error('synthetic protocol gate timed out after 10s')),10000);resolve=value=>{clearTimeout(timer);r(value)}});return {promise,resolve:value=>resolve(value)}};
const watchdog=setTimeout(()=>{fs.writeFileSync(path.join(out,'watchdog.json'),JSON.stringify({status:'FAIL',error:'browser suite exceeded 120 seconds',completed:results.map(r=>({name:r.name,status:r.status}))},null,2));process.exit(1)},120000);

async function run(name,operation,{legacy=false}={}){
 const dir=path.join(out,name);fs.mkdirSync(dir,{mode:0o700});
 const state=copy(template);state.undo_batch={};for(const task of state.tasks)task.personal_revision=R0;
 const actions=[],checks=[],errors=[],blocked=[],receipts=new Map();let browser,page,failed;
 const current=()=>state.tasks.find(t=>t.key===key);
 let actionHandler=null;
 const check=(label,value)=>{assert(value,label);checks.push(label)};
 const commit=(body,revision=body.expected_revision===R1?R2:R1,warning)=>{
  const task=state.tasks.find(t=>t.key===body.key),before=copy(task),undo_id=crypto.randomBytes(16).toString('hex');
  Object.assign(task,copy(body.patch),{personal_revision:revision});
  state.undo_batch={id:undo_id,before:{[body.key]:before},after:{[body.key]:copy(task)},at:state.now,label:'个人计划已保存'};
  const receipt={ok:true,status:'committed',operation_id:body.operation_id,key:body.key,undo_id,personal_revision:revision,...(warning?{warning}:{})};
  receipts.set(body.operation_id,receipt);return receipt;
 };
 try{
  browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',args:['--disable-background-networking','--no-first-run','--disable-component-update']});
  page=await browser.newPage({viewport:{width:1180,height:850},timezoneId:'Asia/Hong_Kong'});page.setDefaultTimeout(5000);
  page.on('pageerror',error=>errors.push(error.message));
  await page.addInitScript(now=>{const RealDate=Date;window.Date=class extends RealDate{constructor(...args){super(...(args.length?args:[now]))}static now(){return now}}},state.now*1000);
  await page.route('**/*',async route=>{
   const request=route.request(),url=new URL(request.url());
   if(url.origin!==base){blocked.push(request.url());return route.abort('blockedbyclient')}
   if(url.pathname==='/api/state')return route.fulfill({json:copy(state)});
   if(url.pathname==='/api/action'){
    const body=request.postDataJSON();actions.push(copy(body));
    if(actionHandler){const handled=await actionHandler(route,body);if(handled)return}
    if(body.action==='task')return route.fulfill({json:commit(body)});
    if(body.action==='task_save_status')return route.fulfill({json:receipts.get(body.operation_id)||{ok:true,status:'unknown',operation_id:body.operation_id,key:body.key}});
    if(body.action==='undo_tasks'){
     assert.equal(body.id,state.undo_batch.id,'Undo targets the currently saved operation');
     for(const [k,before] of Object.entries(state.undo_batch.before))Object.assign(state.tasks.find(t=>t.key===k),copy(before));
     state.undo_batch={};return route.fulfill({json:{ok:true}});
    }
    return route.fulfill({status:409,json:{error:'unexpected_synthetic_action'}});
   }
   const name=url.pathname==='/'?'index.html':url.pathname.slice(1),asset=path.resolve(root,'src/web',name);
   assert.equal(path.dirname(asset),path.resolve(root,'src/web'),'only product web assets may be served');
   if(!fs.existsSync(asset))return route.fulfill({status:404,body:''});
   return route.fulfill({path:asset,contentType:name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':name.endsWith('.svg')?'image/svg+xml':'text/html'});
  });
  await page.goto(base+'/?ux='+(legacy?'legacy':'astra')+'#tasks');await page.waitForFunction(()=>window.campuskeepPageReady===true);
  if(!legacy){
   await page.locator('[data-astra-view="all"]').click();await page.locator(`.row-main[data-task="${key}"]`).click();
   const planTab=page.getByRole('tab',{name:'我的计划',exact:true});if(await planTab.count())await planTab.click();
   await page.getByLabel('我的备注',{exact:true}).waitFor();
   await page.evaluate(()=>window.saveRecoveryForm=document.querySelector('#task-edit'));
  }
  const taskActions=()=>actions.filter(a=>a.action==='task'),statusActions=()=>actions.filter(a=>a.action==='task_save_status');
  const settled=()=>page.waitForFunction(()=>!savingTask);
  const protocol=body=>{check('save uses a UUID32 operation identity',typeof body.operation_id==='string'&&/^[0-9a-f]{32}$/.test(body.operation_id));check('save carries exact observed personal revision',body.expected_revision===R0);check('save is scoped to the edited task',body.key===key)};
  await operation({page,state,current,actions,taskActions,statusActions,check,commit,receipts,setHandler:f=>actionHandler=f,settled,protocol,dir});
  check('all requests remain synthetic local requests',blocked.length===0);
  check('no JavaScript errors',errors.length===0);
  await page.screenshot({path:path.join(dir,'final.png')});
 }catch(error){failed=error;try{await page?.screenshot({path:path.join(dir,'failure.png')})}catch{}}
 finally{
  try{await browser?.close()}catch(error){failed=failed||error}
  const result={name,status:failed?'FAIL':'PASS',checks,actions,errors,blocked,state:{task:current(),undo_batch:state.undo_batch},error:failed?.stack,scope:'Actual product HTML/CSS/JS and real controls against exact synthetic HTTP receipts; no backend transaction/native/Canvas claim'};
  fs.writeFileSync(path.join(dir,'result.json'),JSON.stringify(result,null,2));results.push(result);
  console.log(JSON.stringify({name,status:result.status,checks:checks.length,error:failed?.message}));
 }
}

(async()=>{
 await run('lost-reply-new-input-and-undo',async({page,current,taskActions,statusActions,check,commit,setHandler,settled,protocol})=>{
  const gate=deferred(),sent=deferred();let first=true;
  setHandler(async(route,body)=>{if(body.action==='task'&&first){first=false;commit(body);sent.resolve(body);await gate.promise;await route.abort('failed');return true}});
  const original=current().note||'';
  await page.getByLabel('我的备注',{exact:true}).fill('first captured save');await page.locator('#task-edit button.primary').click();
  const submitted=await sent.promise;protocol(submitted);
  await page.getByLabel('我的备注',{exact:true}).fill('newer typing after commit');
  await page.getByLabel('我的备注',{exact:true}).evaluate(node=>node.setSelectionRange(4,8));gate.resolve();
  await page.waitForFunction(()=>document.querySelector('#save-state').textContent.includes('已保存'));await settled();
  check('response loss sends exactly one task mutation',taskActions().length===1);
  check('read-only lookup targets the exact operation and key',statusActions().length===1&&statusActions()[0].operation_id===submitted.operation_id&&statusActions()[0].key===key);
  check('captured revision alone was committed',current().note==='first captured save');
  check('reconciliation preserves the same live form, newer note and caret',await page.evaluate(()=>document.querySelector('#task-edit')===saveRecoveryForm&&saveRecoveryForm.elements.note.value==='newer typing after commit'&&saveRecoveryForm.elements.note.selectionStart===4&&saveRecoveryForm.dataset.dirty==='true'));
  check('newer draft does not become eligible to undo an older save',await page.locator('.drawer [data-undo]').isDisabled());
  check('confirmed old operation enables an explicit new save',await page.locator('#task-edit button.primary').isEnabled());
  await page.locator('#task-edit button.primary').click();await page.waitForFunction(()=>document.querySelector('#task-edit').dataset.dirty!=='true');await settled();
  const second=taskActions()[1];
  check('next explicit save has a new operation and advanced CAS baseline',taskActions().length===2&&second.operation_id!==submitted.operation_id&&second.expected_revision===R1&&second.patch.note==='newer typing after commit');
  check('new explicit save persists the newer draft',current().note==='newer typing after commit');
  await page.locator('.drawer [data-undo]').click();await page.waitForFunction(()=>!undoPending);await settled();
  check('Undo after recovered saves restores the immediately previous saved value',current().note==='first captured save'&&current().note!==original);
 });

 await run('lookup-failure-unknown-and-explicit-recheck',async({page,current,taskActions,statusActions,check,commit,setHandler,settled,protocol})=>{
  let lookups=0;setHandler(async(route,body)=>{
   if(body.action==='task'){commit(body);await route.abort('failed');return true}
   if(body.action==='task_save_status'&&++lookups===1){await route.fulfill({status:503,json:{error:'synthetic_status_unavailable'}});return true}
   if(body.action==='task_save_status'&&lookups===2){await route.fulfill({json:{ok:true,status:'unknown',operation_id:body.operation_id,key:body.key}});return true}
  });
  await page.getByLabel('我的备注',{exact:true}).fill('saved before network reply loss');await page.locator('#task-edit button.primary').click();
  await page.locator('[data-reconcile-task-save]').waitFor();await settled();protocol(taskActions()[0]);
  check('status failure keeps an uncertain dirty draft and blocks a new operation',await page.locator('#task-edit button.primary').isDisabled()&&await page.evaluate(()=>saveRecoveryForm.dataset.dirty==='true')&&taskActions().length===1);
  await page.getByLabel('我的备注',{exact:true}).fill('newer input while status unknown');await page.keyboard.press('Meta+Enter');await settled();
  check('keyboard Save cannot silently create another uncertain mutation',taskActions().length===1&&current().note==='saved before network reply loss');
  await page.locator('[data-reconcile-task-save]').click();await page.waitForFunction(()=>!savingTask);await page.locator('[data-reconcile-task-save]').waitFor();
  check('explicit unknown receipt still blocks new writes',taskActions().length===1&&statusActions().length===2&&await page.locator('#task-edit button.primary').isDisabled());
  await page.locator('[data-reconcile-task-save]').click();await page.waitForFunction(()=>document.querySelector('#save-state').textContent.includes('已保存'));await settled();
  check('explicit recheck recovers the same operation without another mutation',taskActions().length===1&&statusActions().length===3&&statusActions().every(a=>a.operation_id===taskActions()[0].operation_id&&a.key===key));
  check('recheck preserves newer typing as dirty in the original form',await page.evaluate(()=>document.querySelector('#task-edit')===saveRecoveryForm&&saveRecoveryForm.elements.note.value==='newer input while status unknown'&&saveRecoveryForm.dataset.dirty==='true'));
 });

 for(const mismatch of ['key','operation_id'])await run('mismatched-'+mismatch+'-receipt-rejected',async({page,taskActions,statusActions,check,commit,setHandler,settled,protocol})=>{
  let lookups=0;setHandler(async(route,body)=>{
   if(body.action==='task'){const receipt=commit(body);await route.fulfill({json:{...receipt,[mismatch]:mismatch==='key'?otherKey:'f'.repeat(32)}});return true}
   if(body.action==='task_save_status'&&++lookups===1){const receipt=commitReceipt(body);await route.fulfill({json:{...receipt,[mismatch]:mismatch==='key'?otherKey:'f'.repeat(32)}});return true}
  });
  const commitReceipt=body=>({ok:true,status:'committed',operation_id:body.operation_id,key:body.key,undo_id:'e'.repeat(32),personal_revision:R1});
  await page.getByLabel('我的备注',{exact:true}).fill('draft with mismatched receipt');await page.locator('#task-edit button.primary').click();
  await page.locator('[data-reconcile-task-save]').waitFor();await settled();protocol(taskActions()[0]);
  check('wrong '+mismatch+' never clears the draft or claims a confirmed save',await page.evaluate(()=>saveRecoveryForm.dataset.dirty==='true'&&!document.querySelector('#save-state').textContent.startsWith('已保存')));
  check('wrong receipt blocks implicit new saves',taskActions().length===1&&await page.locator('#task-edit button.primary').isDisabled());
  await page.locator('[data-reconcile-task-save]').click();await page.waitForFunction(()=>document.querySelector('#save-state').textContent.includes('已保存'));await settled();
  check('correct exact receipt is recoverable after mismatch',taskActions().length===1&&statusActions().every(a=>a.key===key&&a.operation_id===taskActions()[0].operation_id));
 });

 await run('explicit-cas-rejection',async({page,current,taskActions,check,setHandler,settled,protocol})=>{
  const before=copy(current());setHandler(async(route,body)=>{if(body.action==='task'){await route.fulfill({status:409,json:{error:'task_revision_conflict',current_revision:R1}});return true}});
  await page.getByLabel('我的备注',{exact:true}).fill('draft rejected because another writer saved');await page.locator('#task-edit button.primary').click();
  await page.waitForFunction(()=>!savingTask&&!document.querySelector('#save-state').textContent.includes('正在保存'));await settled();protocol(taskActions()[0]);
  check('definite rejection leaves persisted state unchanged',JSON.stringify(current())===JSON.stringify(before));
  check('definite rejection preserves user text and never claims saved',await page.evaluate(()=>document.querySelector('#task-edit').elements.note.value==='draft rejected because another writer saved'&&document.querySelector('#task-edit').dataset.dirty==='true'&&!document.querySelector('#save-state').textContent.startsWith('已保存')));
  check('definite rejection never automatically repeats the mutation',taskActions().length===1);
 });

 await run('derived-export-warning-is-still-committed',async({page,current,taskActions,statusActions,check,commit,setHandler,settled,protocol})=>{
  setHandler(async(route,body)=>{if(body.action==='task'){await route.fulfill({json:commit(body,R1,'task_export_pending')});return true}});
  await page.getByLabel('我的备注',{exact:true}).fill('canonical save succeeds while derived export waits');await page.locator('#task-edit button.primary').click();
  await page.waitForFunction(()=>!savingTask&&document.querySelector('#task-edit').dataset.dirty!=='true');await settled();protocol(taskActions()[0]);
  check('derived export warning does not roll back a canonical commit',current().note==='canonical save succeeds while derived export waits'&&taskActions().length===1&&statusActions().length===0);
  const message=await page.locator('#save-state').innerText();
  check('warning communicates saved plan plus pending derived output',message.includes('已保存')&&/导出|索引|重建|延迟|派生/.test(message)&&!message.includes('未能保存'));
  check('saved operation remains undoable despite export warning',await page.locator('.drawer [data-undo]').isEnabled());
 });
 await run('explicit-retry-reuses-captured-operation',async({page,current,taskActions,statusActions,check,commit,setHandler,settled,protocol})=>{
  let saves=0;setHandler(async(route,body)=>{
   if(body.action==='task'&&++saves===1){await route.abort('failed');return true}
   if(body.action==='task_save_status'){await route.fulfill({json:{ok:true,status:'unknown',operation_id:body.operation_id,key:body.key}});return true}
  });
  await page.getByLabel('我的备注',{exact:true}).fill('captured retry payload');await page.locator('#task-edit button.primary').click();
  await page.locator('[data-retry-task-save]').waitFor();await settled();protocol(taskActions()[0]);
  await page.getByLabel('我的备注',{exact:true}).fill('newer typing must not join retry');
  await page.locator('[data-retry-task-save]').click();await page.waitForFunction(()=>document.querySelector('#save-state').textContent.includes('已保存'));await settled();
  check('only explicit retry repeats a write and reuses identical captured body',taskActions().length===2&&JSON.stringify(taskActions()[0])===JSON.stringify(taskActions()[1])&&statusActions().length===1);
  check('retry commits captured payload and leaves newer input dirty',current().note==='captured retry payload'&&await page.evaluate(()=>document.querySelector('#task-edit')===saveRecoveryForm&&saveRecoveryForm.dataset.dirty==='true'&&saveRecoveryForm.elements.note.value==='newer typing must not join retry'));
  await page.locator('#task-edit button.primary').click();await page.waitForFunction(()=>document.querySelector('#task-edit').dataset.dirty!=='true');await settled();
  check('later explicit Save uses a new identity and the recovered baseline',taskActions().length===3&&taskActions()[2].operation_id!==taskActions()[0].operation_id&&taskActions()[2].expected_revision===R1&&current().note==='newer typing must not join retry');
 });
 await run('historical-receipt-does-not-confirm-later-plan',async({page,current,taskActions,check,commit,setHandler,settled,protocol})=>{
  setHandler(async(route,body)=>{if(body.action==='task'){commit(body);Object.assign(current(),{note:'a later saved plan from another writer',personal_revision:R2});await route.abort('failed');return true}});
  await page.getByLabel('我的备注',{exact:true}).fill('my draft predates another writer');await page.locator('#task-edit button.primary').click();
  await page.locator('[data-review-task-save-conflict]').waitFor();await settled();protocol(taskActions()[0]);
  check('old committed receipt does not clear the original draft or downgrade its CAS baseline',await page.evaluate(r1=>document.querySelector('#task-edit')===saveRecoveryForm&&saveRecoveryForm.dataset.dirty==='true'&&saveRecoveryForm.elements.note.value==='my draft predates another writer'&&saveRecoveryForm.dataset.personalRevision!==r1,R1));
  check('newer saved plan requires explicit comparison before another save',await page.locator('#task-edit button.primary').isDisabled()&&current().note==='a later saved plan from another writer'&&taskActions().length===1);
  await page.locator('[data-review-task-save-conflict]').click();await page.locator('#continue-plan-draft').waitFor();
  check('conflict comparison exposes the actual later saved note',(await page.locator('#modal').innerText()).includes('a later saved plan from another writer'));
  await page.locator('#continue-plan-draft').click();
  check('explicit comparison rebases to latest revision while retaining unsaved text',await page.evaluate(r2=>saveRecoveryForm.dataset.personalRevision===r2&&saveRecoveryForm.dataset.dirty==='true'&&saveRecoveryForm.elements.note.value==='my draft predates another writer',R2)&&await page.locator('#task-edit button.primary').isEnabled());
 });
 await run('legacy-quick-save-held-reply-and-recovery',async({page,current,taskActions,statusActions,check,commit,setHandler,settled,protocol})=>{
  const gate=deferred(),sent=deferred(),before=copy(current());
  setHandler(async(route,body)=>{if(body.action==='task'){commit(body);sent.resolve(body);await gate.promise;await route.abort('failed');return true}});
  await page.locator('[data-task-filter="doing"]').click();
  const own=page.locator(`[data-complete="${key}"]`);await own.waitFor();await own.click();const submitted=await sent.promise;protocol(submitted);
  await page.locator(`.row-main[data-task="${key}"]`).click();check('in-flight quick save cannot open the same task into an unbound draft',await page.locator('#task-edit').count()===0);
  const other=page.locator(`.row-main[data-task]:not([data-task="${key}"])`).first();check('another visible task is available for the cross-key click',await other.count()===1);await other.click();
  check('in-flight quick save cannot bind another task editor',await page.locator('#task-edit').count()===0);
  gate.resolve();await page.locator('#task-edit').waitFor();await page.waitForFunction(()=>!savingTask&&document.querySelector('#save-state').textContent.includes('已保存'));
  check('lost quick-save reply exposes the exact originating task and confirms read-only',taskActions().length===1&&statusActions().length===1&&statusActions()[0].key===key&&statusActions()[0].operation_id===submitted.operation_id&&await page.evaluate(k=>drawer.key===k,key));
  check('quick-save recovery preserves note and changes only requested personal progress',current().note===before.note&&current().status===submitted.patch.status&&Object.keys(submitted.patch).length===1);
  await page.locator('.drawer [data-undo]').click();await page.waitForFunction(()=>!undoPending);await settled();
  check('Undo after lost quick-save reply restores the previous personal state',current().status===before.status&&current().note===before.note&&taskActions().length===1);
 },{legacy:true});
 const endHashes=hashes(),sourceStable=JSON.stringify(startHashes)===JSON.stringify(endHashes);
 const report={status:results.every(r=>r.status==='PASS')&&sourceStable?'PASS':'FAIL',cases:results.map(({name,status,checks,error})=>({name,status,checks:checks.length,error})),startHashes,endHashes,sourceStable,scope:'Independent frontend protocol/DOM regression; synthetic exact HTTP boundaries; backend Store/native/installed acceptance remain separate'};
 fs.writeFileSync(path.join(out,'result.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report));clearTimeout(watchdog);if(report.status!=='PASS')process.exitCode=1;
})().catch(error=>{clearTimeout(watchdog);fs.writeFileSync(path.join(out,'harness-error.json'),JSON.stringify({error:error.stack},null,2));console.error(error);process.exitCode=1});
