// A real browser, actual deferred product assets, and one failed local asset.
// Synthetic loopback Store only. Not native / LocalService acceptance.
'use strict';
const assert=require('node:assert/strict');
const cp=require('node:child_process');
const crypto=require('node:crypto');
const fs=require('node:fs');
const path=require('node:path');
const {chromium}=require('playwright');
const root=path.resolve(__dirname,'..');
assert(process.env.CAMPUSKEEP_QA_ROOT,'exclusive output directory required');
const out=path.resolve(process.env.CAMPUSKEEP_QA_ROOT),scenario=process.env.CAMPUSKEEP_ASSET_CASE||'retry';
assert(['retry','service'].includes(scenario),'unknown recovery scenario');
fs.mkdirSync(out,{mode:0o700});
const inputNames=['src/web/app.js','src/web/daily-driver.js','src/web/astra.js','src/web/foundation.js','src/web/index.html','tests/astra_fixture.py','tests/check_local_asset_recovery.cjs'];
const hashes=()=>Object.fromEntries(inputNames.map(n=>[n,crypto.createHash('sha256').update(fs.readFileSync(path.join(root,n))).digest('hex')]));
const startHashes=hashes(),events=[],checks=[];
let server,browser,page,base,before,after,error,stderr='',driverRequests=0,stateRequests=0,browserClosed=false;
const check=(name,value)=>{assert(value,name);checks.push(name)};
const observe=()=>page.evaluate(()=>({ready:window.campuskeepPageReady,hasState:typeof S!=='undefined'&&Boolean(S),banner:document.querySelector('#banner')?.innerText,messages:window.startupReadyMessages,content:document.querySelector('#content')?.innerText?.slice(0,300)}));
(async()=>{
 try{
  const store=path.join(out,'store'),config=path.join(out,'synthetic-config.json');
  fs.writeFileSync(config,JSON.stringify({canvas_url:'https://canvas.invalid',timezone:'Asia/Hong_Kong',data_root:store}),{mode:0o600});
  server=cp.spawn('/usr/bin/python3',['-B','tests/astra_fixture.py',store],{cwd:root,env:{...process.env,CAMPUSKEEP_CONFIG:config,PYTHONDONTWRITEBYTECODE:'1'},stdio:['ignore','pipe','pipe']});
  server.stderr.on('data',b=>stderr+=b);
  const ready=await new Promise((resolve,reject)=>{
   let text='';const timer=setTimeout(()=>reject(Error('fixture startup timeout')),10000);
   server.once('error',e=>{clearTimeout(timer);reject(e)});
   server.stdout.on('data',b=>{text+=b;if(text.includes('\n')){clearTimeout(timer);resolve(JSON.parse(text.split('\n')[0]))}});
  });
  base=`http://127.0.0.1:${ready.port}`;
  browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
  page=await browser.newPage();
  await page.addInitScript(()=>{window.startupReadyMessages=[];window.webkit={messageHandlers:{campuskeepPage:{postMessage(value){startupReadyMessages.push(value)}}}}});
  page.on('request',r=>events.push({request:new URL(r.url()).pathname,method:r.method()}));
  page.on('response',r=>events.push({response:new URL(r.url()).pathname,status:r.status()}));
  page.on('requestfailed',r=>events.push({failed:new URL(r.url()).pathname,error:r.failure()?.errorText}));
  await page.route('**/*',async r=>{
   const u=new URL(r.request().url());
   if(u.origin!==base){events.push({outboundBlocked:true,origin:u.origin});return r.abort('blockedbyclient')}
   if(u.pathname==='/daily-driver.js'&&++driverRequests===1&&scenario==='retry')return r.abort('failed');
   if(u.pathname==='/api/state'&&++stateRequests===1&&scenario==='service')return r.fulfill({status:503,contentType:'application/json',body:JSON.stringify({error:'synthetic_service_unavailable'})});
   return r.continue();
  });
  await page.goto(base+'/#overview');
  await page.waitForSelector('#banner #refresh',{state:'visible'});
  before=await observe();
  if(scenario==='retry'){
   check('API state succeeds but is not installed into an incomplete UI',before.hasState===false&&before.ready===false&&events.some(e=>e.response==='/api/state'&&e.status===200));
   check('failure is the intended first local driver request',driverRequests===1&&events.some(e=>e.failed==='/daily-driver.js'));
   check('initial presentation failure is reported to the native bridge',before.messages.includes('failed'));
   check('local UI load failure is not mislabeled service outage',before.banner.includes('本机界面未能完整载入'));
  }else{
   check('actual service failure has no accepted state or ready UI',before.hasState===false&&before.ready===false&&events.some(e=>e.response==='/api/state'&&e.status===503));
   check('real service outage retains reconnect meaning',before.banner.includes('本机服务暂时未连接')&&!before.banner.includes('重新加载界面'));
  }
  await page.screenshot({path:path.join(out,'before-retry.png')});
  await page.click('#banner #refresh');
  await page.waitForFunction(()=>window.campuskeepPageReady===true,null,{timeout:3000,polling:50});
  after=await observe();
  check(scenario==='retry'?'normal retry fetches the previously missing script':'service reconnect does not unnecessarily reload assets',driverRequests===(scenario==='retry'?2:1));
  check('retry reaches complete page-ready and removes recovery banner',after.ready===true&&!after.banner);
  check('recovered selected Astra layout is actually rendered',await page.evaluate(()=>document.body.classList.contains('astra')&&document.querySelector('#content').innerText.trim().length>0));
  check('retry is read-only loopback, no Canvas/saves/POST',!events.some(e=>e.outboundBlocked||e.method&&e.method!=='GET'));
  await page.screenshot({path:path.join(out,'after-retry.png')});
 }catch(e){error=e;if(page)try{after=await observe()}catch{}}
 finally{
  const cleanupErrors=[];
  const recordFailure=(stage,e)=>{cleanupErrors.push({stage,message:String(e?.message||e)});if(!error)error=e};
  try{if(browser){await browser.close();browserClosed=true}}catch(e){recordFailure('browser_close',e)}
  try{
   if(server&&server.exitCode===null&&server.signalCode===null){server.kill('SIGTERM');await new Promise(resolve=>{const timer=setTimeout(resolve,2000);server.once('exit',()=>{clearTimeout(timer);resolve()})})}
   if(server&&server.exitCode===null&&server.signalCode===null)throw Error('fixture did not exit during cleanup');
  }catch(e){recordFailure('fixture_termination',e)}
  let endHashes=null;
  try{endHashes=hashes();if(JSON.stringify(startHashes)!==JSON.stringify(endHashes))throw Error('source changed during run')}
  catch(e){recordFailure('final_hashes',e)}
  const result={status:error?'FAIL':'PASS',scenario,checks,before,after,driverRequests,stateRequests,events,startHashes,endHashes,error:error?.stack,scope:'Actual product assets/normal browser click, controlled local resource/service failure;synthetic Store/bridge telemetry;not native/full signed service;no Date/CSS/focus override',cleanup:{browserClosed,browserNotStarted:!browser,serverExit:server?.exitCode,serverSignal:server?.signalCode,errors:cleanupErrors}};
  const failReceipt=(stage,e)=>{recordFailure(stage,e);result.status='FAIL';result.error=error?.stack};
  try{fs.writeFileSync(path.join(out,'fixture.stderr'),stderr)}catch(e){failReceipt('write_stderr',e)}
  try{fs.writeFileSync(path.join(out,'result.json'),JSON.stringify(result,null,2))}catch(e){failReceipt('write_result',e)}
  if(error)process.exitCode=1;
  console.log(JSON.stringify({status:result.status,scenario,checks:checks.length,driverRequests,stateRequests,before,after,error:error?.message,cleanupErrors,output:out}));
 }
})();
