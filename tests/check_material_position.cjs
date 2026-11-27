/* Student's long-list Get → Open → Return flow, actual product DOM; no live downloads. */
const test=require('node:test'),assert=require('node:assert/strict'),{chromium}=require('playwright');
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const {fixture,key}=require('./check_task_material_action.cjs');
const root=path.resolve(__dirname,'../src/web'),outRoot=path.resolve(process.env.CAMPUSKEEP_QA_ROOT);
async function scenario(name,{count,targetIndex,pageIndex,width,keyboard=false}){
 const out=path.join(outRoot,name);fs.mkdirSync(out,{recursive:true});const state=fixture(),actions=[],errors=[],checks=[],measurements={};
 state.tasks[0].task_view={personal_remaining:true,pending:true,needs_verification:true,canvas_label:'提交状态未知'};
 state.local_files.entries=Array.from({length:count},(_,i)=>({key:'reading-'+i,file_id:String(700+i),name:'Synthetic reading handout '+String(i).padStart(3,'0')+'.pdf',scope:'course_1',course:'ART1001',status:i===targetIndex+1?'AVAILABLE':'NOT_DOWNLOADED'}));
 const fileKey='reading-'+targetIndex,base='http://campuskeep.synthetic';
 const sourceHashes=Object.fromEntries(['daily-driver.js','app.js','app.css','astra.js'].map(n=>[n,crypto.createHash('sha256').update(fs.readFileSync(path.join(root,n))).digest('hex')]));
 const browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
 const page=await browser.newPage({viewport:{width,height:740}});page.setDefaultTimeout(10000);
 const check=(label,value)=>{assert(value,label);checks.push(label)};
 const measure=()=>page.evaluate(key=>{const panel=document.querySelector('#material-results>.panel'),row=panel.querySelector(`[data-file="${key}"],[data-download="${key}"]`),r=row.getBoundingClientRect(),p=panel.getBoundingClientRect();return {scrollTop:panel.scrollTop,outerScroll:document.querySelector('#modal').scrollTop,targetVisible:r.top>=p.top&&r.bottom<=p.bottom,top:r.top,bottom:r.bottom,panelTop:p.top,panelBottom:p.bottom,active:document.activeElement.dataset.file||document.activeElement.dataset.download||document.activeElement.dataset.materialPage||null}},fileKey);
 page.on('pageerror',e=>errors.push(e.message));
 await page.route('**/*',async route=>{const request=route.request(),u=new URL(request.url());assert.equal(u.origin,base,'external request forbidden');
  if(u.pathname==='/api/state')return route.fulfill({json:structuredClone(state)});
  if(u.pathname==='/api/action'){const body=request.postDataJSON();actions.push(body);assert(['prepare_canvas_access','download_file','open_local_file','activity_read'].includes(body.action),'implicit state write forbidden');if(body.action==='download_file')state.file_download={status:'running',key:body.key,files:{}};return route.fulfill({json:{ok:true,simulated:true}})}
  const file=path.join(root,u.pathname==='/'?'index.html':u.pathname.slice(1));assert.equal(path.dirname(file),root);return route.fulfill({path:file,contentType:file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':'text/html'});
 });
 try{
  await page.goto(base+'/#tasks?key='+encodeURIComponent(key));await page.waitForFunction(()=>window.campuskeepPageReady);
  await page.getByRole('tab',{name:'我的计划',exact:true}).click();await page.getByLabel('我的备注',{exact:true}).fill('Unsaved reading follow-up, keep this live form');
  await page.evaluate(()=>{window.qaReadingForm=document.querySelector('#task-edit');qaReadingForm.elements.note.setSelectionRange(3,9)});
  await page.getByRole('tab',{name:'要求与资料',exact:true}).click();await page.locator('[data-task-course-files]').click();await page.getByLabel('搜索课程资料',{exact:true}).fill('reading handout');
  if(pageIndex)await page.locator(`[data-material-page="${pageIndex}"]`).click();
  await page.locator(`#material-results [data-download="${fileKey}"]`).click();
  check('uncached file still requires explicit unchecked download consent',await page.locator('#download-form [name=consent]').isChecked()===false&&actions.length===0);
  measurements.before=await measure();check('student has already found the exact lower-list file',measurements.before.scrollTop>0&&measurements.before.targetVisible);
  await page.locator('#download-form [name=consent]').check();await page.locator('#download-form [type=submit]').click();
  await page.waitForFunction(()=>!document.querySelector('#download-modal')&&S.file_download.status==='running');
  measurements.running=await measure();
  check('starting Get keeps the same lower-list location',measurements.running.scrollTop===measurements.before.scrollTop&&measurements.running.targetVisible);
  if(keyboard)await page.locator(`#material-results [data-file="reading-${targetIndex+1}"]`).focus();
  measurements.beforeCompletion=await measure();
  state.local_files.entries[targetIndex].status='AVAILABLE';state.file_download={status:'success',key:fileKey,files:{}};
  await page.waitForFunction(()=>S.file_download.status==='success'&&!polling&&!refreshPromise);
  measurements.complete=await measure();
  check('completion keeps exact file visible and inner panel scroll stable',measurements.complete.targetVisible&&measurements.complete.scrollTop===measurements.beforeCompletion.scrollTop);
  check('query, exact course, page and outer dialog position survive metadata update',await page.getByLabel('搜索课程资料',{exact:true}).inputValue()==='reading handout'&&await page.getByLabel('资料课程',{exact:true}).inputValue()==='course_1'&&await page.evaluate(n=>materialPage===n,pageIndex)&&measurements.complete.outerScroll===measurements.beforeCompletion.outerScroll);
  if(keyboard)check('keyboard file focus survives replacement without scrolling',measurements.complete.active==='reading-'+(targetIndex+1));
  const button=page.locator(`#material-results [data-file="${fileKey}"]`),bounds=await button.boundingBox();await page.mouse.click(bounds.x+bounds.width/2,bounds.y+bounds.height/2);await page.waitForFunction(()=>document.querySelector('#toast').textContent.includes('打开本地 PDF'));
  check('Open uses exact cached identity without another consent or download',actions.filter(a=>a.action==='download_file').length===1&&actions.at(-1).action==='open_local_file'&&actions.at(-1).key===fileKey&&await page.locator('#download-modal').count()===0);
  await page.screenshot({path:path.join(out,'completed-materials-NONNATIVE.png')});
  await page.getByRole('button',{name:'返回任务',exact:true}).last().click();await page.waitForFunction(()=>!document.querySelector('#modal').open&&document.activeElement.matches('[data-task-course-files]'));
  await page.getByRole('tab',{name:'我的计划',exact:true}).click();
  check('return keeps same dirty plan, note and selection; no implicit Save',await page.evaluate(()=>qaReadingForm===document.querySelector('#task-edit')&&qaReadingForm.dataset.dirty==='true'&&qaReadingForm.elements.note.value==='Unsaved reading follow-up, keep this live form'&&qaReadingForm.elements.note.selectionStart===3)&&!actions.some(a=>a.action==='task'));
  check('no script errors',errors.length===0);
  fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status:'PASS',checks,measurements,actions,errors,sourceHashes,scope:'Actual product DOM and normal consent controls; synthetic local API/download/Open only; NOT native or real transport'},null,2));console.log(name+': '+checks.length+' checks PASS');
 }catch(error){fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status:'FAIL',checks,measurements,actions,errors,sourceHashes,error:error.stack},null,2));throw error}finally{await browser.close()}
}
test('found reading material stays in place through Get, Open and task return',()=>scenario('long-list-pointer',{count:48,targetIndex:30,pageIndex:0,width:1100}));
test('narrow paginated materials preserve keyboard focus and unsaved plan through completion',()=>scenario('narrow-paginated-keyboard',{count:115,targetIndex:80,pageIndex:1,width:760,keyboard:true}));
