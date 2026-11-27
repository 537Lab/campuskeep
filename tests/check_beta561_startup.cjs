/* Bounded startup/state/lifecycle checks on a disposable cached-data service. */
const {chromium}=require('playwright'),fs=require('fs'),assert=require('assert');
(async()=>{
 const base=process.env.CAMPUSKEEP_QA_BASE||'http://127.0.0.1:18856',out=process.env.CAMPUSKEEP_QA_OUTPUT;if(!out)throw Error('QA output required');fs.mkdirSync(out,{recursive:true});
 const browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
 const page=await browser.newPage({viewport:{width:1180,height:820},timezoneId:'Asia/Shanghai'}),checks=[],errors=[],external=[],actions=[];
 const check=(name,v)=>{assert(v,name);checks.push(name)};
 page.on('pageerror',e=>errors.push(e.message));
 let snapshot,delayState=false,stateGate=null,stateRequests=0,failState=false,manualRequest=null;
 await page.route('**/*',async r=>{
  if(new URL(r.request().url()).origin!==base){external.push(r.request().url());return r.abort()}
  if(r.request().url().endsWith('/api/state')){stateRequests++;if(delayState)await new Promise(resolve=>stateGate=resolve);if(failState)return r.fulfill({status:503,json:{error:'offline_fixture'}});if(snapshot)return r.fulfill({json:snapshot})}
  if(r.request().url().endsWith('/api/action')){const body=r.request().postDataJSON();actions.push(body.action);if(body.action==='manual_sync'){manualRequest=body;return r.fulfill({status:503,json:{error:'network_unavailable'}})}}
  return r.continue();
 });
 await page.addInitScript(()=>{window.nativePhases=[];window.webkit={messageHandlers:{campuskeepPage:{postMessage:m=>nativePhases.push({message:m,rows:document.querySelectorAll('.row').length,content:document.querySelector('#content').innerText.length})},campuskeepNotifications:{postMessage:m=>{}}}}});
 try{
  delayState=true;await page.goto(base);await page.waitForFunction(()=>typeof window.campuskeepPageReady==='boolean');
  check('first render is not acknowledged while cached state is pending',await page.evaluate(()=>!campuskeepPageReady&&nativePhases.length===0));
  delayState=false;stateGate();await page.waitForFunction(()=>campuskeepPageReady);snapshot=await page.evaluate(()=>structuredClone(S));snapshot.application={...snapshot.application,channel:'beta',notifications:'user_opt_in'};
  check('data-backed frame acknowledged after render',await page.evaluate(()=>nativePhases[0].message==='ready'&&nativePhases[0].rows>0));
  check('six saved courses load',snapshot.courses.length===6);check('42 Canvas tasks load',snapshot.tasks.filter(t=>t.kind==='canvas').length===42);check('44 announcements load',snapshot.activities.filter(n=>n.kind==='announcements').length===44);
  check('healthy connected home has no first-connect welcome',await page.locator('.workspace-welcome').count()===0&&await page.locator('.connection-summary').innerText().then(t=>t.includes('6 门课程')&&t.includes('手动同步')));
  const before=stateRequests;delayState=true;const joined=page.evaluate(()=>Promise.all([refresh(),refresh(),refresh()]));await page.waitForTimeout(100);delayState=false;stateGate();await joined;check('concurrent local refreshes share one request',stateRequests-before===1);
  const variant=async patch=>{snapshot.desktop_sync={...snapshot.desktop_sync,...patch};await page.evaluate(()=>refresh());return page.locator('.connection-summary').innerText()};
  check('sync in progress keeps cache usable',(await variant({status:'running'})).includes('已有任务和文件仍可使用'));
  check('failed sync offers manual recovery',(await variant({status:'failed'})).includes('手动重试'));
  check('interrupted sync preserves cache',(await variant({status:'interrupted'})).includes('已保存资料仍可使用'));
  const connection=snapshot.desktop_sync.connection;check('cached but unconfigured prompts setup',(await variant({status:'success',connection:{status:'not_configured'}})).includes('更新课程前需要配置'));
  await variant({connection,status:'success'});
  await page.evaluate(()=>{Object.defineProperty(navigator,'onLine',{configurable:true,get:()=>false});dispatchEvent(new Event('offline'))});
  check('offline hint explicitly keeps cached files usable',await page.locator('.connection-summary').innerText().then(t=>t.includes('网络暂不可用')&&t.includes('已获取的文件')));
  const count=actions.length;await page.evaluate(()=>{Object.defineProperty(navigator,'onLine',{configurable:true,get:()=>true});dispatchEvent(new Event('online'))});check('online recovery never automatically syncs',actions.length===count);
  snapshot.auto_sync.mode='launch';await page.evaluate(()=>refresh());const count2=actions.length;await page.evaluate(()=>{autoTick(true);autoTick(false);dispatchEvent(new Event('focus'))});await page.waitForTimeout(100);check('fixed channel delegates startup checks to service only',actions.length===count2);snapshot.auto_sync.mode='manual';
  await page.evaluate(()=>{location.hash='tasks'});await page.waitForSelector('.row-main');const task=snapshot.tasks.find(t=>t.kind==='canvas');await page.evaluate(k=>showTask(k),task.key);await page.getByLabel('我的备注',{exact:true}).fill('unsaved copy-only draft');
  await page.evaluate(()=>refresh());check('local refresh preserves unsaved form',await page.getByLabel('我的备注',{exact:true}).inputValue()==='unsaved copy-only draft');
  await page.evaluate(()=>{document.querySelector('#task-edit').dataset.dirty='';closeDrawer()});
  failState=true;await page.evaluate(()=>refresh());check('local service failure retains existing tasks and retry',await page.locator('.row-main').count()>0&&await page.locator('#banner').innerText().then(t=>t.includes('重新连接')));failState=false;await page.evaluate(()=>refresh());check('local recovery clears error',await page.locator('#banner').innerText()==='');
  await page.evaluate(()=>showSync());await page.locator('#sync-form [name=consent]').check();await page.locator('#sync-form button[type=submit]').click();await page.waitForFunction(()=>document.querySelector('#modal-error')?.textContent.length>0);check('manual failure stays interactive and never auto-retries',manualRequest.consent===true&&manualRequest.courses.length===6&&await page.locator('#sync-form button[type=submit]').isEnabled());await page.locator('[data-close-modal]').click();
  await page.evaluate(()=>{location.hash='news'});await page.waitForSelector('.news-row');check('announcement list remains interactive after failure',await page.locator('.news-row').count()>0);
  await page.evaluate(()=>{location.hash='files'});await page.waitForSelector('[data-file-mode]');check('file list remains interactive after failure',await page.locator('#search').isEnabled());
  await page.evaluate(()=>{location.hash='settings?section=reminders'});await page.waitForSelector('#notification-settings');await page.evaluate(()=>campuskeepSystemNotificationStatus('not_requested'));check('unapproved system notification shows permission and settings entry',await page.locator('#system-notification-permission').innerText()==='macOS 尚未授权'&&await page.locator('#notification-enable').count()===1&&await page.locator('#notification-test').isDisabled());
  await page.evaluate(()=>{location.hash='overview'});await page.waitForSelector('.focus-card');await page.screenshot({path:out+'/browser-home.png'});
  check('no repeated page-ready notification on refresh',await page.evaluate(()=>nativePhases.filter(x=>x.message==='ready').length===1));
  check('no automatic, provider, notification or download action',actions.every(a=>!['auto_sync_tick','configure_auto_sync','ai_test','ai_summarize','download_file'].includes(a)));check('no JavaScript errors',errors.length===0);check('no external requests',external.length===0);
  fs.writeFileSync(out+'/results.json',JSON.stringify({checks,errors,external,actions,stateRequests,scope:'Disposable cached copy plus intercepted state/failure responses; Chromium, not native acceptance.'},null,2));console.log(JSON.stringify({checks:checks.length,errors,external}));
 }catch(e){await page.screenshot({path:out+'/failure.png'});fs.writeFileSync(out+'/failure.json',JSON.stringify({checks,error:e.message,errors,actions},null,2));throw e}finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
