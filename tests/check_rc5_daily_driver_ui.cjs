// RC5 focused, entirely intercepted browser workflow. No Canvas requests.
const {chromium}=require('playwright');
const fs=require('fs'),path=require('path');
const root=path.resolve(__dirname,'../src/web');
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.CAMPUSKEEP_TEST_CHROME||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
 const page=await browser.newPage({viewport:{width:1180,height:820}}),errors=[],actions=[],checks=[];
 page.on('pageerror',e=>errors.push(e.message));
 const check=(name,ok)=>{if(!ok)throw Error(name);checks.push(name)};
 const origin='https://canvas.example.invalid',key='course_1/assignments/1';
 let task={key,source_key:key,kind:'canvas',scope:'course_1',course:'CS5222',title:'Synthetic assignment',status:'waiting',source_due_at:'2026-10-20T16:00:00Z',recorded_source_due_at:'2026-10-20T16:00:00Z',due_at:'2026-10-20T16:00:00Z',deadline_authoritative:false,note:'',reminder_offset:'off',source:origin+'/courses/1/assignments/1'};
 let state={token:'LOCAL_TEST_ONLY',courses:[{scope:'course_1',course:'CS5222',course_name:'Synthetic course'}],tasks:[task],announcements:[{key:'course_1/announcements/2',scope:'course_1',kind:'announcements',title:'Synthetic notice',text:'Read the course announcement.',read:false}],news_timeline:[],local_files:{folders:[],entries:[{key:'zip-fixture',scope:'course_1',file_id:'3',name:'sample.zip',size:42,status:'AVAILABLE',source:origin+'/courses/1/files/3',folder_status:'UNKNOWN'}]},file_sync:{status:'idle',course_results:{}},file_download:{status:'idle',files:{}},workspace_preferences:{},desktop_sync:{status:'idle',available:true,origin,course_scope:[1],course_catalog:[{id:1,code:'CS5222'}],course_results:{}},auto_sync:{mode:'manual',courses:[],interval:120},recent_changes:[{id:'change-fixture',key,scope:'course_1',kind:'assignments',title:'Synthetic assignment',at:'2026-10-23T00:00:00Z',labels:['作业要求修改'],read:false}],changes_status:'available'};
 await page.route('**/*',async route=>{
  const request=route.request(),url=new URL(request.url());
  if(url.origin!=='http://127.0.0.1:18600')throw Error('Unexpected external request');
  if(url.pathname==='/api/state')return route.fulfill({json:state});
  if(url.pathname==='/api/action'){
   const b=request.postDataJSON();actions.push(b);
   if(b.action==='task'){Object.assign(task,b.patch);task.due_at=task.personal_due?new Date(task.personal_due*1000).toISOString():task.source_due_at;}
   if(b.action==='read_changes')state.recent_changes.forEach(c=>{if(b.ids.includes(c.id))c.read=true});
   if(b.action==='bulk_tasks'){state.undo_batch={id:'undo-fixture',before:{[key]:{...task}},status:b.status};task.status=b.status;}
   if(b.action==='undo_tasks'){Object.assign(task,state.undo_batch.before[key]);state.undo_batch={};}
   if(b.action==='configure_auto_sync'){
    if(b.mode!=='manual'&&(!b.consent||!b.courses.length))return route.fulfill({status:400,json:{error:'automatic_consent_required'}});
    state.auto_sync={mode:b.mode,courses:b.courses,interval:b.interval};
   }
   return route.fulfill({json:{ok:true,status:'idle'}});
  }
  const filename=url.pathname==='/'?'index.html':url.pathname.slice(1);
  if(!/^[a-zA-Z0-9_.-]+$/.test(filename))return route.abort();
  const file=path.join(root,filename);if(!fs.existsSync(file))return route.fulfill({status:404,body:''});
  return route.fulfill({path:file,contentType:filename.endsWith('.js')?'application/javascript':filename.endsWith('.css')?'text/css':filename.endsWith('.html')?'text/html':'image/svg+xml'});
 });
 await page.goto('http://127.0.0.1:18600');await page.waitForSelector('.focus-card');
 check('unconfirmed task does not become a home obligation',await page.locator('.home-columns [data-task]').count()===0);
 await page.getByRole('link',{name:'☑ 任务收件箱'}).click();await page.getByRole('button',{name:/等待确认 1/}).click();await page.locator('.row-main').click();
 await page.getByRole('button',{name:'确认适用 · 纳入计划'}).click();await page.waitForFunction(()=>S.tasks[0].status==='todo');
 await page.getByRole('button',{name:'明天 18:00'}).click();await page.locator('[name=note]').fill('Next action: draft the report.');await page.locator('[name=reminder_offset][value="1"]').check();await page.getByRole('button',{name:'保存个人计划'}).click();await page.waitForFunction(()=>S.tasks[0].note==='Next action: draft the report.');
 check('official date survives personal planning',task.source_due_at==='2026-10-20T16:00:00Z'&&task.personal_due>0);check('reminder and note saved with plan',task.reminder_offset==='1'&&task.note.startsWith('Next action'));
 await page.locator('[name=reminder_offset][value=custom]').check();check('custom reminder requires a time',await page.locator('[name=reminder_custom]').evaluate(n=>n.required));await page.locator('[name=reminder_offset][value="1"]').check();await page.getByRole('button',{name:'开始任务',exact:true}).click();await page.waitForFunction(()=>S.tasks[0].status==='doing');await page.getByRole('button',{name:'标记个人完成',exact:true}).click();await page.waitForFunction(()=>S.tasks[0].status==='done');await page.getByRole('button',{name:'归档任务',exact:true}).click();await page.waitForFunction(()=>S.tasks[0].status==='archived');await page.getByRole('button',{name:'恢复到接下来要做',exact:true}).click();await page.waitForFunction(()=>S.tasks[0].status==='todo');check('start complete archive restore through visible controls',true);
 await page.getByRole('button',{name:'关闭详情'}).click();await page.getByRole('button',{name:/接下来要做 1/}).click();await page.getByRole('button',{name:'批量整理',exact:true}).click();await page.locator('[data-select-task]').check();await page.locator('[data-bulk-status=archived]').click();await page.getByRole('button',{name:'确认已归档'}).click();await page.waitForFunction(()=>S.tasks[0].status==='archived');await page.locator('[data-undo]').click();await page.waitForFunction(()=>S.tasks[0].status==='todo');check('batch archive and undo via visible controls',true);
 await page.getByRole('link',{name:'↻ 最近变化'}).click();await page.locator('[data-change]').click();await page.waitForSelector('#task-edit');check('change jumps to task and saves read state',state.recent_changes[0].read===true);await page.getByRole('button',{name:'关闭详情'}).click();
 await page.getByRole('link',{name:'◈ 今日关注'}).click();check('viewed update clears home focus',await page.locator('.home-columns [data-change]').count()===0);
 const reminderResult=await page.evaluate(()=>{const t=S.tasks[0],now=Date.now()/1000;t.reminder_at=now+10;lastReminderClock=now;advanceReminderClock(now+11);const due=t.reminder_due;t.status='done';advanceReminderClock(now+12);return {due,cancelled:!t.reminder_due}});check('in-app reminder clock advances without a network sync',reminderResult.due&&reminderResult.cancelled);
 await page.getByRole('link',{name:/设置/}).click();await page.getByRole('button',{name:'同步设置'}).click();await page.locator('[name=mode][value=periodic]').check();await page.getByRole('button',{name:'保存检查设置'}).click();await page.waitForSelector('.form-status:not(:empty)');check('automatic sync rejects missing scope or consent',state.auto_sync.mode==='manual');
 await page.locator('[name=auto_course]').check();await page.locator('#auto-settings [name=consent]').check();await page.getByRole('button',{name:'保存检查设置'}).click();await page.waitForFunction(()=>S.auto_sync.mode==='periodic');check('explicit opt in bound to course and interval',state.auto_sync.courses.join()==='1'&&state.auto_sync.interval===120);
 await page.locator('[name=mode][value=manual]').check();await page.getByRole('button',{name:'保存检查设置'}).click();await page.waitForFunction(()=>S.auto_sync.mode==='manual');check('disable does not require network consent',true);
 await page.setViewportSize({width:760,height:550});check('small settings window does not overflow',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 check('no JavaScript errors',errors.length===0);console.log(JSON.stringify({checks,errors,external_requests:0,scope:'SYNTHETIC_BROWSER_ONLY'}));await browser.close();
})().catch(error=>{console.error(error);process.exit(1)});
