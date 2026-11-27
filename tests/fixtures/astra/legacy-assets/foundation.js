'use strict';

async function prepareCanvasAccess(form){
 const dialog=form.closest('dialog'),confirmed=JSON.stringify([...new FormData(form)]);
 if(['beta','stable'].includes(S.application?.channel))await api({action:'prepare_canvas_access',confirm:true});
 // Permission preparation is asynchronous. Cancel, replacement or changed
 // consent/course selection must not authorize the captured network request.
 if(!form.isConnected||!dialog?.open||form.dataset.cancelled==='true')return false;
 if(JSON.stringify([...new FormData(form)])!==confirmed)throw Error('canvas_operation_changed');
 return true;
}
function canvasAccessMessage(error){
 return ({credential_access_denied:'钥匙串访问未获允许。已有课程和文件保留，可再次点击授权。',credential_access_cancelled:'已取消授权，未连接 Canvas。可再次点击继续。',credential_missing:'未找到 Canvas 连接。请在“设置 → 同步”选择已有连接或保存新凭据。',credential_authorization_pending:'请先完成当前 macOS 授权，不会再打开第二个提示。'})[error.message]||'需要 macOS 允许访问 Canvas 连接。点击下方按钮，在系统提示中选择“允许”后继续；无需复制 Token。';
}
function showCanvasAccessRecovery(form,error){
 const status=form.querySelector('#modal-error');status.innerHTML=`<p>${E(canvasAccessMessage(error))}</p><button type="button" data-authorize-canvas>允许访问并继续</button>`;
}
document.addEventListener('click',async event=>{
 const button=event.target.closest('#authorize-canvas-access,[data-authorize-canvas]');if(!button)return;
 const form=button.closest('form'),status=form?.querySelector('#modal-error')||$('#canvas-access-status');
 button.disabled=true;status?.setAttribute('aria-busy','true');
 try{
  await api({action:'authorize_canvas_access',confirm:true});
  if(form?.isConnected&&form.closest('dialog')?.open&&form.dataset.cancelled!=='true'){form.requestSubmit()}
  else if(button.isConnected){if(status)status.textContent='本次已允许访问。可继续同步或获取文件。'}
 }catch(error){
  if(form?.isConnected)showCanvasAccessRecovery(form,error);
  else if(status?.isConnected)status.textContent=canvasAccessMessage(error);
 }finally{status?.removeAttribute('aria-busy');if(button.isConnected)button.disabled=false}
});


function canvasConnectionSettings(){
 if(!['beta','stable'].includes(S.application?.channel))return '';
 if(S.desktop_sync?.available===false)return `<section class="settings-group"><h3>连接 Canvas</h3><form id="canvas-setup-form"><label class="field">Canvas 地址<input type="url" name="origin" value="https://canvas.cityu.edu.hk" required aria-label="Canvas 地址"></label><p>先保存学校的 Canvas 地址，再选择本机已有连接或保存凭据。课程与个人计划继续留在本机；此步骤不联网。</p><button class="primary" type="submit">保存 Canvas 地址</button><p class="form-status" role="status"></p></form></section>`;
 const saved=S.desktop_sync?.connection?.status==='saved' , reused=S.desktop_sync?.connection?.source==='existing_campuskeep';
 return `<section class="settings-group canvas-connection"><h3>本机 Canvas 连接</h3><p class="meta">${E(S.desktop_sync?.origin||'尚未配置来源')} · ${saved?(reused?'已选择本机已有的 CampusKeep 连接':'此通道已保存凭据'):'此通道尚未保存凭据'}</p><button type="button" id="reuse-canvas-connection">使用已有 CampusKeep 连接</button><p id="reuse-canvas-status" role="status"></p><div class="actions"><button type="button" id="authorize-canvas-access">允许访问 Canvas 连接</button><span id="canvas-access-status" role="status">${S.desktop_sync?.connection?.access==='ready'?'本次已允许访问':''}</span></div><details><summary>更换 Canvas 凭据</summary><form id="canvas-connection-form"><label class="field">Canvas Token<input type="password" name="canvas_token" aria-label="Canvas Token" autocomplete="new-password" required maxlength="8192" placeholder="只在本机输入，不要粘贴到聊天"></label><button class="primary" type="submit">保存 Canvas 连接</button><p class="form-status" role="status"></p></form></details></section>`;
}

