const test=require('node:test'),assert=require('node:assert/strict'),{chromium}=require('playwright'),cp=require('node:child_process'),fs=require('node:fs'),path=require('node:path');
const root=path.resolve(__dirname,'..'),out=path.resolve(process.env.CAMPUSKEEP_QA_ROOT);fs.mkdirSync(out,{recursive:true});
const program=`import sys\nfrom astra_fixture import AstraFixture,serve\nfrom daily_automation import ReminderLifecycle\noriginal=AstraFixture.state\ndef projected(self):\n state=original(self)\n ReminderLifecycle(self.store,clock=lambda:self.base['now']).reconcile(state['tasks'])\n return state\nAstraFixture.state=projected\nserve(sys.argv[1])`;
test('paused personal progress honestly explains retained-but-inactive reminders',async()=>{
 const server=cp.spawn('/usr/bin/python3',['-B','-c',program,path.join(out,'store')],{cwd:path.join(root,'tests'),stdio:['ignore','pipe','pipe']});
 const ready=await new Promise((resolve,reject)=>{let text='';const timer=setTimeout(()=>reject(new Error('fixture timeout')),10000);server.once('error',reject);server.stdout.on('data',chunk=>{text+=chunk;if(text.includes('\n')){clearTimeout(timer);resolve(JSON.parse(text.split('\n')[0]))}})});
 const base=`http://127.0.0.1:${ready.port}`,browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'}),page=await browser.newPage(),checks=[],actions=[],errors=[];
 const key='course_4/assignments/1002',check=(name,value)=>{assert(value,name);checks.push(name)};
 page.on('pageerror',error=>errors.push(error.message));await page.addInitScript(now=>{const R=Date;window.Date=class extends R{constructor(...args){super(...(args.length?args:[now]))}static now(){return now}}},ready.now*1000);
 await page.route('**/*',route=>{assert.equal(new URL(route.request().url()).origin,base,'external transport forbidden');if(route.request().method()==='POST')actions.push(route.request().postDataJSON());return route.continue()});
 const status=()=>page.locator('#task-edit [name=status]'),notice=()=>page.locator('#task-reminder-pause');
 const save=async()=>{await page.locator('#task-edit [type=submit]').click();await page.waitForFunction(()=>!savingTask&&document.querySelector('#task-edit')?.dataset.dirty!=='true')};
 try{
  await page.goto(base+'/#tasks?key='+encodeURIComponent(key));await page.waitForFunction(()=>campuskeepPageReady);await page.locator('[data-workspace-tab=plan]').click();
  const facts=await page.evaluate(()=>JSON.stringify(S.tasks.map(t=>({key:t.key,canvas_status:t.canvas_status,source_due_at:t.source_due_at,source_due:t.source_due})))),target=await page.locator('#task-edit [name=personal_due]').inputValue();
  await page.locator('#task-edit [name=note]').fill('Waiting for the study group; keep my note');await page.locator('#task-edit [name=reminder_offset][value=custom]').check();
  const future=await page.evaluate(()=>localDateInput(Date.now()/1000+3600));await page.locator('#task-edit [name=reminder_custom]').fill(future);await status().selectOption('waiting');
  check('waiting state explains paused reminder before explicit Save',await notice().isVisible()&&await notice().innerText().then(t=>t.includes('稍后处理')&&t.includes('暂停')));
  await save();const waiting=await page.evaluate(key=>S.tasks.find(t=>t.key===key),key);
  check('real lifecycle keeps waiting reminder off but retains configured time',waiting.status==='waiting'&&waiting.reminder_state==='off'&&waiting.reminder_at===null&&waiting.reminder_offset==='custom'&&waiting.reminder_custom>ready.now);
  check('saved feedback never implies a paused reminder is active',await page.locator('#toast').innerText().then(t=>t.includes('暂停'))&&await notice().isVisible());
  await notice().scrollIntoViewIfNeeded();await page.screenshot({path:path.join(out,'saved-paused-reminder.png')});
  check('paused state retains target and note',await page.locator('#task-edit [name=personal_due]').inputValue()===target&&await page.locator('#task-edit [name=note]').inputValue()==='Waiting for the study group; keep my note');
  await status().selectOption('doing');await save();const doing=await page.evaluate(key=>S.tasks.find(t=>t.key===key),key);
  check('doing resumes the same retained reminder through actual lifecycle',doing.reminder_state==='scheduled'&&doing.reminder_at===waiting.reminder_custom&&await notice().isHidden());
  await status().selectOption('waiting');await save();check('doing to waiting pauses again without losing reminder',await page.evaluate(key=>S.tasks.find(t=>t.key===key).reminder_at===null,key)&&await notice().isVisible());
  await page.locator('#task-edit [name=reminder_offset][value=off]').check();check('explicit reminder off needs no pause warning',await notice().isHidden());
  check('source facts unchanged and no OS/notification/Canvas operation',await page.evaluate(facts=>JSON.stringify(S.tasks.map(t=>({key:t.key,canvas_status:t.canvas_status,source_due_at:t.source_due_at,source_due:t.source_due})))===facts,facts)&&actions.every(a=>a.action==='task'||a.action==='activity_read'));
  check('no JavaScript errors',errors.length===0);
  fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status:'PASS',checks,actions,errors,waiting:{status:waiting.status,reminder_at:waiting.reminder_at,reminder_custom:waiting.reminder_custom},doing:{status:doing.status,reminder_at:doing.reminder_at},scope:'Actual product DOM, real Store and ReminderLifecycle; isolated synthetic data, no OS delivery/provider/Canvas'},null,2));console.log(`${checks.length} checks PASS`);
 }catch(error){fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status:'FAIL',checks,actions,errors,error:error.stack},null,2));throw error}finally{await browser.close();server.kill()}
});
