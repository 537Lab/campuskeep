// New/affected expiry interactions only. Never a historical full-suite rerun.
'use strict';
const {chromium}=require('playwright'),fs=require('fs'),path=require('path'),cp=require('child_process'),assert=require('assert'),crypto=require('crypto');
const root=path.resolve(__dirname,'..'),out=path.resolve(process.env.CAMPUSKEEP_QA_ROOT),scenario=process.env.CAMPUSKEEP_EXPIRY_CASE||'dirty',key='course_4/assignments/1002';
assert(['dirty','modal','facts-focus','late-get','save','download','rollback'].includes(scenario),'known expiry case');fs.mkdirSync(path.dirname(out),{recursive:true});fs.mkdirSync(out);
const files=['src/web/app.js','src/web/daily-driver.js','src/web/astra.js','src/web/foundation.js','src/student_state.py','src/action_priority.py','tests/astra_fixture.py','tests/source_expiry_fixture.py','tests/check_source_expiry.cjs'];
const hashes=()=>Object.fromEntries(files.map(n=>[n,crypto.createHash('sha256').update(fs.readFileSync(path.join(root,n))).digest('hex')]));
const initial=hashes(),checks=[],errors=[],actions=[],requests=[];let browser,server,stderr='',failure,observed={};
const check=(text,value)=>{assert(value,text);checks.push(text)};
const atomic=(name,value)=>{const p=path.join(out,'store',name);fs.writeFileSync(p+'.next',JSON.stringify(value));fs.renameSync(p+'.next',p)};
(async()=>{try{
 server=cp.spawn('/usr/bin/python3',['-B','tests/source_expiry_fixture.py',path.join(out,'store')],{cwd:root,stdio:['ignore','pipe','pipe']});server.stderr.on('data',x=>stderr+=x);
 const ready=await new Promise((resolve,reject)=>{let text='';const timer=setTimeout(()=>reject(Error('fixture timeout: '+stderr)),10000);server.stdout.on('data',x=>{text+=x;if(text.includes('\n')){clearTimeout(timer);resolve(JSON.parse(text.split('\n')[0]))}});server.on('error',reject);server.on('exit',code=>{clearTimeout(timer);reject(Error('fixture exited '+code+': '+stderr))})});
 const base=`http://127.0.0.1:${ready.port}`;
 browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
 const page=await browser.newPage({viewport:{width:1100,height:820},timezoneId:'Asia/Hong_Kong',reducedMotion:'reduce'});page.setDefaultTimeout(8000);page.on('pageerror',e=>errors.push(e.message));
 await page.clock.install({time:new Date(ready.now*1000)});await page.clock.setFixedTime(new Date(ready.now*1000));
 let holdGet=false,holdSave=false,releaseGet,releaseSave,gotGet,gotSave;
 const getReady=new Promise(resolve=>gotGet=resolve),saveReady=new Promise(resolve=>gotSave=resolve);
 await page.route('**/*',async r=>{const request=r.request(),url=new URL(request.url()),external=url.origin!==base;requests.push({path:url.pathname,method:request.method(),external});if(external)return r.abort();if(request.method()==='POST')actions.push(request.postDataJSON());
  if(holdGet&&url.pathname==='/api/state'){holdGet=false;const response=await r.fetch();const wait=new Promise(resolve=>releaseGet=resolve);gotGet();await wait;return r.fulfill({response})}
  if(holdSave&&request.method()==='POST'&&request.postDataJSON().action==='task'){holdSave=false;const response=await r.fetch();const wait=new Promise(resolve=>releaseSave=resolve);gotSave();await wait;return r.fulfill({response})}
  return r.continue();
 });
 await page.goto(base+'/#overview');await page.waitForFunction(()=>campuskeepPageReady);
 const saved=(await(await page.request.get(base+'/api/state')).json())._qa_snapshot;
 await page.locator(`.row-main[data-task="${key}"]`).click();
 const note=page.locator('#task-edit [name=note]'),modalCase=['modal','download'].includes(scenario);
 if(!modalCase){await page.locator('[data-workspace-tab=plan]').click();if(scenario!=='late-get'){await note.fill('【合成】过期时继续编辑的草稿');await note.press('ArrowLeft')}}
 else{await page.locator('.drawer [data-task-course-files]').click();await page.locator('#material-search').fill('资料');await page.locator('#material-results [data-download="expiry-file-40"]').scrollIntoViewIfNeeded();await page.locator('#material-results [data-download="expiry-file-40"]').focus();await page.evaluate(()=>{window.keptMaterial=document.querySelector('#modal');window.materialBefore={inner:document.querySelector('#material-results>.panel').scrollTop,outer:keptMaterial.scrollTop}})}
 if(scenario==='facts-focus'){await page.locator('[data-workspace-tab=read]').click();await page.locator('.drawer .canvas-facts .observation-details summary').click()}
 const kept=await page.evaluate(()=>{window.keptForm=document.querySelector('#task-edit');const n=keptForm.elements.note;return {caret:n.selectionStart,scroll:document.querySelector('.drawer-body').scrollTop}});
 if(scenario==='download'){
  await page.locator('#material-results [data-download="expiry-file-40"]').click();check('normal Get opens fresh unchecked required consent',await page.locator('#download-form [name=consent]').isChecked()===false);
  await page.locator('#download-form [name=consent]').check();await page.locator('#download-form button[type=submit]').click();await page.waitForFunction(()=>S.file_download?.status==='running'&&!loading);
  await page.locator('#material-results [data-file="expiry-file-41"]').focus();
 }
 if(scenario==='late-get')holdGet=true;
 if(scenario==='save'){
  holdSave=true;await note.fill('【合成】明确保存的版本');await page.locator('#task-edit button[type=submit]').click();await saveReady;
  await note.fill('【合成】保存后继续输入的新草稿');await note.press('ArrowLeft');
 }
 atomic('clock.json',ready.now+31);await page.clock.setFixedTime(new Date((ready.now+31)*1000));
 if(scenario==='save'){
  // Function-level interleaving at the real timer entry; normal Save itself is not bypassed.
  await page.evaluate(()=>{window.pendingExpiry=expireSourceClaims()});
 }else await page.clock.fastForward(30000);
 if(scenario==='late-get'){
  await getReady;await note.fill('【合成】过期时继续编辑的草稿');await note.press('ArrowLeft');releaseGet();
 }
 await page.waitForFunction(()=>!loading&&!refreshPromise);
 observed=await page.evaluate(()=>({current:S.tasks[0].canvas_status.current,view:S.tasks[0].task_view,source:document.querySelector('#source-context').innerText,label:document.querySelector('.drawer .submission-state').textContent}));
 check('expired projection advances without destroying live editor',!observed.current&&observed.view.needs_verification&&await page.evaluate(()=>keptForm===document.querySelector('#task-edit')));
 check('detail and shared context stop implying current non-submission',observed.label.includes('待核对')&&observed.source.includes('非实时'));
 if(scenario==='save'){
  check('new input during Save survives independent expiry observation',await note.inputValue()==='【合成】保存后继续输入的新草稿'&&await page.evaluate(()=>savingTask&&keptForm.dataset.dirty==='true'&&document.activeElement===keptForm.elements.note));
  releaseSave();await page.waitForFunction(()=>!savingTask);observed.save=await page.evaluate(()=>({same:keptForm===document.querySelector('#task-edit'),note:document.querySelector('#task-edit').elements.note.value,dirty:document.querySelector('#task-edit').dataset.dirty,saveState:document.querySelector('#save-state').innerText,toast:document.querySelector('#toast').textContent}));check('Save completion does not clear or claim later draft saved',observed.save.same&&observed.save.note==='【合成】保存后继续输入的新草稿'&&observed.save.dirty==='true'&&observed.save.saveState.includes('尚未保存'));
 }else if(!modalCase){
  if(scenario==='facts-focus')check('expanded source observation and exact summary focus survive expiry',await page.evaluate(()=>document.querySelector('.drawer .canvas-facts .observation-details').open&&document.activeElement===document.querySelector('.drawer .canvas-facts .observation-details summary')));
  else check('dirty textarea and exact caret/focus survive expiry',await page.evaluate(v=>keptForm.dataset.dirty==='true'&&keptForm.elements.note.value==='【合成】过期时继续编辑的草稿'&&document.activeElement===keptForm.elements.note&&keptForm.elements.note.selectionStart===keptForm.elements.note.value.length-1&&(v.skipScroll||document.querySelector('.drawer-body').scrollTop===v.scroll),{...kept,skipScroll:scenario==='late-get'}));
 }else{
  if(scenario==='download'){
   atomic('file-phase.json','available');await page.clock.fastForward(1800);await page.waitForFunction(()=>S.file_download?.status!=='running'&&!loading&&!polling);
   check('download completion retains same task form beneath materials',await page.evaluate(()=>keptForm===document.querySelector('#task-edit')));
   check('exact completed file becomes Open, not another consent request',await page.locator('#material-results [data-file="expiry-file-40"]').count()===1&&await page.locator('#download-modal').count()===0);
  }
  check('material query focus and both scroll containers remain intact',await page.evaluate(download=>keptMaterial===document.querySelector('#modal')&&keptMaterial.open&&document.querySelector('#material-search').value==='资料'&&(download?document.activeElement.dataset.file==='expiry-file-41':document.activeElement.dataset.download==='expiry-file-40')&&materialBefore.inner>0&&materialBefore.inner===document.querySelector('#material-results>.panel').scrollTop&&materialBefore.outer===keptMaterial.scrollTop,scenario==='download'));
  await page.locator('#modal [data-material-return]').click();await page.waitForFunction(()=>document.activeElement.hasAttribute('data-task-course-files'));check('normal material return restores adjacent task focus',await page.evaluate(()=>document.activeElement.hasAttribute('data-task-course-files')));
 }
 if(scenario==='rollback'){
  const beforeRequests=requests.length;atomic('clock.json',ready.now);await page.clock.setFixedTime(new Date(ready.now*1000));await page.clock.fastForward(30000);
  check('browser rollback alone cannot upgrade expired source proof or issue new request',await page.evaluate(()=>!S.tasks[0].canvas_status.current&&S.tasks[0].task_view.needs_verification)&&requests.length===beforeRequests);
 }
 if(!modalCase){await page.locator('.drawer .close').click();await page.locator('#keep-editing').click();check('normal keep-editing retains exact live form',await page.evaluate(()=>keptForm===document.querySelector('#task-edit')&&keptForm.dataset.dirty==='true'));await page.locator('.drawer .close').click();await page.locator('#discard-edits').click()}else await page.locator('.drawer .close').click();
 check('return shows verification lane without stale official deadline row',await page.locator('.verification-section h2 span').innerText()==='1'&&await page.locator('.today-section .row-main').count()===0);
 const after=(await(await page.request.get(base+'/api/state')).json())._qa_snapshot;
 check('raw source facts and requester proof remain byte-equivalent',JSON.stringify(saved.source_raw)===JSON.stringify(after.source_raw)&&JSON.stringify(saved.source_proof)===JSON.stringify(after.source_proof));
 if(scenario==='save'){
  check('real Store contains only explicitly saved version, never later draft',after.saved_states[key].note==='【合成】明确保存的版本'&&actions.filter(a=>a.action==='task').length===1);
  check('unrelated persisted personal records are untouched',Object.keys(saved.saved_states).filter(k=>k!==key).every(k=>JSON.stringify(saved.saved_states[k])===JSON.stringify(after.saved_states[k])));
 }else check('no persisted personal changes or implicit Save',JSON.stringify(saved.saved_states)===JSON.stringify(after.saved_states)&&actions.every(a=>['prepare_canvas_access','download_file'].includes(a.action))&&(scenario==='download'?actions.filter(a=>a.action==='download_file').length===1:actions.length===0));
 check('no external requests or script errors',!requests.some(r=>r.external)&&!errors.length);check('input bytes stayed unchanged',JSON.stringify(initial)===JSON.stringify(hashes()));
}catch(e){failure=e}finally{
 try{if(browser)await browser.close()}catch(e){failure||=e}
 if(server){server.kill();await new Promise(resolve=>{if(server.exitCode!==null||server.signalCode!==null||server.pid===undefined)resolve();else server.once('exit',resolve)})}
 const result={status:failure?'FAIL':'PASS',scenario,checks,check_count:checks.length,observed,actions,requests,errors,stderr,error:failure?.stack,source_hashes_start:initial,source_hashes_end:hashes(),scope:'Current product Chromium DOM,real submission/project/disposableStore,synthetic requester proof/download. Save interleaving invokes expiry timer entry directly;not native/fullproofchain/Canvas/package'};fs.writeFileSync(path.join(out,'result.json'),JSON.stringify(result,null,2));console.log(JSON.stringify({status:result.status,scenario,checks:checks.length,error:failure?.message},null,2));if(failure)process.exitCode=1;
}})();
