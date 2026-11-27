// Personal-plan list uses actual product DOM + existing disposable Store.
const {chromium}=require('playwright'),fs=require('fs'),path=require('path'),assert=require('assert'),cp=require('child_process');
const root=path.resolve(__dirname,'..'),out=path.resolve(process.env.CAMPUSKEEP_QA_ROOT);fs.mkdirSync(out,{recursive:true});
(async()=>{
 const server=cp.spawn('/usr/bin/python3',['-B','tests/astra_fixture.py',path.join(out,'store')],{cwd:root,stdio:['ignore','pipe','pipe']});
 const ready=await new Promise((ok,no)=>{let text='';server.stdout.on('data',chunk=>{text+=chunk;if(text.includes('\n'))ok(JSON.parse(text.split('\n')[0]))});server.on('error',no)});
 const base=`http://127.0.0.1:${ready.port}`,browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'}),page=await browser.newPage(),checks=[],errors=[];
 const check=(name,value)=>{assert(value,name);checks.push(name)};
 page.on('pageerror',error=>errors.push(error.message));
 await page.addInitScript(now=>{const RealDate=Date;window.Date=class extends RealDate{constructor(...args){super(...(args.length?args:[now]))}static now(){return now}}},ready.now*1000);
 await page.route('**/*',route=>{assert.equal(new URL(route.request().url()).origin,base,'external requests forbidden');return route.continue()});
 try{
  await page.goto(base+'/#overview');await page.waitForFunction(()=>campuskeepPageReady);
  const sourceBefore=await page.evaluate(()=>JSON.stringify(S.tasks.map(t=>({key:t.key,canvas_status:t.canvas_status,source_due_at:t.source_due_at,source_due:t.source_due}))));
  await page.locator('[data-astra-plans]').click();await page.locator('#search').waitFor();
  const expected=['course_1/assignments/1016','course_4/assignments/1002','course_3/assignments/1008','course_3/assignments/1005','course_6/assignments/1018'];
  const shown=await page.locator('.row-main').evaluateAll(nodes=>nodes.map(node=>node.dataset.task));
  check('all plans default to personal target order not old official deadlines',JSON.stringify(shown)===JSON.stringify(expected));
  check('sort labels the actual personal target basis',await page.locator('#sort').inputValue()==='personal'&&await page.locator('#sort option:checked').textContent().then(text=>text.includes('个人目标')));
  const key='course_3/assignments/1008';
  await page.locator(`.row-main[data-task="${key}"]`).click();await page.locator('[data-workspace-tab=plan]').click();
  await page.getByLabel('个人目标日期',{exact:true}).fill('');await page.locator('#task-edit [type=submit]').click();
  await page.waitForFunction(()=>!savingTask&&document.querySelector('#task-edit')?.dataset.dirty!=='true');
  await page.locator('.drawer .close').click();
  check('explicit ongoing study plan remains listed after removing its target date',await page.locator(`.row-main[data-task="${key}"]`).count()===1);
  check('undated plan explicitly says no personal target',await page.locator(`.row-main[data-task="${key}"] .personal-column`).textContent().then(text=>text.includes('未设目标')));
  check('undated ongoing plan follows dated plans',await page.locator('.row-main').last().getAttribute('data-task')===key);
  await page.locator('#sort').selectOption('date');await page.locator('.astra-filter-options summary').click();await page.locator('#astra-personal-filter').selectOption('all');await page.locator('#astra-personal-filter').selectOption('planned');
  check('choosing the personal-plan filter defaults to its stated target basis',await page.locator('#sort').inputValue()==='personal');
  check('plan selection preserves all official source facts',await page.evaluate(before=>JSON.stringify(S.tasks.map(t=>({key:t.key,canvas_status:t.canvas_status,source_due_at:t.source_due_at,source_due:t.source_due})))===before,sourceBefore));
  check('implicit source-only work is not manufactured into a personal plan',await page.evaluate(()=>!astraHasPlan(S.tasks.find(t=>t.id==='K'))&&!astraHasPlan(S.tasks.find(t=>t.id==='C'))));
  check('done or archived never reenter the personal plan',await page.evaluate(()=>!astraHasPlan(S.tasks.find(t=>t.id==='F'))&&!astraHasPlan({...S.tasks[0],status:'archived',task_view:{...S.tasks[0].task_view,personal_remaining:false}})));
  check('no source errors',errors.length===0);
  fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status:'PASS',checks,errors,scope:'synthetic product DOM + actual disposable Store, no native claim'},null,2));console.log(`${checks.length} checks PASS`);
 }catch(error){fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status:'FAIL',checks,errors,error:error.stack},null,2));throw error}finally{await browser.close();server.kill()}
})().catch(error=>{console.error(error);process.exit(1)});
