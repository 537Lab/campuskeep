'use strict';
// Offline harness. Legacy assets are byte-identical to the fixed Beta.
const NativeDate=Date, fixedNow=NativeDate.parse(FIXTURE.fixture_metadata.clock);
window.Date=class extends NativeDate{constructor(...a){super(...(a.length?a:[fixedNow]))}static now(){return fixedNow}};
window.LEGACY_STATE=structuredClone(FIXTURE);window.LEGACY_WRITES=[];
window.fetch=async function(url,opts={}){
 const p=String(url);if(p.endsWith('/api/state'))return new Response(JSON.stringify(LEGACY_STATE),{status:200,headers:{'Content-Type':'application/json'}});
 if(p.endsWith('/api/action')){const b=JSON.parse(opts.body||'{}');LEGACY_WRITES.push(b);if(b.action==='task'){const t=LEGACY_STATE.tasks.find(t=>t.key===b.key);Object.assign(t,b.patch);t.inbox_group=t.status==='done'?'complete':t.status==='archived'?'history':t.status==='doing'?'doing':'needs'}else if(b.action==='workspace_preferences')Object.assign(LEGACY_STATE.workspace_preferences,b);else return new Response(JSON.stringify({error:'offline_review_no_side_effect'}),{status:409});return new Response(JSON.stringify({ok:true}),{status:200})}
 return new Response(JSON.stringify({error:'offline_review_no_network'}),{status:403});
};
document.addEventListener('click',e=>{const a=e.target.closest('a[href^="http"]');if(a){e.preventDefault();alert('旧界面对照：原型不连接真实 Canvas。')}},true);
