// New slice only. Real product DOM + project()/Store, no historical10/72 rerun.
'use strict';
const {chromium}=require('playwright'),fs=require('fs'),path=require('path'),cp=require('child_process'),assert=require('assert'),crypto=require('crypto');
const root=path.resolve(__dirname,'..'),out=path.resolve(process.env.CAMPUSKEEP_QA_ROOT),key=n=>'course_4/assignments/group-'+n;
// Exclusive single-use evidence root: never overwrite an older PASS or failure.
fs.mkdirSync(path.dirname(out),{recursive:true});fs.mkdirSync(out);
const inputs=['src/web/astra.js','src/web/app.js','src/web/astra.css','src/web/app.css','src/action_priority.py','src/workbench_store.py','tests/astra_fixture.py','tests/fixtures/astra/state-matrix.json','tests/deadline_group_fixture.py','tests/check_deadline_groups.cjs'];
const hashes=()=>Object.fromEntries(inputs.map(file=>[file,crypto.createHash('sha256').update(fs.readFileSync(path.join(root,file))).digest('hex')])),sourceHashes=hashes();
const endHashes=()=>{try{return hashes()}catch(error){return {error:String(error)}}};
const aggregate=(status,results,extra={})=>fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status,scenario_count:results.length,check_count:results.reduce((n,r)=>n+r.checks.length,0),results,source_hashes_start:sourceHashes,source_hashes_end:endHashes(),...extra},null,2));
const scenarios=[['mixed'],['future'],['past'],['empty'],['boundary'],['authority'],
 ['midnight','boundary','Asia/Hong_Kong','2026-10-29T23:59:59.999+08:00'],
 ['dst-fold','boundary','America/New_York','2026-11-01T01:59:59.999-04:00'],
 ['dst-spring','boundary','America/New_York','2026-03-08T01:59:59.999-05:00']];