document.addEventListener('click',async event=>{
 const button=event.target.closest('#reuse-canvas-connection');if(!button)return;
 button.disabled=true;
 try{await api({action:'reuse_canvas_connection',confirm:true});await refresh();toast('已选择已有连接；选择课程并同意后才会读取 Canvas。')}
 catch{document.getElementById('reuse-canvas-status').textContent='未找到可用的已有连接，或钥匙串暂不可访问。可继续使用缓存。'}
 finally{if(button.isConnected)button.disabled=false}
});

document.addEventListener('submit',async event=>{
 const form=event.target;
 if(form.id==='canvas-setup-form'){
  event.preventDefault();event.stopImmediatePropagation();const button=form.querySelector('button');button.disabled=true;
  try{await api({action:'setup_canvas',origin:form.elements.origin.value,confirm:true});await refresh();toast('Canvas 地址已保存，尚未联网。请选择已有连接。')}
  catch{form.querySelector('.form-status').textContent='请填写完整的 HTTPS Canvas 地址，不包含路径或登录信息；已有工作区不会更换来源。'}
  finally{if(button.isConnected)button.disabled=false}return;
 }
 if(form.id!=='canvas-connection-form')return;
 event.preventDefault();event.stopImmediatePropagation();
 const button=form.querySelector('button'),input=form.elements.canvas_token,revision=form.dataset.editRevision;
 button.disabled=true;
 try{
  await api({action:'canvas_credential',token:input.value});if(form.dataset.editRevision===revision)input.value='';
  await refreshSavedSettings(form,revision);toast('Canvas 连接已保存在本机；尚未连接或验证。');
 }catch{
  input.value='';form.querySelector('.form-status').textContent='未能保存。请核对输入或本机钥匙串权限后重试；已有资料保留。';
 }finally{if(button.isConnected)button.disabled=false}
},true);

function applicationAbout(appearance){
 const app=S.application||{}, beta=app.channel==='beta', name=beta?'CampusKeep Beta':'CampusKeep';
 return `<h2>${name}</h2><p>课程、作业和资料，在本机清楚保存。</p><div class="settings-group">${settingRow('版本','长期使用同一个工作区；更新应用后保留个人进度。',E(app.version||'开发版本'))}${settingRow('本机资料','课程缓存、个人计划、备注与已下载文件保存在应用之外。',beta?'独立的 Beta 工作区':'独立的学习工作区')}${settingRow('Canvas 连接','只读更新；同步前由你选择课程并同意。','不修改 Canvas')}${settingRow('备份与升级','升级前保留完整备份，可恢复到之前的状态。','旧版 App 与原始数据保留')}</div><details class="observation-details"><summary>关于与诊断</summary><p class="meta">CampusKeep 是独立的学生工具。Canvas 状态记录最近成功读取的结果；个人进度由你管理。当前构建只用于本机测试。</p><dl><dt>数据位置</dt><dd class="data-location">${E(app.data_root||'当前独立工作区')}</dd><dt>构建</dt><dd>${E((app.commit||'source').slice(0,12))} · ${E(app.built_at||'本地源码')}</dd></dl><pre>${E(JSON.stringify({channel:app.channel,sync:S.desktop_sync?.status,observed:S.desktop_sync?.last_live_success_at,submission_known:tasks().filter(t=>t.canvas_status&&t.canvas_status.state!=='unknown').length,submission_unknown:tasks().filter(t=>t.canvas_status?.state==='unknown').length,files:S.local_files?.status,appearance},null,2))}</pre></details>`;
}

function fileMatches(file,search=query){const c=courseRecord(file),aliases=[file,...(file.source_aliases||[])],text=[rawCode(file),rawCode(c),courseName(c),c.term?.name,scope(c),file.file_id,...aliases.flatMap(f=>[f.name,f.filename,f.folder_path,...(f.reference_sources||[]).map(s=>s.title)]),...(file.reference_sources||[]).map(s=>s.title),...(file.related_tasks||[]).map(t=>t.title)].join(' ').toLowerCase();return search.toLowerCase().trim().split(/\s+/).every(word=>text.includes(word))}

