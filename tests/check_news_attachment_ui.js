'use strict';
const fs=require('fs'),vm=require('vm'),assert=require('assert'),path=require('path');
const root=path.resolve(__dirname,'..'),element={innerHTML:'',textContent:'',style:{},addEventListener(){}};
const sandbox={Date,URLSearchParams,console,document:{querySelector(){return element},querySelectorAll(){return []},getElementById(){return null},addEventListener(){}},window:{addEventListener(){}},location:{hash:'#news'},setInterval(){},setTimeout(){},clearTimeout(){},fetch(){return new Promise(()=>{})}};
vm.createContext(sandbox);vm.runInContext(fs.readFileSync(path.join(root,'src/web/app.js'),'utf8'),sandbox);
let checks=0;
for(const [kind,policy] of [['announcements',{category:'routine',evidence:[]}],['announcements',null],['assignments',{category:'routine',evidence:[]}]]){
 const item={id:'notice-fixture',key:'course_1/'+kind+'/1',scope:'course_1',kind,title:'One attachment',course:'DEMO1001',policy,changed_fields:[],read:false,observed_at:new Date().toISOString(),local_files:{status:'CURRENT_ATTACHMENTS',course_scope:'course_1',entries:[{key:'only-file',scope:'course_1',name:'One verified local attachment',status:'AVAILABLE'}]}};
 for(const section of ['news','announcements']){
  sandbox.fixture={news:section==='news'?[item]:[],announcements:section==='announcements'?[item]:[],courses:[],news_status:{status:'AVAILABLE'}};
  vm.runInContext('S=fixture;renderNews()',sandbox);
  assert.equal((element.innerHTML.match(/data-local-file-key="only-file"/g)||[]).length,1,kind+' '+Boolean(policy)+' '+section+' attachment appears once');
  assert.equal((element.innerHTML.match(/data-action="open_local_file"/g)||[]).length,1,'Available action retained exactly once');checks+=2;
 }
}
console.log(JSON.stringify({tests:checks,passed:checks,network_attempts:0,scope:'Actual app.js synthetic News VM. Announcement policy/no-policy and non-announcement each tested in changes and announcement sections.'}));
