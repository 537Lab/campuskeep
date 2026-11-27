/* Today hierarchy: synthetic source inputs → real project/Store → actual DOM and pointer. */
const test=require('node:test'),assert=require('node:assert/strict'),{chromium}=require('playwright');
const cp=require('node:child_process'),fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const root=path.resolve(__dirname,'..'),outRoot=path.resolve(process.env.CAMPUSKEEP_QA_ROOT);
const high=['course_3/assignments/1005','course_3/assignments/1008','course_5/assignments/1010','course_4/assignments/1011','course_5/assignments/1003','course_1/assignments/1006'];
const urgent='course_4/assignments/99001';
async function scenario(name,mode,operation){
 const out=path.join(outRoot,name);fs.mkdirSync(out,{recursive:true});let server,browser,page,stderr='',checks=[],measurements=[],actions=[],errors=[],base;
 const check=(label,value)=>{assert(value,label);checks.push(label)};
 const sourceHashes=Object.fromEntries(['src/web/astra.js','src/web/daily-driver.js','tests/today_priority_fixture.py','tests/home_priority_fixture.py'].map(n=>[n,crypto.createHash('sha256').update(fs.readFileSync(path.join(root,n))).digest('hex')]));
 try{
  server=cp.spawn('/usr/bin/python3',['-B','tests/today_priority_fixture.py',path.join(out,'store'),mode],{cwd:root,stdio:['ignore','pipe','pipe']});server.stderr.on('data',chunk=>stderr+=chunk);
  const ready=await new Promise((resolve,reject)=>{let text='';const timer=setTimeout(()=>reject(Error('fixture startup timeout')),10000);server.once('error',e=>{clearTimeout(timer);reject(e)});server.once('exit',code=>{clearTimeout(timer);reject(Error('fixture exited '+code+' '+stderr))});server.stdout.on('data',chunk=>{text+=chunk;if(text.includes('\n')){clearTimeout(timer);resolve(JSON.parse(text.split('\n')[0]))}})});
  base=`http://127.0.0.1:${ready.port}`;browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});page=await browser.newPage({viewport:{width:760,height:740}});page.setDefaultTimeout(10000);
  page.on('pageerror',e=>errors.push(e.message));await page.addInitScript(now=>{const Real=Date;window.Date=class extends Real{constructor(...args){super(...(args.length?args:[now]))}static now(){return now}}},ready.now*1000);
  await page.route('**/*',route=>{assert.equal(new URL(route.request().url()).origin,base,'external transport forbidden');if(route.request().method()==='POST')actions.push(route.request().postDataJSON());return route.continue()});
  await page.goto(base+'/#overview');await page.waitForFunction(()=>window.campuskeepPageReady);await page.waitForTimeout(650);
  const measure=()=>page.evaluate(key=>{const sections=[...document.querySelectorAll('#content .today-section')],due=sections.find(s=>s.querySelector('h2')?.textContent==='截止提醒'),plans=sections.find(s=>s.querySelector('h2')?.textContent==='我的安排'),attention=document.querySelector('[data-astra-attention]'),target=due.querySelector(`[data-task="${key}"]`),rect=n=>{if(!n)return null;const r=n.getBoundingClientRect();return {top:r.top,bottom:r.bottom,height:r.height}};return {scrollY,viewport:{width:innerWidth,height:innerHeight},due:rect(due),plans:rect(plans),attention:rect(attention),urgent:rect(target),urgentTitle:rect(target?.querySelector('.row-title')),deadlineKeys:[...due.querySelectorAll('[data-task]')].map(n=>n.dataset.task),planKeys:[...plans.querySelectorAll('[data-task]')].map(n=>n.dataset.task),attentionKeys:[...attention?.querySelectorAll('[data-task]')||[]].map(n=>n.dataset.task),documentWidth:document.documentElement.scrollWidth}},urgent);
  const preference=async(keys,value)=>{await page.evaluate(async({keys,value})=>{for(const key of keys)await api({action:'task_home_priority',key,value});await refresh()}, {keys,value});await page.evaluate(()=>scrollTo(0,0));await page.waitForTimeout(650)};
  await operation({page,check,measure,preference,measurements,actions,out});check('no JavaScript errors',errors.length===0);
  fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status:'PASS',checks,measurements,actions,errors,sourceHashes,scope:'Actual product DOM / exact preference AST+Store / synthetic source project; headless Chromium, NOT native or student acceptance'},null,2));console.log(name+': '+checks.length+' checks PASS');
 }catch(error){const diagnostic=await page?.evaluate(()=>({ready:window.campuskeepPageReady,route:location.hash,visibility:document.visibilityState,body:document.body.innerText.slice(0,1200),hasState:typeof S!=='undefined'&&!!S,refreshPending:typeof refreshPromise!=='undefined'&&!!refreshPromise})).catch(()=>null);fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status:'FAIL',checks,measurements,actions,errors,stderr,sourceHashes,diagnostic,error:error.stack},null,2));throw error}finally{await browser?.close();server?.kill();fs.writeFileSync(path.join(out,'fixture.log'),stderr)}
}
test('official deadline position does not depend on 0, 6 or 12 attention choices',()=>scenario('official-first-screen','standard',async({page,check,measure,preference,measurements,actions,out})=>{
 const extra=Array.from({length:6},(_,i)=>'course_4/assignments/'+(99100+i)),keys=[...high,...extra];
 const dataBefore=await page.evaluate(()=>JSON.stringify(S.tasks.map(({home_preference,home_rank,home_visible,...t})=>t)));let first;
 for(const count of [6,0,12]){
  await preference(keys,'normal');await preference(keys.slice(0,count),'high');const m=await measure();measurements.push({attentionCount:count,...m});
  check(count+' attention choices keep deadline section before attention and plans',m.due.top<m.plans.top&&(!m.attention||m.due.top<m.attention.top));
  check(count+' attention choices keep urgent full row visible on narrow first screen',m.scrollY===0&&m.urgent.top>=0&&m.urgent.bottom<=m.viewport.height&&m.documentWidth<=m.viewport.width);
  if(first)check(count+' attention choices preserve deadline position, keys/order and planned keys',m.due.top===first.due.top&&JSON.stringify(m.deadlineKeys)===JSON.stringify(first.deadlineKeys)&&JSON.stringify(m.planKeys)===JSON.stringify(first.planKeys));else first=m;
  const row=page.locator(`.today-section .row-main[data-task="${urgent}"]`),bounds=await row.boundingBox();await page.mouse.click(bounds.x+80,bounds.y+bounds.height/2);
  check(count+' attention choices open correct urgent facts in one raw click without scroll',await page.evaluate(key=>drawer?.key===key&&scrollY===0,urgent)&&await page.locator('.canvas-facts').innerText().then(t=>t.includes('未提交')&&t.includes('12:30')));
  await page.getByRole('button',{name:'返回任务',exact:true}).click();
  if(count===6)await page.screenshot({path:path.join(out,'six-high-first-screen-NONNATIVE.png')});
 }
 check('layout and preference choices preserve all source and personal fields',await page.evaluate(before=>JSON.stringify(S.tasks.map(({home_preference,home_rank,home_visible,...t})=>t))===before,dataBefore)&&actions.every(a=>a.action==='task_home_priority'));
 await page.setViewportSize({width:1180,height:820});await page.evaluate(()=>scrollTo(0,0));const wide=await measure();measurements.push({case:'wide',...wide});check('wide first screen also exposes urgent row without overflow',wide.urgent.bottom<=wide.viewport.height&&wide.documentWidth<=wide.viewport.width);
}));
test('empty official deadlines retain attention then personal plans then original empty state',()=>scenario('no-official-due','no-due',async({page,check,measure,measurements})=>{
 const m=await measure();measurements.push(m);
 check('empty official section remains a single original empty state',m.deadlineKeys.length===0&&await page.getByRole('heading',{name:'截止提醒',exact:true}).count()===1);
 check('no due preserves original attention before plans and does not add a leading placeholder',m.attention&&m.attention.top<m.plans.top&&m.plans.top<m.due.top);
 check('existing personal targets remain visible as plans, not official deadlines',m.planKeys.includes('course_4/assignments/1002')&&await page.locator('.personal-agenda').innerText().then(t=>t.includes('个人目标')));
 await page.locator('[data-astra-all-tasks]').click();await page.locator('#search').waitFor();check('all tasks remains reachable from empty official section',await page.evaluate(()=>astraView==='all'&&astraPersonal==='all'&&astraSource==='all'));
}));
for(const mode of ['future-only','many-overdue'])test('crowded hierarchy remains truthful and reachable: '+mode,()=>scenario(mode,mode,async({page,check,measure,preference,measurements,out})=>{
 await preference(high,'normal');const zero=await measure();measurements.push({case:'zero-high',...zero});await preference(high,'high');const six=await measure();measurements.push({case:'six-high',...six});
 check('attention never shifts official section or changes its members in '+mode,six.due.top===zero.due.top&&JSON.stringify(six.deadlineKeys)===JSON.stringify(zero.deadlineKeys));
 check('personal plans retain original membership even when below first screen',JSON.stringify(six.planKeys)===JSON.stringify(zero.planKeys)&&six.planKeys.length>0);
 const rawClick=async locator=>{const before=await locator.boundingBox(),height=await page.evaluate(()=>innerHeight),delta=before.y+before.height>height?before.y+before.height-height+24:before.y<0?before.y-24:0;if(delta){await page.mouse.wheel(0,delta);await page.waitForTimeout(200)}const after=await locator.boundingBox();assert(after.y>=0&&after.y+after.height<=height,'target must be visible before raw click');const scroll=await page.evaluate(()=>scrollY);await page.mouse.click(after.x+after.width/2,after.y+after.height/2);return {before,delta,scroll,rawClicks:1}};
 const urgentCost=await rawClick(page.locator(`.today-section .row-main[data-task="${urgent}"]`));check('official target remains reachable by measured scrolling and a real pointer click',await page.evaluate(key=>drawer?.key===key,urgent));await page.getByRole('button',{name:'返回任务',exact:true}).click();await page.evaluate(()=>scrollTo(0,0));
 const planCost=await rawClick(page.locator('[data-astra-plans]'));await page.locator('#search').waitFor();check('student can still open all personal plans with original explicit sort',await page.evaluate(()=>astraPersonal==='planned'&&sort==='personal'));
 measurements.push({interactionCosts:{urgent:urgentCost,allPlans:planCost},limit:'Programmatically determined wheel distances and raw pointer clicks; not human search-time or full first-screen UX acceptance'});
 await page.locator('nav [data-page=overview]').click();await page.locator('[data-astra-plans]').waitFor();await page.evaluate(()=>scrollTo(0,0));await page.waitForTimeout(650);await page.screenshot({path:path.join(out,'crowded-first-screen-NONNATIVE.png')});
}));
test('personal plans stay first-screen reachable through crowded Today and goal-free ongoing edit',()=>scenario('plans-first-screen-entry','many-overdue',async({page,check,measure,measurements,actions,out})=>{
 const before=await measure();measurements.push({case:'before-entry',...before});const entry=page.locator('[data-astra-plans]'),bounds=await entry.boundingBox();
 check('exactly one existing personal-plan entry is visible on crowded narrow first screen',await entry.count()===1&&bounds.y>=0&&bounds.y+bounds.height<=740&&before.scrollY===0);
 const sourceBefore=await page.evaluate(()=>JSON.stringify(S.tasks.map(t=>({key:t.key,canvas_status:t.canvas_status,source_due:t.source_due,source_due_at:t.source_due_at}))));
 await page.mouse.click(bounds.x+bounds.width/2,bounds.y+bounds.height/2);await page.locator('#search').waitFor();
 check('one raw click opens the same complete personal-plan view and explicit personal sort',await page.evaluate(()=>astraView==='all'&&astraPersonal==='planned'&&astraSource==='all'&&sort==='personal'&&scrollY===0));
 const key='course_3/assignments/1008';await page.locator(`.row-main[data-task="${key}"]`).click();await page.getByRole('tab',{name:'我的计划',exact:true}).click();await page.getByLabel('我的备注',{exact:true}).fill('Explicitly saved goal-free study follow-up');await page.locator('#task-edit [name=status]').selectOption('doing');
 await page.locator('#task-edit button[type=submit]').click();await page.waitForFunction(key=>!savingTask&&document.querySelector('#task-edit')?.dataset.dirty!=='true'&&S.tasks.find(t=>t.key===key).note==='Explicitly saved goal-free study follow-up',key);
 check('normal Save preserves an ongoing personal study plan without inventing a target date',await page.evaluate(key=>S.tasks.find(t=>t.key===key).personal_due===null&&S.tasks.find(t=>t.key===key).status==='doing',key)&&actions.filter(a=>a.action==='task').length===1);
 await page.getByRole('button',{name:'返回任务',exact:true}).click();await page.locator('nav [data-page=overview]').click();await page.locator('[data-astra-plans]').waitFor();await page.evaluate(()=>scrollTo(0,0));await page.waitForTimeout(650);await page.screenshot({path:path.join(out,'plans-entry-first-screen-NONNATIVE.png')});
 const back=await page.locator('[data-astra-plans]').boundingBox();await page.mouse.click(back.x+back.width/2,back.y+back.height/2);await page.locator('#search').waitFor();
 check('saved goal-free ongoing task remains discoverable on the next real plan entry',await page.locator(`.row-main[data-task="${key}"] .personal-column`).innerText().then(t=>t.includes('进行中')&&t.includes('未设目标')));
 check('personal edit and repeated navigation leave all official facts unchanged',await page.evaluate(before=>JSON.stringify(S.tasks.map(t=>({key:t.key,canvas_status:t.canvas_status,source_due:t.source_due,source_due_at:t.source_due_at})))===before,sourceBefore));
 await page.locator('nav [data-page=overview]').click();await page.locator('[data-astra-plans]').waitFor();await page.evaluate(()=>scrollTo(0,0));const final=await measure();measurements.push({case:'after-return',...final});
 check('plan-entry promotion does not change official members or ordering',JSON.stringify(final.deadlineKeys)===JSON.stringify(before.deadlineKeys));
}));
test('plan entry respects existing route-level search and course clearing without data writes',()=>scenario('plans-entry-filter-scope','standard',async({page,check,actions})=>{
 await page.locator('[data-astra-all-tasks]').click();await page.locator('#search').waitFor();await page.locator('#course-filter').selectOption('course_1');await page.locator('#search').fill('Unrelated prior material search');
 await page.locator('nav [data-page=overview]').click();await page.locator('[data-astra-plans]').waitFor();await page.locator('nav [data-page=tasks]').click();await page.locator('#search').waitFor();
 check('ordinary navigation retains its pre-existing route-level search and course clearing contract',await page.locator('#search').inputValue()===''&&await page.locator('#course-filter').inputValue()==='');
 await page.locator('nav [data-page=overview]').click();await page.locator('[data-astra-plans]').waitFor();const bounds=await page.locator('[data-astra-plans]').boundingBox();await page.mouse.click(bounds.x+bounds.width/2,bounds.y+bounds.height/2);await page.locator('#search').waitFor();
 check('explicit all-plans entry does not inherit hidden search or course restrictions',await page.locator('#search').inputValue()===''&&await page.locator('#course-filter').inputValue()===''&&await page.evaluate(()=>astraPersonal==='planned'&&astraView==='all'&&astraSource==='all'&&sort==='personal'));
 check('source tasks with personal targets and submitted goal-free study are both discoverable',await page.locator('.row-main[data-task="course_4/assignments/1002"]').count()===1&&await page.locator('.row-main[data-task="course_3/assignments/1008"]').count()===1);
 check('navigation does not write preferences, source facts or personal plans',actions.length===0);
}));
