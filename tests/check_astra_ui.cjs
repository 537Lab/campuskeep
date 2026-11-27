/* Real product resources + Python-generated task projection, synthetic API only. */
const {chromium}=require('playwright'),fs=require('fs'),path=require('path'),assert=require('assert'),cp=require('child_process');
const root=path.resolve(__dirname,'..'),base='http://campuskeep.synthetic';
const state=JSON.parse(cp.execFileSync('/usr/bin/python3',['-B','-c',`import json,sys;from pathlib import Path;sys.path.insert(0,'src');from action_priority import project;from assignment_workflow import actionable_requirements;s=json.loads(Path('tests/fixtures/astra/state-matrix.json').read_text());\nfor t in s['tasks']:\n t.update(project(t,s['now']));t['inbox_group']=t['task_view']['legacy_group'];e=t.get('work_entry') or {};e['actionable_requirements']=actionable_requirements(e.get('original_text',''));t['work_entry']=e\nprint(json.dumps(s))`],{cwd:root,encoding:'utf8'}));
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'}),page=await browser.newPage({viewport:{width:1365,height:900}}),checks=[],errors=[],actions=[];
 const check=(label,value)=>{assert(value,label);checks.push(label)};
 page.on('pageerror',e=>errors.push(e.message));
 await page.addInitScript(now=>{const RealDate=Date;window.Date=class extends RealDate{constructor(...args){super(...(args.length?args:[now]))}static now(){return now}}},state.now*1000);
 await page.route('**/*',r=>{const u=new URL(r.request().url());assert.equal(u.origin,base);if(u.pathname==='/api/state')return r.fulfill({json:state});if(u.pathname==='/api/action'){actions.push(r.request().postDataJSON());return r.fulfill({json:{ok:true}})}const name=u.pathname==='/'?'index.html':u.pathname.slice(1),p=path.join(root,'src/web',name);assert.equal(path.dirname(p),path.join(root,'src/web'));return r.fulfill({path:p,contentType:name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html'})});
 try{
  await page.goto(base+'/?ux=astra#tasks');await page.waitForFunction(()=>window.campuskeepPageReady);
  check('Astra reversible flag is active',await page.locator('body').evaluate(n=>n.classList.contains('astra')));
  for(const [v,l] of [['pending','待处理'],['verify','待核对'],['all','全部'],['history','历史']])check(l+' view exists',await page.locator(`[data-astra-view="${v}"]`).count()===1);
  check('source and personal columns are independent',await page.locator('.task-table-head').textContent().then(x=>x.includes('Canvas')&&x.includes('我的进度')));
  check('source and personal filters are independently reachable',await page.locator('#astra-source-filter').count()===1&&await page.locator('#astra-personal-filter').count()===1);
  check('no task-list completion circle',await page.locator('.task-table [data-complete]').count()===0);
  await page.locator('[data-astra-view="all"]').click();
  check('all 20 tasks remain searchable',await page.locator('.task-table .row-main').count()===20);
  check('personally done unsubmitted title is not struck',await page.locator('[data-task="course_1/assignments/1006"] .row-title').evaluate(n=>getComputedStyle(n).textDecorationLine==='none'));
  check('no JS errors',errors.length===0);
  console.log(JSON.stringify({status:'PASS',checks,errors,actions,scope:'product DOM; native acceptance separate'},null,2));
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exit(1)});
