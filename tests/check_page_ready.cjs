// Regression: an inactive WebView can suspend every animation-frame callback.
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const source=fs.readFileSync(require('path').join(__dirname,'../src/web/app.js'),'utf8');
const begin=source.indexOf('function pageDidRender()'),end=source.indexOf('\nasync function refresh()',begin);
const messages=[],window={campuskeepPageReady:false,webkit:{messageHandlers:{campuskeepPage:{postMessage:x=>messages.push(x)}}}};
const context=vm.createContext({window,requestAnimationFrame:()=>0});
vm.runInContext(source.slice(begin,end),context);
assert.strictEqual(window.campuskeepPageReady,false);
vm.runInContext('pageDidRender();pageDidRender()',context);
assert.strictEqual(window.campuskeepPageReady,true,'data-backed render must not wait for compositor activity');
assert.deepStrictEqual(messages,['ready'],'one native readiness acknowledgement per page');
console.log('PASS: native readiness while animation frames suspended; no premature or duplicate acknowledgement');
