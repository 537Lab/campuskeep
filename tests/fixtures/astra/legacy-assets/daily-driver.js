 'use strict';
const taskStatusLabels={todo:'待处理',doing:'进行中',waiting:'稍后处理',done:'个人已完成',archived:'已归档'};
let batchMode=false,selectedTasks=new Set(),lastFinishedAt=null,autoTickBusy=false,contextFile='',fileMode='library',filePage=0,newsUnreadOnly=false,drawerReturnKey='',contextTaskKey='';
const activeTask=t=>['todo','doing'].includes(t.status)&&(!t.canvas_status?.resolved||t.personal_work_remaining);
const localDateInput=x=>x?new Date(x*1000-new Date(x*1000).getTimezoneOffset()*60000).toISOString().slice(0,16):'';
let waitingDateFilter='all',taskGrouping='course';
const planTime=t=>ts(t.due_at);
const pastTarget=t=>activeTask(t)&&isPersonal(t)&&planTime(t)!==null&&planTime(t)<Date.now();
const referenceTime=t=>ts(t.source_due_at);
const oldReference=t=>referenceTime(t)!==null&&referenceTime(t)<Date.now();
const taskTarget=t=>t.personal_due??(t.kind==='manual'?t.due_epoch:null);
function taskDate(t){
 const target=taskTarget(t);
 if(t.kind==='manual')return target?`<span>${date(target)}<small>个人目标</small></span>`:'未设个人目标';
 return `<span class="official-date">${canvasDateFact(t).text}<small>${canvasDateFact(t).label}</small></span>${target?`<span class="personal-date">${date(target)}<small>个人目标</small></span>`:''}`;
}
function planSummary(t){return `${t.canvas_status?canvasSubmissionLabel(t)+(t.canvas_status.missing===true&&!t.canvas_status.received?(sourceClaimCurrent(t)?' · 缺交':' · 上次标记缺交'):'')+' · ':''}${t.personal_due?'个人目标 '+fullDate(t.personal_due):t.kind==='manual'?'未设个人目标':canvasDateFact(t,true).label+' '+canvasDateFact(t,true).text}`}
function visibleTasks(){return tasks().filter(matches).filter(t=>t.inbox_group===taskFilter)}
let undoPending=false;
function undoBlocked(u){return savingTask||undoPending||($('#task-edit')?.dataset.dirty==='true'&&Object.hasOwn(u.before||{},drawer?.key))}
function undoDescription(u){const keys=Object.keys(u.before||{}),title=tasks().find(t=>t.key===keys[0])?.title;return u.after?`保存「${title||'个人计划'}」`:`${taskStatusLabels[u.status]||'整理'} ${keys.length} 项`}
function undoBar(){const u=S.undo_batch;return u?.id?`<div class="undo-bar">${E(undoDescription(u))} · ${date(u.at)} <button data-undo="${E(u.id)}" ${undoBlocked(u)?'disabled':''} title="${undoBlocked(u)?'当前任务有未保存修改或操作正在进行':'仅撤销这次已保存操作'}">${u.after?'撤销这次保存':'撤销这次整理'}</button></div>`:''}
function updateUndoControls(){
 document.querySelectorAll('.undo-bar').forEach(n=>{
  if(!S.undo_batch?.id&&$('#task-edit')?.dataset.dirty==='true'&&n.closest('.drawer')){
   // Removing the receipt can clamp a bottom-of-drawer viewport and move the
   // live draft. Retain its geometry until explicit save clears the draft.
   n.style.minHeight=n.getBoundingClientRect().height+'px';n.textContent='当前草稿尚未保存';
  }else n.outerHTML=undoBar();
 });
 const form=$('#task-edit');if(form){if(S.undo_batch?.id&&!form.parentElement.querySelector('.undo-bar'))form.insertAdjacentHTML('afterend',undoBar());form.querySelector('[type=submit]').disabled=savingTask||undoPending}
}
async function refreshUndoReceipt(){
 // A save may finish after more typing. Read its receipt without replacing
 // or serializing the newer live draft, and without claiming it was saved.
 if($('#task-edit')?.dataset.dirty!=='true')return;
 const {response,value}=await localJSON('/api/state');if(response.ok){S.undo_batch=value.undo_batch;updateUndoControls()}
}
function reminderUsable(t){return t.kind==='manual'||taskTarget(t)!==null||t.reminder_offset==='custom'||(sourceClaimCurrent(t)&&(['unsubmitted','no_online'].includes(t.canvas_status?.state)||t.canvas_status?.needs_resubmission===true))}
function reminderRows(){const rows=tasks().filter(t=>activeTask(t)&&reminderUsable(t)&&t.reminder_due);return rows.length?`<div class="panel reminder-panel">${rows.map(t=>`<div class="reminder-row"><div><b>${E(t.title)} · 提醒时间已过</b><p class="meta">${code(t)} · ${date(t.reminder_at)}</p></div><div class="actions"><button data-adjust-reminder="${E(t.key)}">调整提醒</button><button data-dismiss-reminder="${E(t.key)}">关闭提醒</button></div></div>`).join('')}</div>`:''}
const appearanceQuery=matchMedia('(prefers-color-scheme: dark)');
function applyAppearance(){const mode=S?.workspace_preferences?.theme||'system';document.documentElement.dataset.appearance=mode;document.documentElement.dataset.theme=mode==='system'?(appearanceQuery.matches?'dark':'light'):mode;window.webkit?.messageHandlers?.campuskeepAppearance?.postMessage({mode});renderSourceContext()}
appearanceQuery.addEventListener('change',()=>applyAppearance());