const selected=scenarios.filter(s=>!process.env.CAMPUSKEEP_DEADLINE_CASE||s[0]===process.env.CAMPUSKEEP_DEADLINE_CASE);
assert(selected.length,'known scenario required');
const read=page=>page.evaluate(()=>{const section=[...document.querySelectorAll('.today-section')].find(s=>s.querySelector('h2')?.textContent==='截止提醒');return {keys:[...section.querySelectorAll('.row-main')].map(n=>n.dataset.task),text:section.innerText,rows:[...section.querySelectorAll('.row-main')].map(n=>({key:n.dataset.task,source:n.querySelector('.source-column').innerText,date:n.querySelector('.row-date').innerText})),groups:[...section.querySelectorAll('[data-deadline-group]')].map(n=>({kind:n.dataset.deadlineGroup,label:n.querySelector('h3')?.textContent,keys:[...n.querySelectorAll('.row-main')].map(x=>x.dataset.task)}))}});
async function run(browser,scenario){
 const [name,mode=name,timezone='Asia/Hong_Kong',clock]=scenario,dir=path.join(out,name);fs.mkdirSync(dir,{recursive:true});
 const args=['-B','tests/deadline_group_fixture.py',path.join(dir,'store'),mode,...(clock?[clock]:[])];
 const server=cp.spawn('/usr/bin/python3',args,{cwd:root,stdio:['ignore','pipe','pipe']});
 let stderr='',page;server.stderr.on('data',x=>stderr+=x);
 const checks=[],errors=[],actions=[];let observed;
 const check=(label,value)=>{assert(value,label);checks.push(label)};
 try{
  const ready=await new Promise((resolve,reject)=>{let text='';const timer=setTimeout(()=>reject(Error('fixture timeout: '+stderr)),12000);server.stdout.on('data',chunk=>{text+=chunk;if(text.includes('\n')){clearTimeout(timer);resolve(JSON.parse(text.split('\n')[0]))}});server.on('exit',code=>{clearTimeout(timer);reject(Error('fixture exited '+code+': '+stderr))});server.on('error',reject)});
  const base=`http://127.0.0.1:${ready.port}`;
  page=await browser.newPage({viewport:{width:760,height:740},timezoneId:timezone});page.on('pageerror',e=>errors.push(e.message));
  await page.addInitScript(now=>{const R=Date;window.testClock=now;window.Date=class extends R{constructor(...args){super(...(args.length?args:[window.testClock]))}static now(){return window.testClock}}},ready.now*1000);
  await page.route('**/*',route=>{assert.equal(new URL(route.request().url()).origin,base,'No external transport');if(route.request().method()==='POST')actions.push(route.request().postDataJSON());return route.continue()});
  await page.goto(base+'/#overview');await page.waitForFunction(()=>campuskeepPageReady);
  const before=await page.evaluate(()=>JSON.stringify(S.tasks)),savedBefore=await(await page.request.get(base+'/api/state')).json();
  observed=await read(page);
  const names=observed.keys.map(k=>k.split('group-')[1]);
  if(mode==='mixed'){
   check('unexpired dates precede old obligations without losing either',JSON.stringify(names)===JSON.stringify(['next','later','past-old','past-recent']));
   check('mixed dates use neutral date-only headings',JSON.stringify(observed.groups.map(g=>[g.kind,g.label]))===JSON.stringify([['upcoming','截止未过'],['past','截止已过']]));
   check('next official deadline is wholly visible on760px first screen',await page.locator(`[data-deadline-group] .row-main[data-task="${key('next')}"]`).evaluate(n=>{const r=n.getBoundingClientRect();return r.top>=0&&r.bottom<=innerHeight}));
  }else if(mode==='future'||mode==='past'){
   check('single date group adds no redundant heading',observed.groups.length===0);
   check('single group preserves original chronological rows',JSON.stringify(names)===JSON.stringify(mode==='future'?['first','second']:['second','first']));
  }else if(mode==='empty'){
   check('no deadline preserves original empty state and no group',!names.length&&!observed.groups.length&&observed.text.includes('暂无已核实的近期提交截止'));
  }else if(mode==='boundary'){
   check('now equality and±1ms use exact instant;7day upper inclusive',JSON.stringify(names)===JSON.stringify(['now-a','now-b','next-1ms','upper','past-1ms']));
   check('equal ISO instants retain key tie order across offsets/timezones',observed.groups[0].keys.slice(0,2).join()===['now-a','now-b'].map(key).join());
   check('null missing invalid and outside horizon never invent deadlines',!names.some(n=>['null-date','missing-date','invalid-date','over-upper'].includes(n)));
   await page.evaluate(()=>{testClock+=2;render()});const later=await read(page);
   check('rerender across midnight/DST/instant boundary reclassifies without losing obligations',JSON.stringify(later.keys.map(k=>k.split('group-')[1]))===JSON.stringify(['upper','over-upper','past-1ms','now-a','now-b','next-1ms']));
   await page.evaluate(()=>{testClock-=2;render()});
  }else if(mode==='authority'){
   const expected=['redo','done-unsubmitted','archived-unsubmitted','closed','scheduled','acceptance-unknown','fresh-limit','future-tolerance','preference-auto','preference-normal','preference-high','personal-target-later'];
   check('exact obligation membership retains redo/done/archive, excludes resolved unknown stale hidden',JSON.stringify([...names].sort())===JSON.stringify([...expected].sort())&&new Set(names).size===names.length);
   const tasks=await page.evaluate(()=>Object.fromEntries(S.tasks.map(t=>[t.id,t])));
   check('received redo keeps receipt but is unresolved; ordinary submitted review is personal only',tasks.redo.task_view.received&&!tasks.redo.task_view.source_resolved&&tasks.redo.task_view.source_obligation&&!tasks['submitted-review'].task_view.source_obligation&&tasks['submitted-review'].task_view.personal_remaining);
   check('graded without receipt and unknown never become pending submission accusations',!tasks['graded-no-receipt'].task_view.received&&tasks['graded-no-receipt'].task_view.source_resolved&&!tasks.unknown.task_view.source_obligation&&!tasks.external.task_view.source_obligation);
   check('freshness21600/21601 and future tolerance300/301 remain strict',names.includes('fresh-limit')&&!names.includes('stale-limit')&&names.includes('future-tolerance')&&!names.includes('too-future'));
   check('known closed submission window remains visible in future-date row',observed.rows.find(r=>r.key===key('closed')).source.includes('提交入口已关闭'));
   check('known future unlock remains visible without promising submission',observed.rows.find(r=>r.key===key('scheduled')).source.includes('尚未开放'));
   check('past/unknown acceptance is not promoted to late-submission permission',tasks['acceptance-unknown'].action_acceptance==='unknown'&&!/可补交|允许补交|立即提交|今日紧急/.test(observed.text));
   check('personal target never controls official group ordering',observed.groups[1].keys[0]===key('personal-target-later'));
   await page.locator('[data-astra-hidden]').click();
   await page.locator(`.row-main[data-task="${key('preference-hidden')}"]`).waitFor({state:'visible'});
   check('hidden item remains reachable through complete Tasks',await page.evaluate(()=>route().page==='tasks'&&astraView==='all')&&await page.locator(`.row-main[data-task="${key('preference-hidden')}"]`).count()===1);
   check('deadline window annotation does not change ordinary task-list rows',!(await page.locator(`.row-main[data-task="${key('closed')}"] .source-column`).innerText()).includes('提交入口已关闭'));
   await page.locator(`.row-main[data-task="${key('redo')}"]`).click();
   check('redo detail retains actual earlier receipt instead of implying no prior submission',(await page.locator('.canvas-facts').innerText()).includes('保留先前提交回执'));
   await page.locator('.drawer .close').click();
   await page.locator('nav [data-page=overview]').click();
   await page.locator(`[data-deadline-group=upcoming] .row-main[data-task="${key('closed')}"]`).waitFor({state:'visible'});
   check('return navigation waits for actual Today DOM, not only the hash',await page.evaluate(()=>route().page==='overview'));
  }
  await page.evaluate(()=>{S.tasks.reverse();render()});const reversed=await read(page);
  check('input order cannot change group/within-group order',JSON.stringify(reversed.keys)===JSON.stringify(observed.keys));
  check('rendering preserves every source/personal task field',await page.evaluate(()=>JSON.stringify(S.tasks.slice().reverse()))===before);
  if(observed.keys.length){
   const chosen=observed.keys[0];await page.locator(`.today-section .row-main[data-task="${chosen}"]`).first().click();
   check('normal pointer opens exact task and actual source facts',await page.evaluate(chosen=>drawer.key===chosen&&document.querySelector('.canvas-facts').textContent.includes('正式截止'),chosen));
   if(mode==='mixed')check('nearest detail has exact12:30 deadline and unsubmitted status',await page.locator('.canvas-facts').innerText().then(t=>t.includes('12:30')&&t.includes('未提交')));
  }
  const savedAfter=await(await page.request.get(base+'/api/state')).json();
  check('render/filter/detail emit zero actions and zero persisted task/source changes',actions.length===0&&JSON.stringify(savedAfter)===JSON.stringify(savedBefore));
  check('no script errors',errors.length===0);
  // Chromium screenshots are supporting display evidence, never native acceptance.
  if(mode==='mixed'||mode==='authority'){
   await page.locator('.drawer .close').click();await page.screenshot({path:path.join(dir,'product-dom.png'),fullPage:true});
  }
  check('source and test inputs stayed byte-identical during this case',JSON.stringify(hashes())===JSON.stringify(sourceHashes));
  const result={status:'PASS',scenario:name,timezone,clock:ready.now,checks,observed,errors,actions,source_hashes:sourceHashes,scope:'Product Chromium DOM plus actual project()/disposableStore; not full requester-proof chain/native/package/Canvas'};
  fs.writeFileSync(path.join(dir,'result.json'),JSON.stringify(result,null,2));return result;
 }catch(e){fs.writeFileSync(path.join(dir,'result.json'),JSON.stringify({status:'FAIL',scenario:name,checks,observed,errors,actions,error:e.stack,stderr,source_hashes_start:sourceHashes,source_hashes_end:endHashes()},null,2));throw e}
 finally{try{if(page)await page.close()}finally{server.kill();await new Promise(resolve=>{if(server.exitCode!==null||server.signalCode!==null||server.pid===undefined)resolve();else server.once('exit',resolve)})}}
}
(async()=>{
 let browser,activeScenario;const results=[];
 try{
  browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
  for(const scenario of selected){activeScenario=scenario[0];const r=await run(browser,scenario);results.push(r);console.log(r.scenario+': '+r.checks.length+' PASS');aggregate('IN_PROGRESS',results)}
  activeScenario='cleanup';await browser.close();browser=null;aggregate('PASS',results);
 }catch(e){
  const file=activeScenario&&path.join(out,activeScenario,'result.json');
  let prior={checks:[],errors:[],actions:[]};
  if(file&&fs.existsSync(file)){try{prior=JSON.parse(fs.readFileSync(file,'utf8'))}catch(readError){prior.receipt_read_error=String(readError)}}
  const failure={...prior,status:'FAIL',scenario:activeScenario||'startup',error:e.stack,source_hashes_start:sourceHashes,source_hashes_end:endHashes()},isScenario=selected.some(([name])=>name===activeScenario);
  if(isScenario&&results.at(-1)?.scenario===failure.scenario)results.pop();
  if(isScenario&&file&&fs.existsSync(path.dirname(file)))fs.writeFileSync(file,JSON.stringify(failure,null,2));
  aggregate('FAIL',isScenario?[...results,failure]:results,{failed_scenario:isScenario?failure.scenario:null,failed_phase:isScenario?'scenario':activeScenario||'startup',error:e.stack});throw e;
 }finally{if(browser)await browser.close()}
})().catch(e=>{console.error(e);process.exit(1)});
