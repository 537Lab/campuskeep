/* Product JS + real Chromium DOM; all requests intercepted, synthetic data only.
 * Run with NODE_PATH pointing to an existing Playwright installation. No key is logged.
 */
const {chromium}=require('playwright'),fs=require('fs'),path=require('path'),assert=require('assert');
(async()=>{
 const root=path.resolve(__dirname,'../src/web'),base='http://campuskeep.synthetic';
 const browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
 const page=await browser.newPage(),checks=[],errors=[],actions=[],external=[];
 const check=(name,value)=>{assert(value,name);checks.push(name)};
 let state={token:'synthetic',application:{channel:'beta',notifications:'disabled_for_channel'},courses:[],tasks:[],news:[],activities:[],workspace_preferences:{theme:'system'},desktop_sync:{status:'idle',origin:'https://canvas.invalid',course_catalog:[{id:1,code:'CS0000'}],connection:{status:'saved'}},auto_sync:{mode:'manual',courses:[],interval:120},ai_settings:{enabled:false,provider:'mock',model:'offline-extractive',base_url:'https://api.openai.com/v1',connection:{}},file_sync:{status:'idle'},file_download:{status:'idle'}};
 let held=null,holdNext=false,failSave=false,heldAction=null,holdActionNext=false;
 page.on('pageerror',e=>errors.push(e.message));
 await page.route('**/*',async route=>{
  const url=new URL(route.request().url());
  if(url.origin!==base){external.push('blocked');return route.abort()}
  if(url.pathname==='/api/state'){
   const snapshot=structuredClone(state);
   if(holdNext){holdNext=false;await new Promise(resolve=>held=resolve);held=null}
   return route.fulfill({json:snapshot});
  }
  if(url.pathname==='/api/action'){
   const p=route.request().postDataJSON();actions.push(p.action);
   if(holdActionNext){holdActionNext=false;await new Promise(resolve=>heldAction=resolve);heldAction=null}
   if(failSave){failSave=false;return route.fulfill({status:400,json:{error:'synthetic_save_failure'}})}
   if(p.action==='ai_settings')state.ai_settings={...state.ai_settings,enabled:p.enabled,provider:p.provider,base_url:p.base_url,model:p.model};
   else if(p.action==='configure_auto_sync')state.auto_sync={mode:p.mode,courses:p.courses,interval:p.interval};
   else if(p.action!=='canvas_credential')throw Error('Unexpected action');
   return route.fulfill({json:{ok:true}});
  }
  const relative=url.pathname==='/'?'index.html':url.pathname.slice(1),file=path.join(root,relative);
  assert(path.dirname(file)===root,'only product web assets');
  return route.fulfill({path:file,contentType:relative.endsWith('.js')?'application/javascript':relative.endsWith('.css')?'text/css':relative.endsWith('.svg')?'image/svg+xml':'text/html'});
 });
 async function refresh(){await page.evaluate(()=>window.refresh())}
 async function startHeldRefresh(){holdNext=true;await page.evaluate(()=>{window.qaRefresh=refresh();void 0});await page.waitForTimeout(30);assert(held,'state request must be in flight')}
 async function releaseRefresh(){held();await page.evaluate(()=>window.qaRefresh)}
 async function navigate(section){await page.evaluate(s=>location.hash='settings?section='+s,section);await page.waitForSelector(section==='ai'?'#ai-settings-form':'#auto-settings')}
 try{
  await page.goto(base+'/#settings?section=ai');await page.waitForFunction(()=>window.campuskeepPageReady===true);
  await startHeldRefresh();
  await page.locator('[name=enabled]').check();await page.locator('[name=provider]').selectOption('compatible');
  await page.locator('[name=model]').fill('synthetic-draft-model');await page.locator('[name=base_url]').fill('https://model.invalid/v1');
  await page.evaluate(()=>{window.qaSecret=Array.from(crypto.getRandomValues(new Uint8Array(16))).join('-');const f=document.querySelector('#ai-settings-form');f.elements.api_key.value=qaSecret;f.elements.api_key.dispatchEvent(new Event('input',{bubbles:true}));window.qaForm=f;f.elements.model.focus()});
  await releaseRefresh();
  check('in-flight state response preserves actual AI form node, model, endpoint, checkbox and ephemeral key',await page.evaluate(()=>{const f=document.querySelector('#ai-settings-form');return f===qaForm&&f.elements.enabled.checked&&f.elements.provider.value==='compatible'&&f.elements.model.value==='synthetic-draft-model'&&f.elements.base_url.value==='https://model.invalid/v1'&&f.elements.api_key.value===qaSecret&&document.activeElement===f.elements.model}));
  await page.evaluate(()=>{dispatchEvent(new Event('focus'));document.dispatchEvent(new Event('visibilitychange'))});await refresh();
  check('foreground refresh keeps AI draft without sending or persisting it',actions.length===0&&await page.evaluate(()=>document.querySelector('#ai-settings-form')===qaForm&&qaForm.elements.api_key.value===qaSecret));
  // A foreground GET started before Save must not supply stale state after Save.
  await startHeldRefresh();await page.locator('#ai-settings-form [type=submit]').click();await page.waitForTimeout(30);held();
  await page.waitForFunction(()=>document.querySelector('#ai-settings-form')!==qaForm&&S.ai_settings.model==='synthetic-draft-model');
  check('successful save fetches fresh state after older in-flight GET and clears key',await page.evaluate(()=>document.querySelector('#ai-settings-form').elements.api_key.value===''));
  await page.evaluate(()=>window.qaForm=document.querySelector('#ai-settings-form'));await refresh();
  check('saved AI form refreshes normally',await page.evaluate(()=>document.querySelector('#ai-settings-form')!==qaForm));
  await page.locator('[name=model]').fill('submitted-model');holdActionNext=true;await page.locator('#ai-settings-form [type=submit]').click();await page.waitForTimeout(30);assert(heldAction,'save request must be in flight');
  await page.locator('[name=model]').fill('newer-unsaved-model');await page.evaluate(()=>{const f=document.querySelector('#ai-settings-form');f.elements.api_key.value=qaSecret;f.elements.api_key.dispatchEvent(new Event('input',{bubbles:true}));window.qaForm=f});heldAction();
  await page.waitForFunction(()=>S.ai_settings.model==='submitted-model'&&!document.querySelector('#ai-settings-form [type=submit]').disabled);await refresh();
  check('edits made during Save stay dirty and retain their unsent key after older save completes',await page.evaluate(()=>document.querySelector('#ai-settings-form')===qaForm&&qaForm.elements.model.value==='newer-unsaved-model'&&qaForm.elements.api_key.value===qaSecret));
  await page.locator('#ai-settings-form [type=submit]').click();await page.waitForFunction(()=>document.querySelector('#ai-settings-form')!==qaForm);
  check('saving newer edits releases dirty protection and clears the submitted key',await page.evaluate(()=>S.ai_settings.model==='newer-unsaved-model'&&document.querySelector('#ai-settings-form').elements.api_key.value===''));
  await page.locator('[name=model]').fill('retry-draft');failSave=true;await page.locator('#ai-settings-form [type=submit]').click();await page.waitForFunction(()=>document.querySelector('#ai-settings-status').textContent.includes('未能保存'));await refresh();
  check('failed save does not discard non-secret AI edits',await page.locator('[name=model]').inputValue()==='retry-draft');
  await navigate('sync');await page.locator('.canvas-connection details>summary').click();await startHeldRefresh();
  await page.locator('[name=mode][value=periodic]').check();await page.locator('[name=auto_course]').check();await page.locator('[name=interval]').selectOption('60');await page.locator('#auto-settings [name=consent]').check();
  await page.evaluate(()=>{const f=document.querySelector('#canvas-connection-form');f.elements.canvas_token.value=qaSecret;f.elements.canvas_token.dispatchEvent(new Event('input',{bubbles:true}));window.qaAuto=document.querySelector('#auto-settings');window.qaCanvas=f});await releaseRefresh();await refresh();
  check('adjacent automatic-sync and Canvas forms retain draft nodes including unsaved consent and ephemeral token',await page.evaluate(()=>qaAuto===document.querySelector('#auto-settings')&&qaCanvas===document.querySelector('#canvas-connection-form')&&qaAuto.elements.mode.value==='periodic'&&qaAuto.elements.interval.value==='60'&&qaAuto.elements.consent.checked&&qaCanvas.elements.canvas_token.value===qaSecret));
  // Return auto settings to manual before saving; never authorize even a fixture sync.
  await page.locator('[name=mode][value=manual]').check();await page.locator('#auto-settings [type=submit]').click();await page.waitForFunction(()=>document.querySelector('#toast').textContent.includes('检查设置已保存'));
  check('saving adjacent form cannot discard the other dirty secret form',await page.evaluate(()=>qaCanvas===document.querySelector('#canvas-connection-form')&&qaCanvas.elements.canvas_token.value===qaSecret));
  await page.locator('#canvas-connection-form [type=submit]').click();await page.waitForFunction(()=>document.querySelector('#canvas-connection-form')!==qaCanvas);
  check('both successfully saved adjacent forms allow normal fresh rendering',await page.evaluate(()=>!document.querySelector('#content form[data-dirty=true]')&&document.querySelector('[name=canvas_token]').value===''));
  check('no ephemeral credential entered browser persistence',await page.evaluate(()=>!JSON.stringify({...localStorage,...sessionStorage}).includes(qaSecret)));
  check('no external traffic, unexpected actions, or JavaScript errors',external.length===0&&errors.length===0&&actions.every(a=>['ai_settings','configure_auto_sync','canvas_credential'].includes(a)));
  console.log(JSON.stringify({status:'PASS',checks,actions,external_requests:external.length,javascript_errors:errors,scope:'Actual product JS/Chromium DOM; synthetic intercepted state/save, no OS/Canvas/AI requests.'},null,2));
 }finally{await browser.close()}
})().catch(e=>{console.error(e.message);process.exitCode=1});
