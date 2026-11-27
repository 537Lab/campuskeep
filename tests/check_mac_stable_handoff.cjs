/* Focused new handoff regressions using the real product DOM and intercepted APIs. */
const {chromium}=require('playwright'),path=require('path'),assert=require('assert');
const {fixture,key}=require('./check_task_material_action.cjs');
const mode=process.env.CAMPUSKEEP_CASE||'cancel';
(async()=>{
 const state=fixture(),root=path.resolve(__dirname,'../src/web'),base='http://campuskeep.synthetic';
 state.local_files.entries.push(...Array.from({length:120},(_,i)=>({key:'cold-'+i,file_id:String(300+i),version:'revision-1',name:'Synthetic cold '+i+'.pdf',scope:'course_1',course:'ART1001',status:'VERSION_NOT_DOWNLOADED',folder_key:'nested',folder_status:'VERIFIED'})));
 state.local_files.folders=[{key:'root',scope:'course_1',name:'Course files',status:'VERIFIED',parent_key:null},{key:'nested',scope:'course_1',name:'Readings',status:'VERIFIED',parent_key:'root'}];
 if(mode==='undo'){
  state.tasks[0].note='Saved old note';
  state.undo_batch={id:'saved-1',before:{[key]:{note:'Before saved operation',status:'todo'}},after:{[key]:{note:'Saved old note',status:'todo'}},label:'个人计划已保存',at:1793000000};
 }
 if(mode==='projection'){
  const {execFileSync}=require('child_process');
  state.local_files.entries=JSON.parse(execFileSync('python3',['-B',path.join(__dirname,'test_mac_stable_materials.py'),'--fixture'],{encoding:'utf8',env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}}));
 }
 const actions=[],checks=[],errors=[];let releasePrepare,holdPrepare=false,prepareFailure=false,releaseUndo,holdUndo=false,releaseSave,holdSave=false;
 const browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'}),page=await browser.newPage({viewport:{width:1180,height:820}});
 const check=(name,value)=>{assert(value,name);checks.push(name)};
 page.on('pageerror',e=>errors.push(e.message));
 await page.route('**/*',async r=>{
  const u=new URL(r.request().url());assert.equal(u.origin,base,'external request forbidden');
  if(u.pathname==='/api/state')return r.fulfill({json:structuredClone(state)});
  if(u.pathname==='/api/action'){
   const body=r.request().postDataJSON();actions.push(body);
   assert(['prepare_canvas_access','download_file','task','undo_tasks'].includes(body.action),'unexpected action');
   if(body.action==='prepare_canvas_access'&&holdPrepare){holdPrepare=false;await new Promise(resolve=>releasePrepare=resolve);releasePrepare=null;if(prepareFailure){prepareFailure=false;return r.fulfill({status:503,json:{error:'canvas_prepare_failed'}})}}
   if(body.action==='undo_tasks'){
    if(holdUndo){holdUndo=false;await new Promise(resolve=>releaseUndo=resolve);releaseUndo=null}
    if(body.id!==state.undo_batch?.id)return r.fulfill({status:409,json:{error:'undo_expired'}});
    if(state.undo_batch.conflict)return r.fulfill({status:409,json:{error:'undo_conflict'}});
    for(const [k,before] of Object.entries(state.undo_batch.before))Object.assign(state.tasks.find(t=>t.key===k)||{},before||{note:'',status:'todo'});
    state.undo_batch={};
   }
   if(body.action==='task'){
    if(holdSave){holdSave=false;await new Promise(resolve=>releaseSave=resolve);releaseSave=null}
    const t=state.tasks.find(t=>t.key===body.key),before=structuredClone(t);Object.assign(t,body.patch);
    state.undo_batch={id:'saved-'+actions.length,before:{[t.key]:before},after:{[t.key]:structuredClone(t)},label:'个人计划已保存',at:1793000100};
   }
   return r.fulfill({json:{ok:true}});
  }
  const name=u.pathname==='/'?'index.html':u.pathname.slice(1),file=path.join(root,name);assert.equal(path.dirname(file),root);
  return r.fulfill({path:file,contentType:name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html'});
 });
 try{
  await page.goto(base);await page.waitForFunction(()=>campuskeepPageReady);
  await page.evaluate(k=>showTask(k),key);
  await page.getByLabel('我的备注',{exact:true}).fill('New unsaved draft');
  await page.getByLabel('个人目标日期',{exact:true}).fill('2027-01-02T18:00');
  await page.evaluate(()=>{window.originalPlan=document.querySelector('#task-edit');window.originalNote=originalPlan.elements.note;document.querySelector('.full-requirements').open=true;window.taskScroll=document.querySelector('.drawer-body').scrollTop});
  if(mode==='cancel'){
   await page.locator('[data-task-course-files]').click();
   await page.evaluate(()=>{window.taskScroll=document.querySelector('.drawer-body').scrollTop});
   await page.locator('#material-search').fill('Synthetic cold');await page.locator('#material-course').selectOption('course_1');
   await page.locator('[data-material-page="1"]').click();
   await page.evaluate(()=>{window.browserNode=document.querySelector('.material-browser');window.searchNode=document.querySelector('#material-search');document.querySelector('#modal').scrollTop=180;window.browserScroll=document.querySelector('#modal').scrollTop});
   for(const cancel of ['button','Escape','delayed-button','delayed-Escape']){
    await page.locator('#material-results [data-download]').first().click();
    const consent=page.locator('#download-form');await consent.waitFor();
    check(cancel+' keeps original material nodes behind consent',await page.evaluate(()=>browserNode.isConnected&&searchNode.isConnected));
    if(cancel.startsWith('delayed')){
     holdPrepare=true;await consent.locator('[name=consent]').check();await consent.locator('[type=submit]').click();
     while(!releasePrepare)await page.waitForTimeout(10);
    }
    if(cancel.endsWith('Escape'))await page.keyboard.press('Escape');else await consent.locator('[data-close-modal]').click();
    await page.waitForFunction(()=>!document.querySelector('#download-form'));
    if(releasePrepare){releasePrepare();await page.waitForTimeout(60)}
    check(cancel+' restores exact search course page scroll and live task',await page.evaluate(k=>document.querySelector('#modal').open&&browserNode===document.querySelector('.material-browser')&&searchNode.value==='Synthetic cold'&&document.querySelector('#material-course').value==='course_1'&&materialPage===1&&document.querySelector('#modal').scrollTop===browserScroll&&drawer.key===k&&originalPlan===document.querySelector('#task-edit')&&originalNote.value==='New unsaved draft'&&originalPlan.elements.personal_due.value==='2027-01-02T18:00'&&originalPlan.dataset.dirty==='true',key));
   }
   // Late preparation failure must not report against a cancelled/replaced dialog.
   holdPrepare=true;await page.locator('#material-results [data-download]').first().click();
   await page.locator('#download-form [name=consent]').check();await page.locator('#download-form [type=submit]').click();while(!releasePrepare)await page.waitForTimeout(10);
   await page.keyboard.press('Escape');await page.waitForFunction(()=>!document.querySelector('#download-form'));
   await page.evaluate(()=>{window.cancelToasts=[];const oldToast=toast;toast=text=>{cancelToasts.push(text);oldToast(text)}});
   await page.locator('#material-results [data-download]').nth(1).click();
   await page.evaluate(()=>{window.newConsent=document.querySelector('#download-form')});prepareFailure=true;releasePrepare();await page.waitForTimeout(70);
   check('late failed preparation cannot affect a replacement consent or report stale errors',await page.evaluate(()=>cancelToasts.length===0&&newConsent===document.querySelector('#download-form')&&newConsent.closest('dialog').open&&!newConsent.querySelector('#modal-error').textContent)&&!actions.some(a=>a.action==='download_file'));
   await page.keyboard.press('Escape');await page.waitForFunction(()=>!document.querySelector('#download-form'));
   await page.locator('[data-material-return]').click();
   await page.waitForFunction(()=>!document.querySelector('#modal').open&&document.activeElement.matches('[data-task-course-files]'));
   check('material return retains original task reading context',await page.evaluate(()=>document.querySelector('.full-requirements').open&&document.querySelector('.drawer-body').scrollTop===taskScroll));
   check('cancel never dispatches a download or implicit save',!actions.some(a=>a.action==='download_file'||a.action==='task'));
   await page.evaluate(()=>{delete originalPlan.dataset.dirty;closeDrawer();location.hash='course?id=course_1&tab=files'});
   await page.waitForSelector('[data-folder="nested"]');await page.locator('[data-folder="nested"]').click();
   await page.locator('#search').fill('Synthetic cold');await page.locator('[data-file-page="1"]').click();
   await page.evaluate(()=>{window.globalSearch=document.querySelector('#search');window.fileContent=document.querySelector('#content .page');window.scrollTo(0,250);window.libraryScroll=scrollY});
   for(const cancel of ['button','Escape','delayed-Escape']){
    await page.locator('[data-download]').first().click();const consent=page.locator('#download-form');await consent.waitFor();
    if(cancel.startsWith('delayed')){holdPrepare=true;await consent.locator('[name=consent]').check();await consent.locator('[type=submit]').click();while(!releasePrepare)await page.waitForTimeout(10)}
    if(cancel.endsWith('Escape'))await page.keyboard.press('Escape');else await consent.locator('[data-close-modal]').click();
    await page.waitForFunction(()=>!document.querySelector('#download-form'));
    if(releasePrepare){releasePrepare();await page.waitForTimeout(60)}
    check('library '+cancel+' retains node filters folder page scroll',await page.evaluate(()=>globalSearch===document.querySelector('#search')&&fileContent===document.querySelector('#content .page')&&query==='Synthetic cold'&&course==='course_1'&&folder==='nested'&&filePage===1&&scrollY===libraryScroll));
   }
   check('all normal-entry cancellations remain side-effect free',!actions.some(a=>a.action==='download_file'||a.action==='task'));
   await page.evaluate(()=>location.hash='files');await page.waitForSelector('#course-filter');
   await page.locator('#course-filter').selectOption('course_1');await page.locator('#search').fill('Synthetic cold');await page.locator('[data-file-page="1"]').click();
   await page.evaluate(()=>{window.globalLibrarySearch=document.querySelector('#search');window.globalLibraryContent=document.querySelector('#content .page');window.scrollTo(0,250);window.globalLibraryScroll=scrollY});
   for(const cancel of ['button','Escape','delayed-Escape']){
    await page.locator('[data-download]').first().click();
    if(cancel.startsWith('delayed')){holdPrepare=true;await page.locator('#download-form [name=consent]').check();await page.locator('#download-form [type=submit]').click();while(!releasePrepare)await page.waitForTimeout(10)}
    if(cancel.endsWith('Escape'))await page.keyboard.press('Escape');else await page.locator('#download-form [data-close-modal]').click();
    await page.waitForFunction(()=>!document.querySelector('#download-form'));
    if(releasePrepare){releasePrepare();await page.waitForTimeout(60)}
    check('global library '+cancel+' retains exact query course filter page mode and scroll without dispatch',await page.evaluate(()=>route().page==='files'&&globalLibrarySearch===document.querySelector('#search')&&globalLibraryContent===document.querySelector('#content .page')&&query==='Synthetic cold'&&document.querySelector('#course-filter').value==='course_1'&&course==='course_1'&&filePage===1&&fileMode==='library'&&scrollY===globalLibraryScroll)&&!actions.some(a=>a.action==='download_file'||a.action==='task'));
   }
  }
  if(mode==='undo'){
   check('prior saved-operation undo is disabled for a newer affected dirty task',await page.locator('.drawer [data-undo]').isDisabled());
   await page.locator('.drawer [data-undo]').dispatchEvent('click');await page.waitForTimeout(40);
   check('blocked undo leaves new draft and saved backend untouched',!actions.length&&state.tasks[0].note==='Saved old note'&&await page.evaluate(()=>originalPlan===document.querySelector('#task-edit')&&originalNote.value==='New unsaved draft'));
   check('receipt identifies saved task and action, not the unsaved draft',await page.locator('.drawer .undo-bar').textContent().then(t=>t.includes('Synthetic report')&&t.includes('撤销这次保存')&&!t.includes('上次操作')));
   await page.evaluate(()=>{S.undo_batch={id:'bulk-1',before:{'course_1/assignments/2':null,[drawer.key]:null},status:'archived',at:1793000000};render()});
   check('bulk undo touching the dirty task is also blocked',await page.locator('#content [data-undo]').isDisabled());
   await page.evaluate(()=>{S.undo_batch={id:'other-1',before:{'course_1/assignments/2':null},status:'archived',at:1793000000};render()});
   check('unrelated undo does not unnecessarily block a dirty task',!await page.locator('#content [data-undo]').isDisabled());
   await page.evaluate(u=>{S.undo_batch=u;delete originalPlan.dataset.dirty;render();renderDrawer()},state.undo_batch);
   holdUndo=true;await page.locator('.drawer [data-undo]').click();while(!releaseUndo)await page.waitForTimeout(10);
   await page.getByLabel('我的备注',{exact:true}).fill('Typed during undo');
   await page.evaluate(()=>{window.undoPlan=document.querySelector('#task-edit');undoPlan.elements.note.setSelectionRange(2,7);window.undoScroll=document.querySelector('.drawer-body').scrollTop});
   check('pending undo prevents save while input remains editable',await page.locator('#task-edit [type=submit]').isDisabled());
   await page.evaluate(()=>document.querySelector('#task-edit').requestSubmit());await page.waitForTimeout(30);
   check('save cannot race an undo request',!actions.some(a=>a.action==='task'));
   releaseUndo();await page.waitForFunction(()=>!document.querySelector('.drawer [data-undo]'));
   check('undo restores only saved operation, never implicitly saves the new input',state.tasks[0].note==='Before saved operation'&&!actions.some(a=>a.action==='task'));
   const undoGeometry=await page.evaluate(()=>({same:undoPlan===document.querySelector('#task-edit'),value:undoPlan.elements.note.value,dirty:undoPlan.dataset.dirty,caret:undoPlan.elements.note.selectionStart,scroll:document.querySelector('.drawer-body').scrollTop,before:undoScroll,maxScroll:document.querySelector('.drawer-body').scrollHeight-document.querySelector('.drawer-body').clientHeight}));
   check('input during undo survives on same live dirty node with caret and scroll '+JSON.stringify(undoGeometry),undoGeometry.same&&undoGeometry.value==='Typed during undo'&&undoGeometry.dirty==='true'&&undoGeometry.caret===2&&undoGeometry.scroll===undoGeometry.before);
   check('undo result explicitly distinguishes retained draft',await page.locator('#toast').textContent().then(t=>t.includes('撤销')&&t.includes('草稿')));
   holdSave=true;await page.locator('#task-edit [type=submit]').click();while(!releaseSave)await page.waitForTimeout(10);
   await page.getByLabel('我的备注',{exact:true}).fill('Typed during save');
   await page.locator('[data-task-course-files]').click();await page.locator('#material-results [data-download]').first().click();
   holdPrepare=true;await page.locator('#download-form [name=consent]').check();await page.locator('#download-form [type=submit]').click();while(!releasePrepare)await page.waitForTimeout(10);
   await page.keyboard.press('Escape');await page.waitForFunction(()=>!document.querySelector('#download-form'));releasePrepare();await page.waitForTimeout(50);
   check('cancelled material preparation cannot release another in-flight save lock',await page.evaluate(()=>savingTask)&&await page.locator('#task-edit [type=submit]').isDisabled()&&await page.locator('.drawer [data-undo]:not(:disabled)').count()===0);
   await page.locator('[data-material-return]').click();await page.waitForFunction(()=>!document.querySelector('#modal').open);
   await page.evaluate(()=>{window.savePlan=document.querySelector('#task-edit');savePlan.elements.note.setSelectionRange(1,5)});
   releaseSave();await page.waitForFunction(()=>!savingTask);
   check('save request commits only its captured input',state.tasks[0].note==='Typed during undo'&&actions.filter(a=>a.action==='task').length===1);
   check('later input stays dirty on same node and new saved receipt is blocked',await page.evaluate(()=>savePlan===document.querySelector('#task-edit')&&savePlan.elements.note.value==='Typed during save'&&savePlan.dataset.dirty==='true'&&savePlan.elements.note.selectionStart===1)&&await page.locator('.drawer [data-undo]').isDisabled());
   check('receipt after concurrent save points to the actual new operation',await page.locator('.drawer [data-undo]').getAttribute('data-undo')===state.undo_batch.id);
   await page.evaluate(()=>{delete savePlan.dataset.dirty;renderDrawer()});state.undo_batch.conflict=true;
   await page.locator('.drawer [data-undo]').click();await page.waitForFunction(()=>document.querySelector('#toast').textContent.includes('再次编辑'));
   check('backend receipt conflict is surfaced without overwriting saved state',state.tasks[0].note==='Typed during undo'&&!!state.undo_batch.id);
  }
  if(mode==='projection'){
   await page.locator('[data-task-course-files]').click();
   check('task materials show one row for projected directory/history aliases',await page.locator('.material-row').count()===1);
   await page.locator('#material-search').fill('Historical label');
   check('task-material search finds historical filename alias on merged row',await page.locator('.material-row').count()===1);
   await page.locator('#material-search').fill('Historical seminar');
   check('task-material search retains historical source-title discoverability',await page.locator('.material-row').count()===1);
   await page.locator('[data-material-return]').click();await page.waitForFunction(()=>!document.querySelector('#modal').open);
   await page.evaluate(()=>{delete originalPlan.dataset.dirty;closeDrawer();location.hash='files'});await page.waitForSelector('#search');
   await page.locator('#search').fill('Historical label');
   check('global search finds one merged result by historical alias',await page.locator('[data-file-row]').count()===1);
   await page.locator('#search').fill('Historical seminar');
   check('global search finds one merged result by retained source title',await page.locator('[data-file-row]').count()===1);
   check('all source associations are retained in product state',await page.evaluate(()=>S.local_files.entries[0].reference_sources.length===2&&S.local_files.entries[0].source_aliases.length===2));
   check('metadata browsing never saves or fetches a file',actions.length===0);
  }
  check('no product JavaScript errors',errors.length===0);
  console.log(JSON.stringify({status:'PASS',mode,checks,actions,errors,scope:'Intercepted synthetic Chromium product DOM, not native acceptance'},null,2));
 }catch(error){console.log(JSON.stringify({status:'FAIL',mode,checks,actions,errors,error:error.stack},null,2));process.exitCode=1}
 finally{await browser.close()}
})().catch(e=>{console.error(e.stack);process.exitCode=1});