function settingsSync(){
 const saved=S.auto_sync||{mode:'manual'},r=S.desktop_sync,p=saved.mode==='manual'?{...saved,interval:60,courses:r.course_scope||[]}:saved;
 const content=`<h2>Canvas 同步</h2>${canvasConnectionSettings()}<div class="settings-group"><div data-sync-success>${settingRow('最近成功',r.status==='running'?'正在检查，已有资料可用':r.status==='failed'||r.status==='partial'||r.status==='interrupted'?'本次未完整更新 · 旧资料保留':'作业与公告的最近完整读取',r.last_live_success_at?fullDate(r.last_live_success_at):'尚无成功记录')}</div>${settingRow('我的课程','选择当前使用的课程；历史资料继续保留。','<button id="manage-courses">管理课程</button>')}${settingRow('手动同步','每次选择要检查的课程。','<button id="sync-open">选择课程并同步</button>')}${settingRow('课程资料目录','只更新目录；文件内容按需获取。','<button id="files-sync-open">更新课程目录</button>')}</div><section class="auto-settings"><h2>自动检查</h2><p class="meta">当前：${p.mode==='manual'?'仅手动同步':p.paused_reason?'已暂停':p.connection_required?'等待配置 Canvas 连接':p.mode==='launch'?'打开 App 时检查':'运行期间每 '+p.interval+' 分钟检查'}。关闭 App 后不继续检查。</p>${p.retry_at&&!p.paused_reason?`<p class="meta">暂未更新 · 下次重试 ${date(p.retry_at)}</p>`:''}${p.paused_reason?'<p class="notice warn">自动检查已暂停，已有资料保留。请检查连接后重新保存设置；详细原因见高级诊断。</p>':''}<form id="auto-settings"><fieldset class="sync-mode"><legend>检查方式</legend>${[['manual','仅手动同步','每次由你确认课程'],['launch','打开 App 时检查','启动时检查一次，至少相隔 30 分钟'],['periodic','自动检查（推荐每小时）','打开时检查；运行中按间隔检查，休眠或离线后补查']].map(([v,l,help])=>`<label><input type="radio" name="mode" value="${v}" ${p.mode===v?'checked':''}><span>${l}<small>${help}</small></span></label>`).join('')}</fieldset><div id="auto-scope" ${p.mode==='manual'?'hidden':''}><fieldset><legend>自动检查的课程</legend>${S.desktop_sync.course_catalog.map(c=>`<label><input type="checkbox" name="auto_course" value="${c.id}" ${p.courses.includes(c.id)?'checked':''}> ${c.code}</label>`).join('')}</fieldset><label class="field" id="auto-interval" ${p.mode==='periodic'?'':'hidden'}>检查间隔<select name="interval" aria-label="检查间隔">${[[30,'30 分钟'],[60,'1 小时（推荐）'],[120,'2 小时'],[240,'4 小时']].map(([v,l])=>`<option value="${v}" ${p.interval===v?'selected':''}>${l}</option>`).join('')}</select></label><label class="consent"><input type="checkbox" name="consent" ${p.mode!=='manual'?'required':''}> 我同意按所选课程自动只读检查；暂时失败按 5、15、60 分钟重试，之后至少每小时再查。关闭此设置即停止后续检查。</label></div><button class="primary" type="submit">保存检查设置</button><p class="form-status" role="status"></p></form></section><details class="observation-details"><summary>高级诊断</summary><p class="meta">每轮最多 140 次只读 GET、10 分钟；失败不立即重试。登录失效或请求边界异常时暂停自动检查。</p><p class="meta">Canvas：${E(r.origin||'未配置')} · 凭证由本机 Keychain 保管。</p><h3>各课程观察状态</h3><div class="settings-group">${courses().map(c=>{const x=r.course_results?.[scope(c).slice(7)];return settingRow(code(c),x?.last_success_at?'上次成功 '+date(x.last_success_at):'尚无成功记录',x?.status==='failed'?'未更新 · 旧资料保留':x?.status==='success'?'已保存':'待确认')}).join('')}</div><pre>${E(JSON.stringify({course_sync:{status:r.status,message:r.message,requests:r.requests,started_at:r.started_at,finished_at:r.finished_at,course_results:r.course_results},automatic_pause:p.paused_reason,file_sync:S.file_sync},null,2))}</pre></details>`;
 return content;
}