function sourceContextSummary(){
 const rows=tasks().filter(t=>t.kind==='canvas'),r=S.desktop_sync||{},times=rows.map(t=>ts(t.canvas_status?.observed_at||t.date_observed_at)).filter(x=>x!==null);
 const current=rows.length&&rows.every(t=>t.source_verified&&sourceClaimCurrent(t));
 const mode=navigator.onLine===false?'离线缓存':current?'已保存的 Canvas 记录':'本机缓存 · 非实时';
 const result=({running:'更新中',failed:'更新失败',partial:'部分更新',interrupted:'更新中断'})[r.status];
 const at=times.length?date(Math.min(...times)/1000):r.last_live_success_at?date(r.last_live_success_at):'来源时间未确认';
 return [mode,at,result].filter(Boolean).join(' · ');
}
function renderSourceContext(){
 if(!S)return;
 let node=$('#source-context');if(!node){node=document.createElement('section');node.id='source-context';node.className='source-context';document.querySelector('main > header').after(node)}
 node.innerHTML=`<details><summary>${E(sourceContextSummary())}</summary><p>提交、正式日期与要求均为已保存的来源记录。仅成功读取且身份、完整性和适用性证明齐备的数据可用于当前判断。</p><div class="source-proof-list">${courses().map(c=>{const rows=tasks().filter(t=>scope(t)===scope(c)&&t.kind==='canvas'),times=rows.map(t=>ts(t.canvas_status?.observed_at)).filter(x=>x!==null);return `<p><b>${courseLabel(c)}</b> · ${times.length?fullDate(Math.min(...times)/1000):'尚无可确认的读取时间'} · ${rows.filter(t=>t.source_verified).length}/${rows.length} 项有适用性证明${rows.some(t=>!t.canvas_status?.current)?' · 需重新同步':''}</p>`}).join('')}</div><a href="#settings?section=sync">连接与同步设置 →</a></details>${S.auto_sync?.mode==='manual'?'<a href="#settings?section=sync" class="auto-enable-link">开启自动检查 →</a>':''}`;
}
function workspaceWelcome(){return ''}
// Connectivity events are hints only. Never probe Canvas or retry on recovery.
window.addEventListener('offline',()=>{if(S)renderSourceContext()});
window.addEventListener('online',()=>{if(S)renderSourceContext()});

function taskContextHelp(task){
 return `<details class="context-help"><summary>提交记录、个人进度和日期有什么区别？</summary><p>Canvas 的已提交或已评分是老师收到作业的记录。个人完成由你决定；已提交后仍可继续自己的复习或修改计划。</p><p>Canvas 截止日期来自课程。个人目标只安排自己的学习时间，不能延长课程截止或重新开放提交入口。</p><p>已获取的附件可以离线打开。AI 整理是可选功能，只在你预览并确认后发送本次所选的正文和 PDF 文字。</p></details>`;
}

