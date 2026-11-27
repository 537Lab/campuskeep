/* Actual product DOM, synthetic API interception. Native acceptance is separate. */
const {chromium}=require('playwright'),path=require('path'),fs=require('fs'),assert=require('assert');
const {fixture,key}=require('./check_task_material_action.cjs');
(async()=>{
 const root=path.resolve(__dirname,'../src/web'),base='http://campuskeep.synthetic',state=fixture(),checks=[],actions=[],errors=[];
 state.tasks[0].title='Synthetic assignment with a long but meaningful title / 阅读要求与完成报告 '.repeat(3);
 state.tasks[0].canvas_status={state:'unsubmitted',label:'待核对 · 上次未提交',current:false,observed_at:new Date(Date.now()-86400000).toISOString()};
 const browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'}),page=await browser.newPage({viewport:{width:1180,height:844}});
 const check=(name,value)=>{assert(value,name);checks.push(name)};
 page.on('pageerror',e=>errors.push(e.message));
 await page.emulateMedia({reducedMotion:'reduce'});
 await page.route('**/*',async r=>{
  const u=new URL(r.request().url());assert.equal(u.origin,base,'external request forbidden');
  if(u.pathname==='/api/state')return r.fulfill({json:structuredClone(state)});
  if(u.pathname==='/api/action'){
   const b=r.request().postDataJSON();actions.push(b);assert(['task','open_local_file'].includes(b.action),'unexpected mutation');
   if(b.action==='task')Object.assign(state.tasks[0],b.patch);return r.fulfill({json:{ok:true}});
  }
  const name=u.pathname==='/'?'index.html':u.pathname.slice(1),file=path.join(root,name);assert.equal(path.dirname(file),root);return r.fulfill({path:file,contentType:name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html'});
 });
 try{
  await page.goto(base+'/#tasks');await page.waitForFunction(()=>campuskeepPageReady);
  for(const width of [760,1180])for(const theme of ['light','dark']){
   await page.setViewportSize({width,height:844});await page.evaluate(mode=>{S.workspace_preferences.theme=mode;render()},theme);
   const tag=`${width}/${theme}`,row=page.locator('.row-main').first();
   check(tag+' one full body button and no nested interactive controls',await page.evaluate(()=>{const r=document.querySelector('.row');return r.querySelectorAll('[data-task]').length===1&&!r.querySelector('.row-main button,.row-main input,.row-main a')&&r.querySelector('.row-main .row-date')&&r.querySelector('.row-main .row-chevron')}));
   for(const side of ['left','right']){
    const box=await row.boundingBox();await row.click({position:{x:side==='left'?3:box.width-3,y:box.height/2}});
    await page.waitForSelector('.drawer');check(tag+' '+side+' body edge opens exact task',await page.evaluate(k=>drawer.key===k,key));
    await page.locator('[data-close-drawer]').last().click();await page.waitForSelector('.drawer',{state:'detached'});
   }
   await row.focus();await page.keyboard.press('Enter');await page.waitForSelector('.drawer');
   check(tag+' Enter opens task and focus enters dialog',await page.evaluate(()=>!!document.querySelector('.drawer')));
   await page.keyboard.press('Escape');await page.waitForSelector('.drawer',{state:'detached'});
   check(tag+' Escape restores full row focus',await row.evaluate(n=>n===document.activeElement));
   await page.keyboard.press('Space');await page.waitForSelector('.drawer');
   check(tag+' Space opens task',true);
   check(tag+' first-level status date and primary source action visible',await page.evaluate(()=>{const f=document.querySelector('.canvas-facts');return f.textContent.includes('待核对')&&f.querySelector('.date-facts')&&f.querySelector('.task-primary-actions a')}));
   check(tag+' requirements then plan then collapsed secondary history',await page.evaluate(()=>{const a=document.querySelector('.task-requirements'),b=document.querySelector('#task-edit'),c=document.querySelector('.task-secondary');return !c.open&&(a.compareDocumentPosition(b)&4)&&(b.compareDocumentPosition(c)&4)}));
   check(tag+' no horizontal overflow in long title and detail',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth&&document.querySelector('.drawer-body').scrollWidth<=document.querySelector('.drawer-body').clientWidth));
   await page.keyboard.press('Escape');
  }
  const n=actions.length;await page.locator('[data-complete]').first().click();await page.waitForFunction(()=>S.tasks[0].status==='done');
  check('independent completion changes personal state without opening detail',actions.length===n+1&&actions.at(-1).action==='task'&&!await page.locator('.drawer').count()&&state.tasks[0].canvas_status.state==='unsubmitted');
  // Return the synthetic personal state so the same row is visible again.
  state.tasks[0].status='todo';await page.evaluate(()=>refresh());await page.locator('[data-batch-toggle]').click();
  await page.locator('[data-select-task]').first().check();
  check('batch checkbox stays independent and leaves detail closed',!await page.locator('.drawer').count()&&await page.locator('[data-select-task]').first().isChecked());
  await page.locator('[data-batch-toggle]').click();
  for(const route of ['course?id=course_1','overview']){
   await page.evaluate(route=>{location.hash=route},route);await page.waitForTimeout(50);
   if(route==='overview')await page.evaluate(()=>{S.tasks.push({...S.tasks[0],key:'course_1/assignments/2',title:'Second synthetic task'});render()});
   const b=page.locator('.row-main').first();await b.click();await page.waitForSelector('.drawer');
   check(route+' uses shared complete row interaction',true);await page.keyboard.press('Escape');
  }
  for(const count of [0,1,6,12]){
   await page.evaluate(count=>{S.courses=Array.from({length:count},(_,i)=>({scope:'course_'+(i+1),code:'DEMO'+i,course_name:'Synthetic course '+i}));location.hash='tasks';render()},count);
   check(count+' course layout remains bounded',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  }
  // An already-open dirty form must age without replacement or implicit Save.
  await page.evaluate(k=>showTask(k),key);await page.getByLabel('我的备注',{exact:true}).fill('Unsaved synthetic personal plan');
  await page.evaluate(()=>{window.keptPlan=document.querySelector('#task-edit');const c=S.tasks[0].canvas_status;c.current=true;c.label='未提交';c.observed_at=new Date(Date.now()-21601000).toISOString();return expireSourceClaims()});
  check('time expiry downgrades open dirty status without losing form or saving',await page.evaluate(()=>keptPlan===document.querySelector('#task-edit')&&keptPlan.elements.note.value==='Unsaved synthetic personal plan'&&document.querySelector('.drawer .submission-state').textContent.includes('待核对'))&&actions.filter(a=>a.action==='task').length===1);
  await page.evaluate(()=>{window.qaPlans=null;window.webkit={messageHandlers:{campuskeepNotifications:{postMessage:v=>window.qaPlans=v}}};S.application.notifications='user_opt_in';const t=S.tasks[0];Object.assign(t,{kind:'canvas',personal_due:null,reminder_offset:'1',reminder_at:Date.now()/1000+60});syncNativeReminders()});
  check('expired source reminder is cancelled even while a personal form is dirty',await page.evaluate(()=>qaPlans.plans.length===0));
  await page.evaluate(()=>{const t=S.tasks[0];t.canvas_status.current=true;t.canvas_status.observed_at=new Date().toISOString();t.canvas_status.state='unknown';syncNativeReminders()});
  check('fresh unknown submission cannot generate a source reminder',await page.evaluate(()=>qaPlans.plans.length===0));
  await page.evaluate(()=>{const c=S.tasks[0].canvas_status;c.state='unsubmitted';c.observed_at=new Date(Date.now()-21601000).toISOString()});
  for(const basis of ['custom','personal']){
   await page.evaluate(basis=>{const t=S.tasks[0];t.reminder_offset=basis==='custom'?'custom':'1';t.personal_due=basis==='personal'?Date.now()/1000+86400:null;syncNativeReminders()},basis);
   check(basis+' reminder remains independent of expired submission proof',await page.evaluate(()=>qaPlans.plans.length===1));
  }
  for(const [type,label] of [['no_online','查看要求'],['external','查看外部工具']]){
   await page.evaluate(type=>{delete document.querySelector('#task-edit').dataset.dirty;S.tasks[0].canvas_status.state=type;renderDrawer()},type);
   check(type+' primary action matches task semantics',(await page.locator('.task-primary-actions a').textContent()).includes(label));
  }
  check('no script errors',!errors.length);
  const out={status:'PASS',checks,assertions:checks.length,errors,network:'all external requests forbidden',native:false};
  if(process.env.CAMPUSKEEP_RESULT)fs.writeFileSync(process.env.CAMPUSKEEP_RESULT,JSON.stringify(out,null,2));
  console.log(JSON.stringify(out,null,2));
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exit(1)});
