// Real deferred assets + synthetic loopback Catalog state. Only resource timing/failure is injected.
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {spawn}=require('node:child_process'),{createHash}=require('node:crypto'),{once}=require('node:events');
const {chromium}=require('playwright');
const root=path.resolve(__dirname,'..'),scenario=process.argv[2];
assert(['driver-delay','astra-delay','driver-failed'].includes(scenario));
assert(process.env.CAMPUSKEEP_QA_ROOT,'exclusive output directory required');
const out=path.resolve(process.env.CAMPUSKEEP_QA_ROOT),asset=scenario==='astra-delay'?'/astra.js':'/daily-driver.js';
const key='course_4/assignments/1002',checks=[],events=[],pageErrors=[],observed={};
fs.mkdirSync(out,{mode:0o700});
const inputs=[...['index.html','ai.js','app.js','daily-driver.js','foundation.js','astra.js','app.css','astra.css','favicon.svg'].map(n=>'src/web/'+n),
 'tests/interrupted_download_fixture.py','tests/astra_fixture.py','tests/source_expiry_fixture.py','tests/check_deferred_startup.cjs'];
const hashes=()=>Object.fromEntries(inputs.map(n=>[n,createHash('sha256').update(fs.readFileSync(path.join(root,n))).digest('hex')]));
const start=hashes(),check=(label,value)=>{assert(value,label);checks.push(label)};
const sdkTimeout=5000;
let browser,context,page,fixture,release,fixtureStderr='',error,hashEnd,browserClosed=false;
const cleanupErrors=[];
function cleanupError(stage,e){cleanupErrors.push({stage,error:String(e)});error??=e}
(async()=>{try{
 fixture=spawn('/usr/bin/python3',['-B','tests/interrupted_download_fixture.py',path.join(out,'store')],{cwd:root,stdio:['ignore','pipe','pipe']});
 fixture.stderr.on('data',data=>fixtureStderr+=data);
 const {port}=await new Promise((resolve,reject)=>{
  let line='';const timer=setTimeout(()=>reject(Error('fixture did not emit ready')),sdkTimeout);
  fixture.once('error',e=>{clearTimeout(timer);reject(e)});
  fixture.once('exit',(c,s)=>{clearTimeout(timer);reject(Error(`fixture exited ${c}/${s}`))});
  fixture.stdout.on('data',data=>{line+=data;const i=line.indexOf('\n');if(i!==-1){clearTimeout(timer);try{resolve(JSON.parse(line.slice(0,i)))}catch(e){reject(e)}}});
 });
 const base=`http://127.0.0.1:${port}`;
 browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',timeout:sdkTimeout});
 context=await browser.newContext({serviceWorkers:'block',reducedMotion:'reduce',viewport:{width:1180,height:820}});
 page=await context.newPage();page.setDefaultTimeout(sdkTimeout);
 await page.addInitScript(()=>{
  window.startupTrace={dom:false,fetches:[],messages:[]};
  document.addEventListener('DOMContentLoaded',()=>startupTrace.dom=true,{once:true});
  const fetchLocal=window.fetch;
  window.fetch=function(input,...args){startupTrace.fetches.push({path:String(input),afterDOM:startupTrace.dom});return fetchLocal.call(this,input,...args)};
  window.webkit={messageHandlers:{campuskeepPage:{postMessage(message){startupTrace.messages.push({message,afterDOM:startupTrace.dom,ready:window.campuskeepPageReady,astra:document.body.classList.contains('astra'),taskTable:!!document.querySelector('#content .task-table'),key:document.querySelector('#drawer-layer')?.dataset.key||null,editor:!!document.querySelector('#task-edit')})}}}};
 });
 page.on('pageerror',e=>pageErrors.push({message:e.message,stack:e.stack}));
 page.on('request',req=>events.push({event:'request',path:new URL(req.url()).pathname,method:req.method()}));
 page.on('response',res=>events.push({event:'response',path:new URL(res.url()).pathname,status:res.status()}));
 page.on('requestfailed',req=>events.push({event:'failed',path:new URL(req.url()).pathname,error:req.failure()?.errorText}));
 let assetRequests=0,signalArrival;const arrived=new Promise(resolve=>signalArrival=resolve),latch=new Promise(resolve=>release=resolve);
 await page.route('**/*',async route=>{
  const req=route.request(),url=new URL(req.url());
  if(url.origin!==base||req.method()!=='GET'){events.push({event:'blocked',path:url.pathname});return route.abort('blockedbyclient')}
  if(url.pathname!==asset||++assetRequests!==1)return route.continue();
  signalArrival();
  if(scenario==='driver-failed')return route.abort('failed');
  await latch;return route.continue();
 });
 // The backend is independently healthy even when the browser's script is absent.
 const backend=await page.request.get(base+'/api/state',{timeout:sdkTimeout});
 const initial=await backend.json();
 check('actual loopback backend can supply the requested task and idle synthetic state',backend.ok()&&initial.tasks.some(t=>t.key===key)&&initial.file_download.status==='interrupted'&&initial._qa_download.worker_starts===0);
 await page.goto(`${base}/#tasks?key=${encodeURIComponent(key)}`,{waitUntil:'commit'});
 if(scenario==='driver-failed'){
  await page.locator('#banner #refresh').waitFor({state:'visible'});
  observed.unavailable=await page.evaluate(()=>({dom:startupTrace.dom,messages:startupTrace.messages,banner:document.querySelector('#banner').innerText,ready:campuskeepPageReady}));
  check('failed local asset keeps the page unpresented and offers reload, not service reconnect',assetRequests===1&&events.some(e=>e.event==='failed'&&e.path===asset)&&observed.unavailable.dom&&!observed.unavailable.ready&&observed.unavailable.messages.map(m=>m.message).join(',')==='failed'&&observed.unavailable.banner.includes('重新加载界面'));
  await page.locator('#banner #refresh').click();
 }else{
  // Read the actual phase boundary; no wall-clock delay, animation or fake DOMContentLoaded.
  await page.waitForFunction(()=>typeof window.refresh==='function',undefined,{polling:25});
  check('selected dependency request was intercepted',assetRequests===1);await arrived;
  observed.held=await page.evaluate(()=>({dom:startupTrace.dom,ready:campuskeepPageReady,driver:typeof visibleTasks,astra:typeof astraEnabled,fetches:startupTrace.fetches}));
  check('blocked defer asset has not executed and automatic startup has not read state',!observed.held.dom&&!observed.held.ready&&observed.held.astra==='undefined'&&observed.held.driver===(scenario==='driver-delay'?'undefined':'function')&&!observed.held.fetches.length);
  // Exercise the same exposed refresh entry a host can call, not a claim that WK called it during the historical failure.
  const earlyFetches=await page.evaluate(()=>{window.earlyRefreshSettled=false;refresh().finally(()=>window.earlyRefreshSettled=true);return startupTrace.fetches.slice()});
  if(earlyFetches.length)await page.waitForFunction(()=>window.earlyRefreshSettled,undefined,{polling:25});
  observed.early=await page.evaluate(()=>({dom:startupTrace.dom,fetches:startupTrace.fetches,messages:startupTrace.messages,banner:document.querySelector('#banner').innerText}));
  release();
 }
 await page.waitForFunction(()=>window.campuskeepPageReady===true,undefined,{polling:25});
 observed.ready=await page.evaluate(()=>({messages:startupTrace.messages,fetches:startupTrace.fetches,banner:document.querySelector('#banner').innerText,key:document.querySelector('#drawer-layer').dataset.key}));
 const [first,...extra]=observed.ready.messages;
 check('first and only ready bridge message already contains the requested task editor in Astra',first?.message==='ready'&&first.afterDOM&&first.ready&&first.astra&&first.taskTable&&first.key===key&&first.editor&&extra.length===0&&observed.ready.key===key&&!observed.ready.banner);
 check('cold refresh waits for the true DOMContentLoaded and reads state once in the presented document',observed.ready.fetches.length===1&&observed.ready.fetches[0].path==='/api/state'&&observed.ready.fetches[0].afterDOM&&(!observed.early||!observed.early.fetches.length&&!observed.early.messages.length&&!observed.early.banner));
 check('asset failure never cascades to an uncaught script error; normal retry reloads the exact same deep link',pageErrors.length===0&&assetRequests===(scenario==='driver-failed'?2:1));
 check('no POST or out-of-origin requests',!events.some(e=>e.event==='blocked'||e.method&&e.method!=='GET'));
}catch(e){error=e}finally{
 release?.();
 try{if(browser){await browser.close();browserClosed=true}}catch(e){cleanupError('browser',e)}
 try{if(fixture&&fixture.pid&&fixture.exitCode===null&&fixture.signalCode===null){
  const stopped=once(fixture,'exit');fixture.kill('SIGTERM');let timer;
  try{await Promise.race([stopped,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('owned fixture did not exit')),2000)})])}finally{clearTimeout(timer)}
 }}catch(e){cleanupError('fixture',e)}
 try{hashEnd=hashes();assert.deepEqual(hashEnd,start,'inputs changed during run')}catch(e){cleanupError('input_hashes',e)}
 const result={status:error?'FAIL':'PASS',scenario,checks,observed,pageErrors,events,fixtureStderr,source_hashes_start:start,source_hashes_end:hashEnd,error:error?.stack,cleanup:{browserClosed,fixturePID:fixture?.pid,fixtureExit:fixture?.exitCode,fixtureSignal:fixture?.signalCode,errors:cleanupErrors}};
 try{fs.writeFileSync(path.join(out,'result.json'),JSON.stringify(result,null,2),{flag:'wx',mode:0o600})}catch(e){cleanupError('result_write',e)}
 console.log(JSON.stringify({status:error?'FAIL':'PASS',scenario,checks:checks.length,error:error?.message,pageErrors:pageErrors.map(e=>e.message)}));
 if(error)process.exitCode=1;
}})();
