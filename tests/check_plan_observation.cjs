'use strict';
// Product frontend via Chromium CDP pipe; real Store via stdin/out, no socket.
// Use offline.sb launcher; this runner must never be run in a normal browser profile.
const fs=require('node:fs'),path=require('node:path'),cp=require('node:child_process'),rl=require('node:readline'),crypto=require('node:crypto'),assert=require('node:assert/strict');
assert(process.env.CAMPUSKEEP_QA_ROOT,'fresh QA root required');
const source=fs.realpathSync(path.resolve(__dirname,'..')),out=path.resolve(process.env.CAMPUSKEEP_QA_ROOT),scratch=path.dirname(out);
assert(out.startsWith(scratch+path.sep)&&out!==scratch);assert.equal(process.env.CAMPUSKEEP_CONFIG,path.join(scratch,'synthetic-config.json'));
assert(process.env.HOME.startsWith(scratch+path.sep));assert(process.env.TMPDIR.startsWith(scratch+path.sep));fs.mkdirSync(out,{mode:0o700});
const web=path.join(source,'src/web'), base='http://127.0.0.1:18984', key='course_4/assignments/1002';
const readNames=['tests/check_plan_observation.cjs','tests/plan_observation_bridge.py','src/web/app.js','src/web/astra.js','src/web/daily-driver.js','src/web/index.html','src/workbench_store.py','src/daily_driver.py','tests/astra_fixture.py','tests/fixtures/astra/state-matrix.json','tests/date_history_fixture.py','tests/history_entry_case.cjs','tests/date_history_case.cjs','tests/date_history_refresh_case.cjs','tests/history_unavailable_case.cjs','tests/partial_history_case.cjs','tests/missing_history_case.cjs','tests/restored_history_case.cjs','tests/third_date_observation.py','tests/partial_date_observation.py','tests/missing_date_observation.py','tests/restore_date_observation.py'];
const hashes=()=>Object.fromEntries(readNames.map(n=>[n,crypto.createHash('sha256').update(fs.readFileSync(path.join(source,n))).digest('hex')]));
const startHashes=hashes(), results=[]; const write=(p,v)=>fs.writeFileSync(path.join(out,p),JSON.stringify(v,null,2)+'\n',{mode:0o600});
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const wait=(promise,ms=6000)=>{let id;return Promise.race([promise,new Promise((_,r)=>id=setTimeout(()=>r(Error('operation timed out')),ms))]).finally(()=>clearTimeout(id))};
const gate=()=>{let release;const promise=new Promise(r=>release=r);return {release,promise}};
assert(process.env.CAMPUSKEEP_TEST_CHROMIUM,'isolated headless-shell executable required');
const chrome=cp.spawn(process.env.CAMPUSKEEP_TEST_CHROMIUM,[
 '--headless=new','--remote-debugging-pipe','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-gpu','--use-mock-keychain','--password-store=basic','--no-sandbox','--user-data-dir='+path.join(out,'chrome'),'about:blank'
],{stdio:['ignore','ignore',fs.openSync(path.join(out,'chromium.stderr'),'wx',0o600),'pipe','pipe'],env:process.env});
const exited=gate();chrome.on('exit',(code,signal)=>exited.release({code,signal}));
let sequence=0,buff='',sinks=new Map(),pending=new Map();
function cdp(method,params={},sessionId){const id=++sequence;const promise=new Promise((resolve,reject)=>pending.set(id,{resolve,reject,method}));
 chrome.stdio[3].write(JSON.stringify({id,method,params,...(sessionId?{sessionId}:{})})+'\0');
 return wait(promise,7000).finally(()=>pending.delete(id))}
chrome.stdio[4].setEncoding('utf8');chrome.stdio[4].on('data',data=>{buff+=data;let cut;
 while((cut=buff.indexOf('\0'))>=0){const msg=JSON.parse(buff.slice(0,cut));buff=buff.slice(cut+1);
  if(msg.id){const p=pending.get(msg.id);if(p)msg.error?p.reject(Error(p.method+': '+JSON.stringify(msg.error))):p.resolve(msg.result);continue}
  sinks.get(msg.sessionId)?.(msg);
 }});
