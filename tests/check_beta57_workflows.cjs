/* Scoped product UI + actual isolated service. Never sends external traffic. */
const {chromium}=require('playwright'),fs=require('fs'),assert=require('assert');
(async()=>{
const base=process.env.CAMPUSKEEP_QA_BASE||'http://127.0.0.1:18598',out=process.env.CAMPUSKEEP_QA_OUTPUT;
if(!out)throw Error('CAMPUSKEEP_QA_OUTPUT required');fs.mkdirSync(out,{recursive:true});
const browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
const page=await browser.newPage({viewport:{width:1180,height:820},timezoneId:'Asia/Shanghai'}),checks=[],errors=[],external=[],actions=[];
const check=(name,v)=>{assert(v,name);checks.push(name)};
page.on('pageerror',e=>errors.push(e.message));
await page.route('**/*',async r=>{
 if(new URL(r.request().url()).origin!==base){external.push('external');return r.abort()}
 if(r.request().url().endsWith('/api/state')){const response=await r.fetch(),state=await response.json();state.application={...state.application,channel:'beta',notifications:'user_opt_in'};return r.fulfill({response,json:state})}
 if(r.request().url().endsWith('/api/action'))actions.push(r.request().postDataJSON().action);
 return r.continue();
});
await page.addInitScript(()=>{window.nativeMessages=[];window.webkit={messageHandlers:{campuskeepPage:{postMessage(){}},campuskeepNotifications:{postMessage:m=>{nativeMessages.push(m);if(m.action==='status')queueMicrotask(()=>{campuskeepSystemNotificationStatus('not_requested');campuskeepNotificationStatus('not_requested')})}}}}});
try{
 await page.goto(base);await page.waitForFunction(()=>campuskeepPageReady);
 await page.evaluate(async()=>{await api({action:'ai_settings',enabled:false,provider:'mock',base_url:'https://api.openai.com/v1',model:'offline-extractive'});await refresh()});
 check('cached tasks load',await page.evaluate(()=>S.tasks.filter(t=>t.kind==='canvas').length===42));
 check('AI remains disabled by default',await page.evaluate(()=>!S.ai_settings.enabled));
 await page.evaluate(()=>location.hash='settings?section=reminders');await page.waitForSelector('#notification-enable');
 check('permission shown without requesting authorization',await page.locator('#system-notification-permission').innerText()==='macOS 尚未授权');
 check('test notification disabled before enabling',await page.locator('#notification-test').isDisabled());
 await page.locator('#notification-enable').click();check('enable is only an explicit native message',await page.evaluate(()=>nativeMessages.filter(m=>m.action==='enable').length===1));
 await page.evaluate(()=>{campuskeepSystemNotificationStatus('authorized');campuskeepNotificationStatus('enabled');render()});
 check('enabled state survives rerender',await page.locator('#notification-status').innerText().then(t=>t.includes('已开启')));
 await page.setViewportSize({width:760,height:650});check('reminder settings fit narrow native minimum',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 await page.evaluate(()=>location.hash='settings?section=ai');await page.waitForSelector('#ai-settings-form');
 check('AI off hides advanced configuration',await page.locator('#ai-enabled-options').isHidden());
 await page.locator('[name=enabled]').check();await page.locator('#ai-provider').selectOption('compatible');
 await page.locator('#ai-preset').selectOption('deepseek');check('DeepSeek preset sets endpoint without network',await page.locator('[name=base_url]').inputValue()==='https://api.deepseek.com/v1');
 await page.locator('#ai-preset').selectOption('custom');check('custom endpoint remains editable',await page.locator('#ai-endpoint-options').getAttribute('open')!==null);
 await page.locator('#ai-provider').selectOption('mock');await page.locator('#ai-settings-form [type=submit]').click();await page.waitForFunction(()=>S.ai_settings.enabled&&S.ai_settings.provider==='mock');
 check('mock settings fit narrow window',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 const choice=await page.evaluate(()=>{const f=S.local_files.entries.find(f=>f.status==='AVAILABLE'&&/\.pdf$/i.test(f.name));const t=S.tasks.find(t=>t.kind==='canvas'&&scope(t)===scope(f));return {task:t.key,pdf:f.key}});
 await page.evaluate(k=>{location.hash='tasks?key='+encodeURIComponent(k)},choice.task);await page.waitForSelector('.ai-disclosure');await page.locator('.ai-disclosure>summary').click();
 await page.locator('[data-ai-mode]').selectOption('pdf');const pdf=page.locator(`[data-ai-pdf="${choice.pdf}"]`);await pdf.check();await page.locator(`[data-ai-end="${choice.pdf}"]`).fill('1');
 await page.locator('[data-ai-summarize]').click();await page.waitForSelector('#ai-confirm-call');
 check('preview states PDF page scope and local mock',await page.locator('#modal').innerText().then(t=>t.includes('第 1–1 页')&&t.includes('Mock')));
 const count=actions.filter(a=>a==='ai_summarize').length;await page.locator('#modal [data-close-modal]').click();check('cancel preview sends no generation',actions.filter(a=>a==='ai_summarize').length===count);
 await page.locator('[data-ai-summarize]').click();await page.waitForSelector('#ai-confirm-call');await page.locator('#ai-confirm-call').click();await page.waitForFunction(k=>S.tasks.find(t=>t.key===k)?.ai_summary?.status==='ready',choice.task);
 check('Mock result explicitly non-authoritative and page-cited',await page.evaluate(k=>{const r=S.tasks.find(t=>t.key===k).ai_summary;return r.simulation&&r.non_authoritative&&Object.values(r.result).flat().some(x=>x?.evidence_label?.includes('第 1 页'))},choice.task));
 await page.locator('[data-ai-summarize]').click();await page.waitForSelector('#ai-confirm-call');await page.locator('#ai-confirm-call').click();await page.waitForFunction(()=>!aiBusyKeys.size);check('same input reuses saved result',await page.locator('#toast').innerText().then(t=>t.includes('复用')));
 await page.evaluate(()=>closeDrawer());
 const created=await page.evaluate(async()=>{const r=await api({action:'add_task',title:'【合成测试】Beta57 提醒',course:'个人',due_at:Date.now()/1000+172800,note:'Synthetic only'});await refresh();return r.key});
 await page.evaluate(k=>showTask(k),created);await page.locator('[name=reminder_offset][value="1"]').check();await page.locator('#task-edit [type=submit]').click();await page.waitForFunction(k=>S.tasks.find(t=>t.key===k)?.reminder_at>Date.now()/1000,created);
 check('personal goal produces exact native task route',await page.evaluate(k=>nativeMessages.filter(m=>m.action==='plans').at(-1).plans.some(p=>p.route==='tasks?key='+encodeURIComponent(k)),created));
 await page.locator('[data-progress=done]').click();await page.waitForFunction(k=>S.tasks.find(t=>t.key===k)?.status==='done',created);
 check('completion removes task from desired native plans',await page.evaluate(k=>!nativeMessages.filter(m=>m.action==='plans').at(-1).plans.some(p=>p.route==='tasks?key='+encodeURIComponent(k)),created));
 await page.evaluate(()=>closeDrawer());await page.evaluate(()=>location.hash='files');await page.waitForSelector('[data-file-mode]');check('course files remain available',await page.evaluate(()=>S.local_files.entries.filter(f=>f.status==='AVAILABLE').length===3));
 check('no JavaScript errors',!errors.length);check('no external requests',!external.length);check('no Canvas sync/download/real provider tests',!actions.some(x=>['manual_sync','download_file','ai_test'].includes(x)));
 fs.writeFileSync(out+'/results.json',JSON.stringify({checks,errors,external,actions,scope:'Chromium with actual isolated service and mock native message bridge; not real OS notification delivery.'},null,2));console.log(JSON.stringify({passed:checks.length,errors,external}));
}catch(e){await page.screenshot({path:out+'/failure.png'});fs.writeFileSync(out+'/failure.json',JSON.stringify({checks,error:e.message,errors,actions},null,2));throw e}finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