async function autoTick(launch=false){if(!S||autoTickBusy||S.auto_sync?.mode==='manual'||['beta','stable'].includes(S.application?.channel))return;autoTickBusy=true;try{const r=await api({action:'auto_sync_tick',launch});if(r.status==='running')await refresh()}catch{}finally{autoTickBusy=false}}
let launchCheckSent=false;
function ensureLaunchCheck(){if(!S||launchCheckSent)return;launchCheckSent=true;autoTick(true)}
setTimeout(()=>ensureLaunchCheck(),1500);setInterval(()=>autoTick(false),30000);
document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='visible'){autoTick(false);advanceReminderClock()}});
window.addEventListener('focus',()=>{autoTick(false);advanceReminderClock()});
function batchConfirm(keys,status){if(!keys.length){toast('没有需要整理的事项。');return}const m=$('#modal');m.innerHTML=`<h2>${status==='archived'?'归档':'整理'} ${keys.length} 项任务</h2><p>${status==='archived'?'这些事项会移到“已归档”，可随时恢复。':'仅更新个人状态，不会修改 Canvas 提交状态。'}</p><p>${[...new Set(tasks().filter(t=>keys.includes(t.key)).map(code))].join('、')} · ${keys.length} 项。${status==='todo'?'仅纳入你的个人计划，不会把来源日期核实为个人 DDL。':''}操作后可以撤销上次批量整理。</p><div class="actions"><button class="primary" id="confirm-batch">确认${taskStatusLabels[status]}</button><button data-close-modal>取消</button></div>`;m.showModal();$('#confirm-batch').onclick=async()=>{try{await api({action:'bulk_tasks',keys,status});selectedTasks.clear();m.close();await refresh();toast(`已整理 ${keys.length} 项，可撤销。`)}catch{toast('批量整理未完成，原记录保留。')}}}
document.addEventListener('click',async e=>{const n=e.target.closest('button');if(!n)return;const d=n.dataset;try{if(d.targetDays||n.hasAttribute('data-target-clear')){const f=$('#task-edit'),input=f.elements.personal_due;const target=new Date();target.setDate(target.getDate()+Number(d.targetDays||0));target.setHours(18,0,0,0);input.value=n.hasAttribute('data-target-clear')?'':localDateInput(target.getTime()/1000);markTaskEdited(f);}if(n.hasAttribute('data-batch-toggle')){batchMode=!batchMode;selectedTasks.clear();render()}else if(d.bulkStatus){batchConfirm([...selectedTasks],d.bulkStatus)}else if(n.hasAttribute('data-archive-history')){batchConfirm(tasks().filter(matches).filter(t=>t.historical_unknown).map(t=>t.key),'archived')}else if(d.undo){const u=S.undo_batch;if(u?.id!==d.undo||undoBlocked(u)){toast('当前草稿未保存，未撤销已保存操作。');return}undoPending=true;updateUndoControls();try{if(refreshPromise)await refreshPromise;if(S.undo_batch?.id!==u.id||($('#task-edit')?.dataset.dirty==='true'&&Object.hasOwn(u.before||{},drawer?.key))){toast('内容已变化，本次未撤销。');return}await api({action:'undo_tasks',id:u.id});if(refreshPromise)await refreshPromise;S.undo_batch={};updateUndoControls();await refresh();toast(`已撤销${undoDescription(u)}。${$('#task-edit')?.dataset.dirty==='true'?'新草稿尚未保存。':''}`)}finally{undoPending=false;updateUndoControls()}}else if(d.change){const c=S.recent_changes.find(c=>c.id===d.change);await api({action:'read_changes',ids:[c.id]});c.read=true;if(c.kind==='assignments')showTask(c.key);else showNews(c.key)}else if(n.hasAttribute('data-read-all-changes')){await api({action:'read_changes',ids:S.recent_changes.filter(c=>!c.read).map(c=>c.id)});await refresh()}else if(d.taskCourseFiles){showTaskMaterials(d.taskCourseFiles)}else if(n.id==='notification-enable'&&!window.webkit?.messageHandlers?.campuskeepNotifications){toast('系统通知需要在原生 CampusKeep App 中开启。')}}catch(error){toast(error.message==='undo_conflict'?'任务已经再次编辑，无法撤销这次操作；当前内容已保留。':'操作未完成，已保存的资料仍在。')}},true);
document.addEventListener('change',e=>{if(e.target.dataset.selectTask){if(e.target.checked)selectedTasks.add(e.target.dataset.selectTask);else selectedTasks.delete(e.target.dataset.selectTask);const active=e.target.dataset.selectTask;render();document.querySelector(`[data-select-task="${CSS.escape(active)}"]`)?.focus()}if(e.target.id==='select-visible'){visibleTasks().forEach(t=>e.target.checked?selectedTasks.add(t.key):selectedTasks.delete(t.key));render()}if(e.target.name==='reminder_offset'){$('.custom-reminder').hidden=e.target.value!=='custom';$('.custom-reminder input').required=e.target.value==='custom'}});
document.addEventListener('submit',async e=>{const f=e.target;if(f.id==='auto-settings'){e.preventDefault();e.stopImmediatePropagation();const data=new FormData(f),button=f.querySelector('button'),revision=f.dataset.editRevision;button.disabled=true;try{await api({action:'configure_auto_sync',mode:data.get('mode'),courses:data.getAll('auto_course').map(Number),interval:Number(data.get('interval')),consent:data.get('consent')==='on',recovery_consent:data.get('consent')==='on'});await refreshSavedSettings(f,revision);toast('检查设置已保存。');await autoTick(true)}catch{f.querySelector('.form-status').textContent='请选择课程；启用自动检查需要勾选持续联网同意。'}finally{button.disabled=false}}if(f.id==='task-edit'){e.preventDefault();e.stopImmediatePropagation();const data=new FormData(f),b=f.querySelector('button.primary'),revision=f.dataset.editRevision;if(savingTask||undoPending)return;f.dataset.dirty='true';b.disabled=true;savingTask=true;updateUndoControls();try{await api({action:'task',key:drawer.key,patch:{status:data.get('status'),note:data.get('note'),personal_due:data.get('personal_due')?Date.parse(data.get('personal_due'))/1000:null,reminder_offset:data.get('reminder_offset'),reminder_custom:data.get('reminder_custom')?Date.parse(data.get('reminder_custom'))/1000:null}});await refreshSavedSettings(f,revision);await refreshUndoReceipt();toast(f.dataset.dirty==='true'?'已保存；后续修改尚未保存。':'个人计划与提醒已保存。')}catch{toast('未能保存，请检查日期后重试。')}finally{savingTask=false;updateUndoControls();if(b.isConnected)b.disabled=false}}},true);
// Browse cached metadata without navigating away from the live task editor.
// No draft serialization, implied attachment relation or background download.
let materialPage=0;
function renderTaskMaterials(){
 const target=$('#material-results');if(!target)return;
 const selected=$('#material-course').value,search=$('#material-search').value;
 const rows=(S.local_files?.entries||[]).filter(f=>(!selected||scope(f)===selected)&&fileMatches(f,search));
 const pages=Math.max(1,Math.ceil(rows.length/50));materialPage=Math.max(0,Math.min(materialPage,pages-1));
 target.innerHTML=`<div class="section-head"><span class="meta" role="status">${rows.length} 份资料</span>${pages>1?`<div class="pagination"><button data-material-page="${materialPage-1}" ${materialPage===0?'disabled':''}>上一页</button><span>${materialPage+1} / ${pages}</span><button data-material-page="${materialPage+1}" ${materialPage===pages-1?'disabled':''}>下一页</button></div>`:''}</div><div class="panel">${rows.slice(materialPage*50,(materialPage+1)*50).map(f=>`<div class="material-row"><span class="file-name">${E(f.name)}<small title="${courseFullLabel(f)}">${courseLabel(f)}${f.folder_path?' · '+E(f.folder_path):''}</small></span>${fileAction(f)}</div>`).join('')||empty('没有匹配的资料')}</div>`;
}
function showTaskMaterials(selected){
 const modal=$('#modal'),body=$('.drawer-body'),scroll=body?.scrollTop||0;
 materialPage=0;
 modal.innerHTML=`<div class="material-browser"><div class="section-head"><h2 id="material-title">课程资料</h2><button data-material-return>返回任务</button></div><div class="toolbar"><input type="search" id="material-search" aria-label="搜索课程资料" placeholder="文件、课程、学期或关键词"><select id="material-course" aria-label="资料课程"><option value="">全部课程</option>${courses().map(c=>`<option value="${E(scope(c))}" ${scope(c)===selected?'selected':''}>${courseLabel(c)}</option>`).join('')}</select></div><div id="material-results"></div></div>`;
 modal.setAttribute('aria-labelledby','material-title');renderTaskMaterials();modal.showModal();
 modal.addEventListener('close',()=>{modal.removeAttribute('aria-labelledby');if(body?.isConnected)body.scrollTop=scroll;$('.drawer [data-task-course-files]')?.focus({preventScroll:true})},{once:true});
 $('#material-search').focus();
}
document.addEventListener('input',e=>{if(e.target.id==='material-search'){materialPage=0;renderTaskMaterials()}});
document.addEventListener('change',e=>{if(e.target.id==='material-course'){materialPage=0;renderTaskMaterials()}});
document.addEventListener('click',e=>{const n=e.target.closest('button');if(!n)return;if(n.hasAttribute('data-material-return'))$('#modal').close();if(n.dataset.materialPage!==undefined){materialPage=Number(n.dataset.materialPage);renderTaskMaterials();$('#material-results').scrollIntoView({block:'start'})}});

