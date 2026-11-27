/* Focused product DOM checks; synthetic data, intercepted local APIs only. */
const {chromium}=require('playwright'),path=require('path'),assert=require('assert');
const key='course_1/assignments/1';
function fixture(){
 const files=[
  {key:'linked-notes',file_id:'101',name:'reference-notes.pdf',scope:'course_1',course:'ART1001',status:'AVAILABLE'},
  {key:'linked-brief',file_id:'102',name:'brief.pdf',scope:'course_1',course:'ART1001',status:'AVAILABLE'},
  {key:'unrelated-lookalike',file_id:'103',name:'assignment-requirements.pdf',scope:'course_1',course:'ART1001',status:'AVAILABLE'},
  {key:'other-term',file_id:'201',name:'brief.pdf',scope:'course_2',course:'ART1001',status:'AVAILABLE'}];
 const task={key,kind:'canvas',title:'Synthetic report',scope:'course_1',course:'ART1001',status:'todo',inbox_group:'needs',action_class:'actionable',home_visible:true,action_label:'待安排',source:'https://canvas.invalid/courses/1/assignments/1',source_due_at:'2026-12-01T15:59:00Z',deadline_authoritative:false,canvas_status:{state:'unknown',label:'状态不可用',current:false},local_files:{entries:files.slice(0,2)},work_entry:{original_text:'Read the linked notes and brief. Submit one report.',submission:{submission_types:['online_upload']}}};
 return {token:'synthetic',application:{channel:'beta',notifications:'disabled_for_channel'},courses:[{scope:'course_1',code:'ART1001',course:'ART1001',course_name:'Synthetic creative practice with an unusually long name',term:{name:'Autumn 2026'}},{scope:'course_2',code:'ART1001',course:'ART1001',course_name:'Synthetic creative practice with an unusually long name',term:{name:'Spring 2027'}}],tasks:[task],activities:[],recent_changes:[],changes_status:'available',local_files:{entries:files,folders:[]},workspace_preferences:{theme:'light'},desktop_sync:{status:'idle',origin:'https://canvas.invalid',course_catalog:[],connection:{status:'saved'}},auto_sync:{mode:'manual'},ai_settings:{enabled:false},file_sync:{status:'idle'},file_download:{status:'idle'}};
}
module.exports={fixture,key};
if(require.main===module)(async()=>{
 const root=path.resolve(__dirname,'../src/web'),base='http://campuskeep.synthetic',state=fixture(),actions=[],errors=[],checks=[];
 const browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'}),page=await browser.newPage({viewport:{width:1180,height:820}});
 const check=(name,value)=>{assert(value,name);checks.push(name)};
 page.on('pageerror',e=>errors.push(e.message));
 let holdState=false,releaseState=null;
 await page.route('**/*',async r=>{
  const u=new URL(r.request().url());assert.equal(u.origin,base,'external request forbidden');
  if(u.pathname==='/api/state'){const snapshot=structuredClone(state);if(holdState){holdState=false;await new Promise(resolve=>releaseState=resolve);releaseState=null}return r.fulfill({json:snapshot})}
  if(u.pathname==='/api/action'){const body=r.request().postDataJSON();actions.push(body);assert(['task','open_local_file','activity_read'].includes(body.action),'unexpected action');if(body.action==='task')Object.assign(state.tasks[0],body.patch);return r.fulfill({json:{ok:true}})}
  const name=u.pathname==='/'?'index.html':u.pathname.slice(1),file=path.join(root,name);assert.equal(path.dirname(file),root);return r.fulfill({path:file,contentType:name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html'});
 });
 try{
  await page.goto(base);await page.waitForFunction(()=>campuskeepPageReady);
  await page.evaluate(k=>showTask(k),key);
  check('multiple linked PDFs do not promote the first cached file to authoritative instructions',await page.evaluate(()=>{const n=document.querySelector('.assignment-entry');return !/查看作业说明|获取作业说明/.test(n.textContent)&&!n.querySelector('.primary[data-file]')}));
  check('each exact attachment remains available by its explicit filename',await page.evaluate(()=>{const n=document.querySelector('.detail-attachments');return n.textContent.includes('reference-notes.pdf')&&n.textContent.includes('brief.pdf')&&!n.textContent.includes('assignment-requirements.pdf')}));
  await page.locator('[data-show-attachments]').click();
  check('material chooser moves reading focus to exact attachments',await page.evaluate(()=>document.activeElement===document.querySelector('.detail-attachments [data-file]')));

  await page.getByLabel('我的备注',{exact:true}).fill('Synthetic unsaved next step');
  await page.getByLabel('个人目标日期',{exact:true}).fill('2027-01-02T18:00');
  await page.evaluate(()=>{window.originalPlan=document.querySelector('#task-edit');window.originalNote=originalPlan.elements.note;document.querySelector('.full-requirements').open=true});

  await page.locator('[data-task-course-files]').click();
  check('task materials browse opens without requiring a plan save or leaving the task',await page.evaluate(k=>document.querySelector('#modal').open&&!!document.querySelector('#material-search')&&drawer.key===k,key));
  check('task material browser defaults to its exact course scope',await page.evaluate(()=>document.querySelector('#material-course').value==='course_1'&&!document.querySelector('#material-results').textContent.includes('Spring 2027')));
  await page.locator('#material-course').selectOption('');
  await page.locator('#material-search').fill('Spring 2027');
  check('cross-course materials can be found by semester without a filename guess',await page.locator('#material-results [data-file="other-term"]').count()===1);
  await page.evaluate(()=>{window.materialToasts=[];const originalToast=toast;toast=text=>{materialToasts.push(text);originalToast(text)}});
  await page.locator('#material-results [data-file="other-term"]').click();
  await page.waitForFunction(()=>document.querySelector('#toast').textContent.includes('打开本地 PDF'));
  check('PDF handoff targets exactly the selected cross-course file',actions.some(p=>p.action==='open_local_file'&&p.key==='other-term'));
  check('task plan remains the same dirty live DOM through PDF handoff',await page.evaluate(()=>originalPlan===document.querySelector('#task-edit')&&originalNote.value==='Synthetic unsaved next step'&&originalPlan.elements.personal_due.value==='2027-01-02T18:00'&&originalPlan.dataset.dirty==='true'));
  check('PDF local refresh never flashes a save prerequisite',await page.evaluate(()=>materialToasts.length===1&&materialToasts[0]==='已请求系统打开本地 PDF'));
  await page.evaluate(async()=>{materialToasts.length=0;await refresh();await refresh()});
  check('native activation refresh stays silent with the same dirty plan',await page.evaluate(()=>materialToasts.length===0&&originalPlan===document.querySelector('#task-edit')&&originalPlan.dataset.dirty==='true'));
  await page.evaluate(()=>{document.querySelector('#banner').innerHTML=serviceRecovery();document.querySelector('#refresh').click()});
  check('explicit refresh explains deferral without making browsing require saving',await page.evaluate(()=>materialToasts.length===1&&materialToasts[0]==='已保留未保存的个人计划，本次未刷新资料。'&&originalNote.value==='Synthetic unsaved next step'&&originalPlan.elements.personal_due.value==='2027-01-02T18:00'));
  await page.evaluate(()=>document.querySelector('#banner').innerHTML='');
  const reading=await page.evaluate(()=>document.querySelector('.drawer-body').scrollTop);
  await page.locator('[data-material-return]').click();
  check('return from materials keeps task reading position and disclosure state',await page.evaluate(scroll=>!document.querySelector('#modal').open&&document.querySelector('.drawer-body').scrollTop===scroll&&document.querySelector('.full-requirements').open,reading));
  check('browsing and opening materials never save personal state implicitly',!actions.some(p=>p.action==='task'));
  await page.locator('#task-edit [type=submit]').click();await page.waitForFunction(()=>!savingTask&&document.querySelector('#task-edit').dataset.dirty!=='true');
  check('explicit plan save after material return writes only personal fields',actions.filter(p=>p.action==='task').length===1&&state.tasks[0].note==='Synthetic unsaved next step'&&actions.filter(p=>p.action==='task').every(p=>!Object.keys(p.patch).some(k=>k.startsWith('source_')||k.startsWith('canvas_'))));
  await page.evaluate(()=>closeDrawer());await page.goto(base+'/#files');await page.waitForSelector('#search');
  check('global library exposes an exact course filter',await page.locator('#course-filter').count()===1);
  await page.locator('#search').fill('Spring 2027 brief');
  check('global library search combines semester and filename tokens',await page.locator('[data-file-row="other-term"]').count()===1&&await page.locator('[data-file-row]').count()===1);
  await page.locator('#search').fill('brief');
  check('same-code file results visibly disambiguate semester and retain full accessible names',await page.evaluate(()=>[...document.querySelectorAll('[data-file-row] .file-name small')].every(n=>n.title.includes('Synthetic creative practice'))&&document.querySelector('[data-file-row="other-term"]').textContent.includes('Spring 2027')&&document.querySelector('[data-file-row="linked-brief"]').textContent.includes('Autumn 2026')));
  await page.locator('#course-filter').selectOption('course_2');
  check('global library course scope filters exact IDs, not duplicate codes',await page.locator('[data-file-row="other-term"]').count()===1&&await page.locator('[data-file-row]').count()===1);
  await page.evaluate(k=>{
   const changes=[{id:'change-due',at:'2026-10-26T09:00:00Z',event:'updated',labels:['截止日期变化'],changed_fields:['due_at'],date_before:null,date_after:'2026-12-01T15:59:00Z',evidence_status:'complete_historical_observation'}];
   S.activities=[{...S.tasks[0],kind:'assignment_change',change_ids:['change-due'],source_changes:changes,change_labels:['截止日期变化'],changed_at:changes[0].at,activity_time:changes[0].at,read:false,priority:{important:false,category:'课程通知'}},{key:'course_2/announcements/4',scope:'course_2',title:'Synthetic room change',text:'The next seminar meets in room B.',source:'https://canvas.invalid/courses/2/announcements/4',read:false,priority:{important:false},source_changes:[{id:'change-body',event:'updated',at:'2026-10-26T10:00:00Z',labels:['公告正文修改'],changed_fields:['message']}],changed_at:'2026-10-26T10:00:00Z'},{key:'course_2/announcements/5',scope:'course_2',title:'Synthetic ordinary note',read:false,priority:{important:false},source_published_at:'2026-10-20T10:00:00Z'}];
   location.hash='overview';
  },key);await page.waitForSelector('.home-columns');
  state.activities=await page.evaluate(()=>S.activities);
  check('Today makes source changes discoverable even without inferred importance',await page.locator('.home-columns [data-news="'+key+'"]').count()===1);
  await page.evaluate(()=>location.hash='news');await page.waitForSelector('#search');
  check('announcements expose a dedicated source-change scope',await page.locator('[data-news-filter="changes"]').count()===1);
  await page.locator('[data-news-filter="changes"]').click();
  check('change scope includes only observed changes, not ordinary notices',await page.locator('.news-row').count()===2);
  check('change list dates are observation times, not invented publication times',await page.evaluate(()=>[...document.querySelectorAll('.news-row')].every(n=>n.textContent.includes('观察')&&!n.textContent.includes('发布'))));
  await page.locator('[data-news="'+key+'"]').click();await page.waitForSelector('.source-change-history');
  check('date transition retains explicit null and labels historical applicability',await page.locator('.source-change-history').textContent().then(t=>t.includes('未设置截止日期')&&t.includes('历史')&&t.includes('截止日期变化')));
  check('source change inspection does not create a personal target or urgency',await page.evaluate(()=>!document.querySelector('.source-change-history').textContent.includes('个人目标日期')&&!document.querySelector('.news-row .warn-text')));
  await page.locator('.drawer [data-task="'+key+'"]').click();
  check('source change leads to the exact task and its existing personal plan',await page.evaluate(k=>drawer.kind==='task'&&drawer.key===k&&document.querySelector('#task-edit').elements.note.value==='Synthetic unsaved next step',key));
  await page.setViewportSize({width:760,height:740});
  await page.evaluate(()=>{S.local_files.entries[0].name='Synthetic_'+('long_file_name_'.repeat(30))+'.pdf';showTaskMaterials('course_1')});
  for(const theme of ['light','dark']){
   await page.evaluate(mode=>{S.workspace_preferences.theme=mode;applyAppearance()},theme);
   check(theme+' filenames remain inside their visible material row',await page.evaluate(()=>{const n=document.querySelector('.material-row .file-name');return n.getBoundingClientRect().right<=n.closest('.panel').getBoundingClientRect().right}));
   check(theme+' long material labels fit without horizontal scroll',await page.evaluate(()=>{const m=document.querySelector('#modal');return m.scrollWidth<=m.clientWidth&&m.getBoundingClientRect().width<=innerWidth}));
   if(process.env.CAMPUSKEEP_EVIDENCE_DIR)await page.screenshot({path:path.join(process.env.CAMPUSKEEP_EVIDENCE_DIR,'materials-'+theme+'.png')});
  }
  await page.keyboard.press('Escape');await page.waitForFunction(()=>!document.querySelector('#modal').open&&document.activeElement.matches('[data-task-course-files]'));
  const returnFocus=await page.evaluate(()=>({open:document.querySelector('#modal').open,active:document.activeElement.outerHTML.slice(0,200),atEntry:document.activeElement.matches('[data-task-course-files]'),plan:!!document.querySelector('#task-edit')}));
  check('Escape returns keyboard focus to the material entry without discarding the plan '+JSON.stringify(returnFocus),!returnFocus.open&&returnFocus.atEntry&&returnFocus.plan);
  holdState=true;await page.evaluate(()=>{window.pendingMaterialRefresh=refresh();void 0});
  await page.waitForFunction(()=>loading);while(!releaseState)await page.waitForTimeout(10);
  await page.getByLabel('我的备注',{exact:true}).fill('Concurrent new draft');
  await page.evaluate(()=>{window.concurrentPlan=document.querySelector('#task-edit');concurrentPlan.elements.note.setSelectionRange(3,8);window.pendingScroll=document.querySelector('.drawer-body').scrollTop});
  releaseState();await page.evaluate(()=>pendingMaterialRefresh);
  check('older GET preserves concurrent new draft node, caret, focus and scroll',await page.evaluate(()=>concurrentPlan===document.querySelector('#task-edit')&&concurrentPlan.elements.note.value==='Concurrent new draft'&&concurrentPlan.dataset.dirty==='true'&&document.activeElement===concurrentPlan.elements.note&&concurrentPlan.elements.note.selectionStart===3&&document.querySelector('.drawer-body').scrollTop===pendingScroll));
  check('no JavaScript errors',errors.length===0);
  console.log(JSON.stringify({status:'PASS',checks,actions,errors,scope:'Synthetic product DOM; no native acceptance.'},null,2));
 }finally{await browser.close()}
})().catch(e=>{console.error(e.stack);process.exitCode=1});
