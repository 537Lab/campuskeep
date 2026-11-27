/* Actual product DOM, intercepted synthetic APIs only; not native screenshots. */
const {chromium}=require('playwright'),path=require('path'),fs=require('fs'),assert=require('assert');
const {fixture,key}=require('./check_task_material_action.cjs');
(async()=>{
 const root=path.resolve(__dirname,'../src/web'),base='http://campuskeep.synthetic',state=fixture(),checks=[],errors=[],actions=[],matrix=[];
 state.desktop_sync={...state.desktop_sync,available:true,course_catalog:[],course_scope:[]};
 state.ai_settings={enabled:false,provider:'compatible',base_url:'http://127.0.0.1:19999/v1',model:'fixture-model',credential_status:'not_checked',connection:{status:'untested'}};
 Object.assign(state.tasks[0],{deadline_authoritative:true,source_verified:true,source_current:false,canvas_due_state:'dated',source_due_at:'2026-10-23T08:00:00Z',personal_due:1792738800,personal_work_remaining:true,action_basis:'personal',action_scope:'personal_plan',action_class:'actionable',action_label:'个人目标已过',next_action:'继续个人学习目标，完成后标记个人完成',canvas_status:{state:'graded',label:'已评分',received:true,resolved:true,current:false,observed_at:'2026-10-20T02:00:00Z',grade_visibility:'not_returned'}});
 const browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'}),page=await browser.newPage({viewport:{width:1180,height:820}});
 const check=(label,value)=>{assert(value,label);checks.push(label)};
 let holdPrepare=false,releasePrepare;
 page.on('pageerror',e=>errors.push(e.message));
 await page.emulateMedia({reducedMotion:'reduce'});
 await page.route('**/*',async r=>{
  const u=new URL(r.request().url());assert.equal(u.origin,base,'external requests forbidden');
  if(u.pathname==='/api/state')return r.fulfill({json:structuredClone(state)});
  if(u.pathname==='/api/action'){
   const b=r.request().postDataJSON();actions.push(b);
   assert(['prepare_canvas_access','manual_sync','sync_files','ai_settings','ai_test'].includes(b.action),'unexpected action '+b.action);
   if(b.action==='prepare_canvas_access'&&holdPrepare){holdPrepare=false;await new Promise(resolve=>releasePrepare=resolve);releasePrepare=null}
   if(b.action==='ai_settings'){Object.assign(state.ai_settings,b);delete state.ai_settings.action;delete state.ai_settings.api_key;state.ai_settings.credential_status=b.api_key?'present':state.ai_settings.credential_status}
   if(b.action==='ai_test')state.ai_settings.connection={status:'connected',models:['fixture-model'],message:'模型列表可读；生成尚未测试。'};
   return r.fulfill({json:{ok:true,ai_settings:state.ai_settings}});
  }
  const name=u.pathname==='/'?'index.html':u.pathname.slice(1),file=path.join(root,name);assert.equal(path.dirname(file),root);return r.fulfill({path:file,contentType:name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html'});
 });
 try{
  await page.goto(base);await page.waitForFunction(()=>campuskeepPageReady);
  check('one global cached/as-of indicator; no per-row last/historical qualifiers',await page.evaluate(()=>document.querySelectorAll('#source-context').length===1&&document.querySelector('#source-context summary').textContent.includes('非实时')&&!/上次|保存于/.test(document.querySelector('.focus-card').textContent)));
  check('focus item is not repeated in the remaining home task list',await page.locator('.home-columns [data-task="'+key+'"]').count()===0);
  await page.evaluate(()=>{location.hash='tasks'});await page.waitForSelector('.group');
  check('graded personal target belongs only to personal-study group',await page.evaluate(()=>[...document.querySelectorAll('.group')].every(n=>!n.textContent.includes('核实补交'))&&document.querySelector('.group h2').textContent.includes('个人学习计划')));
  await page.evaluate(k=>showTask(k),key);
  check('default detail order is facts requirements original files then personal plan',await page.evaluate(()=>{const b=document.querySelector('.drawer-body'),nodes=[b.querySelector('.canvas-facts'),b.querySelector('.deliverables'),b.querySelector('.full-requirements'),b.querySelector('.detail-attachments'),b.querySelector('#task-edit')];return nodes.every(Boolean)&&nodes.every((n,i)=>!i||Boolean(nodes[i-1].compareDocumentPosition(n)&Node.DOCUMENT_POSITION_FOLLOWING))}));
  const linkFacts=await page.evaluate(()=>({links:[...document.querySelectorAll('.drawer a')].map(n=>n.href),files:document.querySelectorAll('.detail-attachments [data-file]').length,origin:S.desktop_sync.origin}));
  check('single assignment-level Canvas entry; file source links retained '+JSON.stringify(linkFacts),linkFacts.links.filter(h=>new URL(h).pathname==='/courses/1/assignments/1').length===1&&linkFacts.files>0);
  check('requirements technical evidence and AI are progressively disclosed',await page.evaluate(()=>!document.querySelector('.full-requirements').open&&!document.querySelector('.task-secondary').open&&!document.querySelector('.ai-disclosure').open));
  await page.evaluate(()=>closeDrawer());
  for(const count of [0,1,2]){
   await page.evaluate(({key,count})=>{window.qaOriginalTask=structuredClone(S.tasks[0]);const t=S.tasks[0];t.work_entry={original_text:'',intelligence:{documents:[{status:'SOURCE_UNAVAILABLE',name:'not-cached.pdf'}]}};t.local_files.entries=t.local_files.entries.slice(0,count);showTask(key)},{key,count});
   check(count+' PDFs with unavailable requirements render no empty explanation card',await page.evaluate(()=>!document.querySelector('.assignment-intelligence')&&!document.querySelector('.deliverables')&&!document.querySelector('.full-requirements')&&document.querySelector('.task-primary-actions a').textContent.includes('查看要求与提交')));
   check(count+' PDFs preserve actual attachment actions',await page.locator('.detail-attachments .attachment').count()===count);
   await page.evaluate(()=>{closeDrawer();S.tasks[0]=qaOriginalTask});
  }
  check('unused plan summary also preserves positive receipt against missing flag',await page.evaluate(()=>!planSummary({...S.tasks[0],canvas_status:{...S.tasks[0].canvas_status,missing:true,received:true}}).includes('缺交')));
  for(const count of [0,1,6,12])for(const files of [false,true]){
   await page.evaluate(({count,files})=>{S.desktop_sync.course_catalog=Array.from({length:count+1},(_,i)=>({id:i+1,code:'SYN'+(1000+i)}));S.desktop_sync.course_scope=Array.from({length:count},(_,i)=>i+1);course='course_1';showSync(files)},{count,files});
   const tag=count+' courses '+(files?'files':'assignments');
   check(tag+' opens actual dialog and defaults to all enabled courses',await page.locator('#sync-form [name=course]:checked').count()===count&&await page.locator('#sync-form [name=course]').count()===count);
   check(tag+' selected count is exact and consent not implied',await page.locator('#sync-selected-count').textContent()===`已选 ${count} / ${count} 门`&&!await page.locator('#sync-form [name=consent]').isChecked());
   await page.locator('[data-sync-select=none]').click();check(tag+' deselect all disables confirmation',await page.locator('#sync-form [type=submit]').isDisabled());
   await page.locator('[data-sync-select=all]').click();check(tag+' select all restores exact count',await page.locator('#sync-form [name=course]:checked').count()===count);
   if(count){await page.locator('#sync-form [name=course]').first().uncheck();check(tag+' individual toggle updates count',await page.locator('#sync-selected-count').textContent()===`已选 ${count-1} / ${count} 门`)}
   const n=actions.length;await page.locator('#sync-form [data-close-modal]').click();check(tag+' cancel performs no request',actions.length===n);
  }
  await page.evaluate(()=>{S.desktop_sync.course_scope=[1,2,3,4,5,6];showSync()});
  await page.locator('#sync-form [name=consent]').check();await page.locator('#sync-form [type=submit]').click();await page.waitForFunction(()=>!document.querySelector('#modal').open);
  check('only confirmed synthetic sync dispatches all six course IDs',actions.some(b=>b.action==='manual_sync'&&b.consent===true&&JSON.stringify(b.courses)==='[1,2,3,4,5,6]'));
  for(const change of ['cancel','scope']){
   await page.evaluate(()=>{S.desktop_sync.course_catalog=Array.from({length:6},(_,i)=>({id:i+1,code:'SYN'+(1000+i)}));S.desktop_sync.course_scope=[1,2,3,4,5,6];showSync()});holdPrepare=true;await page.locator('#sync-form [name=consent]').check();await page.locator('#sync-form [type=submit]').click();
   for(let i=0;i<100&&!releasePrepare;i++)await page.waitForTimeout(10);assert(releasePrepare,'prepare intercepted');
   const before=actions.filter(b=>b.action==='manual_sync').length;
   if(change==='cancel')await page.keyboard.press('Escape');else await page.locator('#sync-form [name=course]').first().uncheck();
   releasePrepare();await page.waitForTimeout(90);check(change+' during permission preparation blocks stale sync',actions.filter(b=>b.action==='manual_sync').length===before);
   await page.evaluate(()=>document.querySelector('#modal').close());
  }
  await page.evaluate(()=>{location.hash='settings?section=ai'});await page.waitForSelector('#ai-settings-form');
  check('AI off is compact with provider and test controls hidden',!await page.locator('#ai-enabled-options').isVisible()&&!await page.locator('#ai-test').isVisible());
  await page.locator('#ai-settings-form [name=enabled]').check();check('AI enable reveals only supported current configuration, no preset catalog',await page.locator('#ai-real-options').isVisible()&&await page.locator('#ai-preset').count()===0&&await page.locator('#ai-test').isDisabled());
  await page.locator('#ai-settings-form [name=api_key]').fill('synthetic-fixture-key');await page.locator('#ai-settings-form [type=submit]').click();await page.waitForFunction(()=>S.ai_settings.enabled&&document.querySelector('#ai-settings-form').dataset.dirty!=='true');
  check('saved synthetic configuration enables explicit connection test',!await page.locator('#ai-test').isDisabled());
  await page.locator('#ai-test').click();await page.waitForFunction(()=>S.ai_settings.connection.status==='connected');
  check('model-list result never claims real generation passed',await page.locator('#ai-settings-status').textContent().then(t=>t.includes('生成尚未测试'))&&await page.locator('#ai-models option').count()===1);
  await page.locator('#ai-settings-form [name=model]').fill('new-unsaved');check('dirty provider settings cannot test a different saved configuration',await page.locator('#ai-test').isDisabled());
  await page.evaluate(()=>{delete document.querySelector('#ai-settings-form').dataset.dirty});
  for(const width of [760,1024,1440])for(const theme of ['light','dark'])for(const view of ['today','detail','settings']){
   await page.setViewportSize({width,height:850});
   await page.evaluate(({theme,view,key})=>{if(drawer)closeDrawer();S.workspace_preferences.theme=theme;location.hash=view==='settings'?'settings?section=ai':'overview';render();if(view==='detail')showTask(key)},{theme,view,key});await page.waitForTimeout(250);
   const geometry=await page.evaluate(()=>{
    const visible=n=>n.getClientRects().length&&getComputedStyle(n).visibility!=='hidden';
    const bounds=[...document.querySelectorAll('.focus-card,.row,.settings-content,.drawer,dialog[open]')].filter(visible).map(n=>({class:n.className,left:n.getBoundingClientRect().left,right:n.getBoundingClientRect().right,scroll:n.scrollWidth,client:n.clientWidth}));
    const controls=[...document.querySelectorAll('.settings-content input:not([type=checkbox]),.settings-content select,.plan-grid input,.plan-grid select')].filter(visible).map(n=>{const a=n.getBoundingClientRect(),b=n.closest('.field').getBoundingClientRect();return a.left>=b.left-1&&a.right<=b.right+1});
    const cards=[...document.querySelectorAll('.row-title,.focus-card h2,.drawer-body>h2')].filter(visible).map(n=>{const a=n.getBoundingClientRect(),b=n.closest('.row,.focus-card,.drawer-body').getBoundingClientRect();return a.left>=b.left+8&&a.right<=b.right-8});
    return {viewport:innerWidth,documentWidth:document.documentElement.scrollWidth,bounds,controlsFit:controls.every(Boolean),textInsets:cards.every(Boolean)};
   });
   matrix.push({width,theme,view,...geometry});check(`${width}/${theme}/${view} bounds controls and text insets fit`,geometry.documentWidth<=width&&geometry.bounds.every(n=>n.left>=-1&&n.right<=width+1&&n.scroll<=n.client+1)&&geometry.controlsFit&&geometry.textInsets);
  }
  check('no JavaScript errors',errors.length===0);
  console.log(JSON.stringify({status:'PASS',checks,assertions:checks.length,matrix,actions:actions.map(({api_key,...b})=>b),errors,network:'all API intercepted; zero real Canvas/provider calls',scope:'Chromium real product DOM; supplemental to separate actual native acceptance'},null,2));
 }catch(e){console.log(JSON.stringify({status:'FAIL',checks,errors,error:e.stack,matrix},null,2));process.exitCode=1}finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