// A contextual file menu keeps download/open, Finder and source together.
document.addEventListener('contextmenu',e=>{const row=e.target.closest('[data-file-row]');if(!row)return;e.preventDefault();$('#file-context')?.remove();contextFile=row.dataset.fileRow;selectedFile=contextFile;document.querySelectorAll('[data-file-row]').forEach(r=>r.classList.toggle('selected',r===row));const f=findFile(contextFile),menu=document.createElement('div');menu.id='file-context';menu.className='file-context';menu.setAttribute('role','menu');menu.innerHTML=`<button role="menuitem" data-file="${E(contextFile)}">${f.status==='AVAILABLE'?'打开本地文件':'获取文件…'}</button>${f.status==='AVAILABLE'?`<button role="menuitem" data-reveal="${E(contextFile)}">在 Finder 中显示</button>`:''}${safeLink(f.source,'在 Canvas 中查看')}`;menu.style.left=Math.min(e.clientX,innerWidth-240)+'px';menu.style.top=Math.min(e.clientY,innerHeight-150)+'px';document.body.append(menu);menu.querySelector('button')?.focus()});
document.addEventListener('click',()=>$('#file-context')?.remove());document.addEventListener('keydown',e=>{if(e.key==='Escape')$('#file-context')?.remove()});
let nativeNotificationState='unknown',nativeNotificationOptIn=false;
let systemNotificationPermission='unknown',notificationStatusRequested=false;
function requestNotificationStatus(){const handler=window.webkit?.messageHandlers?.campuskeepNotifications;if(handler&&!notificationStatusRequested){notificationStatusRequested=true;handler.postMessage({action:'status'})}}
window.campuskeepSystemNotificationStatus=function(value){systemNotificationPermission=value;const node=$('#system-notification-permission');if(node)node.textContent=notificationPermissionLabel()};
function notificationPermissionLabel(){return {not_requested:'macOS 尚未授权',denied:'macOS 未授予权限',authorized:'macOS 已授权',unknown:'macOS 权限尚未读取'}[systemNotificationPermission]||'macOS 权限尚未读取'}
function notificationStateLabel(value=nativeNotificationState){return {enabled:'已开启 · 按个人提醒偏好登记',denied:'系统权限未授予，可前往系统设置',not_requested:'尚未授权 · 点击开启后由系统询问',disabled:'已关闭',error:'登记失败，将在下次刷新重试',test_accepted:'测试请求已登记，实际横幅请以 macOS 为准',channel_disabled:'此通道关闭系统通知 · 应用内提醒可用'}[value]||'未启用'}
function notificationControls(){const capable=S.application?.notifications!=='disabled_for_channel',enabled=nativeNotificationOptIn;return `<span id="system-notification-permission" class="meta">${notificationPermissionLabel()}</span>${capable?`<button id="notification-enable" class="notification-toggle">${enabled?'关闭系统通知':'开启系统通知'}</button><span id="notification-status" role="status" class="meta">${notificationStateLabel()}</span><button id="notification-test" ${enabled?'':'disabled'}>发送一条测试通知</button>`:'<span class="meta">系统提醒由 Beta 负责，正式通道不重复投递；应用内提醒仍可用。</span>'}<button id="notification-settings">打开系统通知设置</button><p class="meta">个人目标的提醒时间由下方偏好控制。关闭窗口后已登记的系统提醒仍可投递；完全退出时不会同步新变化。此版本仅 Beta 可登记系统提醒，避免通道重复。</p>`}
document.addEventListener('click',e=>{if(e.target.closest('#notification-test')){window.webkit?.messageHandlers?.campuskeepNotifications?.postMessage({action:'test'});return}if(e.target.closest('#notification-settings')){const handler=window.webkit?.messageHandlers?.campuskeepNotifications;if(handler)handler.postMessage({action:'settings'});else toast('请在 macOS 系统设置中打开通知设置。')}});
window.campuskeepNotificationStatus=function(value){if(value==='test_accepted'){toast('测试请求已登记；实际投递请查看 macOS 通知。');return}if(S?.application?.notifications==='disabled_for_channel')value='channel_disabled';nativeNotificationState=value;if(value==='enabled')nativeNotificationOptIn=true;else if(value!=='error')nativeNotificationOptIn=false;const node=$('#notification-status');if(node)node.textContent=notificationStateLabel(value);const button=$('#notification-enable');if(button)button.textContent=nativeNotificationOptIn?'关闭系统通知':'开启系统通知';const test=$('#notification-test');if(test)test.disabled=value!=='enabled';};
function syncNativeReminders(){const handler=window.webkit?.messageHandlers?.campuskeepNotifications;if(!handler||!S||S.application?.notifications==='disabled_for_channel')return;handler.postMessage({action:'plans',plans:tasks().filter(t=>activeTask(t)&&reminderUsable(t)&&Number.isFinite(t.reminder_at)).sort((a,b)=>Number(b.reminder_at>Date.now()/1000)-Number(a.reminder_at>Date.now()/1000)||a.reminder_at-b.reminder_at).slice(0,60).map(t=>({id:'rc5_'+t.key+'_'+Math.floor(t.reminder_at),at:t.reminder_at,title:t.title,body:code(t)+' · 你的学习目标提醒',route:'tasks?key='+encodeURIComponent(t.key)}))})}


