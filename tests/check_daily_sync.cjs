/* Synthetic local APIs only; native WKWebView acceptance is recorded separately. */
const {chromium}=require('playwright'),path=require('path'),assert=require('assert'),fs=require('fs');
const {fixture,key}=require('./check_task_material_action.cjs');
(async()=>{
 const root=path.resolve(__dirname,'../src/web'),base='http://campuskeep.synthetic',state=fixture(),actions=[],checks=[],errors=[];
 state.desktop_sync={...state.desktop_sync,available:true,status:'failed',last_live_success_at:'2026-10-28T01:13:21Z',finished_at:'2026-10-29T02:00:00Z',course_scope:[1],course_catalog:[{id:1,code:'DEMO1001'},{id:2,code:'DEMO1002'}]};
 state.auto_sync={mode:'manual',courses:[],interval:120};
 const browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'}),page=await browser.newPage({viewport:{width:1180,height:844}});
 const check=(name,value)=>{assert(value,name);checks.push(name)};
 page.on('pageerror',e=>errors.push(e.message));
 let hold=false,release=null;
 await page.route('**/*',async r=>{
  const u=new URL(r.request().url());assert.equal(u.origin,base,'external network forbidden');
  if(u.pathname==='/api/state'){const value=structuredClone(state);if(hold){hold=false;await new Promise(x=>release=x)}return r.fulfill({json:value})}
  if(u.pathname==='/api/action'){const b=r.request().postDataJSON();actions.push(b);assert.equal(b.action,'configure_auto_sync');state.auto_sync={...b,explicit_consent:b.consent};return r.fulfill({json:{ok:true}})}
  const name=u.pathname==='/'?'index.html':u.pathname.slice(1);return r.fulfill({path:path.join(root,name),contentType:name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html'});
 });
 try{
  await page.goto(base+'/#settings?section=sync');await page.waitForFunction(()=>campuskeepPageReady);
  check('failure is not hidden behind old success',await page.evaluate(()=>/未完成|失败/.test(syncLabel())));
  check('last successful source time never uses failed attempt finish',await page.evaluate(()=>{const n=document.querySelector('[data-sync-success]');return n?.textContent.includes(date('2026-10-28T01:13:21Z'))&&!n.textContent.includes(date('2026-10-29T02:00:00Z'))}));
  check('manual saved preference remains off with no automatic action',actions.length===0&&await page.locator('[name=mode][value=manual]').isChecked());
  await page.locator('[name=mode][value=periodic]').check();
  check('new one-time opt-in recommends sixty minutes and enabled scope only',await page.locator('[name=interval]').inputValue()==='60'&&await page.locator('[name=auto_course]:checked').count()===1&&!await page.locator('[name=consent]').isChecked());
  await page.locator('#auto-settings button[type=submit]').click();
  check('unchecked consent never sends configuration',actions.length===0);
  await page.locator('[name=consent]').check();await page.locator('#auto-settings button[type=submit]').click();await page.waitForFunction(()=>S.auto_sync.mode==='periodic');
  check('explicit save sends exact course-bound persistent consent once',actions.length===1&&actions[0].consent===true&&actions[0].interval===60&&JSON.stringify(actions[0].courses)==='[1]');
  await page.evaluate(()=>{location.hash='tasks'});await page.waitForSelector('[data-task]');await page.evaluate(k=>showTask(k),key);await page.getByLabel('我的备注',{exact:true}).fill('Unsaved while Canvas updates');
  await page.evaluate(()=>window.kept=document.querySelector('#task-edit'));
  state.tasks[0].canvas_status={state:'submitted',label:'已提交',current:true,received:true,resolved:true,observed_at:new Date().toISOString()};
  state.desktop_sync.status='success';state.desktop_sync.finished_at=new Date().toISOString();
  await page.evaluate(value=>applySyncObservation(value),structuredClone(state));
  check('fresh submission updates dirty detail without replacing or saving plan',await page.evaluate(()=>kept===document.querySelector('#task-edit')&&kept.elements.note.value==='Unsaved while Canvas updates'&&document.querySelector('.canvas-facts').textContent.includes('已提交'))&&actions.length===1);
  // A GET already in flight must not overwrite typing that starts afterwards.
  await page.evaluate(()=>{delete kept.dataset.dirty});hold=true;
  await page.evaluate(()=>{window.qaRefresh=refresh();void 0});while(!release)await page.waitForTimeout(10);
  await page.getByLabel('我的备注',{exact:true}).fill('Typed after GET started');release();
  await page.evaluate(()=>qaRefresh);
  check('in-flight GET preserves new live input',await page.evaluate(()=>kept===document.querySelector('#task-edit')&&kept.elements.note.value==='Typed after GET started'));
  await page.evaluate(()=>{lastFinishedAt=S.desktop_sync.finished_at;closeDrawer()});await page.locator('#discard-edits').click();
  await page.waitForFunction(()=>!document.querySelector('.drawer'));
  await page.waitForFunction(()=>document.querySelector('.row-main .submission-state')?.textContent.includes('已提交'));
  check('closing a dirty plan applies pending source update to task rows without saving',actions.length===1);
  check('no script errors',errors.length===0);
  const result={status:'PASS',checks,errors,external_requests:0};if(process.env.CAMPUSKEEP_RESULT)fs.writeFileSync(process.env.CAMPUSKEEP_RESULT,JSON.stringify(result,null,2));console.log(JSON.stringify(result,null,2));
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exit(1)});
