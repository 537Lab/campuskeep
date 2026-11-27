// Real product DOM with synthetic saved home preference; no native/Canvas claim.
const {chromium}=require('playwright'),assert=require('assert'),cp=require('child_process'),fs=require('fs'),path=require('path');
const root=path.resolve(__dirname,'..'),out=path.resolve(process.env.CAMPUSKEEP_QA_ROOT);
fs.mkdirSync(out,{recursive:true});
(async()=>{
 const server=cp.spawn('/usr/bin/python3',['-B','tests/astra_fixture.py',path.join(out,'store')],{cwd:root,stdio:['ignore','pipe','pipe']});
 const ready=await new Promise((resolve,reject)=>{let text='';server.stdout.on('data',chunk=>{text+=chunk;if(text.includes('\n'))resolve(JSON.parse(text.split('\n')[0]))});server.on('error',reject)});
 const base=`http://127.0.0.1:${ready.port}`,browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'}),page=await browser.newPage(),checks=[],errors=[];
 const check=(name,value)=>{assert(value,name);checks.push(name)};
 const key='course_4/assignments/1002';let hidden=false;
 page.on('pageerror',error=>errors.push(error.message));
 await page.addInitScript(now=>{const RealDate=Date;window.Date=class extends RealDate{constructor(...args){super(...(args.length?args:[now]))}static now(){return now}}},ready.now*1000);
 await page.route('**/*',async route=>{
  const request=route.request(),url=new URL(request.url());assert.equal(url.origin,base,'external requests prohibited');
  if(url.pathname==='/api/state'&&hidden){const response=await route.fetch(),state=await response.json();state.tasks.forEach(task=>task.home_preference='hidden');return route.fulfill({response,json:state})}
  return route.continue();
 });
 try{
  await page.goto(base+'/#tasks');await page.waitForFunction(()=>campuskeepPageReady);
  await page.locator('#course-filter').selectOption('course_2');await page.locator('#search').fill('研究报告');
  await page.locator('nav [data-page=overview]').click();await page.waitForFunction(()=>route().page==='overview');await page.locator('[data-astra-plans]').waitFor({state:'visible'});
  await page.locator('[data-astra-plans]').click();await page.waitForFunction(()=>route().page==='tasks');await page.locator('#search').waitFor({state:'visible'});
  check('Today plan shortcut clears unrelated query and course',await page.locator('#search').inputValue()===''&&await page.locator('#course-filter').inputValue()==='');
  check('all planned work remains reachable',await page.locator(`.row-main[data-task="${key}"]`).count()===1);
  await page.locator('nav [data-page=overview]').click();await page.waitForFunction(()=>route().page==='overview');await page.locator('[data-astra-plans]').waitFor({state:'visible'});
  check('default plan appears on Today',await page.locator(`.personal-agenda [data-task="${key}"]`).count()===1);
  hidden=true;await page.evaluate(()=>refresh());
  check('saved hide-from-home preference removes plan from Today',await page.locator(`.personal-agenda [data-task="${key}"]`).count()===0);
  check('hidden source facts are not falsely described as absent',!(await page.locator('main').innerText()).includes('暂无已核实的近期提交截止'));
  check('hidden personal plans are not falsely described as absent',!(await page.locator('main').innerText()).includes('今天没有到期的个人目标'));
  check('Today discloses hidden items with a reachable full-task entry',await page.locator('[data-astra-hidden]').count()===1&&await page.locator('.hidden-home-items').innerText().then(text=>text.includes('20')&&text.includes('隐藏')));
  const expectedVerify=await page.evaluate(()=>tasks().filter(t=>t.task_view?.needs_verification&&!t.task_view?.history).length);
  check('verification summary count matches its complete destination even when hidden',Number(await page.locator('.verification-section h2 span').innerText())===expectedVerify);
  await page.locator('[data-astra-review]').click();await page.locator('#search').waitFor();
  check('verification entry and homepage count have one scope',await page.locator('.row-main').count()===expectedVerify);
  await page.locator('nav [data-page=overview]').click();await page.locator('[data-astra-plans]').waitFor();
  await page.locator('[data-astra-hidden]').click();await page.locator('#search').waitFor();
  check('hidden disclosure opens the complete task inventory',await page.locator('.row-main').count()===20);
  await page.locator('nav [data-page=overview]').click();await page.locator('[data-astra-plans]').waitFor();
  await page.locator('[data-astra-plans]').click();await page.waitForFunction(()=>route().page==='tasks');await page.locator('#search').waitFor({state:'visible'});
  check('hiding from home never removes plan from Tasks',await page.locator(`.row-main[data-task="${key}"]`).count()===1);
  check('no UI errors',errors.length===0);
  fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status:'PASS',checks,errors,scope:'synthetic product DOM; saved preference supplied at documented API boundary'},null,2));console.log(`${checks.length} checks PASS`);
 }catch(error){fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status:'FAIL',checks,errors,error:error.stack},null,2));throw error}finally{await browser.close();server.kill()}
})().catch(error=>{console.error(error);process.exit(1)});