let lastReminderClock=Date.now()/1000,reminderAnnounced=new Set();
function advanceReminderClock(now=Date.now()/1000){
 let changed=false,crossed=0;
 for(const t of tasks()){
  const due=Boolean(activeTask(t)&&reminderUsable(t)&&t.reminder_at&&t.reminder_at<=now);
  t.reminder_state=due?'elapsed':t.reminder_at&&activeTask(t)?'scheduled':'off';
  if(due!==Boolean(t.reminder_due)){t.reminder_due=due;changed=true}
  const reminderIdentity=t.key+':'+t.reminder_at;
  if(due&&t.reminder_at>lastReminderClock&&!reminderAnnounced.has(reminderIdentity)){crossed++;reminderAnnounced.add(reminderIdentity)}
 }
 lastReminderClock=now;
 if(changed&&route().page==='overview'&&!drawer)render();
 if(crossed)toast(`${crossed} 项学习目标到了提醒时间，可在今日关注调整或关闭。`);
}
setInterval(()=>{advanceReminderClock();syncNativeReminders()},30000);
document.addEventListener('click',e=>{if(e.target.closest('#notification-enable')){e.stopImmediatePropagation();window.webkit?.messageHandlers?.campuskeepNotifications?.postMessage({action:nativeNotificationOptIn?'disable':'enable'})}},true);