let legacyPreview=null,legacyChoices={},legacyFilter='choices',legacyBusy=false,legacyMessage='';
const legacyStatusNames={'safe-new':'可新增','conflict':'需要选择','already-present':'已存在','unidentified':'暂不导入'};
function legacyValue(value,label=''){
 if(value===null||value===undefined||value==='')return '未设置';
 if(typeof value==='number'&&/日期|提醒|稍后/.test(label))return fullDate(value);
 if(typeof value==='boolean')return value?'是':'否';
 if(typeof value==='object')return Array.isArray(value)?value.join('、'):JSON.stringify(value);
 return ({todo:'待处理',doing:'进行中',waiting:'稍后处理',done:'个人已完成',archived:'已归档',off:'关闭提醒',custom:'自定义提醒'})[value]||String(value);
}
function legacyResult(){
 const result=S.legacy_import_status;if(!result?.receipt_id)return '';
 return `<div class="notice ${result.status==='applied'?'good':''}" role="status">${result.status==='applied'?`上次导入已保存 ${result.changed} 项个人记录。`:'上次导入已撤销，原有个人计划已恢复。'}${result.status==='applied'?` <button data-legacy-undo="${E(result.receipt_id)}">撤销这次导入</button>`:''}<small>${date(result.at)}${result.backup_available?' · 导入前备份已保留':''}</small></div>`;
}
function legacyRecord(record){
 const selectable=record.allowed_actions?.includes('use_source'),selected=legacyChoices[record.id]==='use_source';
 return `<article class="legacy-record ${record.status}"><div class="legacy-record-title"><div><b>${E(record.title)}</b><p class="meta">${E(record.course)} · ${E(record.source_label)}</p></div><span class="badge">${legacyStatusNames[record.status]}</span></div>${record.reason?`<p class="meta">${E(record.reason.split(' / ')[0])}</p>`:''}${record.changes?.length?`<details ${record.status==='conflict'?'open':''}><summary>查看合并后的变化</summary><div class="legacy-diff"><div class="legacy-diff-head"><b>个人内容</b><b>当前 Beta</b><b>选择旧版后的结果</b></div>${record.changes.map(change=>`<div><span>${E(change.label.split(' / ')[0])}</span><span>${E(legacyValue(change.before,change.label))}</span><span>${E(legacyValue(change.after,change.label))}</span></div>`).join('')}</div></details>`:''}${selectable?`<label class="field legacy-choice">本项处理<select data-legacy-choice="${E(record.id)}" aria-label="${E(record.title)}的导入选择"><option value="keep_beta" ${selected?'':'selected'}>${record.status==='safe-new'?'暂不添加，保留 Beta':'保留 Beta 内容'}</option><option value="use_source" ${selected?'selected':''}>${record.status==='safe-new'?'添加这项旧记录':'使用此来源的个人内容'}</option></select></label>`:''}</article>`;
}
function settingsData(){
 const preview=legacyPreview,counts=preview?.counts||{},selected=Object.values(legacyChoices).filter(v=>v==='use_source').length;
 const records=(preview?.records||[]).filter(r=>legacyFilter==='all'||legacyFilter==='choices'&&['safe-new','conflict'].includes(r.status)||r.status===legacyFilter);
 return `<h2>数据与备份</h2><p>本机课程缓存与个人计划在更新 App 后继续保留。</p><div class="settings-group">${settingRow('升级与恢复','更新前保留完整备份；前一版 Beta 可回退。','旧 App 与原始数据保留')}${settingRow('从旧版导入','先看差异，再选择要带入 Beta 的个人计划。','<button id="legacy-preview" '+(legacyBusy?'disabled':'')+'>'+(legacyBusy?'正在读取旧记录…':preview?'重新预览':'从旧版导入')+'</button>')}</div>${legacyResult()}${legacyMessage?`<p class="notice" role="status">${E(legacyMessage)}</p>`:''}${!preview?'<p class="meta">检查原 CampusKeep、CityU Study 和 RC5.3.1。旧数据只读，预览不会把任务导入 Beta。</p>':`<section class="legacy-preview"><h3>1 · 查看来源</h3><div class="legacy-sources">${preview.sources.map(source=>`<div><b>${E(source.label.split(' / ')[0])}</b><p>${source.readable?`${source.task_count} 条任务关联 · ${source.counts['safe-new']} 可新增 · ${source.counts.conflict} 需选择` :E(source.errors?.[0]?.split(' / ')[0]||'无法读取')}</p>${source.readable?`<small>${source.counts['already-present']} 已存在 · ${source.counts.unidentified} 暂不导入</small>`:''}</div>`).join('')}</div><p class="meta">旧系统提醒关联没有可确认的个人进度，不会转成新任务。同一任务可能在多个来源出现，实际导入会去重。</p><h3 class="legacy-step">2 · 比较差异并选择</h3><div class="legacy-toolbar"><div class="segmented" aria-label="导入预览范围">${[['choices','可处理'],['conflict','冲突'],['unidentified','暂不导入'],['all','全部']].map(([v,l])=>`<button data-legacy-filter="${v}" class="${legacyFilter===v?'selected':''}">${l}${v==='conflict'?` ${counts.conflict||0}`:''}</button>`).join('')}</div><button id="legacy-select-safe" ${counts['safe-new']?'':'disabled'}>选择全部可安全新增项</button></div><div class="legacy-apply-bar"><p>已选择 ${selected} 条来源记录。只有你选中的个人内容会保存；旧工作区保留。</p><div class="actions"><button id="legacy-review" class="primary" ${selected?'':'disabled'}>3 · 预览并导入</button><button id="legacy-cancel">取消导入</button></div></div><div class="legacy-records">${records.length?records.map(legacyRecord).join(''):empty('这一类没有记录','可切换查看其他来源和差异。')}</div></section>`}<details class="context-help"><summary>导入与撤销如何保护我的数据？</summary><p>根据课程、来源和原始任务身份匹配，名称相同不会自动合并。冲突默认保留 Beta，你可以逐项比较再选择。</p><p>保存前创建本机备份。导入会保留没有冲突的现有内容；随后可撤销。已经再次编辑的记录会被保护，请重新预览处理。</p></details>`;
}
function legacyReview(){
 const selected=(legacyPreview?.records||[]).filter(r=>legacyChoices[r.id]==='use_source');if(!selected.length)return;
 const modal=$('#modal');modal.innerHTML=`<h2>确认合并后的个人计划</h2><p>以下 ${selected.length} 条来源记录将带入 Beta。同一任务只保存一份；没有选中的内容保留当前状态。</p><div class="legacy-confirm-rows">${selected.map(r=>`<article><b>${E(r.title)}</b><p class="meta">${E(r.source_label)}</p>${r.changes.map(c=>`<p>${E(c.label.split(' / ')[0])}：${E(legacyValue(c.after,c.label))}</p>`).join('')}</article>`).join('')}</div><p>保存前会建立备份，可在此页撤销本次导入。旧版数据不会被改写。</p><div class="actions"><button id="legacy-confirm" class="primary">确认并导入所选内容</button><button data-close-modal>返回预览</button></div><p id="legacy-error" role="status"></p>`;modal.showModal();
}
function legacyError(error){
 const code=error.message||'';return /changed/.test(code)?'预览后记录发生了变化，已保留当前内容。请重新预览再选择。':/choose_one_source/.test(code)?'同一任务选择了不同来源，请为这项任务保留一个来源。':/undo_conflict/.test(code)?'导入后已有新的编辑，当前内容已保护。请重新预览处理。':'操作未完成，当前计划与旧数据均保留。请重新预览后重试。';
}
document.addEventListener('change',event=>{
 const id=event.target.dataset.legacyChoice;if(!id)return;
 legacyChoices[id]=event.target.value;
 if(event.target.value==='use_source'){
  const record=legacyPreview.records.find(r=>r.id===id);
  if(record.identity_group)for(const other of legacyPreview.records)if(other.id!==id&&other.identity_group===record.identity_group)legacyChoices[other.id]='keep_beta';
 }
 render();document.querySelector(`[data-legacy-choice="${id}"]`)?.focus();
});
document.addEventListener('click',async event=>{
 const button=event.target.closest('button');if(!button)return;
 if(button.id==='dismiss-welcome'){await api({action:'workspace_preferences',welcome_dismissed:true});await refresh();return}
 if(button.dataset.legacyFilter){legacyFilter=button.dataset.legacyFilter;render();return}
 if(button.id==='legacy-select-safe'){for(const record of legacyPreview.records)if(record.status==='safe-new')legacyChoices[record.id]='use_source';render();return}
 if(button.id==='legacy-cancel'){legacyPreview=null;legacyChoices={};legacyMessage='已取消，本次没有导入内容。';render();return}
 if(button.id==='legacy-review'){legacyReview();return}
 if(button.id!=='legacy-preview'&&button.id!=='legacy-confirm'&&!button.dataset.legacyUndo)return;
 if(legacyBusy)return;legacyBusy=true;button.disabled=true;
 try{
  if(button.id==='legacy-preview'){const response=await api({action:'legacy_import_preview'});legacyPreview=response.preview;legacyChoices={};legacyFilter='choices';legacyMessage='预览已完成，尚未导入。';}
  else if(button.id==='legacy-confirm'){const response=await api({action:'legacy_import_apply',snapshot_id:legacyPreview.snapshot_id,choices:legacyChoices,confirm:true});$('#modal').close();legacyPreview=null;legacyChoices={};legacyMessage=`已保存 ${response.result.changed} 项个人记录，可撤销本次导入。`;await refresh();}
  else{await api({action:'legacy_import_undo',receipt_id:button.dataset.legacyUndo});legacyPreview=null;legacyChoices={};legacyMessage='已撤销导入。';await refresh();}
 }catch(error){legacyMessage=legacyError(error);if($('#legacy-error'))$('#legacy-error').textContent=legacyMessage;}
 finally{legacyBusy=false;if(button.isConnected)button.disabled=false;render();}
});


