const test=require('node:test'),assert=require('node:assert/strict'),{chromium}=require('playwright'),cp=require('node:child_process'),fs=require('node:fs'),path=require('node:path');
const root=path.resolve(__dirname,'..'),main=path.resolve(process.env.CAMPUSKEEP_QA_ROOT);
async function scenario(name,operation){
 const out=path.join(main,name);fs.mkdirSync(out,{recursive:true});let server,browser,page,stderr='',checks=[],actions=[],errors=[],base,ready;
 const check=(label,value)=>{assert(value,label);checks.push(label)};
 try{
  server=cp.spawn('/usr/bin/python3',['-B','tests/home_priority_fixture.py',path.join(out,'store')],{cwd:root,stdio:['ignore','pipe','pipe']});server.stderr.on('data',chunk=>stderr+=chunk);
  ready=await new Promise((resolve,reject)=>{let text='';const timer=setTimeout(()=>reject(new Error('fixture startup timeout')),10000);server.once('error',e=>{clearTimeout(timer);reject(e)});server.once('exit',code=>{clearTimeout(timer);reject(new Error('fixture exited '+code+' '+stderr))});server.stdout.on('data',chunk=>{text+=chunk;if(text.includes('\n')){clearTimeout(timer);resolve(JSON.parse(text.split('\n')[0]))}})});
  base=`http://127.0.0.1:${ready.port}`;browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});page=await browser.newPage({viewport:{width:1180,height:820}});
  page.on('pageerror',error=>errors.push(error.message));await page.addInitScript(now=>{const R=Date;window.Date=class extends R{constructor(...args){super(...(args.length?args:[now]))}static now(){return now}}},ready.now*1000);
  await page.route('**/*',route=>{assert.equal(new URL(route.request().url()).origin,base,'external transport forbidden');if(route.request().method()==='POST')actions.push(route.request().postDataJSON());return route.continue()});
  await page.goto(base+'/#overview');await page.waitForFunction(()=>campuskeepPageReady===true);
  const deadlines=()=>page.locator('.today-section').filter({has:page.getByRole('heading',{name:'截止提醒',exact:true})}).locator('.row-main').evaluateAll(nodes=>nodes.map(n=>n.dataset.task));
  const home=async()=>{if(await page.locator('.drawer [data-close-drawer]').isVisible())await page.locator('.drawer [data-close-drawer]').click();await page.locator('nav [data-page=overview]').click();await page.locator('[data-astra-plans]').waitFor()};
  const invariant=()=>page.evaluate(()=>JSON.stringify(S.tasks.map(({home_preference,home_rank,home_visible,...task})=>task)));
  await operation({page,check,home,deadlines,invariant,actions,out,ready});check('no script errors',errors.length===0);
  const metadata=await page.evaluate(()=>S._test_home_priority);
  fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status:'PASS',checks,actions,errors,metadata,scope:'Actual product DOM→exact production preference branch AST→real Store→fresh projected state; NOT full rc_runtime activation/LocalService/native/Canvas'},null,2));console.log(`${name}: ${checks.length} checks PASS`);
 }catch(error){fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status:'FAIL',checks,actions,errors,stderr,error:error.stack},null,2));throw error}finally{await browser?.close();server?.kill();fs.writeFileSync(path.join(out,'server.log'),stderr)}
}
test('save high → find tomorrow preparation on Today → open → normal restores automatic display',()=>scenario('prepare-tomorrow',async({page,check,home,deadlines,invariant,actions,out})=>{
 const key='course_3/assignments/1005',before=await invariant(),due=await deadlines();
 await page.locator('[data-astra-all-tasks]').click();await page.locator('.row-main').filter({hasText:'课堂展示 · 设计取舍'}).click();await page.locator('[data-workspace-tab=plan]').click();check('home arrangement is directly reachable in My Plan, not hidden under Records',await page.locator('#task-home-priority').isVisible());await page.locator('#task-home-priority').selectOption('high');
 await page.waitForFunction(key=>S.tasks.find(t=>t.key===key).home_preference==='high',key);
 check('real production preference branch saves high without touching personal plan',await invariant()===before);
 await home();const focused=page.locator('[data-astra-attention] .row-main').filter({hasText:'课堂展示 · 设计取舍'});
 check('student can find tomorrow preparation on Today after selecting high',await focused.count()===1);
 check('focus is explicit attention, not a new personal-completion action',await page.locator('[data-astra-attention] [data-complete],[data-astra-attention] [data-select-task]').count()===0);
 const target=await page.evaluate(key=>date(taskTarget(S.tasks.find(t=>t.key===key))),key);check('tomorrow personal target remains identified separately from official due',await focused.locator('.personal-column').innerText().then(t=>t.includes('目标')&&t.includes(target)));
 await page.screenshot({path:path.join(out,'focused-tomorrow.png')});await focused.click();check('focus row opens same task details',await page.evaluate(key=>drawer?.key===key,key));
 await page.locator('[data-workspace-tab=plan]').click();await page.locator('#task-home-priority').selectOption('normal');await page.waitForFunction(key=>S.tasks.find(t=>t.key===key).home_preference==='normal',key);await home();
 check('normal removes special focus without removing a task or changing deadline group',await page.locator('[data-astra-attention]').count()===0&&JSON.stringify(await deadlines())===JSON.stringify(due)&&await invariant()===before);
 await page.reload();await page.waitForFunction(()=>campuskeepPageReady);check('normal preference survives fresh state read from persistent Store',await page.evaluate(key=>S.tasks.find(t=>t.key===key).home_preference==='normal',key));
 check('attention choices never emit task edits or OS/network actions',actions.every(a=>['task_home_priority','activity_read'].includes(a.action)));
}));
test('attention preserves source/plan boundaries and existing task selection',()=>scenario('scope-boundaries',async({page,check,home,deadlines,invariant,actions})=>{
 const keys={today:'course_4/assignments/1002',study:'course_3/assignments/1008',offline:'course_4/assignments/1011',sourceOnly:'course_5/assignments/1010',unknown:'course_5/assignments/1003',completed:'course_2/assignments/1001',history:'course_6/assignments/1007',archived:'course_2/assignments/1013',doneUnsubmitted:'course_1/assignments/1006'},before=await invariant(),due=await deadlines();
 await page.evaluate(async keys=>{for(const key of keys)await api({action:'task_home_priority',key,value:'high'});await refresh()},Object.values(keys));
 const focused=()=>page.locator('[data-astra-attention] .row-main');
 const focusedKeys=await focused().evaluateAll(nodes=>nodes.map(n=>n.dataset.task)),expected=[keys.study,keys.offline,keys.sourceOnly,keys.unknown,keys.doneUnsubmitted];
 check('only explicit eligible attention appears; complete/history/archive stay out',JSON.stringify([...focusedKeys].sort())===JSON.stringify([...expected].sort())&&new Set(focusedKeys).size===focusedKeys.length);
 const agenda=page.locator(`.personal-agenda [data-task="${keys.today}"]`);
 check('already-visible personal target is marked high without duplicate attention row',await agenda.count()===1&&await agenda.innerText().then(t=>t.includes('优先关注'))&&!focusedKeys.includes(keys.today));
 const study=page.locator(`[data-astra-attention] [data-task="${keys.study}"]`),unknown=page.locator(`[data-astra-attention] [data-task="${keys.unknown}"]`),personalDone=page.locator(`[data-astra-attention] [data-task="${keys.doneUnsubmitted}"]`);
 check('received undated study stays received with no invented personal date',await study.locator('.source-column').innerText().then(t=>t.includes('已提交'))&&await study.locator('.personal-column').innerText().then(t=>t.includes('未设目标')));
 check('no-online/source-only/unknown records retain their distinct meaning',await page.locator(`[data-astra-attention] [data-task="${keys.offline}"] .source-column`).innerText().then(t=>t.includes('无需在线提交'))&&await unknown.locator('.source-column').innerText().then(t=>/未知|核对/.test(t))&&await page.evaluate(keys=>!S.tasks.find(t=>t.key===keys.sourceOnly).task_view.personal_remaining&&!S.tasks.find(t=>t.key===keys.unknown).task_view.source_obligation,keys));
 check('personal done never resolves an unsubmitted source obligation',await personalDone.locator('.personal-column').innerText().then(t=>t.includes('个人已完成'))&&await personalDone.locator('.source-column').innerText().then(t=>t.includes('未提交'))&&await page.evaluate(key=>S.tasks.find(t=>t.key===key).task_view.source_obligation,keys.doneUnsubmitted));
 check('attention never changes deadline membership/order or source/personal data',JSON.stringify(await deadlines())===JSON.stringify(due)&&await invariant()===before);
 await page.evaluate(()=>{batchMode=true;render()});check('Today shows no orphan batch controls from earlier Tasks mode',await page.locator('#content [data-select-task]').count()===0);
 await page.locator('[data-astra-all-tasks]').click();await page.locator('#search').waitFor();if(await page.locator('[data-batch-toggle]').innerText()==='批量整理')await page.locator('[data-batch-toggle]').click();check('normal Tasks still offers batch selection after readonly home rendering',await page.locator('[data-select-task]').count()>0);await home();
 await page.evaluate(async key=>{await api({action:'task_home_priority',key,value:'hidden'});await refresh()},keys.study);
 check('hidden attention disappears without deleting the stored task',await page.locator(`[data-astra-attention] [data-task="${keys.study}"]`).count()===0&&await page.evaluate(key=>S.tasks.some(t=>t.key===key),keys.study));
 await page.locator('[data-astra-hidden]').click();await page.locator('#search').waitFor();check('hidden task remains reachable in complete inventory',await page.locator(`[data-task="${keys.study}"]`).count()===1);
 await page.evaluate(async keys=>{for(const key of keys)await api({action:'task_home_priority',key,value:'normal'});await refresh()},Object.values(keys));await home();check('empty special-focus section disappears, not the task archive',await page.locator('[data-astra-attention]').count()===0&&await page.evaluate(()=>S.tasks.length===20));
 const denied=await page.evaluate(async key=>{try{await api({action:'task_home_priority',key,value:'invalid'});return false}catch{return true}},keys.study);check('unchanged production branch still rejects invalid preference',denied&&await invariant()===before);
 check('attention operations never save or mutate personal work',actions.every(a=>['task_home_priority','activity_read'].includes(a.action)));
}));
test('archived unknown is verification, while a proven unresolved source remains explicit',()=>scenario('archive-source-authority',async({page,check,home})=>{
 const unknownKey='course_2/assignments/1013',knownKey='course_4/assignments/1002',facts=await page.evaluate(()=>JSON.stringify(S.tasks.map(t=>({key:t.key,canvas_status:t.canvas_status,source_due:t.source_due,source_due_at:t.source_due_at}))));
 check('archive warning does not infer a proven obligation from unknown source',await page.evaluate(key=>!S.tasks.find(t=>t.key===key).task_view.source_obligation,unknownKey)&&await page.locator('[data-astra-archived]').locator('..').innerText().then(t=>t.includes('提交状态')&&!t.includes('来源义务')));
 await page.locator('[data-astra-archived]').click();await page.locator('#search').waitFor();const row=page.locator(`[data-task="${unknownKey}"]`);
 check('archived unknown row stays a verification warning',await row.locator('.source-column').innerText().then(t=>t.includes('待核对')&&!t.includes('来源义务')));
 await row.click();check('archived unknown detail makes no obligation claim',await page.locator('.canvas-facts .warn-text').innerText().then(t=>t.includes('核对')&&!t.includes('来源义务')));await page.locator('.drawer [data-close-drawer]').click();
 await page.evaluate(async key=>{await api({action:'task',key,patch:{status:'archived'}});await refresh()},knownKey);
 const known=page.locator(`[data-task="${knownKey}"]`);check('verified unresolved obligation remains explicit in archived row',await known.locator('.source-column').innerText().then(t=>t.includes('来源义务'))&&await page.evaluate(key=>S.tasks.find(t=>t.key===key).task_view.source_obligation,knownKey));
 await known.click();check('verified unresolved obligation remains explicit in detail',await page.locator('.canvas-facts .warn-text').innerText().then(t=>t.includes('来源义务')));
 check('UI explanation never rewrites source evidence',await page.evaluate(facts=>JSON.stringify(S.tasks.map(t=>({key:t.key,canvas_status:t.canvas_status,source_due:t.source_due,source_due_at:t.source_due_at})))===facts,facts));
}));