document.addEventListener('keydown',e=>{const menu=$('#file-context');if(!menu||!['ArrowDown','ArrowUp'].includes(e.key))return;e.preventDefault();const items=[...menu.querySelectorAll('button,a')],index=items.indexOf(document.activeElement);items[(index+(e.key==='ArrowDown'?1:-1)+items.length)%items.length]?.focus()});

document.addEventListener('keydown',e=>{if((e.metaKey||e.ctrlKey)&&e.key==='Enter'&&$('#task-edit')){e.preventDefault();$('#task-edit').requestSubmit()}});

document.addEventListener('change',e=>{
 if(e.target.name==='mode'){$('#auto-scope').hidden=e.target.value==='manual';$('#auto-interval').hidden=e.target.value!=='periodic';$('#auto-settings [name=consent]').required=e.target.value!=='manual'}
 if(e.target.id==='waiting-date'){waitingDateFilter=e.target.value;selectedTasks.clear();render()}
 if(e.target.id==='task-grouping'){taskGrouping=e.target.value;selectedTasks.clear();render()}
});
document.addEventListener('click',async e=>{
 const n=e.target.closest('button');if(!n)return;
 if(n.dataset.selectGroup){const t=tasks().find(t=>t.key===n.dataset.selectGroup),rows=visibleTasks().filter(x=>taskGrouping==='course'?scope(x)===scope(t):oldReference(t)?oldReference(x):referenceTime(t)===null?referenceTime(x)===null:!oldReference(x)&&referenceTime(x)!==null),clear=rows.every(t=>selectedTasks.has(t.key));rows.forEach(t=>clear?selectedTasks.delete(t.key):selectedTasks.add(t.key));render()}
 if(n.dataset.adjustReminder){showTask(n.dataset.adjustReminder);document.querySelector('.reminder-fields')?.scrollIntoView({block:'center'});document.querySelector('[name="reminder_offset"]:checked')?.focus()}
 if(n.dataset.dismissReminder){try{await api({action:'task',key:n.dataset.dismissReminder,patch:{reminder_offset:'off'}});await refresh();toast('这项提醒已关闭，个人目标保留。')}catch{toast('未能关闭提醒，请重试。')}}
});


