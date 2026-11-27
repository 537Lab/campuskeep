/* Actual product DOM; all network intercepted with synthetic content. */
const {chromium}=require('playwright'),path=require('path'),assert=require('assert');
(async()=>{
 const root=path.resolve(__dirname,'../src/web'),base='http://campuskeep.synthetic',checks=[],errors=[],actions=[];
 const browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'}),page=await browser.newPage({viewport:{width:1180,height:820}});
 const key='course_1/assignments/1';
 const task={key,kind:'canvas',title:'Synthetic report',course:'ART1001',status:'todo',inbox_group:'needs',action_class:'actionable',home_visible:true,action_label:'待安排',source:'https://canvas.invalid/courses/1/assignments/1',source_due_at:'2026-12-01T15:59:00Z',canvas_due_state:'unavailable',deadline_authoritative:false,canvas_status:{state:'unknown',label:'状态不可用',current:false},work_entry:{original_text:'Submit report.pdf.',submission:{submission_types:['online_upload'],allowed_extensions:['pdf']}}};
 const state={token:'synthetic',application:{channel:'beta',notifications:'disabled_for_channel'},courses:[{scope:'course_1',course:'ART1001',course_name:'Synthetic creative practice',term:{name:'Autumn 2026'}}],tasks:[task],activities:[],workspace_preferences:{theme:'system'},desktop_sync:{status:'idle',origin:'https://canvas.invalid',course_catalog:[],connection:{status:'saved'}},auto_sync:{mode:'manual'},ai_settings:{enabled:false},file_sync:{status:'idle'},file_download:{status:'idle'}};
 let holdState=false,releaseState=null;
 page.on('pageerror',e=>errors.push(e.message));
 await page.route('**/*',async r=>{
  const u=new URL(r.request().url());assert.equal(u.origin,base,'external request forbidden');
  if(u.pathname==='/api/state'){if(holdState){holdState=false;await new Promise(resolve=>releaseState=resolve)}return r.fulfill({json:state})}
  if(u.pathname==='/api/action'){const p=r.request().postDataJSON();actions.push(p);assert(['task','open_local_file'].includes(p.action));if(p.action==='task')Object.assign(task,p.patch);return r.fulfill({json:{ok:true}})}
  const name=u.pathname==='/'?'index.html':u.pathname.slice(1),file=path.join(root,name);assert.equal(path.dirname(file),root);return r.fulfill({path:file,contentType:name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html'});
 });
 const failures=[],check=(name,value)=>{if(!value)failures.push(name);else checks.push(name)};
 try{
  await page.goto(base);await page.waitForFunction(()=>campuskeepPageReady);
  const text=await page.evaluate(k=>{showTask(k);return {home:home(),row:taskDate(S.tasks[0]),plan:planSummary(S.tasks[0]),detail:document.querySelector('.canvas-facts').textContent}},key);
  check('unproved dated values are review-only throughout Today/list/detail/plan',Object.values(text).every(s=>s.includes('待核实')&&!s.includes('Canvas 截止')));
  const dates=await page.evaluate(()=>{const t=S.tasks[0];return [canvasDateFact({...t,source_due_at:null,canvas_due_state:'none'}),canvasDateFact({...t,deadline_authoritative:true,source_due_at:null,canvas_due_state:'none'}),taskDate({...t,personal_due:1800000000})]});
  check('unproved null is unknown, proven explicit null is no deadline',dates[0].text.includes('待核实')&&dates[1].text==='未设置截止日期');
  check('personal target and unproved source date stay separate',dates[2].includes('个人目标')&&dates[2].includes('待核实'));
  const identities=await page.evaluate(()=>{
   S.courses=[{scope:'course_1',course:'ART1001',course_name:'An unusually long general creative practice course',term:{name:'Autumn 2026'}},{scope:'course_2',course:'ART1001',course_name:'An unusually long general creative practice course',term:{name:'Spring 2027'}},{scope:'course_3',name:'Seminar without a code',term:{name:'Autumn 2026'}}];
   const t=S.tasks[0];showTask(t.key);return {row:taskRow(t),home:home(),detail:document.querySelector('.drawer-top').textContent,full:document.querySelector('.drawer-top span').getAttribute('title'),nav:[...document.querySelectorAll('#course-nav a')].map(n=>({text:n.textContent,title:n.title,aria:n.getAttribute('aria-label')})),labels:S.courses.map(courseLabel)};
  });
  check('compact identities retain code with full accessible name term and scope',identities.labels[0].startsWith('ART1001')&&!identities.labels[0].includes('An unusually long')&&identities.full?.includes('An unusually long general creative practice course')&&identities.full.includes('Autumn 2026')&&identities.full.includes('course_1')&&identities.nav[0].aria===identities.nav[0].title);
  check('same-code terms remain visibly distinct and no-code courses retain identifiable names',identities.labels[0]!==identities.labels[1]&&identities.labels[2].includes('Seminar without a code')&&identities.nav[2].title.includes('Autumn 2026'));
  await page.evaluate(()=>{
   const t=S.tasks[0],f={key:'file-synthetic',name:'requirements.pdf',status:'AVAILABLE',scope:'course_1'};
   S.local_files={entries:[f]};t.local_files={entries:[f]};t.source_unlock_at=1800000000;t.source_lock_at=1801000000;t.source_verified=false;
   t.work_entry.intelligence={documents:[{file_key:f.key,name:f.name,content_hash:'synthetichash',pages_read:1,total_pages:1,item_count:1,groups:[{id:'submission',title:'提交要求',context:[],items:[{id:'r1',text:'Submit one PDF report.',modality:'required',evidence:[{page:1,quote:'Submit one PDF report.'}]}]}],pages:[{page:1,text:'Submit one PDF report.'}],deadline_checks:[{text:'1 December 2026',page:1,comparison:'unconfirmed'}]}]};
   showTask(t.key);
  });
  check('submission channel is next to source facts before requirements',await page.evaluate(()=>document.querySelector('.canvas-facts .submission-summary')!==null));
  check('PDF date and extraction details are progressive rather than ahead of outputs',await page.evaluate(()=>{const p=document.querySelector('.pdf-date');return p?.closest('details')&&!p.closest('details').open}));
  check('PDF open action sits beside its document',await page.locator('.intelligence-document > .section-head [data-file]').count()===1);
  check('unproved unlock and lock values retain review labels',await page.evaluate(()=>[...document.querySelectorAll('.date-facts dt')].filter(n=>/开放|关闭/.test(n.textContent)).every(n=>n.textContent.includes('待核实'))));
  check('unproved unlock does not claim the assignment is not yet open',await page.evaluate(()=>!taskRow(S.tasks[0]).includes('>尚未开放<')));
  await page.evaluate(()=>{S.tasks[0].work_entry.intelligence.documents[0].deadline_checks[0].comparison='different';renderDrawer()});
  check('date conflict remains visible before expanding technical details',await page.locator('.document-dates > summary').textContent().then(s=>s.includes('待核对')));
  check('Today avoids a redundant default personal status',await page.evaluate(()=>!taskRow(S.tasks[0]).includes('class="personal-state"')));
  check('personal target never hides Canvas date in Today focus',await page.evaluate(()=>{const t=S.tasks[0];t.personal_due=1800000000;const html=home();delete t.personal_due;return html.includes('focus-dates')&&html.includes('个人目标')&&html.includes('Canvas 日期 · 待核实')}));
  check('plan action is reachable next to the primary reading action',await page.locator('.assignment-entry [data-edit-plan]').count()===1);
  check('compact navigation uses one line with full identity on hover and accessibility',await page.evaluate(()=>{const n=document.querySelector('#course-nav a'),s=n.querySelector('span:last-child');return getComputedStyle(s).whiteSpace==='nowrap'&&n.title.includes('Autumn 2026')&&n.title===n.getAttribute('aria-label')}));
  await page.setViewportSize({width:760,height:740});
  check('long course identity and nearby controls fit the native minimum viewport',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth&&document.querySelector('.drawer-top').scrollWidth<=document.querySelector('.drawer-top').clientWidth));
  await page.locator('.assignment-entry [data-file]').click();
  check('primary PDF action targets the exact linked cached file',actions.some(p=>p.action==='open_local_file'&&p.key==='file-synthetic'));
  const stale=await page.evaluate(()=>canvasDateFact({...S.tasks[0],deadline_authoritative:true,source_current:false,canvas_status:{current:false}}));
  check('old proven deadline remains an explicitly historical observation',stale.label.includes('上次记录'));
  await page.goto(base+'/?bootstrap=direct#tasks?key='+encodeURIComponent(key));await page.waitForSelector('#task-edit');
  check('initial detail hash renders once data arrives',await page.evaluate(k=>drawer?.key===k,key));
  holdState=true;releaseState=null;await page.goto(base+'/?bootstrap=held#overview');
  for(let i=0;i<100&&!releaseState;i++)await page.waitForTimeout(10);assert(releaseState,'held initial state request');
  await page.evaluate(k=>location.hash='tasks?key='+encodeURIComponent(k),key);releaseState();await page.waitForSelector('#task-edit');
  check('detail hash delivered during bootstrap is not lost in product JS',await page.evaluate(k=>drawer?.key===k,key));
  await page.locator('.assignment-entry [data-edit-plan]').click();
  check('nearby plan action focuses personal target input',await page.getByLabel('个人目标日期',{exact:true}).evaluate(n=>document.activeElement===n));
  await page.getByLabel('我的备注',{exact:true}).fill('Synthetic next step');
  await page.locator('#task-edit [type=submit]').click();await page.waitForFunction(()=>!savingTask&&document.querySelector('#task-edit').dataset.dirty!=='true');
  check('explicit plan save sends only personal edits and leaves Canvas date intact',task.note==='Synthetic next step'&&task.source_due_at==='2026-12-01T15:59:00Z'&&actions.filter(p=>p.action==='task').every(p=>!Object.keys(p.patch).some(k=>k.startsWith('source_')||k.startsWith('canvas_'))));
  const compactCases=await page.evaluate(()=>{
   const oldCourses=S.courses,t=S.tasks[0],oldCourse=t.course;
   S.courses=[{scope:'course_1',course:'202609ART1001',course_name:'ART1001 Synthetic creative practice'}, {scope:'course_2',course:'2026ABC123',course_name:'Metropolis ABC123 field notes'}, {scope:'course_3',code:'HUM-β / Seminar',name:'Cross-school seminar'}];
   t.course='ART1001';const out=S.courses.map(courseLabel);S.courses=oldCourses;t.course=oldCourse;return out;
  });
  check('compact code uses corroborated existing fields without guessing another school format',compactCases[0]==='ART1001'&&compactCases[1]==='2026ABC123'&&compactCases[2]==='HUM-β / Seminar');
  check('same code and term retain visible scope disambiguation',await page.evaluate(()=>{const old=S.courses;S.courses=[{scope:'course_11',code:'ART1001',name:'Shared title',term:{name:'Autumn'}},{scope:'course_12',code:'ART1001',name:'Shared title',term:{name:'Autumn'}}];const labels=S.courses.map(courseLabel);S.courses=old;return labels[0]!==labels[1]&&labels[0].includes('11')&&labels[1].includes('12')}));
  const submissionLabels=await page.evaluate(()=>{
   const t=S.tasks[0],before=JSON.stringify(t);t.canvas_status={...t.canvas_status,state:'unsubmitted',label:'未提交',current:false};showTask(t.key);
   const out={home:home(),row:taskRow(t),detail:document.querySelector('.canvas-facts').textContent,plan:planSummary(t)};
   const unchanged=t.canvas_status.state==='unsubmitted'&&t.canvas_status.current===false;t.canvas_status.current=true;out.current=planSummary(t);delete t.canvas_status.current;out.absent=planSummary(t);Object.assign(t,JSON.parse(before));renderDrawer();return {out,unchanged};
  });
  check('stale submission is explicitly historical in Today row detail and plan without state changes',['home','row','detail','plan'].every(k=>submissionLabels.out[k].includes('Canvas · 上次未提交'))&&submissionLabels.unchanged);
  check('current or unspecified freshness retains the original submission caption',submissionLabels.out.current.includes('Canvas · 未提交')&&!submissionLabels.out.current.includes('上次未提交')&&submissionLabels.out.absent.includes('Canvas · 未提交'));
  check('no JavaScript errors',errors.length===0);
  assert.deepEqual(failures,[],JSON.stringify({failures,checks}));
  console.log(JSON.stringify({status:'PASS',checks,errors,actions,scope:'Synthetic product DOM only; not native visual acceptance.'},null,2));
 }finally{await browser.close()}
})().catch(e=>{console.error(e.stack);process.exitCode=1});
