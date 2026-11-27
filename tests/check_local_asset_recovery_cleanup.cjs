// Execute the actual runner finalizer in an isolated VM; no browser/fixture starts.
'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'check_local_asset_recovery.cjs'),'utf8');
const matched=source.match(/\n finally\{([\s\S]*)\n \}\n\}\)\(\);/);
assert(matched,'runner finalizer must be extracted from current source');
async function runFinalizer({closeFails=false,killFails=false,resultWriteFails=false,originalFailure=false}={}){
 const calls={close:0,kill:0},writes=new Map(),summaries=[];
 const server={pid:424242,exitCode:null,signalCode:null,
  kill(){calls.kill++;if(killFails)throw Error('fixture-kill-rejected');this.signalCode='SIGTERM'},
  once(event,callback){assert.equal(event,'exit');queueMicrotask(callback)}};
 const context={browser:{async close(){calls.close++;if(closeFails)throw Error('browser-close-rejected')}},server,
  browserClosed:false,hashes:()=>({input:'same'}),startHashes:{input:'same'},
  error:originalFailure?Error('original-case-failure'):undefined,
  scenario:'retry',checks:[],events:[],before:{},after:{},driverRequests:2,stateRequests:2,
  out:'/synthetic-output-only',stderr:'fixture diagnostic',path,JSON,Error,Promise,setTimeout,clearTimeout,
  fs:{writeFileSync(filename,value){if(resultWriteFails&&path.basename(filename)==='result.json')throw Error('receipt-write-rejected');writes.set(path.basename(filename),String(value))}},
  console:{log(value){summaries.push(JSON.parse(value))}},process:{exitCode:0}};
 let unhandled;
 try{await vm.runInNewContext('(async()=>{'+matched[1]+'})()',context)}catch(e){unhandled=e}
 return {calls,writes,summaries,unhandled,exit:context.process.exitCode,
  receipt:writes.has('result.json')?JSON.parse(writes.get('result.json')):null};
}

test('browser close rejection still terminates fixture and preserves original FAIL receipt',async()=>{
 const r=await runFinalizer({closeFails:true,originalFailure:true});
 assert.equal(r.unhandled,undefined,'cleanup rejection must be contained');
 assert.equal(r.calls.kill,1,'fixture cleanup must not be skipped');
 assert.equal(r.exit,1);assert.equal(r.receipt.status,'FAIL');
 assert.match(r.receipt.error,/original-case-failure/,'first failure must not be replaced');
 assert(r.receipt.cleanup.errors.some(e=>e.stage==='browser_close'&&e.message.includes('browser-close-rejected')));
 assert.equal(r.receipt.cleanup.browserClosed,false);
});

test('fixture termination rejection still emits FAIL and nonzero',async()=>{
 const r=await runFinalizer({killFails:true});
 assert.equal(r.unhandled,undefined);assert.equal(r.calls.close,1);assert.equal(r.calls.kill,1);
 assert.equal(r.exit,1);assert.equal(r.receipt.status,'FAIL');
 assert(r.receipt.cleanup.errors.some(e=>e.stage==='fixture_termination'));
});

test('unwritable result never prints PASS and exits nonzero',async()=>{
 const r=await runFinalizer({resultWriteFails:true});
 assert.equal(r.unhandled,undefined);assert.equal(r.calls.close,1);assert.equal(r.calls.kill,1);
 assert.equal(r.receipt,null);assert.equal(r.exit,1);
 assert.equal(r.summaries.length,1);assert.equal(r.summaries[0].status,'FAIL');
 assert(r.summaries[0].cleanupErrors.some(e=>e.stage==='write_result'));
});

test('normal cleanup completes before a PASS receipt',async()=>{
 const r=await runFinalizer();
 assert.equal(r.unhandled,undefined);assert.equal(r.calls.close,1);assert.equal(r.calls.kill,1);
 assert.equal(r.exit,0);assert.equal(r.receipt.status,'PASS');
 assert.equal(r.receipt.cleanup.browserClosed,true);assert.equal(r.receipt.cleanup.serverSignal,'SIGTERM');
 assert.deepEqual(r.receipt.cleanup.errors,[]);
});
