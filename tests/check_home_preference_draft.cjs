/* Real product dialog controls → production preference AST/Store. Synthetic data only. */
const test=require('node:test'),assert=require('node:assert/strict'),{chromium}=require('playwright');
const cp=require('node:child_process'),fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const root=path.resolve(__dirname,'..'),output=path.resolve(process.env.CAMPUSKEEP_QA_ROOT);
const key='course_3/assignments/1005';
async function scenario(name,operation){
 const out=path.join(output,name);fs.mkdirSync(out,{recursive:true});
 let server,browser,page,stderr='',base,ready,checks=[],actions=[],errors=[];
 const check=(label,value)=>{assert(value,label);checks.push(label)};
 const sourceHashes=Object.fromEntries(['src/web/app.js','src/web/daily-driver.js','src/web/astra.js','tests/home_priority_fixture.py',__filename].map(file=>[path.relative(root,path.resolve(root,file)),crypto.createHash('sha256').update(fs.readFileSync(path.resolve(root,file))).digest('hex')]));
 try{
  server=cp.spawn('/usr/bin/python3',['-B','tests/home_priority_fixture.py',path.join(out,'store')],{cwd:root,stdio:['ignore','pipe','pipe']});
  server.stderr.on('data',chunk=>stderr+=chunk);
  ready=await new Promise((resolve,reject)=>{let text='';const timer=setTimeout(()=>reject(Error('fixture startup timeout')),10000);server.once('error',e=>{clearTimeout(timer);reject(e)});server.once('exit',code=>{clearTimeout(timer);reject(Error('fixture exited '+code+' '+stderr))});server.stdout.on('data',chunk=>{text+=chunk;if(text.includes('\n')){clearTimeout(timer);resolve(JSON.parse(text.split('\n')[0]))}})});
  base=`http://127.0.0.1:${ready.port}`;
  browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
  page=await browser.newPage({viewport:{width:760,height:740}});page.setDefaultTimeout(10000);
  page.on('pageerror',error=>errors.push(error.message));
  await page.addInitScript(now=>{const Real=Date;window.Date=class extends Real{constructor(...args){super(...(args.length?args:[now]))}static now(){return now}}},ready.now*1000);
  await page.route('**/*',route=>{assert.equal(new URL(route.request().url()).origin,base,'external transport forbidden');if(route.request().method()==='POST')actions.push(route.request().postDataJSON());return route.continue()});
  await page.goto(base+'/#overview');await page.waitForFunction(()=>window.campuskeepPageReady===true);
  const persisted=async()=>{const response=await page.request.get(base+'/api/state');assert(response.ok());return response.json()};
  const openPlan=async()=>{await page.locator('[data-astra-all-tasks]').click();await page.locator(`.row-main[data-task="${key}"]`).click();await page.getByRole('tab',{name:'我的计划',exact:true}).click();await page.getByLabel('我的备注',{exact:true}).waitFor()};
  const close=()=>page.getByRole('dialog',{name:'作业详情',exact:true}).getByRole('button',{name:'返回任务',exact:true}).click();
  const discard=async()=>{await close();const confirmation=page.getByRole('dialog').filter({has:page.getByRole('heading',{name:'个人计划还没有保存',exact:true})});await confirmation.getByRole('button',{name:'放弃修改',exact:true}).click();await page.waitForFunction(()=>!drawer)};
  const home=async()=>{await page.locator('nav [data-page=overview]').click();await page.locator('[data-astra-plans]').waitFor()};
  await operation({page,check,actions,persisted,openPlan,close,discard,home,out,base});
  check('no JavaScript errors',errors.length===0);
  fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status:'PASS',checks,actions,errors,sourceHashes,scope:'Actual Astra dialog/confirm/navigation controls, exact production preference AST + real Store; Chromium synthetic fixture, NOT packaged LocalService/native/Canvas'},null,2));
  console.log(name+': '+checks.length+' checks PASS');
 }catch(error){
  const state=await page?.evaluate(()=>({route:location.hash,preference:S?.tasks.find(t=>t.key==='course_3/assignments/1005')?.home_preference,dialog:document.querySelector('dialog[open]')?.innerText,toast:document.querySelector('#toast')?.textContent,dirty:document.querySelector('#task-edit')?.dataset.dirty,attention:[...document.querySelectorAll('[data-astra-attention] [data-task]')].map(n=>n.dataset.task)})).catch(()=>null);
  fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status:'FAIL',checks,actions,errors,state,stderr,sourceHashes,error:error.stack},null,2));throw error;
 }finally{await browser?.close();server?.kill();fs.writeFileSync(path.join(out,'server.log'),stderr)}
}
test('dirty plan → independently save attention → discard only plan → return Today',()=>scenario('discard-saved-attention',async({page,check,actions,persisted,openPlan,close,discard,home,out})=>{
 const before=await persisted(),original=before.tasks.find(t=>t.key===key);
 check('representative tomorrow plan is not already displayed on Today',await page.locator(`[data-astra-attention] [data-task="${key}"]`).count()===0&&await page.locator(`.personal-agenda [data-task="${key}"]`).count()===0);
 await openPlan();await page.getByLabel('我的备注',{exact:true}).fill('UNSAVED draft must not be persisted');
 await page.evaluate(()=>{window.qaForm=document.querySelector('#task-edit');qaForm.elements.note.setSelectionRange(3,8)});
 await page.getByLabel('首页安排',{exact:true}).selectOption('high');await page.waitForFunction(()=>document.querySelector('#toast')?.textContent==='首页安排已保存');
 const saved=await persisted();
 check('independent preference is persisted and personal plan is not saved',saved.tasks.find(t=>t.key===key).home_preference==='high'&&saved.tasks.find(t=>t.key===key).note===original.note&&actions.every(a=>a.action==='task_home_priority'));
 check('same live form and unsaved note remain after preference save',await page.evaluate(()=>document.querySelector('#task-edit')===qaForm&&qaForm.dataset.dirty==='true'&&qaForm.elements.note.value==='UNSAVED draft must not be persisted'&&qaForm.elements.note.selectionStart===3));
 await close();const confirmation=page.getByRole('dialog').filter({has:page.getByRole('heading',{name:'个人计划还没有保存',exact:true})});await confirmation.getByRole('button',{name:'继续编辑',exact:true}).click();
 check('real Continue Editing retains dirty form and saved preference selection',await page.evaluate(()=>document.querySelector('#task-edit')===qaForm&&qaForm.dataset.dirty==='true'&&document.querySelector('#task-home-priority').value==='high'));
 await discard();await home();await page.screenshot({path:path.join(out,'returned-today.png')});
 check('explicit discard then Today immediately displays independently saved attention',await page.locator(`[data-astra-attention] .row-main[data-task="${key}"]`).count()===1);
 const after=await persisted();
 check('discard removes only unsaved plan; source facts, saved plan and preference survive',after.tasks.find(t=>t.key===key).note===original.note&&after.tasks.find(t=>t.key===key).home_preference==='high'&&JSON.stringify(after.tasks.map(({home_preference,home_rank,home_visible,...t})=>t))===JSON.stringify(before.tasks.map(({home_preference,home_rank,home_visible,...t})=>t)));
 check('no implicit plan save or browser draft store',actions.every(a=>a.action==='task_home_priority')&&await page.evaluate(()=>localStorage.length===0&&sessionStorage.length===0));
}));
test('older in-flight state read cannot hide saved preference or replace newer plan typing',()=>scenario('preference-after-older-get',async({page,check,actions,persisted,openPlan,discard,home,base})=>{
 await openPlan();const original=await persisted();let reads=0,releaseOld,oldStarted;
 const started=new Promise(resolve=>oldStarted=resolve),gate=new Promise(resolve=>releaseOld=resolve);
 await page.route(base+'/api/state',async route=>{const response=await route.fetch();reads++;if(reads===1){oldStarted();await gate}await route.fulfill({response})});
 await page.evaluate(()=>{window.qaOldRefresh=refresh();void 0});await started;
 await page.getByLabel('我的备注',{exact:true}).fill('draft before independent save');
 await page.evaluate(()=>window.qaForm=document.querySelector('#task-edit'));
 const saved=page.waitForResponse(r=>r.url().endsWith('/api/action')&&r.request().postDataJSON().action==='task_home_priority');
 await page.getByLabel('首页安排',{exact:true}).selectOption('high');await saved;
 await page.getByLabel('我的备注',{exact:true}).fill('newer input while older read is held');
 await page.getByLabel('我的备注',{exact:true}).evaluate(n=>n.setSelectionRange(4,10));
 check('preference save waits for older read instead of claiming its snapshot is current',reads===1&&await page.evaluate(()=>document.querySelector('#toast').textContent!=='首页安排已保存'));
 releaseOld();await page.waitForFunction(()=>document.querySelector('#toast').textContent==='首页安排已保存');
 check('fresh state read follows old GET and includes actually saved preference',reads===2&&await page.evaluate(()=>S.tasks.find(t=>t.key==='course_3/assignments/1005').home_preference==='high'));
 check('read responses preserve newest dirty form, note, caret and focus',await page.evaluate(()=>document.querySelector('#task-edit')===qaForm&&qaForm.dataset.dirty==='true'&&qaForm.elements.note.value==='newer input while older read is held'&&qaForm.elements.note.selectionStart===4&&document.activeElement===qaForm.elements.note));
 await discard();await home();check('saved attention is visible immediately after older read and explicit discard',await page.locator(`[data-astra-attention] .row-main[data-task="${key}"]`).count()===1);
 const after=await persisted();check('both rounds of unsaved typing stayed out of real Store',after.tasks.find(t=>t.key===key).note===original.tasks.find(t=>t.key===key).note&&actions.every(a=>a.action==='task_home_priority'));
}));
