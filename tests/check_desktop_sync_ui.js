// Focused integration check for fast completion and in-flight button protection.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const controls=new Map(),listeners={};let interval,calls=0,toasts=[],backend,release;
for(const id of ['desktop-controls','desktop-course','desktop-sync-open','desktop-sync-status','freshness','desktop-sync-dialog','desktop-sync-result','desktop-course-summary'])controls.set(id,{close(){this.closed=true}});
const base={available:true,course_scope:[72512,70596],status:'success',mode:'live',finished_at:'2026-10-21T12:00:00Z',last_live_success_at:'2026-10-21T12:00:00Z'};
backend={desktop_sync:{...base},tasks:['old']};
const ctx={console,Date,Set,Number,document:{activeElement:null,getElementById:id=>id==='desktop-consent'?{checked:true}:controls.get(id),querySelectorAll:()=>[],addEventListener:(type,fn)=>listeners[type]=fn},setInterval:fn=>interval=fn,E:String,dt:String,courseOptions:()=>[],course:'',courseLabel:()=>'',route:()=>({q:new URLSearchParams(),page:'tasks'}),location:{hash:'#tasks'},render(){},toast:t=>toasts.push(t),S:structuredClone(backend),
 async refresh(){ctx.S=structuredClone(backend)},async localJSON(){return {response:{ok:true},value:structuredClone(backend)}}};
ctx.api=async body=>{calls++;assert.equal(body.action,'manual_sync');assert.equal(body.consent,true);assert.deepEqual([...body.courses],[72512,70596]);backend={desktop_sync:{...base,message:'完成'},tasks:['new']}};
vm.createContext(ctx);vm.runInContext(fs.readFileSync('src/web/desktop-sync.js','utf8'),ctx);
const submit=()=>listeners.submit({preventDefault(){},target:{id:'desktop-live-form',querySelectorAll:()=>[{value:'72512'},{value:'70596'}]}});
const tick=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
 submit();await tick();assert.equal(calls,1);assert.equal(toasts.length,1);assert.deepEqual(ctx.S.tasks,['new']);assert.match(controls.get('desktop-sync-status').textContent,/更新完成/);
 ctx.api=async()=>{calls++;await new Promise(resolve=>release=resolve)};
 backend={desktop_sync:{...base,status:'running',selected_courses:[72512,70596]},tasks:['new']};
 submit();submit();assert.equal(calls,2);release();await tick();assert.equal(controls.get('desktop-sync-open').disabled,true);
 backend={desktop_sync:{...base,status:'failed',message:'失败，旧资料保留'},tasks:['new']};
 await interval();assert.equal(controls.get('desktop-sync-open').disabled,false);assert.match(controls.get('desktop-sync-status').textContent,/更新失败/);assert.deepEqual(ctx.S.tasks,['new']);assert.equal(toasts.at(-1),'失败，旧资料保留');
 console.log('PASS: fast completion refresh, pending double-click prevention, failure display and retained data');
})().catch(error=>{console.error(error);process.exitCode=1});
