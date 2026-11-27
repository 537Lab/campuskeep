const test=require('node:test'),assert=require('node:assert/strict'),{chromium}=require('playwright'),cp=require('node:child_process'),fs=require('node:fs'),path=require('node:path');
const root=path.resolve(__dirname,'..'),out=path.resolve(process.env.CAMPUSKEEP_QA_ROOT);fs.mkdirSync(out,{recursive:true});
test('explicit Today inventory entry never inherits personal or verification scope',async()=>{
 const server=cp.spawn('/usr/bin/python3',['-B','tests/astra_fixture.py',path.join(out,'store')],{cwd:root,stdio:['ignore','pipe','pipe']});
 const ready=await new Promise((resolve,reject)=>{let text='';server.once('error',reject);server.stdout.on('data',chunk=>{text+=chunk;if(text.includes('\n'))resolve(JSON.parse(text.split('\n')[0]))})});
 const base=`http://127.0.0.1:${ready.port}`,browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'}),page=await browser.newPage(),checks=[],actions=[],errors=[];
 const check=(name,value)=>{assert(value,name);checks.push(name)};
 page.on('pageerror',error=>errors.push(error.message));await page.addInitScript(now=>{const R=Date;window.Date=class extends R{constructor(...args){super(...(args.length?args:[now]))}static now(){return now}}},ready.now*1000);
 await page.route('**/*',route=>{assert.equal(new URL(route.request().url()).origin,base);if(route.request().method()==='POST')actions.push(route.request().postDataJSON().action);return route.continue()});
 const home=async()=>{await page.locator('nav [data-page=overview]').click();await page.locator('[data-astra-plans]').waitFor()};
 const allEntry=()=>page.locator('.today-section').filter({has:page.getByRole('heading',{name:'截止提醒',exact:true})}).getByRole('link',{name:'全部任务',exact:false});
 try{
  await page.goto(base+'/#overview');await page.waitForFunction(()=>campuskeepPageReady);const before=await page.evaluate(()=>JSON.stringify(S.tasks)),count=await page.evaluate(()=>S.tasks.length);
  await page.locator('[data-astra-plans]').click();await page.locator('#search').waitFor();
  check('personal-plan entry retains its intentional restricted scope',await page.evaluate(()=>astraPersonal==='planned'&&sort==='personal')&&await page.locator('.row-main').count()<count);
  await home();const obligations=await page.locator('.today-section').filter({has:page.getByRole('heading',{name:'截止提醒',exact:true})}).locator('.row-main').evaluateAll(nodes=>nodes.map(n=>n.dataset.task));
  await allEntry().click();await page.locator('#search').waitFor();
  check('all tasks from official deadlines clears the previous personal-plan scope',await page.locator('.row-main').count()===count&&await page.evaluate(()=>astraView==='all'&&astraPersonal==='all'&&astraSource==='all'));
  check('every obligation just seen on Today remains visible in complete inventory',(await page.locator('.row-main').evaluateAll(nodes=>nodes.map(n=>n.dataset.task))).length===count&&await page.evaluate(keys=>keys.every(key=>[...document.querySelectorAll('.row-main')].some(n=>n.dataset.task===key)),obligations));
  await home();await page.locator('[data-astra-review]').click();await page.locator('#search').waitFor();check('verification entry keeps its intentional scope',await page.evaluate(()=>astraView==='verify'));
  await home();await allEntry().click();await page.locator('#search').waitFor();check('all tasks clears verification view as well',await page.evaluate(()=>astraView==='all')&&await page.locator('.row-main').count()===count);
  check('navigation never changes source/personal data or emits task writes',await page.evaluate(before=>JSON.stringify(S.tasks)===before,before)&&!actions.some(a=>['task','bulk_tasks','undo_tasks','task_home_priority'].includes(a)));
  check('no script errors',errors.length===0);
  fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status:'PASS',checks,obligations,actions,errors,scope:'actual product DOM+disposable Store, no Canvas/native claim'},null,2));console.log(`${checks.length} checks PASS`);
 }catch(error){fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status:'FAIL',checks,actions,errors,error:error.stack},null,2));throw error}finally{await browser.close();server.kill()}
});
