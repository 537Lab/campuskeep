// New local-clock slice only; actual product DOM with synthetic HTTP/Store.
'use strict';
const {chromium}=require('playwright'),fs=require('fs'),path=require('path'),cp=require('child_process'),assert=require('assert'),crypto=require('crypto');
const root=path.resolve(__dirname,'..'),out=path.resolve(process.env.CAMPUSKEEP_QA_ROOT),scenario=process.env.CAMPUSKEEP_CLOCK_CASE||'due';
assert(['due','window','boundary','midnight','focus','draft','modal','idle','guard'].includes(scenario),'known local clock scenario');
fs.mkdirSync(path.dirname(out),{recursive:true});fs.mkdirSync(out);
const inputs=['src/web/astra.js','src/web/app.js','src/web/daily-driver.js','src/web/foundation.js','src/action_priority.py','tests/astra_fixture.py','tests/deadline_group_fixture.py','tests/check_home_clock.cjs'];
const hashes=()=>Object.fromEntries(inputs.map(n=>[n,crypto.createHash('sha256').update(fs.readFileSync(path.join(root,n))).digest('hex')]));
const startHashes=hashes(),checks=[],errors=[],requests=[];
const check=(label,ok)=>{assert(ok,label);checks.push(label)};
const key=n=>'course_4/assignments/group-'+n;
let browser,page,server,stderr='',observed={},failure;
const read=()=>page.evaluate(()=>{const s=[...document.querySelectorAll('.today-section')].find(n=>n.querySelector('h2')?.textContent==='截止提醒');return {now:Date.now(),keys:[...s.querySelectorAll('.row-main')].map(n=>n.dataset.task),groups:[...s.querySelectorAll('[data-deadline-group]')].map(g=>({kind:g.dataset.deadlineGroup,keys:[...g.querySelectorAll('.row-main')].map(n=>n.dataset.task)})),text:s.innerText,headings:[...s.querySelectorAll('h3')].map(n=>n.textContent)}});
const inGroup=(value,kind,n)=>value.groups.find(g=>g.kind===kind)?.keys.includes(key(n));
const facts=()=>page.evaluate(()=>JSON.stringify(S.tasks.map(t=>{const {reminder_due,reminder_state,...rest}=t;return rest})));
(async()=>{
 try{
  const mode=scenario==='window'?'clock-window':scenario==='boundary'?'boundary':scenario==='midnight'?'clock-calendar':'mixed';
  const args=['-B','tests/deadline_group_fixture.py',path.join(out,'store'),mode,...(scenario==='midnight'?['2026-10-29T23:59:59.999+08:00']:[])];
  server=cp.spawn('/usr/bin/python3',args,{cwd:root,stdio:['ignore','pipe','pipe']});server.stderr.on('data',b=>stderr+=b);
  const ready=await new Promise((resolve,reject)=>{let text='';const timer=setTimeout(()=>reject(Error('fixture timeout: '+stderr)),12000);server.stdout.on('data',b=>{text+=b;if(text.includes('\n')){clearTimeout(timer);resolve(JSON.parse(text.split('\n')[0]))}});server.on('error',reject);server.on('exit',code=>{clearTimeout(timer);reject(Error('fixture exited '+code+': '+stderr))})});
  const base=`http://127.0.0.1:${ready.port}`;
  browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
  page=await browser.newPage({viewport:{width:1000,height:800},timezoneId:'Asia/Hong_Kong',reducedMotion:'reduce'});page.on('pageerror',e=>errors.push(e.message));page.setDefaultTimeout(10000);
  await page.clock.install({time:new Date(ready.now*1000)});await page.clock.pauseAt(new Date(ready.now*1000));
  await page.route('**/*',r=>{const request=r.request(),url=new URL(request.url());requests.push({path:url.pathname,method:request.method(),external:url.origin!==base});return url.origin===base?r.continue():r.abort()});
  await page.goto(base+'/#overview');await page.waitForFunction(()=>campuskeepPageReady);
  const saved=await(await page.request.get(base+'/api/state')).json(),originalFacts=await facts();
  observed.before=await read();const requestCount=requests.length;
  if(scenario==='idle'){
   await page.evaluate(()=>window.keptIdleRow=document.querySelector('.today-section .row-main'));
   check('first render has exactly one header plan entry',await page.locator('[data-astra-plans]').count()===1&&await page.locator('#header-actions [data-astra-plans]').count()===1);
   await page.clock.runFor(30000);observed.after=await read();
   check('first idle tick preserves exact row instead of needless repaint',await page.evaluate(()=>keptIdleRow===document.querySelector('.today-section .row-main')));
   check('local tick cannot duplicate moved header plan entry',await page.locator('[data-astra-plans]').count()===1&&await page.locator('#content [data-astra-plans]').count()===0);
  }else if(scenario==='guard'){
   // In-process guard test only: this does not certify the backend Undo transaction.
   await page.evaluate(()=>{undoPending=true;window.keptBusyRow=document.querySelector('.today-section .row-main')});
   await page.clock.fastForward(1800001);observed.blocked=await read();
   check('pending Undo guard keeps current row and background grouping intact',inGroup(observed.blocked,'upcoming','next')&&await page.evaluate(()=>keptBusyRow===document.querySelector('.today-section .row-main')));
   await page.evaluate(()=>undoPending=false);await page.clock.runFor(30000);observed.after=await read();
   check('releasing Undo guard catches up latest date once safe',inGroup(observed.after,'past','next'));
  }else if(scenario==='due'){
   check('initial upcoming exact next deadline is present',inGroup(observed.before,'upcoming','next'));
   await page.clock.fastForward(1800001);observed.after=await read();
   check('open Today moves crossed exact deadline to past without user render',inGroup(observed.after,'past','next')&&!inGroup(observed.after,'upcoming','next'));
   check('all old obligations retained exactly once',observed.after.keys.length===observed.before.keys.length&&new Set(observed.after.keys).size===observed.after.keys.length&&[...observed.after.keys].sort().join()===[...observed.before.keys].sort().join());
  }else if(scenario==='window'){
   check('initial future unlock is labelled and unknown window has no open promise',observed.before.text.includes('尚未开放')&&!observed.before.text.includes('允许补交'));
   await page.clock.fastForward(60001);observed.after=await read();
   check('elapsed source lock is visible without stale open-window implication',await page.locator(`.row-main[data-task="${key('closing')}"] .source-column`).innerText().then(t=>t.includes('关闭时间')));
   check('elapsed unlock stops claiming not yet open without claiming permission',await page.locator(`.row-main[data-task="${key('opening')}"] .source-column`).innerText().then(t=>t.includes('请核对入口')&&!t.includes('尚未开放')&&!/允许提交|可补交|立即提交/.test(t)));
   check('unknown acceptance remains unannotated, single group has no heading',await page.locator(`.row-main[data-task="${key('window-unknown')}"] .warn-text`).count()===0&&observed.after.groups.length===0&&observed.after.headings.length===0);
  }else if(scenario==='boundary'){
   check('exact-now deadline starts in upcoming',inGroup(observed.before,'upcoming','now-a'));
   await page.clock.runFor(30000);observed.after=await read();
   check('ordinary 30s timer moves exact-now to past',inGroup(observed.after,'past','now-a'));
   check('rolling seven-day horizon includes the newly eligible exact item',observed.after.keys.includes(key('over-upper')));
   await page.clock.setFixedTime(new Date(ready.now*1000));await page.clock.runFor(30000);observed.reversed=await read();
   check('clock rollback restores original date membership and order',observed.reversed.keys.join()===observed.before.keys.join()&&inGroup(observed.reversed,'upcoming','now-a'));
   await page.evaluate(()=>window.keptRow=document.querySelector('.today-section .row-main'));
   await page.clock.runFor(30000);
   check('unchanged local time leaves exact row DOM node intact',await page.evaluate(()=>keptRow===document.querySelector('.today-section .row-main')));
  }else if(scenario==='midnight'){
   const before=await page.locator('#eyebrow').innerText();
   check('tomorrows personal target is not in todays agenda',await page.locator(`.personal-agenda [data-task="${key('tomorrow-plan')}"]`).count()===0);
   await page.clock.runFor(30000);observed.after=await read();
   check('local midnight advances calendar header',await page.locator('#eyebrow').innerText()!==before);
   check('local midnight brings actual next-day personal target into agenda',await page.locator(`.personal-agenda [data-task="${key('tomorrow-plan')}"]`).count()===1);
  }else if(scenario==='focus'){
   await page.locator(`[data-astra-review]`).focus();await page.clock.fastForward(1800001);observed.blocked=await read();
   check('non-task active control defers clock DOM replacement without stealing focus',inGroup(observed.blocked,'upcoming','next')&&await page.evaluate(()=>document.activeElement.hasAttribute('data-astra-review')));
   await page.locator(`.row-main[data-task="${key('next')}"]`).focus();const scroll=await page.evaluate(()=>window.scrollY);await page.clock.runFor(30000);observed.after=await read();
   check('unique exact task focus survives clock regrouping',inGroup(observed.after,'past','next')&&await page.evaluate(k=>document.activeElement.dataset.task===k,key('next')));
   check('reading scroll stays in place during local update',await page.evaluate(()=>window.scrollY)===scroll);
   await page.evaluate(()=>document.querySelector('#source-context details').open=true);await page.clock.runFor(30000);
   check('expanded source context is not collapsed or rebuilt',await page.locator('#source-context details').getAttribute('open')!==null);
  }else if(scenario==='draft'){
   await page.locator(`.row-main[data-task="${key('next')}"]`).click();await page.locator('[data-workspace-tab=plan]').click();
   const note=page.getByRole('textbox',{name:'我的备注',exact:true});await note.fill('【合成】未保存计划');await note.press('ArrowLeft');
   const kept=await page.evaluate(()=>{window.keptForm=document.querySelector('#task-edit');window.keptPage=document.querySelector('#content > .page');const n=keptForm.elements.note;return {start:n.selectionStart,end:n.selectionEnd,scroll:document.querySelector('.drawer-body').scrollTop}});
   await page.clock.fastForward(1800001);observed.blocked=await read();
   check('clock crossing retains live dirty plan, caret, focus and drawer scroll',await page.evaluate(p=>keptForm===document.querySelector('#task-edit')&&keptPage===document.querySelector('#content > .page')&&keptForm.dataset.dirty==='true'&&keptForm.elements.note.value==='【合成】未保存计划'&&document.activeElement===keptForm.elements.note&&keptForm.elements.note.selectionStart===p.start&&keptForm.elements.note.selectionEnd===p.end&&document.querySelector('.drawer-body').scrollTop===p.scroll,kept));
   check('drawer defers background date movement',inGroup(observed.blocked,'upcoming','next'));
   await page.locator('[data-workspace-tab=read]').click();await page.locator('.drawer [data-task-course-files]').click();await page.locator('#material-search').fill('【合成】搜索');
   await page.evaluate(()=>window.keptModal=document.querySelector('#modal'));await page.clock.runFor(30000);
   check('material modal and its query/focus survive clock tick',await page.evaluate(()=>keptModal===document.querySelector('#modal')&&keptModal.open&&document.querySelector('#material-search').value==='【合成】搜索'&&document.activeElement===document.querySelector('#material-search')&&keptForm===document.querySelector('#task-edit')));
   await page.locator('#modal [data-material-return]').click();await page.waitForFunction(()=>!document.querySelector('#modal').open);await page.locator('.drawer .close').click();await page.locator('#keep-editing').click();
   check('normal keep-editing retains the same unsaved form',await page.evaluate(()=>keptForm===document.querySelector('#task-edit')&&keptForm.dataset.dirty==='true'));
   await page.locator('.drawer .close').click();await page.locator('#discard-edits').click();await page.clock.runFor(30000);observed.after=await read();
   check('normal discard and return allow pending clock update without saving',inGroup(observed.after,'past','next')&&await page.locator('#task-edit').count()===0);
  }else if(scenario==='modal'){
   await page.locator('#header-actions [data-action=new_task]').click();const input=page.locator('#new-task [name=title]');await input.fill('【合成】未确认待办');await input.press('ArrowLeft');
   const kept=await page.evaluate(()=>{window.keptModalForm=document.querySelector('#new-task');const n=keptModalForm.elements.title;return {start:n.selectionStart,end:n.selectionEnd}});
   await page.clock.fastForward(1800001);observed.blocked=await read();
   check('new-task modal keeps unsaved text, caret and focus through boundary',await page.evaluate(p=>keptModalForm===document.querySelector('#new-task')&&keptModalForm.elements.title.value==='【合成】未确认待办'&&document.activeElement===keptModalForm.elements.title&&keptModalForm.elements.title.selectionStart===p.start&&keptModalForm.elements.title.selectionEnd===p.end,kept));
   check('open modal defers background deadline movement',inGroup(observed.blocked,'upcoming','next'));
   await page.keyboard.press('Escape');await page.clock.runFor(30000);observed.after=await read();check('closing modal allows deferred clock display update',inGroup(observed.after,'past','next'));
  }
  check('clock-only change makes no HTTP request or action',requests.length===requestCount&&!requests.some(r=>r.external||r.method==='POST'));
  check('all source, task-view and personal fields remain byte-equivalent',await facts()===originalFacts);
  const after=await(await page.request.get(base+'/api/state')).json();check('persisted synthetic source and personal records remain unchanged',JSON.stringify(saved)===JSON.stringify(after));
  check('no script errors',errors.length===0);check('source and test bytes stayed frozen during execution',JSON.stringify(startHashes)===JSON.stringify(hashes()));
 }catch(e){failure=e;}
 finally{
  try{if(browser)await browser.close()}catch(e){failure||=e}
  if(server){server.kill();await new Promise(resolve=>{if(server.exitCode!==null||server.signalCode!==null||server.pid===undefined)resolve();else server.once('exit',resolve)})}
  const report={status:failure?'FAIL':'PASS',scenario,check_count:checks.length,checks,observed,requests,errors,stderr,error:failure?.stack,source_hashes_start:startHashes,source_hashes_end:hashes(),scope:'Local-clock product Chromium DOM with synthetic HTTP/Store. Not native, packaged service, Canvas or deployment.'};
  fs.writeFileSync(path.join(out,'result.json'),JSON.stringify(report,null,2));console.log(JSON.stringify({status:report.status,scenario,checks:checks.length,error:failure?.message},null,2));if(failure)process.exitCode=1;
 }
})();
