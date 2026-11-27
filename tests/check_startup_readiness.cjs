// Tight startup boundary: actual product/deferred assets + synthetic local Store.
const test=require('node:test'),assert=require('node:assert/strict'),{chromium}=require('playwright'),cp=require('node:child_process'),fs=require('node:fs'),path=require('node:path');
const root=path.resolve(__dirname,'..'),out=path.resolve(process.env.CAMPUSKEEP_QA_ROOT);fs.mkdirSync(out,{recursive:true});
for(const [name,delayed,expectedAstra,deepTask] of [['ordinary',null,true,false],['slow-daily-driver','/daily-driver.js',true,false],['slow-astra','/astra.js',true,false],['legacy-slow-driver','/daily-driver.js',false,false],['deep-task-slow-driver','/daily-driver.js',true,true]]){
 test(`data-ready waits for complete deferred UI: ${name}`,async()=>{
  const dir=path.join(out,name);fs.mkdirSync(dir,{recursive:true});
  const server=cp.spawn('/usr/bin/python3',['-B','tests/astra_fixture.py',path.join(dir,'store')],{cwd:root,stdio:['ignore','pipe','pipe']});
  const ready=await new Promise((resolve,reject)=>{let text='';const timer=setTimeout(()=>reject(new Error('Fixture startup timeout')),10000);server.once('error',reject);server.stdout.on('data',chunk=>{text+=chunk;if(text.includes('\n')){clearTimeout(timer);resolve(JSON.parse(text.split('\n')[0]))}})});
  const base=`http://127.0.0.1:${ready.port}`,browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'}),page=await browser.newPage(),events=[],errors=[];
  let diagnostic;
  await page.addInitScript(now=>{const R=Date;window.Date=class extends R{constructor(...args){super(...(args.length?args:[now]))}static now(){return now}};window.startupReadyMessages=[];window.webkit={messageHandlers:{campuskeepPage:{postMessage(value){startupReadyMessages.push({value,astra:document.body.classList.contains('astra'),dom:document.readyState})}}}}},ready.now*1000);
  page.on('pageerror',error=>errors.push(error.message));page.on('requestfailed',request=>events.push({failed:new URL(request.url()).pathname,error:request.failure()?.errorText}));
  page.on('response',response=>events.push({response:new URL(response.url()).pathname,status:response.status()}));
  await page.route('**/*',async route=>{const u=new URL(route.request().url());assert.equal(u.origin,base,'external transport forbidden');if(u.pathname===delayed)await new Promise(resolve=>setTimeout(resolve,500));return route.continue()});
  try{
   await page.goto(base+(deepTask?'/#tasks?key='+encodeURIComponent('course_4/assignments/1002'):expectedAstra?'/#overview':'/?ux=legacy#overview'));
   try{await page.waitForFunction(()=>window.campuskeepPageReady===true,null,{timeout:3000,polling:50})}catch(error){diagnostic=await page.evaluate(()=>({ready:window.campuskeepPageReady,dom:document.readyState,visibility:document.visibilityState,banner:document.querySelector('#banner')?.innerText,content:document.querySelector('#content')?.innerText?.slice(0,1200),hasState:typeof S!=='undefined'&&!!S,dailyLoaded:typeof refreshTaskMaterials,astraLoaded:typeof astraEnabled,readyMessages:window.startupReadyMessages}));throw error}
   const state=await page.evaluate(()=>({ready:campuskeepPageReady,banner:document.querySelector('#banner').textContent,astra:document.body.classList.contains('astra'),messages:startupReadyMessages}));
   diagnostic=state;
   assert.equal(state.ready,true);assert.equal(state.banner,'','a local asset race must not become a false service-recovery message');assert.equal(state.astra,expectedAstra);
   if(deepTask)assert.deepEqual(await page.evaluate(()=>({key:document.querySelector('#drawer-layer').dataset.key,editor:!!document.querySelector('#task-edit'),workspace:!!document.querySelector('.workspace-tabs')})),{key:'course_4/assignments/1002',editor:true,workspace:true});
   assert.deepEqual(state.messages.map(x=>[x.value,x.astra]),[['ready',expectedAstra]],'first data-ready message must represent the selected complete layout, not half-loaded UI');
   assert.deepEqual(errors,[]);
   fs.writeFileSync(path.join(dir,'result.json'),JSON.stringify({status:'PASS',name,delayed,state,events,errors,scope:'actual deferred product assets and Store; transport synthetic loopback, no native/full package claim'},null,2));
  }catch(error){fs.writeFileSync(path.join(dir,'result.json'),JSON.stringify({status:'FAIL',name,delayed,diagnostic,events,errors,error:error.stack},null,2));throw error}finally{await browser.close();server.kill()}
 });
}
