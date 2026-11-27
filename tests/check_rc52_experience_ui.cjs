// Local state projection acceptance; every network request is intercepted.
// Input state is private, outside Git.
const {chromium}=require('playwright');
const fs=require('fs'),path=require('path');
(async()=>{
 const taskRoot=path.resolve(__dirname,'..'),web=path.join(taskRoot,'src/web');
 const output=path.resolve(process.env.CAMPUSKEEP_QA_OUTPUT||'.');fs.mkdirSync(output,{recursive:true});
 let state=JSON.parse(fs.readFileSync(path.resolve(process.env.CAMPUSKEEP_UI_STATE)));
 state.token='PRIVATE_LOCAL_RENDER_TEST';
 const browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
 const page=await browser.newPage({viewport:{width:1280,height:900},colorScheme:'light'}),errors=[],checks=[],actions=[],external=[];
 const check=(name,ok)=>{if(!ok)throw Error(name);checks.push(name)};
 page.on('pageerror',e=>errors.push(e.message));
 const snapshot=async options=>{await page.evaluate(async()=>{await Promise.all(document.getAnimations().map(a=>a.finished.catch(()=>{})))});await page.screenshot(options)};
 await page.route('**/*',async route=>{
  const req=route.request(),url=new URL(req.url());
  if(url.origin!=='http://127.0.0.1:18802'){external.push(url.origin);return route.abort()}
  if(url.pathname==='/api/state')return route.fulfill({json:state});
  if(url.pathname==='/api/action'){
   const b=req.postDataJSON();actions.push(b);
   if(b.action==='workspace_preferences')Object.assign(state.workspace_preferences,Object.fromEntries(Object.entries(b).filter(([k])=>k!=='action')));
   if(b.action==='task'){
    const t=state.tasks.find(t=>t.key===b.key);Object.assign(t,b.patch);
    t.inbox_group=t.status==='doing'?'doing':t.status==='done'||t.canvas_status?.resolved?'complete':t.status==='archived'?'history':'needs';
   }
   if(b.action==='activity_read')state.activities.find(n=>n.key===b.key).read=b.read;
   if(b.action==='activity_priority'){
    const p=state.activities.find(n=>n.key===b.key).priority;p.correction=b.value;p.important=b.value==='important'||b.value==='auto'&&p.automatic;
   }
   if(b.action==='favorite_file')state.local_files.entries.find(f=>f.key===b.key).favorite=b.favorite;
   if(b.action==='bulk_tasks'){
    state.undo_batch={id:'render-undo',before:Object.fromEntries(b.keys.map(k=>[k,JSON.parse(JSON.stringify(state.tasks.find(t=>t.key===k)))])),status:b.status};
    for(const k of b.keys){const t=state.tasks.find(t=>t.key===k);t.status=b.status;t.inbox_group=b.status==='archived'?'history':b.status==='done'?'complete':'needs'}
   }
   if(b.action==='undo_tasks'){for(const [k,v] of Object.entries(state.undo_batch.before))Object.assign(state.tasks.find(t=>t.key===k),v);state.undo_batch={}}
   return route.fulfill({json:{ok:true,status:'idle'}});
  }
  const file=path.join(web,url.pathname==='/'?'index.html':url.pathname.slice(1));
  if(!file.startsWith(web)||!fs.existsSync(file))return route.fulfill({status:404,body:''});
  return route.fulfill({path:file});
 });
 await page.goto('http://127.0.0.1:18802');await page.waitForSelector('.focus-card');
 check('home has no manufactured waiting inbox',!(await page.locator('body').innerText()).includes('等待确认'));
 check('old changes navigation removed',await page.locator('nav [data-page=changes]').count()===0);
 await snapshot({path:path.join(output,'home-light.png')});
 await page.goto('http://127.0.0.1:18802/#tasks');await page.waitForSelector('.row');
 check('task inbox defaults to action group',await page.locator('[data-task-filter=needs]').getAttribute('aria-pressed')==='true');
 check('source and personal labels distinct',await page.locator('.row').first().innerText().then(t=>t.includes('Canvas ·')&&t.includes('我的进度')));
 const taskHeight=await page.locator('.row').first().evaluate(n=>n.offsetHeight);
 const target=state.tasks.find(t=>t.inbox_group==='needs'),canvasBefore=JSON.stringify(state.tasks.find(t=>t.inbox_group==='needs').canvas_status);
 await page.locator(`[data-task="${target.key}"]`).first().click();await page.waitForSelector('.drawer');
 check('requirements entry visible without scrolling',await page.locator('.full-requirements summary').evaluate(n=>{const r=n.getBoundingClientRect();return r.top<innerHeight&&r.bottom>0}));
 check('submission and all date roles present',await page.locator('.canvas-facts').innerText().then(t=>t.includes('Canvas 截止日期')&&t.includes('个人目标日期')&&t.includes('Canvas ·')));
 await page.locator('.full-requirements summary').click();check('full English text expandable',await page.locator('.full-requirements').getAttribute('open')!==null);
 await snapshot({path:path.join(output,'task-detail-light.png')});
 await page.locator('[name=note]').fill('Local render test note');
 await page.getByRole('button',{name:'开始任务',exact:true}).click();await page.waitForFunction(()=>S.tasks.some(t=>t.status==='doing'));
 check('personal progress preserves Canvas submission',JSON.stringify(state.tasks.find(t=>t.key===target.key).canvas_status)===canvasBefore);
 await page.keyboard.press('Escape');
 await page.locator('[data-task-filter=doing]').click();check('progress shown in correct lane',await page.locator('.row').count()>=1);
 await page.locator('[data-task-filter=needs]').click();await page.getByRole('button',{name:'批量整理',exact:true}).click();
 await page.locator('[data-select-task]').first().check();await page.locator('[data-bulk-status=archived]').click();await page.locator('#confirm-batch').click();
 await page.waitForSelector('[data-undo]');await page.locator('[data-undo]').click();check('bulk action offers working undo',actions.some(a=>a.action==='undo_tasks'));
 await page.goto('http://127.0.0.1:18802/#news');await page.waitForSelector('.news-row');
 const newsHeight=await page.locator('.news-row').first().evaluate(n=>n.offsetHeight);
 check('all activity segments have counts',await page.locator('.activity-filters .segmented button small').count()===3);
 check('unread count uses the selected activity range',await page.locator('.unread-filter small').innerText()===String(state.activities.filter(n=>n.priority.important&&!n.read).length));
 check('important history stays important even read',await page.locator('[data-news-filter=important]').getAttribute('aria-pressed')==='true');
 await page.locator('.news-row').first().click();await page.waitForSelector('.priority-control');
 check('source actions and original body accessible',await page.locator('.source-actions a').count()>0&&await page.locator('.source-text').count()>0);
 await page.locator('#activity-priority').selectOption('normal');await page.waitForFunction(()=>document.querySelector('#activity-priority').value==='normal');
 check('priority correction reaches local API',actions.some(a=>a.action==='activity_priority'&&a.value==='normal'));
 await page.keyboard.press('Escape');await page.locator('#news-unread').check();check('unread filter changes list',await page.locator('.news-row').count()===state.activities.filter(n=>n.priority.important&&!n.read).length);
 await page.goto('http://127.0.0.1:18802/#files');await page.waitForSelector('.library-intro');
 check('global library useful without selecting course',await page.locator('.file-row').count()>0&&await page.locator('[data-library-course]').count()===6);
 await page.locator('[data-file-mode=all]').first().click();
 check('library has bounded DOM for thousands of records',await page.locator('[data-file-row]').count()<=50&&state.local_files.entries.length>2000);
 check('file metadata contains course folder and size',await page.locator('.file-name small').first().innerText().then(t=>/CS\d{4}/.test(t)&&t.includes(' · ')));
 const fileHeight=await page.locator('[data-file-row]').first().evaluate(n=>n.offsetHeight);
 await page.locator('[data-file-page="1"]').click();check('file pagination moves without growing DOM',await page.locator('.pagination').innerText().then(t=>t.includes('2 /'))&&await page.locator('[data-file-row]').count()<=50);
 await page.locator('#search').fill('Lab');check('cross course filename search keeps input focus',await page.locator('#search').evaluate(n=>document.activeElement===n));
 await page.locator('#search').fill('');await page.locator('[data-favorite]').first().click();check('favorites are actionable',actions.some(a=>a.action==='favorite_file'));
 await page.goto('http://127.0.0.1:18802/#settings');await page.waitForSelector('.theme-picker');
 check('only implemented settings categories',await page.locator('.settings-nav button').allTextContents().then(a=>JSON.stringify(a)===JSON.stringify(['外观','同步','提醒','关于'])));
 await page.locator('[data-theme=dark]').click();await page.waitForFunction(()=>document.documentElement.dataset.theme==='dark');
 check('dark color scheme reaches native form controls',await page.locator('select').first().evaluate(n=>getComputedStyle(n).colorScheme)==='dark');
 await snapshot({path:path.join(output,'settings-dark.png')});
 await page.locator('#density').selectOption('compact');await page.waitForFunction(()=>document.body.classList.contains('compact'));
 await page.goto('http://127.0.0.1:18802/#tasks');await page.waitForSelector('.row');check('task density changes row height',await page.locator('.row').first().evaluate(n=>n.offsetHeight)<taskHeight);
 await snapshot({path:path.join(output,'tasks-dark.png')});
 await page.goto('http://127.0.0.1:18802/#news');await page.waitForSelector('.news-row');check('announcement density changes row height',await page.locator('.news-row').first().evaluate(n=>n.offsetHeight)<newsHeight);
 await snapshot({path:path.join(output,'news-dark.png')});
 await page.goto('http://127.0.0.1:18802/#files');await page.waitForSelector('[data-file-row]');check('file density changes row height',await page.locator('[data-file-row]').first().evaluate(n=>n.offsetHeight)<fileHeight);
 await snapshot({path:path.join(output,'files-dark.png')});
 await page.goto('http://127.0.0.1:18802/#settings');await page.locator('[data-theme=system]').click();await page.emulateMedia({colorScheme:'light'});await page.waitForFunction(()=>document.documentElement.dataset.theme==='light');
 await page.emulateMedia({colorScheme:'dark'});await page.waitForFunction(()=>document.documentElement.dataset.theme==='dark');check('system appearance reacts without restart',true);
 await page.locator('[data-theme=light]').click();await page.waitForFunction(()=>document.documentElement.dataset.appearance==='light');await page.emulateMedia({colorScheme:'dark'});check('manual light ignores system change',await page.evaluate(()=>document.documentElement.dataset.theme)==='light');
 await page.goto('http://127.0.0.1:18802/#changes');await page.waitForFunction(()=>location.hash==='#news');check('old changes deep link redirects',true);
 await page.setViewportSize({width:760,height:550});await page.goto('http://127.0.0.1:18802/#tasks');await page.waitForSelector('.row');
 check('small window has no horizontal document overflow',await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 await page.locator('.row-main').first().click();await snapshot({path:path.join(output,'small-detail-light.png')});
 check('small detail keeps requirement entry in first screen',await page.locator('.full-requirements summary').evaluate(n=>n.getBoundingClientRect().top<innerHeight));
 await page.keyboard.press('Escape');await page.reload();await page.waitForSelector('.row');check('saved appearance and density reapplied',await page.evaluate(()=>document.documentElement.dataset.theme==='light'&&document.body.classList.contains('compact')));
 await page.goto('http://127.0.0.1:18802/#tasks?key='+encodeURIComponent(target.key));await page.waitForSelector('.drawer');await page.getByRole('button',{name:'关闭详情',exact:true}).click();await page.locator('[data-task-filter=complete]').click();check('closed deep-linked task does not reopen on filter',await page.locator('.drawer').count()===0);
 const courseScope=state.courses[0].scope;await page.goto('http://127.0.0.1:18802/#course?id='+courseScope+'&tab=files');await page.waitForSelector('.breadcrumb');check('course files deep link opens file tab',await page.locator('.tabs [data-course-tab=files]').getAttribute('class')==='selected');
 check('no render exceptions',errors.length===0);check('no external requests',external.length===0);check('no accidental sync or permission requests',!actions.some(a=>['manual_sync','sync_files','download_file','configure_auto_sync'].includes(a.action)));
 fs.writeFileSync(path.join(output,'ui-results.json'),JSON.stringify({checks,errors,external,actions:actions.map(a=>a.action)},null,2));
 console.log(JSON.stringify({checks:checks.length,errors,external:external.length},null,2));await browser.close();
})().catch(e=>{console.error(e);process.exit(1)});
