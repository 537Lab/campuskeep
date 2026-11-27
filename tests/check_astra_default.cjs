'use strict';
// Candidate default routing contract / 候选默认布局与显式回退。
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync(require('node:path').join(__dirname,'../src/web/astra.js'),'utf8');
const preamble=source.slice(0,source.indexOf('let astraView='));
for(const [search,expected] of [['',true],['?other=1',true],['?ux=astra',true],['?ux=legacy',false],['?ux=preview',false],['?ux=',false]]){
 const result=vm.runInNewContext(preamble+'\nastraEnabled()',{URLSearchParams,location:{search}});
 assert.equal(result,expected,`layout for ${search||'(no query)'}`);
 console.log('PASS',search||'(no query)',expected?'Astra':'Legacy');
}
