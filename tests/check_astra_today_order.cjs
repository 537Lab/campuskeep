// Actual product Today DOM; source facts unchanged, deterministic fixture clock.
const {chromium}=require('playwright'),fs=require('fs'),path=require('path'),cp=require('child_process'),assert=require('assert');
const root=path.resolve(__dirname,'..'),out=path.resolve(process.env.CAMPUSKEEP_QA_ROOT);fs.mkdirSync(out,{recursive:true});
(async()=>{
 const server=cp.spawn('/usr/bin/python3',['-B','tests/astra_fixture.py',path.join(out,'store')],{cwd:root,stdio:['ignore','pipe','pipe']});
 const ready=await new Promise((resolve,reject)=>{let text='';server.stdout.on('data',chunk=>{text+=chunk;if(text.includes('\n'))resolve(JSON.parse(text.split('\n')[0]))});server.on('error',reject)});
 const base=`http://127.0.0.1:${ready.port}`,browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'}),page=await browser.newPage(),checks=[],errors=[];
 const check=(name,value)=>{assert(value,name);checks.push(name)};const actions=[];
 page.on('pageerror',error=>errors.push(error.message));
 await page.addInitScript(now=>{const R=Date;window.Date=class extends R{constructor(...args){super(...(args.length?args:[now]))}static now(){return now}}},ready.now*1000);
 await page.route('**/*',route=>{assert.equal(new URL(route.request().url()).origin,base,'No external transport');if(route.request().method()==='POST')actions.push(route.request().postDataJSON()?.action);return route.continue()});
 try{
  await page.goto(base+'/#overview');await page.waitForFunction(()=>campuskeepPageReady);
  const observed=await page.evaluate(()=>{
   const section=[...document.querySelectorAll('.today-section')].find(n=>n.querySelector('h2')?.textContent==='截止提醒');
   const keys=[...section.querySelectorAll('.row-main')].map(n=>n.dataset.task),lookup=new Map(S.tasks.map(t=>[t.key,t]));
   return {keys,dates:keys.map(key=>Date.parse(lookup.get(key).source_due_at))};
  });
  check('fixture exercises at least two distinct official deadlines',observed.keys.length>=2&&new Set(observed.dates).size>=2);
  check('Today orders unexpired deadlines before past dates, chronologically within each group',observed.dates.every((date,i)=>{if(!i)return true;const previous=observed.dates[i-1],now=ready.now*1000;return (date<now?1:0)>(previous<now?1:0)||(date<now)===(previous<now)&&date>=previous}));
  check('date grouping retains exactly the original official obligation membership',await page.evaluate(keys=>{const expected=tasks().filter(t=>t.home_preference!=='hidden'&&t.task_view?.source_obligation&&t.deadline_actionable&&sourceClaimCurrent(t)&&ts(t.source_due_at)!==null&&ts(t.source_due_at)<=Date.now()+7*86400000).map(t=>t.key);return JSON.stringify([...keys].sort())===JSON.stringify(expected.sort())},observed.keys));
  await page.evaluate(()=>{window.orderSourceBefore=JSON.stringify(S.tasks);S.tasks.reverse();render()});
  const reversed=await page.evaluate(()=>{const section=[...document.querySelectorAll('.today-section')].find(n=>n.querySelector('h2')?.textContent==='截止提醒');return [...section.querySelectorAll('.row-main')].map(n=>n.dataset.task)});
  check('official order is stable after input order changes',JSON.stringify(reversed)===JSON.stringify(observed.keys));
  check('sorting does not mutate task/source objects or emit a task write',await page.evaluate(()=>JSON.stringify(S.tasks.slice().reverse())===orderSourceBefore)&&!actions.some(a=>['task','bulk_tasks','undo_tasks','task_home_priority'].includes(a)));
  check('no JavaScript errors',errors.length===0);
  fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status:'PASS',checks,observed,errors,scope:'Product Chromium DOM + actual disposable Store; no native/Canvas claim'},null,2));console.log(`${checks.length} checks PASS`);
 }catch(error){fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({status:'FAIL',checks,errors,error:error.stack},null,2));throw error}finally{await browser.close();server.kill()}
})().catch(error=>{console.error(error);process.exit(1)});
