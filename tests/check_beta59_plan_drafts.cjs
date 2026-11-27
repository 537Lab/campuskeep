/* Real product DOM, synthetic intercepted transport only; no private data or network. */
const {chromium}=require('playwright'),path=require('path'),assert=require('assert');
(async()=>{
 const root=path.resolve(__dirname,'../src/web'),base='http://campuskeep.synthetic',checks=[],errors=[],actions=[];
 const browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'}),page=await browser.newPage({viewport:{width:1180,height:844}});
 const key='course_1/assignments/1';
 const state={token:'synthetic',application:{channel:'beta',notifications:'disabled_for_channel'},courses:[{scope:'course_1',code:'ART1001',name:'Synthetic course'}],tasks:[{key,kind:'canvas',title:'Synthetic reading plan',course:'ART1001',status:'todo',inbox_group:'needs',action_class:'actionable',source:'https://canvas.invalid/courses/1/assignments/1',source_due_at:'2026-12-01T15:59:00Z',note:'saved note',canvas_status:{state:'unsubmitted',label:'未提交',current:true},work_entry:{original_text:'Submit report.pdf.'}}],activities:[],workspace_preferences:{theme:'system'},desktop_sync:{status:'idle',origin:'https://canvas.invalid',course_catalog:[],connection:{status:'saved'}},auto_sync:{mode:'manual'},ai_settings:{enabled:false},file_sync:{status:'idle'},file_download:{status:'idle'}};
 let holdSave=false,saveGate=null,holdGet=false,getGate=null,failSave=false,revision=0;
 state.tasks[0].personal_revision='0'.repeat(64);
 page.on('pageerror',e=>errors.push(e.message));
 await page.route('**/*',async r=>{
  const u=new URL(r.request().url());assert.equal(u.origin,base,'external request forbidden');
  if(u.pathname==='/api/state'){const snapshot=structuredClone(state);if(holdGet){holdGet=false;await new Promise(resolve=>getGate=resolve);getGate=null}return r.fulfill({json:snapshot})}
  if(u.pathname==='/api/action'){
   const p=r.request().postDataJSON();actions.push(p.action);assert.equal(p.action,'task');
   if(holdSave){holdSave=false;await new Promise(resolve=>saveGate=resolve);saveGate=null}
   if(failSave){failSave=false;return r.fulfill({status:400,json:{error:'invalid_time'}})}
   Object.assign(state.tasks[0],p.patch,{personal_revision:String(++revision).padStart(64,'0')});return r.fulfill({json:{ok:true,status:'committed',key:p.key,operation_id:p.operation_id,undo_id:'synthetic-'+revision,personal_revision:state.tasks[0].personal_revision}});
  }
  const name=u.pathname==='/'?'index.html':u.pathname.slice(1),file=path.join(root,name);assert.equal(path.dirname(file),root);
  return r.fulfill({path:file,contentType:name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':name.endsWith('.svg')?'image/svg+xml':'text/html'});
 });
 const check=(name,value)=>{assert(value,name);checks.push(name)};
 try{
  await page.goto(base+'/#tasks?key='+encodeURIComponent(key));await page.waitForSelector('#task-edit',{state:'attached'});if(await page.locator('[data-workspace-tab=plan]').count())await page.locator('[data-workspace-tab=plan]').click();await page.waitForSelector('#task-edit');
  await page.getByLabel('我的备注',{exact:true}).fill('submitted note');holdSave=true;await page.locator('#task-edit [type=submit]').click();await page.waitForFunction(()=>savingTask);while(!saveGate)await page.waitForTimeout(10);
  await page.getByLabel('我的备注',{exact:true}).fill('newer unsaved note');await page.evaluate(()=>window.qaForm=document.querySelector('#task-edit'));saveGate();await page.waitForFunction(()=>!savingTask);
  check('edits typed while Save is in flight retain live form and remain unsaved',await page.evaluate(()=>document.querySelector('#task-edit')===qaForm&&qaForm.elements.note.value==='newer unsaved note'&&qaForm.dataset.dirty==='true'));
  check('first save persists only submitted revision',state.tasks[0].note==='submitted note');
  await page.locator('#task-edit [type=submit]').click();await page.waitForFunction(()=>!savingTask&&document.querySelector('#task-edit').dataset.dirty!=='true');
  check('second explicit Save persists newer revision and resumes normal rendering',state.tasks[0].note==='newer unsaved note');
  holdGet=true;await page.evaluate(()=>{window.qaRefresh=refresh();void 0});while(!getGate)await page.waitForTimeout(10);
  await page.getByLabel('我的备注',{exact:true}).fill('draft begun during GET');await page.evaluate(()=>{window.qaForm=document.querySelector('#task-edit');qaForm.elements.note.setSelectionRange(3,8);window.qaScroll=document.querySelector('.drawer-body').scrollTop});getGate();await page.evaluate(()=>qaRefresh);
  check('edit begun after GET dispatch preserves form, caret, focus and scroll on response',await page.evaluate(()=>document.querySelector('#task-edit')===qaForm&&qaForm.elements.note.value==='draft begun during GET'&&document.activeElement===qaForm.elements.note&&qaForm.elements.note.selectionStart===3&&document.querySelector('.drawer-body').scrollTop===qaScroll));
  await page.locator('#task-edit [type=submit]').click();await page.waitForFunction(()=>!savingTask&&document.querySelector('#task-edit').dataset.dirty!=='true');
  await page.getByLabel('我的备注',{exact:true}).fill('save before shortcut');holdSave=true;await page.locator('#task-edit [type=submit]').click();while(!saveGate)await page.waitForTimeout(10);await page.getByRole('button',{name:'明天 18:00',exact:true}).click();const laterTarget=await page.getByLabel('个人目标日期',{exact:true}).inputValue();saveGate();await page.waitForFunction(()=>!savingTask);
  check('target-date shortcut during Save remains an unsaved newer edit',await page.getByLabel('个人目标日期',{exact:true}).inputValue()===laterTarget&&await page.locator('#task-edit').getAttribute('data-dirty')==='true');
  await page.locator('#task-edit [type=submit]').click();await page.waitForFunction(()=>!savingTask&&document.querySelector('#task-edit').dataset.dirty!=='true');
  holdGet=true;await page.evaluate(()=>{window.qaRefresh=refresh();void 0});while(!getGate)await page.waitForTimeout(10);await page.getByLabel('我的备注',{exact:true}).fill('save after old GET');await page.locator('#task-edit [type=submit]').click();await page.waitForFunction(()=>savingTask);getGate();await page.waitForFunction(()=>!savingTask);
  check('Save drains older GET then fetches committed state rather than restoring old note',await page.getByLabel('我的备注',{exact:true}).inputValue()==='save after old GET'&&await page.evaluate(()=>S.tasks[0].note==='save after old GET'));
  await page.getByLabel('我的备注',{exact:true}).fill('retryable draft');failSave=true;await page.locator('#task-edit [type=submit]').click();await page.waitForFunction(()=>!savingTask);await page.evaluate(()=>refresh());
  check('failed Save leaves retryable live draft and does not overwrite saved record',await page.getByLabel('我的备注',{exact:true}).inputValue()==='retryable draft'&&state.tasks[0].note==='save after old GET'&&await page.locator('#task-edit').getAttribute('data-dirty')==='true');
  await page.locator('.drawer [data-close-drawer]').click();await page.waitForSelector('#keep-editing');await page.getByRole('button',{name:'继续编辑',exact:true}).click();check('close confirmation can keep unsaved edits',await page.getByLabel('我的备注',{exact:true}).inputValue()==='retryable draft');
  await page.locator('#task-edit [type=submit]').click();await page.waitForFunction(()=>!savingTask&&document.querySelector('#task-edit').dataset.dirty!=='true');
  check('retry saves correctly and still separates personal progress from Canvas',state.tasks[0].note==='retryable draft'&&state.tasks[0].canvas_status.state==='unsubmitted'&&state.tasks[0].status==='todo');
  await page.getByLabel('我的备注',{exact:true}).fill('discard only this edit');await page.locator('.drawer [data-close-drawer]').click();await page.getByRole('button',{name:'放弃修改',exact:true}).click();await page.waitForFunction(()=>!drawer);await page.evaluate(k=>showTask(k),key);
  check('explicit discard restores last saved note without persisting a second draft store',await page.getByLabel('我的备注',{exact:true}).inputValue()==='retryable draft'&&await page.evaluate(()=>!localStorage.length&&!sessionStorage.length));
  await page.setViewportSize({width:760,height:740});if(await page.locator('[data-workspace-tab=plan]').count())await page.locator('[data-workspace-tab=plan]').click();else await page.locator('.drawer-footer [data-edit-plan]').click();check('plan remains reachable at native minimum width',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth&&document.querySelector('#task-edit [type=submit]').getBoundingClientRect().width>0));
  check('no JavaScript errors',!errors.length);console.log(JSON.stringify({status:'PASS',checks,actions,errors,scope:'Actual product DOM; synthetic HTTP interception only.'},null,2));
 }finally{await browser.close()}
})().catch(e=>{console.error(e.stack);process.exitCode=1});
