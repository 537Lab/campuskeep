// Actual product DOM; synthetic download lifecycle, no Canvas transport.
const {chromium}=require('playwright'),fs=require('fs'),path=require('path'),assert=require('assert');
const {fixture,key}=require('./check_task_material_action.cjs');
const out=path.resolve(process.env.CAMPUSKEEP_QA_ROOT);fs.mkdirSync(out,{recursive:true});
(async()=>{
 const root=path.resolve(__dirname,'../src/web'),base='http://campuskeep.synthetic',state=fixture(),actions=[],errors=[],checks=[];
 state.tasks[0].task_view={personal_remaining:true,pending:true,needs_verification:true,canvas_label:'提交状态未知'};
 state.local_files.entries[0].status='NOT_DOWNLOADED';state.local_files.entries[1].status='NOT_DOWNLOADED';
 const browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'}),page=await browser.newPage({viewport:{width:1100,height:820}});
 const check=(name,value)=>{assert(value,name);checks.push(name)};
 page.on('pageerror',error=>errors.push(error.message));
 await page.route('**/*',async route=>{
  const request=route.request(),u=new URL(request.url());assert.equal(u.origin,base,'external requests forbidden');
  if(u.pathname==='/api/state')return route.fulfill({json:structuredClone(state)});
  if(u.pathname==='/api/action'){
   const body=request.postDataJSON();actions.push(body);
   assert(['prepare_canvas_access','download_file','open_local_file','activity_read'].includes(body.action),'unexpected action');
   if(body.action==='download_file')state.file_download={status:'running',key:body.key,files:{},message:'Synthetic download in progress'};
   return route.fulfill({json:{ok:true,simulated:true}});
  }
  const name=u.pathname==='/'?'index.html':u.pathname.slice(1),file=path.join(root,name);assert.equal(path.dirname(file),root);
  return route.fulfill({path:file,contentType:name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html'});
 });
 try{
  await page.goto(base+'/?ux=astra#tasks?key='+encodeURIComponent(key));await page.waitForFunction(()=>campuskeepPageReady);await page.locator('#task-edit').waitFor({state:'attached'});
  await page.locator('[data-task-course-files]').click();await page.locator('#material-search').fill('brief');
  await page.locator('#material-results [data-download="linked-brief"]').click();
  await page.locator('#download-form [name=consent]').check();await page.locator('#download-form [type=submit]').click();
  await page.waitForFunction(()=>S.file_download.status==='running'&&!document.querySelector('#download-modal'));
  state.local_files.entries[1].status='AVAILABLE';state.file_download={status:'success',key:'linked-brief',files:{},message:'Synthetic complete'};
  await page.waitForFunction(()=>findFile('linked-brief')?.status==='AVAILABLE'&&S.file_download.status==='success'&&!refreshPromise&&!polling);
  check('successful download refreshes exact open material action without retyping',await page.locator('#material-results [data-file="linked-brief"]').count()===1&&await page.locator('#material-results [data-download="linked-brief"]').count()===0);
  check('search and exact course survive completion',await page.locator('#material-search').inputValue()==='brief'&&await page.locator('#material-course').inputValue()==='course_1');
  await page.locator('#material-results [data-file="linked-brief"]').click();await page.waitForFunction(()=>document.querySelector('#toast').textContent.includes('打开本地 PDF'));
  check('reopen requests cached exact file not a second download',actions.filter(a=>a.action==='download_file').length===1&&actions.some(a=>a.action==='open_local_file'&&a.key==='linked-brief')&&!await page.locator('#download-modal').count());
  await page.locator('[data-material-return]').click();await page.locator('[data-workspace-tab=plan]').click();
  await page.getByLabel('我的备注',{exact:true}).fill('Unsaved plan survives file completion');
  await page.evaluate(()=>{window.liveMaterialPlan=document.querySelector('#task-edit');liveMaterialPlan.elements.note.setSelectionRange(3,9)});
  await page.locator('[data-workspace-tab=read]').click();await page.locator('[data-task-course-files]').click();await page.locator('#material-search').fill('reference');
  await page.locator('#material-results [data-download="linked-notes"]').click();await page.locator('#download-form [name=consent]').check();await page.locator('#download-form [type=submit]').click();
  await page.waitForFunction(()=>!document.querySelector('#download-modal')&&document.querySelector('#toast').textContent.includes('正在获取这个文件'));
  check('manual-mode download tracks running status without saving dirty plan',await page.evaluate(()=>S.file_download.status==='running'));
  state.local_files.entries[0].status='AVAILABLE';state.file_download={status:'success',key:'linked-notes',files:{},message:'Synthetic dirty completion'};
  await page.waitForFunction(()=>S.file_download.status==='success'&&!polling);
  check('download completion refreshes metadata beside an unsaved plan',await page.evaluate(()=>findFile('linked-notes')?.status==='AVAILABLE'));
  check('dirty-plan material action becomes local Open',await page.locator('#material-results [data-file="linked-notes"]').count()===1);
  check('same dirty plan, note and selection survive without save',await page.evaluate(()=>liveMaterialPlan===document.querySelector('#task-edit')&&liveMaterialPlan.dataset.dirty==='true'&&liveMaterialPlan.elements.note.value==='Unsaved plan survives file completion'&&liveMaterialPlan.elements.note.selectionStart===3)&&!actions.some(a=>a.action==='task'));
  state.local_files.entries.push(...Array.from({length:65},(_,i)=>({key:'handout-'+i,file_id:String(500+i),name:'Synthetic handout '+i+'.pdf',scope:'course_1',course:'ART1001',status:'AVAILABLE'})));
  await page.evaluate(()=>refresh({operationObservation:true}));await page.locator('#material-search').fill('handout');await page.locator('[data-material-page="1"]').click();
  await page.locator('[data-material-page="0"]').focus();
  const scroll=await page.evaluate(()=>{const modal=document.querySelector('#modal');modal.scrollTop=150;return modal.scrollTop});
  await page.evaluate(()=>refresh({operationObservation:true}));
  check('material observation preserves page and pagination focus',await page.evaluate(()=>materialPage===1&&document.activeElement.dataset.materialPage==='0'));
  check('material observation preserves query course and scroll',await page.locator('#material-search').inputValue()==='handout'&&await page.locator('#material-course').inputValue()==='course_1'&&await page.locator('#modal').evaluate((n,y)=>n.scrollTop===y,scroll));
  await page.evaluate(()=>{window.stableMaterialButton=document.querySelector('#material-results [data-material-page="0"]')});
  await page.evaluate(()=>refresh({operationObservation:true}));
  check('unchanged polling does not replace live material controls',await page.evaluate(()=>stableMaterialButton===document.querySelector('#material-results [data-material-page="0"]')));
  await page.locator('[data-material-return]').click();
  check('dirty detail keeps its original stale attachment action for regression',await page.locator('.detail-attachments [data-download="linked-notes"]').count()===1);
  await page.locator('.detail-attachments [data-download="linked-notes"]').click();
  check('stale Get action for an already cached exact file never reopens network consent',await page.locator('#download-modal').count()===0);
  await page.waitForFunction(()=>document.querySelector('#toast').textContent.includes('打开本地 PDF'));
  check('stale action resolves through current exact local file identity',actions.at(-1)?.action==='open_local_file'&&actions.at(-1)?.key==='linked-notes'&&actions.filter(a=>a.action==='download_file').length===2);
  check('no script errors',errors.length===0);
  fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status:'PASS',checks,actions,errors,scope:'synthetic product DOM; download transport simulated; no native claim'},null,2));console.log(`${checks.length} checks PASS`);
 }catch(error){fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status:'FAIL',checks,actions,errors,error:error.stack},null,2));throw error}finally{await browser.close()}
})().catch(error=>{console.error(error);process.exit(1)});