document.addEventListener('click',async e=>{
 const n=e.target.closest('button');if(!n)return;
 try{
  if(n.dataset.theme){await api({action:'workspace_preferences',theme:n.dataset.theme});if(refreshPromise)await refreshPromise;await refresh()}
  if(n.dataset.fileMode){fileMode=n.dataset.fileMode;filePage=0;render()}
  if(n.dataset.filePage!==undefined){filePage=Number(n.dataset.filePage);render()}
  if(n.dataset.libraryCourse){filePage=0;location.hash='course?id='+encodeURIComponent(n.dataset.libraryCourse)+'&tab=files'}
  if(n.dataset.favorite){const f=findFile(n.dataset.favorite);await api({action:'favorite_file',key:f.key,favorite:!f.favorite});await refresh()}
 }catch{toast('操作未保存，请重试。')}
});
document.addEventListener('change',async e=>{
 if(e.target.id==='news-unread'){newsUnreadOnly=e.target.checked;render()}
 if(e.target.id==='activity-priority'){try{await api({action:'activity_priority',key:drawer.key,value:e.target.value});await refresh();toast('重要性偏好已保存')}catch{toast('偏好未保存，请重试。')}}
});

function taskPriorityControl(t){return `<section class="action-explanation"><b>${E(t.action_label||'行动安排')}</b><p class="task-next-step">${E(t.next_action||'按个人计划安排')}</p><details><summary>为什么出现 · 调整首页安排</summary><p class="meta">${E(t.action_reason||'按个人计划安排')}</p><label class="field">首页优先级<select id="task-home-priority" aria-label="首页优先级">${[['auto','自动安排'],['high','优先关注'],['normal','普通安排'],['hidden','从首页隐藏']].map(([v,l])=>`<option value="${v}" ${(t.home_preference||'auto')===v?'selected':''}>${l}</option>`).join('')}</select></label></details></section>`}
document.addEventListener('change',async e=>{if(e.target.id==='task-home-priority'){try{await api({action:'task_home_priority',key:drawer.key,value:e.target.value});await refresh();toast('首页安排已保存')}catch{toast('未能保存首页安排')}}});

// Recalculate only local projections when an open window's source proof expires.
// A dirty personal form keeps its live DOM; no Canvas request is dispatched.
async function expireSourceClaims(){
 if(!S||!tasks().some(t=>t.canvas_status?.current&&!sourceClaimCurrent(t)))return;
 if($('#task-edit')?.dataset.dirty==='true'){
  const t=tasks().find(t=>t.key===drawer?.key),n=$('.drawer .submission-state');
  if(t&&n){n.textContent=canvasSubmissionLabel(t);const at=$('.drawer .source-observed');if(at&&!sourceClaimCurrent(t))at.textContent='Canvas 记录 · '+fullDate(t.canvas_status?.observed_at)+' · 当前未复核'}
  return;
 }
 await refresh();
}
setInterval(()=>expireSourceClaims(),30000);
document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='visible')expireSourceClaims()});
