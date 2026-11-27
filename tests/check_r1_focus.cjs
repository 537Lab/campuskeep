// R1 only: real keyboard traversal of product UI + disposable synthetic Store.
const {chromium}=require('playwright'),fs=require('fs'),path=require('path'),cp=require('child_process'),assert=require('assert');
const root=path.resolve(__dirname,'..'),out=path.resolve(process.env.CAMPUSKEEP_QA_ROOT);
fs.mkdirSync(out,{recursive:true});
const server=cp.spawn('/usr/bin/python3',['-B','tests/astra_fixture.py',path.join(out,'store')],{cwd:root,stdio:['ignore','pipe','pipe']});
(async()=>{
 let browser;const checks=[],traces=[],errors=[],blocked=[];
 const check=(name,pass,detail)=>{checks.push({name,pass:!!pass,...(detail?{detail}:{})})};
 try{
  const ready=await new Promise((ok,no)=>{let s='';server.stdout.on('data',x=>{s+=x;if(s.includes('\n'))ok(JSON.parse(s.split('\n')[0]))});server.on('error',no);server.on('exit',c=>no(Error('fixture exited '+c)))});
  const base=`http://127.0.0.1:${ready.port}`;
  browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
  const page=await browser.newPage({viewport:{width:420,height:844}});
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',async r=>{
   if(new URL(r.request().url()).origin!==base){blocked.push(r.request().url());return r.abort()}
   if(r.request().url().endsWith('/api/state')){const response=await r.fetch(),body=await response.json();body.auto_sync={mode:'manual'};return r.fulfill({response,json:body})}
   return r.continue();
  });
  await page.addInitScript(now=>{const R=Date;window.Date=class extends R{constructor(...a){super(...(a.length?a:[now]))}static now(){return now}}},ready.now*1000);
  await page.goto(base+'/#tasks');await page.waitForFunction(()=>campuskeepPageReady);
  await page.locator('[data-astra-view=all]').click();const key='course_4/assignments/1002';
  await page.locator(`[data-task="${key}"]`).click();
  const focus=()=>page.evaluate(()=>{const n=document.activeElement;return {tag:n.tagName,id:n.id,label:n.getAttribute('aria-label')||n.textContent?.trim().slice(0,80),inside:!!n.closest('.drawer'),hidden:!!n.closest('[hidden],[inert]'),tabIndex:n.tabIndex}});
  const tab=k=>page.locator(`[data-workspace-tab=${k}]`);
  async function cycle(name){
   await page.locator('.drawer .close').focus();const steps=[];let returned=false;
   for(let i=0;i<80;i++){
    await page.keyboard.press('Tab');const n=await focus();steps.push(n);
    if(!n.inside||n.hidden||n.tabIndex<0)break;
    if(await page.locator('.drawer .close').evaluate(n=>n===document.activeElement)){returned=true;break}
   }
   check(name+' forward cycle',returned,{steps:steps.length});
   const last=steps.length>1?steps.at(-2):null;
   await page.locator('.drawer .close').focus();await page.keyboard.press('Shift+Tab');const reverse=await focus();
   check(name+' reverse boundary',returned&&JSON.stringify(reverse)===JSON.stringify(last));
   if(returned){await page.keyboard.press('Tab');check(name+' last Tab wraps to start',await page.locator('.drawer .close').evaluate(n=>n===document.activeElement))}
   traces.push({name,steps,reverse});
  }
  for(const open of [false,true]){
   await tab('read').click();await page.locator('.ai-disclosure').evaluate((n,v)=>n.open=v,open);
   for(const panel of ['read','plan','record']){await tab(panel).click();await cycle(`${panel} AI ${open?'expanded':'collapsed'}`)}
  }
  await tab('read').focus();
  for(const [key,want] of [['ArrowLeft','record'],['ArrowRight','read'],['End','record'],['Home','read'],['ArrowRight','plan'],['ArrowLeft','read']]){
   await page.keyboard.press(key);check('tab '+key+' -> '+want,await tab(want).evaluate(n=>n===document.activeElement&&n.getAttribute('aria-selected')==='true'&&n.tabIndex===0));
  }
  await tab('plan').click();await page.getByLabel('我的备注',{exact:true}).fill('R1 unsaved draft');
  await tab('read').click();await page.keyboard.press('Escape');await page.locator('#keep-editing').click();
  check('cancel departure restores visible drawer focus',await page.evaluate(()=>!!document.activeElement.closest('.drawer')&&!document.activeElement.closest('[hidden]')));
  await tab('plan').click();check('cancel departure retains draft',await page.getByLabel('我的备注',{exact:true}).inputValue()==='R1 unsaved draft');
  await page.keyboard.press('Escape');await page.locator('#discard-edits').click();
  check('Escape + discard returns exact original task row',await page.evaluate(k=>!drawer&&document.activeElement.dataset.task===k,key));
  await page.locator('#astra-switch').click();await page.locator('[data-task-filter=doing]').click();await page.locator(`[data-task="${key}"]`).click();
  for(const open of [false,true]){await page.locator('.ai-disclosure').evaluate((n,v)=>n.open=v,open);await cycle(`Legacy AI ${open?'expanded':'collapsed'}`)}
  await page.locator('.ai-disclosure').evaluate(n=>n.open=false);await page.locator('.ai-disclosure > summary').focus();await page.keyboard.press('Tab');
  check('Legacy collapsed AI continues to history disclosure',await page.locator('.task-secondary > summary').evaluate(n=>n===document.activeElement));
  await page.keyboard.press('Escape');check('Legacy Escape returns original row',await page.evaluate(k=>!drawer&&document.activeElement.dataset.task===k,key));
  await page.locator('#astra-switch').click();await page.locator(`[data-task="${key}"]`).click();await tab('read').click();
  // Exercise generic exclusions with real Tab, not a copy of the filter.
  await page.locator('.drawer').evaluate(n=>n.insertAdjacentHTML('beforeend',`<section id="r1-stops">
   <button id="r1-first">first</button><a id="r1-nohref">no href</a><button tabindex="-1">programmatic only</button>
   <div hidden><button>hidden ancestor</button></div><div inert><button>inert ancestor</button></div>
   <button disabled>disabled</button><fieldset disabled><button>disabled by fieldset</button></fieldset>
   <button style="display:none">no layout</button><button style="visibility:hidden">invisible layout</button><input type="hidden">
   <details><summary id="r1-summary">closed summary <button id="r1-summary-button">summary child</button></summary>
    <details open><summary>nested hidden summary</summary><button>nested hidden content</button></details><button>closed content</button>
   </details><details open><summary id="r1-open-summary">open summary</summary><button id="r1-last">last real stop</button></details>
   <button tabindex="-1">excluded tail</button><details><summary tabindex="-1">nonsequential summary</summary><button>collapsed tail</button></details>
  </section>`));
  await page.locator('#r1-first').focus();const ids=[];
  for(let i=0;i<6;i++){ids.push(await page.evaluate(()=>document.activeElement.id));await page.keyboard.press('Tab')}
  check('generic exclusions and first-summary descendants follow native Tab order',JSON.stringify(ids)===JSON.stringify(['r1-first','r1-summary','r1-summary-button','r1-open-summary','r1-last','']));
  check('generic last Tab wraps to drawer start',await page.locator('[data-workspace-tab=read]').evaluate(n=>n===document.activeElement));
  await page.locator('.drawer .close').focus();await page.keyboard.press('Shift+Tab');
  check('generic reverse skips all excluded tail controls',await page.locator('#r1-last').evaluate(n=>n===document.activeElement));
  traces.push({name:'generic real keyboard order',ids});
  check('no uncaught errors or external requests',errors.length===0&&blocked.length===0);
  fs.writeFileSync(path.join(out,'result.json'),JSON.stringify({engine:'Chromium; actual product assets + disposable Store; not native acceptance',status:checks.every(x=>x.pass)?'PASS':'FAIL',checks,traces,errors,blocked},null,2));
  console.log(JSON.stringify({checks:checks.length,failed:checks.filter(x=>!x.pass)},null,2));
  if(checks.some(x=>!x.pass))process.exitCode=1;
 }catch(e){fs.writeFileSync(path.join(out,'failure.json'),JSON.stringify({checks,traces,errors,error:e.stack},null,2));throw e}
 finally{await browser?.close();server.kill()}
})().catch(e=>{console.error(e);process.exitCode=1});