// Dynamic course identity and searchable navigation, shared by every page.
let courseSearch='';
function courseSearchMatches(c){return !courseSearch||[rawCode(c),courseName(c),c.term?.name,scope(c)].join(' ').toLowerCase().includes(courseSearch.toLowerCase())}
function renderCourseNav(){
 const nav=$('#course-nav'),r=route();nav.innerHTML=courses().filter(courseSearchMatches).map(c=>`<a href="#course?id=${E(scope(c))}" title="${courseFullLabel(c)}" aria-label="${courseFullLabel(c)}" class="${r.page==='course'&&course===scope(c)?'active':''}" ${r.page==='course'&&course===scope(c)?'aria-current="page"':''}><span class="course-dot"></span><span>${courseLabel(c)}</span></a>`).join('');
 const input=$('#course-search');input.hidden=courses().length<=6;if(document.activeElement!==input)input.value=courseSearch;
}
function showCourseManager(){
 const r=S.desktop_sync,m=$('#modal');m.innerHTML=`<h2>我的课程</h2><form id="course-selection-form"><input type="search" id="catalog-search" placeholder="搜索课程、学期或 ID" aria-label="搜索可选课程"><fieldset class="course-picker"><legend>选择要显示的课程</legend>${r.course_catalog.map(c=>`<label data-course-choice data-match="${E([c.code,c.name,c.term?.name,c.id].join(' ').toLowerCase())}"><input type="checkbox" name="selected_course" value="${c.id}" ${r.course_scope.includes(c.id)?'checked':''}><span><b>${E(c.code)}</b><small>${E(c.name)} · ${E(c.term?.name||'学期未提供')} · ID ${c.id}${c.workflow_state==='completed'?' · 已结束':''}</small></span></label>`).join('')||'<p>尚未发现课程。连接 Canvas 后查找可用课程。</p>'}</fieldset><div class="actions"><button class="primary" type="submit">保存课程选择</button><button type="button" data-close-modal>关闭</button></div><p id="modal-error" role="status"></p></form><details class="course-discovery" ${r.course_catalog.length?'':'open'}><summary>查找新增或其他学期课程</summary><form id="course-discovery-form"><label class="consent"><input type="checkbox" name="consent" required>同意本次连接 Canvas 读取我的课程列表</label><button type="submit" ${!r.available||r.status==='running'?'disabled':''}>查找 Canvas 课程</button><p class="form-status" role="status"></p></form></details>`;m.showModal();
}
document.addEventListener('input',e=>{
 if(e.target.hasAttribute('data-course-search')){courseSearch=e.target.value;renderCourseNav();const grid=$('#home-courses');if(grid)grid.innerHTML=courseCards()}
 if(e.target.id==='catalog-search'){const q=e.target.value.toLowerCase();document.querySelectorAll('[data-course-choice]').forEach(n=>n.hidden=!n.dataset.match.includes(q))}
});
document.addEventListener('click',e=>{if(e.target.closest('#manage-courses'))showCourseManager()});
document.addEventListener('submit',async e=>{
 const f=e.target;if(!['course-selection-form','course-discovery-form'].includes(f.id))return;e.preventDefault();e.stopImmediatePropagation();const button=f.querySelector('[type=submit]');button.disabled=true;
 try{
  if(f.id==='course-selection-form'){await api({action:'select_courses',courses:new FormData(f).getAll('selected_course').map(Number)});$('#modal').close();await refresh();toast('课程选择已保存')}
  else{if(!await prepareCanvasAccess(f))return;await api({action:'discover_courses',consent:new FormData(f).get('consent')==='on'});f.querySelector('.form-status').textContent='正在查找课程…';let remaining=620;while(remaining--){await new Promise(resolve=>setTimeout(resolve,1000));const {value}=await localJSON('/api/state');S=value;if(value.desktop_sync.status!=='running'){if(value.desktop_sync.status==='success'){await refresh();showCourseManager()}else f.querySelector('.form-status').textContent=value.desktop_sync.message;break}}}
 }catch(error){const status=f.querySelector('#modal-error,.form-status');status.textContent=canvasAccessMessage(error)}finally{if(button.isConnected)button.disabled=false}
},true);
