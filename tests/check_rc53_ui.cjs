const {chromium}=require('playwright'),fs=require('fs'),path=require('path');
(async()=>{
 const web=path.resolve(__dirname,'../src/web'),state=JSON.parse(fs.readFileSync(process.env.CAMPUSKEEP_UI_STATE)),out=process.env.CAMPUSKEEP_QA_OUTPUT;fs.mkdirSync(out,{recursive:true});
 state.token='LOCAL_QA_ONLY';const checks=[],errors=[],external=[],actions=[];let generations=0;
 const check=(s,x)=>{if(!x)throw Error(s);checks.push(s)};
 const browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'}),page=await browser.newPage({viewport:{width:1280,height:900}});page.on('pageerror',e=>errors.push(e.message));
 await page.route('**/*',async r=>{
  const u=new URL(r.request().url());if(u.origin!=='http://127.0.0.1:18803'){external.push(u.origin);return r.abort()}
  if(u.pathname==='/api/state')return r.fulfill({json:state});
  if(u.pathname==='/api/action'){
   const b=r.request().postDataJSON();actions.push(b.action);
   if(b.action==='workspace_preferences')Object.assign(state.workspace_preferences,{theme:b.theme||state.workspace_preferences.theme});
   if(b.action==='activity_read')state.activities.find(t=>t.key===b.key).read=b.read;
   if(b.action==='task_home_priority')state.tasks.find(t=>t.key===b.key).home_preference=b.value;
   if(b.action==='ai_settings')state.ai_settings={...state.ai_settings,...b,credential_status:b.api_key?'present':state.ai_settings.credential_status};
   if(b.action==='ai_test')state.ai_settings.connection={status:'simulation',models:['offline-extractive'],message:'Mock 连接通过'};
   if(b.action==='ai_summarize'){
    const t=[...state.tasks,...state.activities].find(x=>x.key===b.key),task=t.kind==='canvas';generations++;
    t.ai_summary={status:'ready',simulation:true,model:state.ai_settings.model,non_authoritative:true,result:Object.fromEntries((task?['summary','deliverables','constraints','submission']:['summary','actions','dates','materials']).map(k=>[k,[{text:k==='summary'?'Mock: 整理原文内容':'原文明确项',quote:'Synthetic source evidence'}]]))};t.ai_summary.result.uncertain=['原文未说明的事项需核实'];
   }
   return r.fulfill({json:{ok:true,ai_settings:state.ai_settings}});
  }
  const f=path.join(web,u.pathname==='/'?'index.html':u.pathname.slice(1));return fs.existsSync(f)&&f.startsWith(web)?r.fulfill({path:f}):r.fulfill({status:404,body:''});
 });
 await page.goto('http://127.0.0.1:18803');await page.waitForSelector('.focus-card');
 const focus=state.tasks.filter(t=>t.home_visible&&t.home_preference!=='hidden').sort((a,b)=>a.home_rank-b.home_rank);
 check('home leads with actual projected priority',await page.locator('.focus-card h2').innerText().then(t=>t.includes(focus[0].title)));
 check('completed tasks do not occupy homepage',await page.locator('.home-columns [data-task]').evaluateAll(ns=>ns.map(n=>n.dataset.task)).then(keys=>keys.every(k=>!['complete','historical'].includes(state.tasks.find(t=>t.key===k).action_class))));
 check('home exposes next action',await page.locator('.focus-card button').innerText().then(t=>t.includes(focus[0].next_action)));
 await page.goto('http://127.0.0.1:18803/#tasks?key='+encodeURIComponent(focus[0].key));await page.waitForSelector('.drawer');
 check('unconfigured AI offers settings guide',await page.locator('[data-ai-open-settings]').count()===1);
 check('Canvas record remains separately displayed',await page.locator('.canvas-facts').innerText().then(t=>t.includes('Canvas 截止日期')&&t.includes('我的进度')));
 await page.locator('.action-explanation details summary').click();await page.locator('#task-home-priority').selectOption('hidden');await page.waitForFunction(()=>document.querySelector('#task-home-priority')?.value==='hidden');check('hide preference is saved without changing source',actions.includes('task_home_priority'));
 await page.locator('[data-ai-open-settings]').click();await page.waitForSelector('#ai-settings-form');
 check('AI settings share existing settings navigation',await page.locator('.settings-nav').innerText().then(t=>t.includes('外观')&&t.includes('AI 整理')));
 await page.locator('[name=provider]').selectOption('mock');await page.locator('[name=enabled]').check();await page.locator('[name=model]').fill('offline-extractive');await page.getByRole('button',{name:'保存 AI 设置',exact:true}).click();await page.waitForFunction(()=>S.ai_settings.enabled&&S.ai_settings.provider==='mock');
 check('enabled status shown clearly',await page.locator('.settings-content').innerText().then(t=>t.includes('已启用')&&t.includes('Mock')));
 await page.locator('#ai-test').click();await page.waitForFunction(()=>S.ai_settings.connection.status==='simulation');check('connection test does not generate',generations===0);
 const target=state.tasks.find(t=>t.kind==='canvas');const original=JSON.stringify(target.canvas_status);
 await page.goto('http://127.0.0.1:18803/#tasks?key='+encodeURIComponent(target.key));await page.waitForSelector('[data-ai-summarize]');await page.locator('[data-ai-summarize]').click();
 check('explicit confirmation required before summary',await page.locator('#modal').evaluate(n=>n.open)&&generations===0);await page.locator('[data-close-modal]').click();check('cancel does not call model',generations===0);
 await page.locator('[data-ai-summarize]').click();await page.locator('#ai-confirm-call').click();await page.waitForSelector('.ai-claim');
 check('manual summary shows requested assignment sections',await page.locator('.ai-panel').innerText().then(t=>['要完成什么','具体交付物','格式与限制','提交说明','需要自行核实'].every(x=>t.includes(x))));
 check('summary evidence is inspectable',await page.locator('.ai-claim details').count()>0);
 check('summary never modifies Canvas status',JSON.stringify(target.canvas_status)===original);
 await page.locator('.drawer [data-close-drawer]').click();await page.goto('http://127.0.0.1:18803/#tasks?key='+encodeURIComponent(target.key));await page.waitForSelector('.ai-claim');await page.locator('[data-ai-summarize]').click();check('opening and viewing cached summary never regenerates',generations===1&&!await page.locator('#modal').evaluate(n=>n.open));
 await page.locator('.drawer [data-close-drawer]').click();await page.goto('http://127.0.0.1:18803/#news');await page.locator('[data-news-filter=all]').click();await page.locator('.news-row').first().click();await page.locator('[data-ai-summarize]').click();await page.locator('#ai-confirm-call').click();await page.waitForSelector('.ai-claim');
 check('announcement summary shows content action date material sections',await page.locator('.ai-panel').innerText().then(t=>['核心内容','老师要求的行动','原文明确提到的日期','重要链接或材料'].every(x=>t.includes(x))));
 check('original entry retained beside AI',await page.locator('.ai-panel a').count()>0);
 await page.locator('.drawer [data-close-drawer]').click();await page.goto('http://127.0.0.1:18803/#settings?section=appearance');await page.locator('[data-theme=dark]').click();await page.waitForFunction(()=>document.documentElement.dataset.theme==='dark');
 await page.goto('http://127.0.0.1:18803/#settings?section=ai');await page.waitForSelector('#ai-settings-form');check('dark settings input inherits theme',await page.locator('[name=model]').evaluate(n=>getComputedStyle(n).colorScheme)==='dark');
 check('dark AI settings background is themed',await page.locator('.settings-content').evaluate(n=>getComputedStyle(document.body).backgroundColor!=='rgb(255, 255, 255)'));
 await page.goto('http://127.0.0.1:18803/#tasks?key='+encodeURIComponent(target.key));await page.waitForSelector('.ai-panel');check('dark summary is legible themed surface',await page.locator('.ai-panel').evaluate(n=>getComputedStyle(n).backgroundColor!=='rgb(255, 255, 255)'));
 await page.locator('.drawer [data-close-drawer]').click();await page.goto('http://127.0.0.1:18803/#settings?section=ai');await page.locator('[name=enabled]').uncheck();await page.getByRole('button',{name:'保存 AI 设置',exact:true}).click();await page.waitForFunction(()=>!S.ai_settings.enabled);check('AI can be disabled',true);
 await page.goto('http://127.0.0.1:18803/#course?id='+state.courses[0].scope+'&tab=files');await page.waitForSelector('.breadcrumb');await page.locator('[data-page=files]').click();await page.waitForSelector('.library-intro');check('global library clears course and hides misleading filter',await page.evaluate(()=>course==='')&&await page.locator('#course-filter').count()===0&&await page.locator('[data-library-course]').count()===6);
 await page.locator('[data-library-course]').first().click();await page.waitForSelector('.breadcrumb');check('course library card opens course workspace',await page.evaluate(()=>route().page==='course'&&courseTab==='files'));
 await page.locator('[data-page=files]').click();await page.waitForSelector('.library-intro');await page.locator('[data-file-mode=all]').click();check('library remains bounded with real cached catalog',await page.locator('[data-file-row]').count()<=50&&state.local_files.entries.length>2000);
 await page.setViewportSize({width:760,height:550});await page.goto('http://127.0.0.1:18803/#settings?section=ai');await page.waitForSelector('#ai-settings-form');check('small AI settings has no page overflow',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 check('unconfigured core still has all courses',state.courses.length===6&&state.tasks.length===43);
 check('no JavaScript errors',errors.length===0);check('no external requests',external.length===0);check('no accidental Canvas calls or downloads',!actions.some(a=>['manual_sync','sync_files','download_file','configure_auto_sync'].includes(a)));
 fs.writeFileSync(path.join(out,'browser-results.json'),JSON.stringify({checks,errors,external,generations,actions},null,2));console.log(JSON.stringify({checks:checks.length,errors,external:external.length,generations}));await browser.close();
})().catch(e=>{console.error(e);process.exit(1)});
