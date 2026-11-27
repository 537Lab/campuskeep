// Product DOM + real Catalog/start/worker; all source/client/transport offline.
'use strict';
const {chromium}=require('playwright'),fs=require('fs'),cp=require('child_process'),path=require('path'),assert=require('assert'),crypto=require('crypto');
const R=path.resolve(__dirname,'..'),O=path.resolve(process.env.CAMPUSKEEP_QA_ROOT),scenario=process.env.CAMPUSKEEP_KEY_CASE||'metadata-focus';
assert(['metadata-focus','prepare-upgrade','cancel-reopen','download-upgrade','other-key-running','get-throws','close-observation','newer-observation'].includes(scenario));
fs.mkdirSync(path.dirname(O),{recursive:true});fs.mkdirSync(O);
const names=['src/web/app.js','src/web/daily-driver.js','src/web/foundation.js','src/desktop_files.py','src/local_files.py','tests/key_transition_fixture.py','tests/check_key_transition.cjs'];
const hash=()=>Object.fromEntries(names.map(n=>[n,crypto.createHash('sha256').update(fs.readFileSync(path.join(R,n))).digest('hex')]));
const start=hash(),checks=[],actions=[],errors=[],releases=[];let server,browser,failure,stderr='',observed={};
const check=(label,value)=>{assert(value,label);checks.push(label)};
const control=mode=>{const p=path.join(O,'store/key-transition-control.json');fs.writeFileSync(p+'.next',JSON.stringify({mode,nonce:crypto.randomUUID()}));fs.renameSync(p+'.next',p)};
const wait=async(fn,label)=>{const end=Date.now()+7000;while(!await fn()){if(Date.now()>end)throw Error('bounded wait: '+label);await new Promise(r=>setTimeout(r,20))}};
(async()=>{try{
 server=cp.spawn('/usr/bin/python3',['-B','tests/key_transition_fixture.py',path.join(O,'store')],{cwd:R,stdio:['ignore','pipe','pipe']});server.stderr.on('data',x=>stderr+=x);
 const ready=await new Promise((resolve,reject)=>{let text='';const t=setTimeout(()=>reject(Error(stderr||'fixture timeout')),10000);server.stdout.on('data',x=>{text+=x;if(text.includes('\n')){clearTimeout(t);resolve(JSON.parse(text.split('\n')[0]))}});server.on('error',reject);server.on('exit',c=>{clearTimeout(t);reject(Error('fixture '+c+': '+stderr))})});
 const base=`http://127.0.0.1:${ready.port}`;browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
 const p=await browser.newPage({reducedMotion:'reduce',viewport:{width:1200,height:850},timezoneId:'Asia/Hong_Kong'});p.setDefaultTimeout(8000);p.on('pageerror',e=>errors.push(e.message));
 await p.clock.install({time:new Date(ready.now*1000)});await p.clock.setFixedTime(new Date(ready.now*1000));
 let holdPrepare=false,prepareEntered=false,releasePrepare,holdRead=false,readEntered=false,releaseRead,losePost=false,abortRead=false;
 await p.route('**/*',async route=>{
  const req=route.request();assert.equal(new URL(req.url()).origin,base,'external network denied');
  if(req.method()==='POST'){
   const body=req.postDataJSON();actions.push(body);
   if(body.action==='prepare_canvas_access'&&holdPrepare){holdPrepare=false;const response=await route.fetch();prepareEntered=true;await new Promise(r=>{releasePrepare=r;releases.push(r)});return route.fulfill({response})}
   if(body.action==='download_file'&&losePost){losePost=false;await route.fetch();if(scenario==='get-throws')abortRead=true;else holdRead=true;return route.abort('failed')}
  }
  if(req.method()==='GET'&&new URL(req.url()).pathname==='/api/state'){
   if(abortRead){abortRead=false;return route.abort('failed')}
   if(holdRead){holdRead=false;const response=await route.fetch();readEntered=true;await new Promise(r=>{releaseRead=r;releases.push(r)});return route.fulfill({response})}
  }
  return route.continue();
 });
 const state=async()=>(await(await p.request.get(base+'/api/state')).json()),initial=await state(),old=initial._qa_key.source_key;
 check('real Catalog starts at exact SOURCE_LINK_ONLY identity',initial._qa_key.current.key===old&&initial._qa_key.current.metadata_status==='SOURCE_LINK_ONLY'&&initial._qa_key.current.version===null&&initial._qa_key.current.file_id==='9120');
 check('same display name has distinct exact ID keys',initial._qa_key.same_name_keys.length>=2&&new Set(initial._qa_key.same_name_keys).size===initial._qa_key.same_name_keys.length&&initial._qa_key.same_name_keys.includes(old));
 await p.goto(base+'/#tasks?key='+encodeURIComponent('course_4/assignments/1002'));await p.waitForFunction(()=>campuskeepPageReady&&document.querySelector('#task-edit'));
 await p.evaluate(()=>{window.keyToasts=[];const t=toast;toast=s=>{keyToasts.push(s);return t(s)};window.keyReconciliations=0;const reconcile=reconcileDownloadRequestFailure;reconcileDownloadRequestFailure=async f=>{try{return await reconcile(f)}finally{keyReconciliations++}};window.keyPreparations=0;const prep=prepareCanvasAccess;prepareCanvasAccess=async f=>{try{return await prep(f)}finally{keyPreparations++}}});
 await p.locator('[data-workspace-tab=plan]').click();await p.locator('#task-edit [name=note]').fill('【合成】身份切换时不应丢失的计划');await p.locator('#task-edit [name=note]').press('ArrowLeft');
 await p.evaluate(()=>{window.keyDraft=document.querySelector('#task-edit');window.keyCaret=keyDraft.elements.note.selectionStart});await p.locator('[data-workspace-tab=read]').click();await p.locator('.drawer [data-task-course-files]').click();await p.locator('#material-search').fill('合成');
 const action=k=>p.locator(`#material-results [data-download="${k}"],#material-results [data-file="${k}"]`),form=p.locator('#download-form');
 for(let i=0;await action(old).count()===0&&i<4;i++)await p.locator(`#material-results [data-material-page="${await p.evaluate(()=>materialPage+1)}"]`).click();
 await action(old).scrollIntoViewIfNeeded();await action(old).focus();
 const before=await p.evaluate(()=>{window.keySearch=document.querySelector('#material-search');return {inner:document.querySelector('#material-results>.panel').scrollTop,outer:document.querySelector('#modal').scrollTop,course:document.querySelector('#material-course').value,page:materialPage}});
 const refresh=async()=>p.evaluate(async()=>{if(refreshPromise)await refreshPromise;await refresh({operationObservation:true})});
 const close=async()=>{await p.locator('#download-modal [data-close-modal]').click();await p.waitForFunction(()=>!document.querySelector('#download-modal'))};
 const open=async k=>{await action(k).click();await form.waitFor({state:'visible'});check('normal confirmation binds exact selected key and starts unchecked',await form.getAttribute('data-key')===k&&!await form.locator('[name=consent]').isChecked())};
 const confirm=async()=>{await form.locator('[name=consent]').check();await form.locator('button[type=submit]').dblclick()};
 let current;
 if(scenario==='metadata-focus'){
  control('metadata');await refresh();current=(await state())._qa_key.current;
  check('source-link upgrades key only for same exact scope and ID',current.key!==old&&current.scope==='course_4'&&current.file_id==='9120'&&current.version?.length===64&&!current.metadata_status);
  check('metadata observation never starts download',!actions.length&&(await state())._qa_key.worker_starts===0);
 }else if(['prepare-upgrade','cancel-reopen','other-key-running'].includes(scenario)){
  await open(old);await form.locator('button[type=submit]').click();check('unchecked native form validity blocks preparation and dispatch',!actions.length);
  holdPrepare=true;await confirm();await wait(()=>prepareEntered,'normal preparation');
  check('one explicit preparation only and no download while held',actions.filter(a=>a.action==='prepare_canvas_access').length===1&&!actions.some(a=>a.action==='download_file'));
  if(scenario==='cancel-reopen'){
   await close();control('metadata');await refresh();current=(await state())._qa_key.current;await open(current.key);releasePrepare();await p.waitForFunction(()=>keyPreparations===1);
   check('cancelled prepare cannot dispatch or consume reopened form',!actions.some(a=>a.action==='download_file')&&await form.getAttribute('data-key')===current.key&&!await form.locator('[name=consent]').isChecked());await close();
  }else if(scenario==='prepare-upgrade'){
   control('metadata');await refresh();current=(await state())._qa_key.current;releasePrepare();await p.waitForFunction(()=>keyPreparations===1&&document.querySelector('#download-form button[type=submit]').disabled);
   observed.oldForm=await form.evaluate(f=>({key:f.dataset.key,invalidated:f.dataset.invalidated,submitDisabled:f.querySelector('button[type=submit]').disabled,status:f.querySelector('#modal-error').textContent}));
   check('key upgrade during prepare consumes stale confirmation before any download POST',!actions.some(a=>a.action==='download_file')&&observed.oldForm.invalidated==='true'&&observed.oldForm.key===old&&observed.oldForm.submitDisabled);
   await close();await open(current.key);await close();
  }else{
   control('other-running');const other=await state();await refresh();releasePrepare();await p.waitForFunction(()=>keyReconciliations===1&&document.querySelector('#download-form')?.dataset.invalidated==='true');
   observed.error=await form.locator('#modal-error').innerText();
   check('another key running never becomes this-file progress or success',other.file_download.key!==old&&other._qa_key.worker_starts===1&&!/仍在获取这个文件|文件已缓存/.test(observed.error)&&/无法确认/.test(observed.error));
   check('own conflicting request is not retried',actions.filter(a=>a.action==='download_file').length===1&&(await state())._qa_key.worker_starts===1);await close();current=(await state())._qa_key.current;
  }
 }else{
  await open(old);
  if(scenario==='download-upgrade'){holdRead=true;await p.evaluate(()=>{window.keyOldRead=refresh({operationObservation:true})});await wait(()=>readEntered,'old state captured')}
  else losePost=true;
  await confirm();await wait(async()=>(await state())._qa_key.worker_starts===1,'accepted exact worker');
  if(scenario==='download-upgrade'){
   control('finish');await wait(async()=>(await state()).file_download.status==='success'&&(await state())._qa_key.current,'offline worker completion');releaseRead();await p.waitForFunction(()=>!document.querySelector('#download-modal')&&S.file_download.status==='success');current=(await state())._qa_key.current;
   check('late old GET is drained before successful fresh exact observation',await p.evaluate(k=>S.local_files.entries.some(f=>f.key===k&&f.status==='AVAILABLE'),current.key));
   check('worker receipt relates source key to exact metadata key',current.key!==old&&(await state()).file_download.files[old].file_key===current.key&&current.status==='AVAILABLE');
  }else if(scenario==='get-throws'){
   await p.waitForFunction(()=>keyReconciliations===1&&document.querySelector('#download-form')?.dataset.invalidated==='true');observed.error=await form.locator('#modal-error').innerText();
   check('failed reconciliation GET remains unknown,not old state success',/无法确认/.test(observed.error)&&!await p.evaluate(()=>keyToasts.some(t=>/正在获取这个文件|已在本机|已缓存/.test(t))));
   await close();current=(await state())._qa_key.current;
  }else{
   await wait(()=>readEntered,'held reconciliation GET');if(scenario==='close-observation')await close();control('metadata');await refresh();current=(await state())._qa_key.current;releaseRead();await p.waitForFunction(()=>keyReconciliations===1);
   check('late GET cannot overwrite newer exact metadata',await p.evaluate(k=>S.local_files.entries.some(f=>f.key===k),current.key));
   if(scenario==='close-observation')check('closed confirmation cannot be revived by late observation',await p.locator('#download-modal').count()===0);
   else {check('superseded GET is not used as current running proof',/无法确认/.test(await form.locator('#modal-error').innerText()));await close()}
  }
  check('accepted source-link action dispatched once to old exact key,never to sibling or upgraded key',actions.filter(a=>a.action==='download_file').length===1&&actions.find(a=>a.action==='download_file').key===old&&(await state())._qa_key.worker_starts===1);
 }
 observed.current=current;
 const context=await p.evaluate(()=>({sameDraft:keyDraft===document.querySelector('#task-edit'),note:keyDraft.elements.note.value,dirty:keyDraft.dataset.dirty,caret:keyDraft.elements.note.selectionStart,oldCaret:keyCaret,sameSearch:keySearch===document.querySelector('#material-search'),search:keySearch.value,course:document.querySelector('#material-course').value,page:materialPage,inner:document.querySelector('#material-results>.panel').scrollTop,max:document.querySelector('#material-results>.panel').scrollHeight-document.querySelector('#material-results>.panel').clientHeight,outer:document.querySelector('#modal').scrollTop,activeId:document.activeElement.id,activeData:{...document.activeElement.dataset}}));observed.context={before,after:context};
 check('live draft caret search course page survive',context.sameDraft&&context.note==='【合成】身份切换时不应丢失的计划'&&context.dirty==='true'&&context.caret===context.oldCaret&&context.sameSearch&&context.search==='合成'&&context.course===before.course&&context.page===before.page);
 check('feasible inner and observed outer scroll survive',before.inner>0&&context.inner===Math.min(before.inner,context.max)&&context.outer===before.outer);
 check('focus returns to safe search or current exact-key action,never same-name sibling',context.activeId==='material-search'||[old,current?.key].some(k=>k&&(context.activeData.file===k||context.activeData.download===k||context.activeData.fileState===k)));
 const after=await state();assert.deepStrictEqual(after._qa_snapshot,initial._qa_snapshot);check('source obligation and personal authority unchanged by frontend actions',true);
 check('source/test inputs frozen and no JS errors',errors.length===0&&JSON.stringify(start)===JSON.stringify(hash()));
}catch(e){failure=e}finally{
 for(const r of releases)r();try{if(browser)await browser.close()}catch(e){failure||=e}
 if(server){server.kill();await new Promise(r=>{if(server.exitCode!==null||server.signalCode!==null||!server.pid)r();else server.once('exit',r)})}
 const result={status:failure?'FAIL':'PASS',scenario,checks,check_count:checks.length,observed,actions,errors,stderr,error:failure?.stack,source_hashes_start:start,source_hashes_end:hash(),scope:'Real Catalog/start/worker with injected offline client/body;Chromium DOM/local HTTP;not Canvas/native/fullpackage/OS opener. Fixed clock,not wallclock timeout.'};
 fs.writeFileSync(path.join(O,'result.json'),JSON.stringify(result,null,2));console.log(JSON.stringify({status:result.status,scenario,checks:checks.length,error:failure?.message},null,2));if(failure)process.exitCode=1;
}})();