chrome.on('error',e=>{for(const p of pending.values())p.reject(e);exited.release({error:e.message})});
for(const i of [3,4])chrome.stdio[i].on('error',e=>{for(const p of pending.values())p.reject(e)});
function backend(name){const closed=gate(),queue=[];
 const p=cp.spawn('/usr/bin/python3',['-IB','-u',path.join(source,'tests/plan_observation_bridge.py'),source,path.join(out,name+'-db')],{stdio:['pipe','pipe',fs.openSync(path.join(out,name+'-python.stderr'),'wx',0o600)],env:process.env});
 fs.writeFileSync(path.join(out,'owned-store.json'),JSON.stringify({source,name,argv:p.spawnargs}));
 p.on('exit',(code,signal)=>{closed.release({code,signal});while(queue.length)queue.shift().reject(Error('Store pipe closed: '+code+'/'+signal))});
 p.on('error',e=>{closed.release({error:e.message});while(queue.length)queue.shift().reject(e)});
 p.stdin.on('error',e=>{while(queue.length)queue.shift().reject(e)});
 rl.createInterface({input:p.stdout}).on('line',line=>{const q=queue.shift();if(q)try{q.resolve(JSON.parse(line))}catch(e){q.reject(e)}});
 return {request:msg=>wait(new Promise((resolve,reject)=>{queue.push({resolve,reject});p.stdin.write(JSON.stringify(msg)+'\n')})),
  close:async()=>{p.stdin.end();try{return await wait(closed.promise,3000)}catch{p.kill('SIGTERM');return wait(closed.promise,3000)}}};
}
async function run(name,operation){
 if(process.env.CK_CASE&&process.env.CK_CASE!==name)return;
 const b=backend(name), log=[],errors=[],checks=[];let failure=null,session,context,finish;
 const observed={};let getHook=null,postHook=null,storeStarted=false;
 const getTask=tasks=>tasks.find(t=>t.key===key);
 const state=async()=>{const r=await b.request({cmd:'state'});assert.equal(r.status,200);return r.value};
 const inspect=async()=>{const r=await b.request({cmd:'inspect',key});assert.equal(r.status,200);return r.value};
 const app=async(method,params)=>cdp(method,params,session);
 const js=async(expression)=>{const d=await app('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(d.exceptionDetails)throw Error(d.exceptionDetails.exception?.description||d.exceptionDetails.text);return d.result.value};
 const until=async(expression)=>{const deadline=Date.now()+6000;while(Date.now()<deadline){try{if(await js(expression))return}catch(e){if(!String(e).includes('context'))throw e}await sleep(35)}throw Error('condition not reached: '+expression)};
 const reveal=async(selector)=>{const s=JSON.stringify(selector);await until(`(()=>{const el=document.querySelector(${s});return !!el?.getClientRects().length&&!el.matches(':disabled')})()`);
  return js(`(()=>{const el=document.querySelector(${s});el.scrollIntoView({block:'center',inline:'center',behavior:'instant'});const r=el.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2;const hit=document.elementFromPoint(x,y);if(hit!==el&&!el.contains(hit))throw Error('unreachable control '+${s}+' overlay '+hit?.outerHTML.slice(0,150));return {x,y}})()`)};
 const click=async selector=>{const p=await reveal(selector);for(const type of ['mouseMoved','mousePressed','mouseReleased'])await app('Input.dispatchMouseEvent',{...p,type,button:type==='mouseMoved'?'none':'left',clickCount:type==='mouseMoved'?0:1})};
 const note='#task-edit textarea[name=note]', save='#task-edit button[type=submit]';
 const fill=async value=>{await click(note);await js(`document.querySelector(${JSON.stringify(note)}).select()`);await app('Input.insertText',{text:value});assert.equal(await js(`document.querySelector(${JSON.stringify(note)}).value`),value)};
 const open=async(taskKey=key)=>{await click('[data-astra-view="all"]');await click(`.row-main[data-task="${taskKey}"]`);await click('[data-workspace-tab="plan"]');await until('!!document.querySelector("#task-edit textarea")?.getClientRects().length')};
 const discard=async()=>{await click('.drawer .close');await click('#discard-edits');await until('!drawer');await open()};
 const nav=async()=>{await app('Page.navigate',{url:base+'/?ux=astra#tasks'});await until('window.campuskeepPageReady===true');await open()};
 const readForm=()=>js(`({note:document.querySelector('#task-edit textarea').value,dirty:document.querySelector('#task-edit').dataset.dirty==='true',revision:document.querySelector('#task-edit').dataset.personalRevision,message:document.querySelector('#save-state').innerText,projection:S.tasks.find(t=>t.key===${JSON.stringify(key)}).note})`);
 const ensure=(label,value)=>{assert(value,label);checks.push(label)};
 try{
  await state();storeStarted=true;
  context=(await cdp('Target.createBrowserContext',{disposeOnDetach:true})).browserContextId;
  const {targetId}=await cdp('Target.createTarget',{url:'about:blank',browserContextId:context});
  session=(await cdp('Target.attachToTarget',{targetId,flatten:true})).sessionId;
  sinks.set(session,msg=>{if(msg.method==='Runtime.exceptionThrown')errors.push(msg.params.exceptionDetails.exception?.description||msg.params.exceptionDetails.text);
   if(msg.method!=='Fetch.requestPaused')return;
   const {request,requestId}=msg.params;
   const response=(code,bytes,type)=>app('Fetch.fulfillRequest',{requestId,responseCode:code,responseHeaders:[{name:'Content-Type',value:type},{name:'Cache-Control',value:'no-store'}],body:Buffer.from(bytes).toString('base64')});
   const json=(code,value)=>response(code,JSON.stringify(value),'application/json; charset=utf-8');
   (async()=>{
    const url=new URL(request.url);
    if(url.origin!==base){errors.push('blocked origin '+url.origin);return app('Fetch.failRequest',{requestId,errorReason:'BlockedByClient'})}
    if(url.pathname==='/api/state'){const snapshot=await state(),item={method:'GET',note:getTask(snapshot.tasks).note};log.push(item);const fault=getHook?await getHook(snapshot,item):null;if(fault==='503')return json(503,{error:'synthetic_unavailable'});return json(200,snapshot)}
    if(url.pathname==='/api/action'){const body=JSON.parse(request.postData),item={method:'POST',body};log.push(item);const result=await b.request({cmd:'action',body});item.result=result;const fault=postHook?await postHook(body,result):null;if(fault==='abort')return app('Fetch.failRequest',{requestId,errorReason:'Failed'});if(fault==='503')return json(503,{error:'synthetic_unavailable'});return json(result.status,result.value)}
    const file=path.resolve(web,url.pathname==='/'?'index.html':url.pathname.slice(1));assert.equal(path.dirname(file),web);
    if(!fs.existsSync(file))return response(404,'','text/plain');const type=({'.js':'text/javascript','.css':'text/css','.svg':'image/svg+xml','.png':'image/png','.html':'text/html; charset=utf-8'})[path.extname(file)]||'application/octet-stream';
    return response(200,fs.readFileSync(file),type);
   })().catch(e=>errors.push(String(e)));
  });
  await app('Runtime.enable');await app('Page.enable');await app('Emulation.setDeviceMetricsOverride',{width:1160,height:840,deviceScaleFactor:1,mobile:false});
  await app('Emulation.setTimezoneOverride',{timezoneId:'Asia/Hong_Kong'});
  await app('Fetch.enable',{patterns:[{urlPattern:'*'}]});
  await operation({getTask,state,inspect,js,until,click,note,save,fill,open,discard,nav,readForm,ensure,observed,log,get:f=>getHook=f,post:f=>postHook=f,b,app});
  ensure('no JavaScript or request routing errors',errors.length===0);
 }catch(e){failure=e.stack;if(session)try{const x=await app('Page.captureScreenshot',{format:'png'});fs.writeFileSync(path.join(out,name+'.png'),Buffer.from(x.data,'base64'),{mode:0o600})}catch{}}
 finally{if(context)try{await cdp('Target.disposeBrowserContext',{browserContextId:context})}catch(e){errors.push(String(e))}if(session)sinks.delete(session);try{finish=await b.close();if(finish.code!==0)errors.push('Store exit '+JSON.stringify(finish))}catch(e){errors.push(String(e))}}
 const result={name,result:failure||errors.length?'FAIL':'PASS',storeStarted,checks,observed,log,errors,failure,finish};
 write(name+'.json',result);results.push({name,result:result.result,checks:checks.length,error:failure?.split('\n')[0],observed,errors});
 console.log(JSON.stringify(results.at(-1)));}

(async()=>{const version=await cdp('Browser.getVersion');
 for(const mode of ['pending','unknown'])await run('bulk-reconfirm-'+mode,async({post,inspect,js,until,click,nav,ensure,observed,log,app})=>{
  await nav();await click('.drawer .close');await until('!drawer');await click('[data-batch-toggle]');await click(`[data-select-task="${key}"]`);
  const reply=gate(),first=gate(),second=gate();let posts=0;
  post(async(body,result)=>{if(body.action!=='bulk_tasks')return;posts++;if(posts===1){first.release(result);await reply.promise}else second.release(result);return mode==='unknown'?'503':null});
  await click('[data-bulk-status="archived"]');await click('#confirm-batch');await wait(first.promise);
  const original=await inspect();observed.first={status:original.task.status,id:original.undo.id,before:original.undo.before[key].status};
  if(mode==='unknown'){reply.release();await until('document.querySelector("#toast").textContent.includes("结果尚未确认")')}
  // A second genuine mouse press on the still-visible button, even when disabled.
  // Do not call the handler, .click(), or remove its disabled state.
  const p=await js(`(()=>{const b=document.querySelector('#confirm-batch');b.scrollIntoView({block:'center',behavior:'instant'});const r=b.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2;if(!r.width||!r.height||document.elementFromPoint(x,y)!==b)throw Error('second confirm is not visible/reachable');return {x,y,disabled:b.disabled,label:b.textContent,closeLabel:document.querySelector('#modal [data-close-modal]').textContent}})()`);
  observed.secondButton=p;
  for(const type of ['mouseMoved','mousePressed','mouseReleased'])await app('Input.dispatchMouseEvent',{x:p.x,y:p.y,type,button:type==='mouseMoved'?'none':'left',clickCount:type==='mouseMoved'?0:1});
  observed.secondReachedStore=await Promise.race([second.promise.then(()=>true),sleep(250).then(()=>false)]);
  const current=await inspect();observed.after={posts:log.filter(x=>x.body?.action==='bulk_tasks').length,status:current.task.status,id:current.undo.id,before:current.undo.before[key].status};
  reply.release();
  if(mode==='pending')await until('!refreshPromise&&!document.querySelector("#modal").open');
  else {await click('#modal [data-close-modal]');await until('!document.querySelector("#modal").open')}
  ensure('first normal click committed archive with a reversible doing baseline',observed.first.status==='archived'&&observed.first.before==='doing');
  ensure('same panel cannot dispatch a second bulk while pending or unknown',!observed.secondReachedStore&&observed.after.posts===1);
  ensure('repeated confirmation cannot replace original Undo.before',observed.after.id===observed.first.id&&observed.after.before==='doing');
  ensure('confirmation is locked without preventing normal panel close',p.disabled);
  ensure('sent request panel offers close, not cancellation of dispatched work',p.closeLabel==='关闭');
 });
 await run('bulk-late-refresh',async({get,post,inspect,js,until,click,nav,ensure,observed,log})=>{
  await nav();await click('.drawer .close');await until('!drawer');
  await click('[data-batch-toggle]');await click(`[data-select-task="${key}"]`);
  const old=gate(),ready=gate();let reads=0;
  get(async(s,row)=>{if(++reads===1){row.tag='pre-bulk refresh snapshot';ready.release();await old.promise}});
  // DesktopHost.swift foreground/service refresh invokes this exact entrypoint.
  await js('void refresh()');await wait(ready.promise);
  ensure('host-entry refresh GET is in flight before bulk confirmation',await js('!!refreshPromise'));
  const committed=gate();post((body,result)=>{if(body.action==='bulk_tasks')committed.release(result)});
  await click('[data-bulk-status="archived"]');await click('#confirm-batch');await wait(committed.promise);
  observed.committed=(await inspect()).task;
  ensure('normal batch buttons committed one real archive',observed.committed.status==='archived'&&log.filter(x=>x.body?.action==='bulk_tasks').length===1);
  old.release();await until('!refreshPromise&&document.querySelector("#toast").textContent.includes("已整理")');
  observed.projection=await js(`(({status,home_visible})=>({status,home_visible}))(S.tasks.find(t=>t.key===${JSON.stringify(key)}))`);observed.reads=reads;
  ensure('late pre-bulk GET cannot resurrect the archived projection',observed.projection.status==='archived');
  ensure('bulk acknowledgement is followed by a new local read',reads===2);
  ensure('fresh bulk receipt is available to Undo',await js('!!S.undo_batch.id'));
 });
 await run('bulk-failed-reply',async({post,inspect,js,until,click,nav,ensure,observed,log})=>{
  await nav();await click('.drawer .close');await until('!drawer');await click('[data-batch-toggle]');await click(`[data-select-task="${key}"]`);
  post((body)=>body.action==='bulk_tasks'?'503':null);
  await click('[data-bulk-status="archived"]');await click('#confirm-batch');await until('document.querySelector("#toast").textContent.includes("批量整理")');
  observed.toast=await js('document.querySelector("#toast").textContent');observed.storeStatus=(await inspect()).task.status;
  ensure('failed bulk acknowledgement cannot announce success',!observed.toast.includes('已整理')&&log.filter(x=>x.body?.action==='bulk_tasks').length===1);
  ensure('unknown reply must not claim that committed records were rolled back',observed.storeStatus==='archived'&&!observed.toast.includes('原记录保留')&&observed.toast.includes('核对'));
 });
 await run('bulk-unrelated-draft',async({b,get,post,inspect,js,until,click,fill,nav,open,ensure,observed,log})=>{
  const otherKey='course_2/assignments/1001';
  await nav();await click('.drawer .close');await until('!drawer');await click('[data-batch-toggle]');await click(`[data-select-task="${key}"]`);
  const reply=gate(),committed=gate(),read=gate(),reading=gate();
  post(async(body,result)=>{if(body.action==='bulk_tasks'){committed.release(result);await reply.promise}});
  await click('[data-bulk-status="archived"]');await click('#confirm-batch');await wait(committed.promise);
  await click('#modal [data-close-modal]');await until('!document.querySelector("#modal").open');await open(otherKey);await fill('B unrelated unsaved plan');
  const revision=await js('document.querySelector("#task-edit").dataset.personalRevision');
  await b.request({cmd:'source_observation',key:otherKey});
  get(async(s,row)=>{row.tag='fresh bulk readback held during new input';reading.release();await read.promise});
  reply.release();await wait(reading.promise);await fill('C typed during bulk readback');
  await js('window.keptBulkPlan=document.querySelector("#task-edit");keptBulkPlan.elements.note.setSelectionRange(2,7)');read.release();
  await until('!refreshPromise&&document.querySelector("#toast").textContent.includes("已整理")');
  observed.form=await js('({note:keptBulkPlan.elements.note.value,dirty:keptBulkPlan.dataset.dirty,revision:keptBulkPlan.dataset.personalRevision})');
  observed.storeOther=(await b.request({cmd:'inspect',key:otherKey})).value.task;
  ensure('bulk preserves unrelated live node, new input, caret and CAS baseline',await js(`document.querySelector('#task-edit')===keptBulkPlan&&keptBulkPlan.elements.note.value==='C typed during bulk readback'&&keptBulkPlan.dataset.dirty==='true'&&keptBulkPlan.elements.note.selectionStart===2&&keptBulkPlan.elements.note.selectionEnd===7&&keptBulkPlan.dataset.personalRevision===${JSON.stringify(revision)}`));
  ensure('bulk updates archive and fresh source facts while dirty',await js(`S.tasks.find(t=>t.key===${JSON.stringify(key)}).status==='archived'&&document.querySelector('.canvas-facts').textContent.includes('【合成】来源已更新')`));
  ensure('no implicit Save of unrelated draft',observed.storeOther.note===''&&log.filter(x=>x.body?.action==='task').length===0);
  ensure('fresh bulk receipt remains available beside unrelated draft',await js('!!S.undo_batch.id&&!!document.querySelector(".drawer [data-undo]")'));
 });
 await run('bulk-shared-modal-owner',async({post,inspect,js,until,click,app,ensure,observed,log})=>{
  const title='【合成】下周复习',note='【合成】先读第二章';
  const posts=()=>log.filter(x=>x.method==='POST').map(x=>x.body);
  const snapshot=()=>js(`(()=>{const modal=document.querySelector('#modal'),form=modal.querySelector('#new-task'),field=form?.elements.note;
   return {open:modal.open,sameDialog:modal===window.oldBatchDialog,sameForm:!!form&&form===window.newTaskDraft,
    title:form?.elements.title.value,note:field?.value,focused:!!field&&document.activeElement===field,
    selection:field?[field.selectionStart,field.selectionEnd]:null,toast:document.querySelector('#toast').textContent,
    status:S.tasks.find(t=>t.key===${JSON.stringify(key)}).status,undo:S.undo_batch.id||null}})()`);
  await app('Page.navigate',{url:base+'/#tasks'});await until('window.campuskeepPageReady===true');
  await click('[data-astra-view="all"]');await click('[data-batch-toggle]');await click(`[data-select-task="${key}"]`);
  const reply=gate(),committed=gate();
  post(async(body,result)=>{if(body.action==='bulk_tasks'){committed.release(result);await reply.promise}});
  try{
   await click('[data-bulk-status="archived"]');await click('#confirm-batch');const response=await wait(committed.promise);
   const db=await inspect();const undoId=db.undo.id;
   observed.durable={status:db.task.status,undoId,before:db.undo.before[key].status};
   ensure('one bulk POST durably archives with an Undo baseline before its response',response.status===200&&response.value.ok&&response.value.count===1&&posts().length===1&&db.task.status==='archived'&&!!undoId&&db.undo.before[key].status==='doing');
   ensure('the first confirmation offers normal Close after dispatch',await js(`(()=>{window.oldBatchDialog=document.querySelector('#modal');return oldBatchDialog.open&&oldBatchDialog.querySelector('[data-close-modal]').textContent==='关闭'})()`));
   await click('#modal [data-close-modal]');await until('!document.querySelector("#modal").open');
   await click('#header-actions [data-action="new_task"]');await until('!!document.querySelector("#modal[open] #new-task")');
   await click('#new-task input[name="title"]');await app('Input.insertText',{text:title});
   await click('#new-task textarea[name="note"]');await app('Input.insertText',{text:note});
   await js('window.newTaskDraft=document.querySelector("#modal[open] #new-task")');
   observed.beforeRelease=await snapshot();
   ensure('normal header action opens a new form in the same dialog, with real input and focus',observed.beforeRelease.open&&observed.beforeRelease.sameDialog&&observed.beforeRelease.sameForm&&observed.beforeRelease.title===title&&observed.beforeRelease.note===note&&observed.beforeRelease.focused&&observed.beforeRelease.status==='doing'&&posts().length===1);
   const reads=log.filter(x=>x.method==='GET').length;
   reply.release();await until('!refreshPromise&&document.querySelector("#toast").textContent.includes("已整理 1 项，可撤销")');
   observed.afterRelease=await snapshot();
   ensure('old bulk result and exact Undo receipt are read back without repeating a mutation',log.filter(x=>x.method==='GET').length===reads+1&&observed.afterRelease.status==='archived'&&observed.afterRelease.undo===undoId&&posts().length===1);
   ensure('late old bulk reply leaves the second shared modal open with its live draft, focus and caret',observed.afterRelease.open&&observed.afterRelease.sameDialog&&observed.afterRelease.sameForm&&observed.afterRelease.title===title&&observed.afterRelease.note===note&&observed.afterRelease.focused&&JSON.stringify(observed.afterRelease.selection)===JSON.stringify(observed.beforeRelease.selection));
   await click('#new-task [data-close-modal]');await until('!document.querySelector("#modal").open');
   await click(`[data-undo="${undoId}"]`);await until('!undoPending&&document.querySelector("#toast").textContent.includes("已撤销")');
   const restored=await inspect();observed.restored={status:restored.task.status,undo:restored.undo.id||null,posts:posts().map(x=>x.action)};
   ensure('normal Cancel then Undo restores original plan in SQLite and UI, without saving the second form',restored.task.status==='doing'&&!restored.undo.id&&posts().length===2&&posts()[1].action==='undo_tasks'&&posts()[1].id===undoId&&await js(`S.tasks.find(t=>t.key===${JSON.stringify(key)}).status==='doing'&&!S.undo_batch.id`));
  }finally{reply.release()}
 });
 await run('bulk-cross-assignment-close-reopen',async({b,post,inspect,js,until,click,fill,save,nav,open,ensure,observed,log})=>{
  const otherKey='course_2/assignments/1001',savedNote='【合成】课程二作业的已保存计划',newDraft='【合成】课程二作业的新草稿';
  const reply=gate(),committed=gate();
  post(async(body,result)=>{if(body.action==='bulk_tasks'){committed.release(result);await reply.promise}});
  await nav();await click('.drawer .close');await until('!drawer');await click('[data-batch-toggle]');await click(`[data-select-task="${key}"]`);
  await click('[data-bulk-status="archived"]');await click('#confirm-batch');await wait(committed.promise);
  const firstA=(await b.request({cmd:'inspect',key})).value;
  observed.bulkCommitted={status:firstA.task.status,undoID:firstA.undo.id||null,before:firstA.undo.before?.[key]?.status};
  ensure('course A batch mutation is durable before its delayed response',firstA.task.status==='archived'&&!!firstA.undo.id&&firstA.undo.before[key].status==='doing'&&log.filter(x=>x.body?.action==='bulk_tasks').length===1);
  await click('#modal [data-close-modal]');await until('!document.querySelector("#modal").open');
  await open(otherKey);await fill(savedNote);await click(save);await until('!savingTask&&document.querySelector("#task-edit").dataset.dirty!=="true"');
  let secondB=(await b.request({cmd:'inspect',key:otherKey})).value;
  const savedReceipt=log.find(x=>x.body?.action==='task').result.value,secondRevision=savedReceipt.personal_revision;
  observed.savedB={note:secondB.task.note,revision:secondRevision,receiptCount:secondB.receipts,undoID:secondB.undo.id,undoKeys:Object.keys(secondB.undo.before||{})};
  ensure('one explicit Save belongs only to course B and owns the newest Undo while A response is held',savedReceipt.key===otherKey&&/^[0-9a-f]{64}$/.test(secondRevision)&&secondB.task.note===savedNote&&secondB.receipts===1&&secondB.undo.id!==firstA.undo.id&&JSON.stringify(observed.savedB.undoKeys)===JSON.stringify([otherKey])&&log.filter(x=>x.body?.action==='task').length===1);
  await click('.drawer .close');await until('!drawer');await open(otherKey);
  const reopened=await js(`(()=>{const f=document.querySelector('#task-edit');return {key:drawer?.key,note:f?.elements.note.value,dirty:f?.dataset.dirty==='true',revision:f?.dataset.personalRevision,projection:S.tasks.find(t=>t.key===${JSON.stringify(otherKey)})?.note}})()`);
  observed.reopenedBeforeOldReceipt=reopened;
  ensure('close/reopen resolves the saved plan to course B before the old A response arrives',reopened.key===otherKey&&reopened.note===savedNote&&reopened.projection===savedNote&&!reopened.dirty&&reopened.revision===secondRevision);
  await fill(newDraft);await js('window.keptCrossAssignmentForm=document.querySelector("#task-edit");keptCrossAssignmentForm.elements.note.setSelectionRange(2,7)');
  reply.release();await until('!refreshPromise&&document.querySelector("#toast").textContent.includes("已整理 1 项")');
  const after=await js(`(()=>{const f=document.querySelector('#task-edit');return {key:drawer?.key,same:f===keptCrossAssignmentForm,note:f?.elements.note.value,dirty:f?.dataset.dirty==='true',revision:f?.dataset.personalRevision,caret:[f?.elements.note.selectionStart,f?.elements.note.selectionEnd],a:S.tasks.find(t=>t.key===${JSON.stringify(key)})?.status,b:S.tasks.find(t=>t.key===${JSON.stringify(otherKey)})?.note,undo:S.undo_batch.id||null,toast:document.querySelector('#toast').textContent,undoLabel:document.querySelector('.drawer [data-undo]')?.textContent}})()`);
  const storedA=(await b.request({cmd:'inspect',key})).value,storedB=(await b.request({cmd:'inspect',key:otherKey})).value;
  observed.afterOldReceipt={...after,storedA:{status:storedA.task.status,undoID:storedA.undo.id},storedB:{note:storedB.task.note,receiptCount:storedB.receipts}};
  ensure('late course A response cannot re-anchor, clean, or overwrite course B live draft',after.key===otherKey&&after.same&&after.note===newDraft&&after.dirty&&JSON.stringify(after.caret)==='[2,7]'&&after.revision===secondRevision);
  ensure('late A response cannot replace the newer B Undo or change either saved row',after.a==='archived'&&after.b===savedNote&&storedA.task.status==='archived'&&storedA.undo.id===secondB.undo.id&&storedB.task.note===savedNote&&storedB.receipts===1&&after.undo===secondB.undo.id);
  ensure('late A success cannot promise A Undo after newer B Save replaced it',!after.toast.includes('可撤销')&&after.undo===secondB.undo.id&&after.undoLabel==='撤销这次保存');
  await click('.drawer .close');await click('#discard-edits');await until('!drawer');await open(otherKey);
  const reopenedAfter=await js(`(()=>{const f=document.querySelector('#task-edit');return {key:drawer?.key,note:f?.elements.note.value,dirty:f?.dataset.dirty==='true',revision:f?.dataset.personalRevision,projection:S.tasks.find(t=>t.key===${JSON.stringify(otherKey)})?.note}})()`);
  observed.reopenedAfterDiscard=reopenedAfter;
  ensure('discarding B-only unsaved input then reopening B returns its saved plan, not A data or draft residue',reopenedAfter.key===otherKey&&reopenedAfter.note===savedNote&&reopenedAfter.projection===savedNote&&!reopenedAfter.dirty&&reopenedAfter.revision===secondRevision);
  await click('.drawer [data-undo]');await until('!undoPending&&document.querySelector("#toast").textContent.includes("已撤销")');
  const undoneA=(await b.request({cmd:'inspect',key})).value,afterUndoB=(await b.request({cmd:'inspect',key:otherKey})).value;
  observed.afterUndo={a:undoneA.task.status,b:afterUndoB.task.note,undoID:undoneA.undo.id||null};
  ensure('newest exact Undo belongs to B; it reverts B only and does not resurrect archived A',undoneA.task.status==='archived'&&!undoneA.undo.id&&afterUndoB.task.note===''&&afterUndoB.receipts===1&&log.filter(x=>x.body?.action==='undo_tasks').length===1&&log.find(x=>x.body?.action==='undo_tasks').body.id===secondB.undo.id);
  ensure('only one course B Save was sent; late A receipt caused no hidden plan mutation',log.filter(x=>x.body?.action==='task').length===1&&log.filter(x=>x.body?.action==='bulk_tasks').length===1);
 });
 await run('late-poll',async({b,get,state,getTask,inspect,js,until,readForm,post,click,fill,save,nav,discard,ensure,observed,log})=>{
  const old=gate(),oldArrived=gate(),send=gate(),sent=gate();let gets=0;
  get(async(s,row)=>{gets++;if(gets===1){s.file_download.status='running';row.tag='first view sees operation running'}if(gets===2){row.tag='pre-save terminal poll snapshot';oldArrived.release();await old.promise}});
  await nav();const initial=await readForm();await wait(oldArrived.promise);ensure('old response from actual polling, not refreshPromise',await js('polling===true&&refreshPromise===null'));
  post(async(body,result)=>{if(body.action==='task'){sent.release(result);await send.promise}});
  await fill('A committed after old poll snapshot');await click(save);const ack=await wait(sent.promise);ensure('real Store transaction committed A',ack.value.status==='committed');
  await fill('B newer unsaved draft');await js('window.keptPlan=document.querySelector("#task-edit");keptPlan.elements.note.setSelectionRange(3,8)');await b.request({cmd:'source_observation',key});send.release();await until('!savingTask&&document.querySelector("#save-state").textContent.includes("后续修改尚未保存")');
  observed.afterSave=await readForm();ensure('save readback projects A while live form retains B',observed.afterSave.projection==='A committed after old poll snapshot'&&observed.afterSave.note==='B newer unsaved draft'&&observed.afterSave.dirty);
  ensure('fresh source facts still update without replacing draft/caret',await js('document.querySelector(".canvas-facts").textContent.includes("【合成】来源已更新")&&document.querySelector("#task-edit")===keptPlan&&keptPlan.elements.note.selectionStart===3&&keptPlan.elements.note.selectionEnd===8'));
  old.release();await until('!polling');observed.afterOldPoll=await readForm();ensure('late poll does not erase live B yet',observed.afterOldPoll.note==='B newer unsaved draft'&&observed.afterOldPoll.dirty);
  ensure('late response cannot roll back newer source facts or cross task key',await js('document.querySelector(".canvas-facts").textContent.includes("【合成】来源已更新")&&S.tasks.find(t=>t.key==="course_2/assignments/1001").note===""&&document.querySelector("#task-edit")===keptPlan'));
  await discard();observed.reopened=await readForm();const db=await inspect();observed.store={note:db.task.note,receiptCount:db.receipts,editEvents:db.events.edit};observed.initial=initial.note;
  ensure('one Save, no automatic write after discard',log.filter(l=>l.method==='POST'&&l.body.action==='task').length===1&&db.receipts===1);
  ensure('discard B/reopen shows last committed note A, not a pre-save value marked saved',observed.reopened.note===db.task.note&&db.task.note==='A committed after old poll snapshot');
 });
 await run('undo-with-new-draft',async({inspect,until,readForm,post,click,fill,save,nav,discard,ensure,observed,log})=>{
  await nav();const original=(await readForm()).note;await fill('A to be undone');await click(save);await until('!savingTask&&document.querySelector("#task-edit").dataset.dirty!=="true"');
  ensure('save A read back from real Store', (await inspect()).task.note==='A to be undone');
  const hold=gate(),undone=gate();post(async(body,result)=>{if(body.action==='undo_tasks'){undone.release(result);await hold.promise}});
  await click('.drawer [data-undo]');const reply=await wait(undone.promise);ensure('real Undo succeeded',reply.status===200&&reply.value.ok===true);
  const readsAtUndo=log.filter(l=>l.method==='GET').length;
  await fill('B typed while Undo reply held');hold.release();await until('!undoPending');observed.afterUndo=await readForm();
  ensure('B remains a draft after Undo',observed.afterUndo.note==='B typed while Undo reply held'&&observed.afterUndo.dirty);
  await discard();observed.reopened=await readForm();const db=await inspect();observed.store={note:db.task.note,receiptCount:db.receipts,editEvents:db.events.edit,undoID:db.undo.id||null};observed.initial=original;
  observed.getsBeforeAndAfter=[readsAtUndo,log.filter(l=>l.method==='GET').length];
  ensure('can undo A separately from B in Store',db.task.note===original&&db.undo.id===undefined&&db.events.edit===1);
  ensure('discard B/reopen reflects reverted original note and does not claim undone A was saved',observed.reopened.note===original);
 });
 for(const mode of ['unrelated-draft','bulk-with-new-draft'])await run('undo-'+mode,async({b,get,inspect,js,until,readForm,post,click,fill,save,nav,open,discard,ensure,observed,log})=>{
  const otherKey='course_2/assignments/1001',initial=(await inspect()).task;
  const old=gate(),oldReady=gate();let reads=0;
  if(mode==='bulk-with-new-draft'){
   const result=await b.request({cmd:'action',body:{action:'bulk_tasks',keys:[key,otherKey],status:'archived'}});ensure('prior-session bulk really persisted through DailyDriver',result.value.ok&&result.value.count===2);
   get(async(s)=>{if(++reads===1)s.file_download.status='running';if(reads===2){oldReady.release();await old.promise}});
  }
  await nav();
  if(mode==='unrelated-draft'){
   await fill('saved A while different task will be edited');await click(save);await until('!savingTask&&document.querySelector("#task-edit").dataset.dirty!=="true"');await click('.drawer .close');await until('!drawer');await open(otherKey);
  }else await wait(oldReady.promise);
  const hold=gate(),undone=gate();post(async(body,result)=>{if(body.action==='undo_tasks'){undone.release(result);await hold.promise}});
  const revision=await js('document.querySelector("#task-edit").dataset.personalRevision');await click('.drawer [data-undo]');await wait(undone.promise);await fill('B remains local '+mode);await js('window.keptPlan=document.querySelector("#task-edit");keptPlan.elements.note.setSelectionRange(1,4)');hold.release();await until('!undoPending');
  if(mode==='bulk-with-new-draft'){old.release();await until('!polling')}
  observed.form=await readForm();observed.store=(await inspect()).task;
  ensure('Undo keeps newer live form caret and original CAS baseline',await js(`document.querySelector('#task-edit')===keptPlan&&keptPlan.dataset.dirty==='true'&&keptPlan.elements.note.selectionStart===1&&keptPlan.elements.note.selectionEnd===4&&keptPlan.dataset.personalRevision===${JSON.stringify(revision)}`));
  ensure('Undo readback consumes receipt without crossing keys',await js(`!S.undo_batch.id&&S.tasks.find(t=>t.key===${JSON.stringify(key)}).note===${JSON.stringify(initial.note)}&&S.tasks.find(t=>t.key===${JSON.stringify(otherKey)}).note===''`));
  ensure('real Undo restored personal state with no implicit Save',observed.store.note===initial.note&&observed.store.status===initial.status&&log.filter(x=>x.body?.action==='task').length===(mode==='unrelated-draft'?1:0));
  await discard();ensure('discard and reopen matches reverted SQLite plan',(await readForm()).note===initial.note);
 });
 await run('undo-readback-503',async({get,inspect,js,until,readForm,post,click,fill,save,nav,open,discard,ensure,observed,log})=>{
  await nav();const original=(await readForm()).note;await fill('A before Undo unavailable readback');await click(save);await until('!savingTask&&document.querySelector("#task-edit").dataset.dirty!=="true"');
  const hold=gate(),undone=gate();post(async(body,result)=>{if(body.action==='undo_tasks'){undone.release(result);await hold.promise}});
  await click('.drawer [data-undo]');await wait(undone.promise);await fill('B during Undo 503');
  await js('window.keptPlan=document.querySelector("#task-edit");keptPlan.elements.note.setSelectionRange(2,5)');get(()=> '503');const reads=log.filter(x=>x.method==='GET').length;hold.release();await until('!undoPending');
  observed.after=await readForm();observed.toast=await js('document.querySelector("#toast").innerText');
  ensure('Undo commits but failed fresh GET is never called a completed readback',log.filter(x=>x.method==='GET').length>reads&&(await inspect()).task.note===original&&observed.toast.includes('已撤销')&&observed.toast.includes('待核对'));
  ensure('Undo 503 keeps newer input node and caret without implicit Save',await js('document.querySelector("#task-edit")===keptPlan&&keptPlan.elements.note.value==="B during Undo 503"&&keptPlan.elements.note.selectionStart===2&&keptPlan.elements.note.selectionEnd===5&&keptPlan.dataset.dirty==="true"')&&log.filter(x=>x.body?.action==='task').length===1);
  await discard();observed.reopened=await readForm();observed.banner=await js('document.querySelector("#banner").innerText');
  ensure('reopen cannot label the stale pre-Undo projection saved',observed.reopened.message.includes('待核对')&&observed.banner.includes('已撤销'));
  get(null);await click('.drawer .close');await until('!drawer');await click('#refresh');await until('!refreshPromise');await open();observed.recovered=await readForm();
  ensure('explicit local retry recovers reverted plan without another mutation',observed.recovered.note===original&&!observed.recovered.message.includes('待核对')&&log.filter(x=>x.body?.action==='undo_tasks').length===1&&log.filter(x=>x.body?.action==='task').length===1);
 });
 await run('conflict-reminder',async({b,js,until,inspect,post,click,fill,save,nav,ensure,observed,log})=>{
  await nav();await fill('B edits note only');
  const other=await b.request({cmd:'other_writer',key,patch:{reminder_offset:'custom',reminder_custom:1793505600}});
  ensure('concurrent reminder is stored',other.value.status==='committed'&&(await inspect()).task.reminder_offset==='custom');
  await click(save);await until('!savingTask&&!!taskSaveConflict');
  ensure('actual Store CAS blocks stale first Save',log.some(x=>x.result?.value.error==='task_revision_conflict'));
  await click('[data-review-task-save-conflict]');await until('!!document.querySelector("#continue-plan-draft")');
  observed.review=await js('document.querySelector("#modal").innerText');
  await click('#continue-plan-draft');await click(save);await until('!savingTask&&!taskSaveConflict');
  const db=await inspect();observed.store={note:db.task.note,reminder_offset:db.task.reminder_offset,reminder_custom:db.task.reminder_custom,receiptCount:db.receipts};observed.outgoingAfterReview=log.filter(x=>x.body?.action==='task').at(-1).body.patch;
  ensure('note itself was saved',db.task.note==='B edits note only');
  ensure('note-only edit cannot silently overwrite a concurrent unreviewed custom reminder',db.task.reminder_offset==='custom'&&db.task.reminder_custom===1793505600);
 });
 for(const choice of ['draft','saved'])await run('conflict-both-reminders'+(choice==='saved'?'-saved':''),async({b,js,until,inspect,click,fill,save,nav,ensure,observed,log})=>{
  await nav();await fill('local note beside reminder');
  await click('#task-edit [name=reminder_offset][value=custom]');
  await js(`(()=>{const input=document.querySelector('#task-edit [name=reminder_custom]');input.value='2027-01-02T18:00';input.dispatchEvent(new Event('input',{bubbles:true}));window.originalPlan=document.querySelector('#task-edit')})()`);
  const remote=await b.request({cmd:'other_writer',key,patch:{reminder_offset:'custom',reminder_custom:1793505600}});ensure('real concurrent reminder committed',remote.value.status==='committed');
  await click(save);await until('!savingTask&&!!taskSaveConflict');await click('[data-review-task-save-conflict]');await until('!!document.querySelector("#continue-plan-draft")');
  observed.review=await js('document.querySelector("#modal").innerText');
  ensure('both reminder mode and time are visible for explicit conflict review',observed.review.includes('我的提醒')&&observed.review.includes('2027')&&observed.review.includes('2026'));
  ensure('conflicting reminder group has no implicit choice',await js('document.querySelector("#continue-plan-draft").disabled&&!document.querySelector("[name=reminder_conflict]:checked")'));
  await click(`#modal [name=reminder_conflict][value=${choice}]`);await click('#continue-plan-draft');
  ensure('comparison never saves implicitly and retains live form',log.filter(x=>x.body?.action==='task').length===1&&await js('document.querySelector("#task-edit")===originalPlan&&originalPlan.dataset.dirty==="true"'));
  await click(save);await until('!savingTask&&!taskSaveConflict');const db=await inspect();observed.store=db.task;
  ensure('only explicit next Save persists chosen reminder group',db.task.reminder_offset==='custom'&&db.task.reminder_custom===(choice==='draft'?Date.parse('2027-01-02T18:00+08:00')/1000:1793505600)&&db.task.note==='local note beside reminder');
 });
 await run('conflict-again-after-review',async({b,js,until,inspect,click,fill,save,nav,ensure,observed,log})=>{
  await nav();await fill('local note must stay CAS fenced');
  await b.request({cmd:'other_writer',key,patch:{reminder_offset:'custom',reminder_custom:1793505600}});
  await click(save);await until('!savingTask&&!!taskSaveConflict');await click('[data-review-task-save-conflict]');await click('#continue-plan-draft');
  ensure('first comparison updates untouched reminder in same form without saving',await js('document.querySelector("#task-edit").elements.reminder_offset.value==="custom"')&&log.filter(x=>x.body?.action==='task').length===1);
  await b.request({cmd:'other_writer',key,patch:{reminder_offset:'custom',reminder_custom:1793505600+3600}});
  await click(save);await until('!savingTask&&!!taskSaveConflict');observed.rejected=(await inspect()).task;
  ensure('a later remote update still requires a new explicit comparison',observed.rejected.note!=='local note must stay CAS fenced'&&observed.rejected.reminder_custom===1793505600+3600&&log.filter(x=>x.body?.action==='task').length===2);
  await click('[data-review-task-save-conflict]');await click('#continue-plan-draft');await click(save);await until('!savingTask&&!taskSaveConflict');observed.saved=(await inspect()).task;
  ensure('explicitly reviewed save preserves latest unedited remote reminder',observed.saved.note==='local note must stay CAS fenced'&&observed.saved.reminder_custom===1793505600+3600&&log.filter(x=>x.body?.action==='task').every(x=>!('reminder_offset' in x.body.patch)));
 });
 await run('quick-save-lost-reply',async({inspect,app,js,until,post,click,fill,save,ensure,observed,log})=>{
  await app('Page.navigate',{url:base+'/?ux=legacy#tasks'});await until('window.campuskeepPageReady===true');await click('[data-task-filter="doing"]');const initial=(await inspect()).task;
  const hold=gate(),sent=gate();let first=true;post(async(body,result)=>{if(body.action==='task'&&first){first=false;sent.release(result);await hold.promise;return 'abort'}});
  await click(`[data-complete="${key}"]`);await wait(sent.promise);hold.release();await until('!savingTask&&!!document.querySelector("#task-edit")&&document.querySelector("#task-edit").dataset.dirty!=="true"');
  observed.recovered=(await inspect()).task;ensure('real quick save recovers exact receipt without redoing mutation',observed.recovered.status==='done'&&observed.recovered.note===initial.note&&log.filter(x=>x.body?.action==='task').length===1&&log.filter(x=>x.body?.action==='task_save_status').length===1);
  await fill('note after quick-save recovery');await click(save);await until('!savingTask&&document.querySelector("#task-edit").dataset.dirty!=="true"');
  ensure('recovered quick form has a correct changed-field baseline',JSON.stringify(log.filter(x=>x.body?.action==='task').at(-1).body.patch)===JSON.stringify({note:'note after quick-save recovery'}));
  await click('.drawer [data-undo]');await until('!undoPending');observed.undone=(await inspect()).task;
  ensure('Undo rereads a clean recovered form and keeps saved progress',observed.undone.note===initial.note&&observed.undone.status==='done'&&await js(`document.querySelector('#task-edit').elements.note.value===${JSON.stringify(initial.note)}`));
 });
 await run('renderer-reload',async({until,readForm,inspect,post,click,fill,save,nav,ensure,observed,log,open,app})=>{
  await nav();const send=gate(),sent=gate();post(async(body,result)=>{if(body.action==='task'){sent.release(result);await send.promise;return 'abort'}if(body.action==='task_save_status')return '503'});
  await fill('A committed; reply lost');await click(save);const ack=await wait(sent.promise);ensure('real Store has pending A committed with an exact receipt',ack.value.status==='committed');
  await fill('B newer without a Save');send.release();await until('!savingTask&&!!taskSavePending&&document.querySelector("#save-state").innerText==="保存结果尚未确认"');
  observed.beforeReload=await readForm();await click('.drawer .close');observed.closeResult=await readForm();ensure('unknown outcome does not silently discard form',observed.closeResult.note==='B newer without a Save'&&observed.closeResult.dirty);
  const reads=log.filter(x=>x.method==='GET').length;await app('Page.reload',{});await until(`window.campuskeepPageReady===true&&!drawer&&!taskSavePending`);await open();observed.afterReload=await readForm();
  const db=await inspect();observed.store={note:db.task.note,editEvents:db.events.edit,receiptCount:db.receipts};observed.stateReadAfterReload=log.filter(x=>x.method==='GET').length>reads;
  ensure('reload does not duplicate Save and reopens actual persisted A',db.task.note===observed.afterReload.note&&db.events.edit===1&&db.receipts===1&&log.filter(x=>x.body?.action==='task').length===1);
  observed.limit='renderer new document, not full App/service restart; B never submitted';
 });
 await run('history-archive-record-roundtrip',require('./history_entry_case.cjs'));
 await run('official-date-history-record-roundtrip',require('./date_history_case.cjs'));
 await run('live-date-history-refresh',require('./date_history_refresh_case.cjs'));
 await run('history-readback-unavailable',require('./history_unavailable_case.cjs'));
 await run('partial-history-target-omitted',require('./partial_history_case.cjs'));
 await run('complete-observation-target-missing',require('./missing_history_case.cjs'));
 await run('restored-assignment-live-record',require('./restored_history_case.cjs'));
 const endHashes=hashes();const stable=JSON.stringify(startHashes)===JSON.stringify(endHashes);
 let shutdown;try{await cdp('Browser.close');shutdown=await wait(exited.promise,5000)}catch{chrome.kill('SIGTERM');shutdown=await wait(exited.promise,5000)}
 write('summary.json',{version,results,startHashes,endHashes,stable,shutdown});process.exitCode=results.some(x=>x.result==='FAIL')||!stable||shutdown.code!==0?1:0;
})().catch(async e=>{write('runner-error.json',{error:String(e),stack:e.stack});console.error(e);chrome.kill('SIGTERM');try{await wait(exited.promise,3000)}catch{}process.exitCode=2});
