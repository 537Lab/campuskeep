// Bounded actual DesktopHost/WKWebView; evaluateJS handlers, NOT AX/full LocalService.
import AppKit
import WebKit
import UserNotifications
import CoreGraphics

enum DesktopProfile {
 static let offlineRC=true,manualSyncRC=true,notificationsEnabled=false
 static let name="CampusKeep · Student workflow QA",scheme="campuskeep-beta"
 static let port=Int(CommandLine.arguments[1])!
}
final class LocalService {
 var diagnostic="synthetic loopback test adapter",isChecking=false
 func connect(allowStart:Bool,completion:@escaping(Bool,String)->Void){completion(true,"synthetic")}
 func shutdown(){}
 func recordLifecycle(_ event:String,milliseconds:Int){}
}
final class NoOSCenter:NotificationCenterAdapter {
 func status(_ c:@escaping(String)->Void){c("not_requested")}
 func authorize(_ c:@escaping(Bool)->Void){preconditionFailure("OS permission prohibited")}
 func snapshot(_ c:@escaping([NativeNotificationPlan],Set<String>)->Void){c([],[])}
 func add(_ p:NativeNotificationPlan,completion:@escaping(Bool)->Void){preconditionFailure("OS delivery prohibited")}
 func remove(_ ids:[String]){}
 func removeDelivered(_ ids:[String]){}
}
func emit(_ value:[String:Any]){}
func waitFor<T>(_ op:(@escaping(T)->Void)->Void)->T?{nil}
let app=NSApplication.shared;setbuf(stdout,nil);app.setActivationPolicy(.regular);app.finishLaunching()
func spin(_ seconds:Double=0.1){let end=Date().addingTimeInterval(seconds);while Date()<end{if let e=app.nextEvent(matching:.any,until:Date().addingTimeInterval(0.01),inMode:.default,dequeue:true){app.sendEvent(e)};app.updateWindows();RunLoop.current.run(until:Date().addingTimeInterval(0.01))}}
let suite="CampusKeep.StudentQA."+UUID().uuidString
let defaults=UserDefaults(suiteName:suite)!
defer{defaults.removePersistentDomain(forName:suite)}
let host=DesktopHost(notificationCenter:NoOSCenter(),notificationDefaults:defaults,notificationCapable:false)
let out=CommandLine.arguments[2]
let session=CGSessionCopyCurrentDictionary() as? [String:Any] ?? [:]
let locked=(session["CGSSessionScreenIsLocked"] as? Bool ?? false) || !(session["kCGSSessionOnConsoleKey"] as? Bool ?? false)
var checks:[String]=[],gaps:[String]=[],images:[[String:Any]]=[]
if locked{gaps.append("Screen locked/off-console: no visible-first-screen or screenshot claim; no unlock attempted")}
func receipt(_ status:String){let v:[String:Any]=["status":status,"checks":checks,"check_count":checks.count,"gaps":gaps,"images":images,"screen_locked_or_offconsole":locked,"test_only_timer_frames":false,"scope":"Current DesktopHost.swift + NativeNotifications.swift + product WK DOM + AppKit event pump; evaluateJavaScript handlers, NOT AX, NOT packaged LocalService; synthetic HTTP/Store", "canvas_requests":0,"ai_requests":0,"notification_requests":0,"production_data_access":false];try! JSONSerialization.data(withJSONObject:v,options:[.prettyPrinted,.sortedKeys]).write(to:URL(fileURLWithPath:out+"/native-result.json"),options:.atomic)}
func check(_ value:Bool,_ label:String){if !value{receipt("FAIL: "+label);print("FAIL "+label);exit(2)};checks.append(label);receipt("IN_PROGRESS");print("PASS "+label)}
func eval(_ js:String)->Any?{var result:Any?,done=false;host.web.evaluateJavaScript(js){v,e in result=v;done=true;if let e=e{print("JS_ERROR "+e.localizedDescription)}};let end=Date().addingTimeInterval(8);while !done && Date()<end{spin(0.02)};return result}
func until(_ js:String){let end=Date().addingTimeInterval(15);while Date()<end{if eval(js) as? Bool == true{return};spin()};print("DOM_DIAG",eval("JSON.stringify({ready:window.campuskeepPageReady,html:document.body.innerText.slice(-1200)})") ?? "nil");check(false,"timed out: "+js)}
func jscheck(_ js:String,_ label:String){check(eval(js) as? Bool == true,label)}
func act(_ js:String){_ = eval(js+";void 0");spin(0.12)}
func qa(){act("window.qaReceipt=null;localJSON('/qa/receipt').then(({value})=>window.qaReceipt=value)");until("!!window.qaReceipt")}
func shot(_ name:String){
 if locked || ProcessInfo.processInfo.environment["CAMPUSKEEP_QA_SKIP_ALL_SCREENSHOTS"] == "1"{return}
 let s=CGSessionCopyCurrentDictionary() as? [String:Any] ?? [:]
 if s["CGSSessionScreenIsLocked"] as? Bool == true{gaps.append("Screen locked mid-run: screenshot omitted");return}
 host.window.makeKeyAndOrderFront(nil);app.activate(ignoringOtherApps:true);spin(0.4)
 let p=Process();p.executableURL=URL(fileURLWithPath:"/usr/sbin/screencapture");p.arguments=["-x","-l",String(host.window.windowNumber),out+"/"+name+".png"]
 do{try p.run();while p.isRunning{spin(0.02)};if p.terminationStatus != 0{gaps.append("Native screenshot unavailable; no permission requested");return}}catch{gaps.append("Screenshot failed: "+error.localizedDescription);return}
 if let image=NSImage(contentsOfFile:out+"/"+name+".png"),let rep=image.representations.first{
   check(rep.pixelsWide>0 && rep.pixelsHigh>0,"native PNG dimensions verified "+name)
   images.append(["file":name+".png","pixels_width":rep.pixelsWide,"pixels_height":rep.pixelsHigh,"web_width":host.web.bounds.width,"web_height":host.web.bounds.height,"window_width_points":host.window.frame.width,"window_height_points":host.window.frame.height,"scale":host.window.backingScaleFactor])
 }
}
host.createWindow();host.window.setContentSize(NSSize(width:1180,height:820))
let script="""
const R=Date;window.Date=class extends R{constructor(...a){super(...(a.length?a:[1793246400000]))}static now(){return 1793246400000}};
window.nativeQAErrors=[];window.addEventListener('error',e=>nativeQAErrors.push(e.message));window.addEventListener('unhandledrejection',e=>nativeQAErrors.push(String(e.reason)));
"""
host.web.configuration.userContentController.addUserScript(WKUserScript(source:script,injectionTime:.atDocumentStart,forMainFrameOnly:true))
host.show("overview");until("window.campuskeepPageReady===true")
jscheck("document.documentElement.classList.contains('astra') || !!document.querySelector('[data-astra-plans]')","default first screen uses current Astra")
if !locked{jscheck("document.visibilityState==='visible'","normal visible WebKit first screen");print("NATIVE_BOUNDS",host.web.bounds,host.window.frame,host.window.backingScaleFactor);check(host.window.isVisible && host.web.bounds.width>400 && host.web.bounds.height>500 && host.web.bounds.size==host.window.contentView!.bounds.size,"native visible WK bounds match actual content view")}
if ProcessInfo.processInfo.environment["CAMPUSKEEP_QA_SKIP_FIRST_SCREENSHOT"] != "1"{shot("01-first-screen")}
act("window.sourceBefore=JSON.stringify(S.tasks.map(t=>({key:t.key,canvas_status:t.canvas_status,source_due_at:t.source_due_at,source_due:t.source_due})));showTask('course_4/assignments/1002');document.querySelector('#task-home-priority').value='hidden';document.querySelector('#task-home-priority').dispatchEvent(new Event('change',{bubbles:true}))")
until("S.tasks.find(t=>t.key==='course_4/assignments/1002').home_preference==='hidden'&&!refreshPromise")
act("closeDrawer()")
jscheck("!document.querySelector('.personal-agenda [data-task=\"course_4/assignments/1002\"]') && !!document.querySelector('[data-astra-hidden]')","hide persists through HTTP/Store and Today exposes hidden/full-list entry")
act("document.querySelector('[data-astra-hidden]').click()")
until("route().page==='tasks'&&!!document.querySelector('.row-main[data-task=\"course_4/assignments/1002\"]')")
check(true,"hidden task remains reachable in complete task list")
act("document.querySelector('.row-main[data-task=\"course_4/assignments/1002\"]').click();document.querySelector('#task-home-priority').value='auto';document.querySelector('#task-home-priority').dispatchEvent(new Event('change',{bubbles:true}))")
until("S.tasks.find(t=>t.key==='course_4/assignments/1002').home_preference==='auto'&&!refreshPromise")
act("closeDrawer();location.hash='overview'")
until("!!document.querySelector('.personal-agenda [data-task=\"course_4/assignments/1002\"]')")
check(true,"restore returns same task to Today")
act("window.verifyCount=Number(document.querySelector('.verification-section h2 span').textContent);window.verifyKey=S.tasks.find(t=>t.task_view.needs_verification&&!t.task_view.history).key;showTask(verifyKey);document.querySelector('#task-home-priority').value='hidden';document.querySelector('#task-home-priority').dispatchEvent(new Event('change',{bubbles:true}))")
until("S.tasks.find(t=>t.key===verifyKey).home_preference==='hidden'&&!refreshPromise")
act("closeDrawer()")
jscheck("verifyCount>0&&Number(document.querySelector('.verification-section h2 span').textContent)===verifyCount&&JSON.stringify(S.tasks.map(t=>({key:t.key,canvas_status:t.canvas_status,source_due_at:t.source_due_at,source_due:t.source_due})))===sourceBefore","hidden verification item retains aggregate count and unchanged source facts")
act("showTask(verifyKey);document.querySelector('#task-home-priority').value='auto';document.querySelector('#task-home-priority').dispatchEvent(new Event('change',{bubbles:true}))")
until("S.tasks.find(t=>t.key===verifyKey).home_preference==='auto'&&!refreshPromise")
act("closeDrawer()")
act("document.querySelector('[data-astra-plans]').click()")
until("route().page==='tasks'&&!!document.querySelector('#sort')")
jscheck("sort==='personal'&&document.querySelector('#sort').value==='personal'&&document.querySelector('#sort option:checked').textContent.includes('个人目标')","all plans explicitly sorts by personal targets")
act("showTask('course_3/assignments/1008');document.querySelector('[data-workspace-tab=plan]').click()")
act("window.nativePlanBefore=document.querySelector('#task-edit');nativePlanBefore.elements.note.value='Native note retained when clearing target';nativePlanBefore.elements.note.dispatchEvent(new Event('input',{bubbles:true}));nativePlanBefore.querySelector('[data-target-clear]').click()")
jscheck("nativePlanBefore===document.querySelector('#task-edit')&&nativePlanBefore.elements.personal_due.value===''&&nativePlanBefore.elements.note.value==='Native note retained when clearing target'","normal Clear Goal preserves the same draft and clears only target")
jscheck("nativePlanBefore.checkValidity()&&!nativePlanBefore.querySelector(':invalid')","normal native validation accepts an optional cleared personal target")
act("nativePlanBefore.querySelector('[data-target-days]').click();nativePlanBefore.querySelector('[data-target-clear]').click()")
jscheck("nativePlanBefore===document.querySelector('#task-edit')&&nativePlanBefore.elements.personal_due.value===''&&nativePlanBefore.checkValidity()","repeated target shortcut then Clear Goal stays normally valid without replacing draft")
act("nativePlanBefore.querySelector('[name=reminder_offset][value=custom]').click();nativePlanBefore.querySelector('[type=submit]').click()")
qa();jscheck("!nativePlanBefore.noValidate&&nativePlanBefore.elements.reminder_custom.required&&!nativePlanBefore.checkValidity()&&qaReceipt.calls.filter(a=>a.action==='task').length===0","required reminder still blocks normal Save; date fix never disables validation")
act("nativePlanBefore.querySelector('[name=reminder_offset][value=off]').click()")
jscheck("!nativePlanBefore.elements.reminder_custom.required&&nativePlanBefore.checkValidity()","turning optional reminder off restores valid normal form")
act("nativePlanBefore.querySelector('[type=submit]').click()")
until("!savingTask&&document.querySelector('#task-edit')?.dataset.dirty!=='true'")
jscheck("S.tasks.find(t=>t.key==='course_3/assignments/1008').personal_due===null&&S.tasks.find(t=>t.key==='course_3/assignments/1008').note==='Native note retained when clearing target'","normal Save button persists cleared date and original note without submit-event bypass")
act("closeDrawer()")
jscheck("!!document.querySelector('.row-main[data-task=\"course_3/assignments/1008\"]')&&document.querySelector('.row-main[data-task=\"course_3/assignments/1008\"] .personal-column').textContent.includes('未设目标')","saved ongoing plan remains listed after clearing target date")
jscheck("JSON.stringify(S.tasks.map(t=>({key:t.key,canvas_status:t.canvas_status,source_due_at:t.source_due_at,source_due:t.source_due})))===sourceBefore","plan save leaves all source dates/submission facts unchanged")
act("showTask('course_4/assignments/1002');document.querySelector('[data-workspace-tab=plan]').click();window.livePlan=document.querySelector('#task-edit');livePlan.elements.note.value='Native unsaved exact-file draft';livePlan.elements.note.dispatchEvent(new Event('input',{bubbles:true}));livePlan.elements.note.setSelectionRange(3,9);window.materialToasts=[];const previousToast=toast;toast=text=>{materialToasts.push(text);previousToast(text)};document.querySelector('[data-workspace-tab=read]').click();document.querySelector('[data-task-course-files]').click();document.querySelector('#material-search').value='handout';document.querySelector('#material-search').dispatchEvent(new Event('input',{bubbles:true}));document.querySelector('[data-material-page=\"1\"]').click();document.querySelector('[data-download=\"native-exact-file\"]').click()")
jscheck("!!document.querySelector('#download-modal')&&!document.querySelector('#download-form [name=consent]').checked","uncached exact file requires fresh unchecked consent")
qa();jscheck("qaReceipt.calls.filter(a=>a.action==='download_file').length===0","opening consent dialog alone performs no synthetic fetch")
act("document.querySelector('#download-form [name=consent]').checked=true;document.querySelector('#download-form [type=submit]').click()")
until("!document.querySelector('#download-modal')&&S.file_download.status==='running'")
act("document.querySelector('[data-material-page=\"0\"]').focus();document.querySelector('#modal').scrollTop=150;window.materialScroll=document.querySelector('#modal').scrollTop")
until("S.file_download.status==='success'&&findFile('native-exact-file')?.status==='AVAILABLE'&&!polling&&!refreshPromise")
jscheck("!!document.querySelector('#material-results [data-file=\"native-exact-file\"]')&&!document.querySelector('#material-results [data-download=\"native-exact-file\"]')","real product polling observes fixture completion and changes Get to Open")
jscheck("livePlan===document.querySelector('#task-edit')&&livePlan.dataset.dirty==='true'&&livePlan.elements.note.value==='Native unsaved exact-file draft'&&livePlan.elements.note.selectionStart===3&&livePlan.elements.note.selectionEnd===9","poll retains same dirty form note and selection")
jscheck("materialPage===1&&document.querySelector('#material-search').value==='handout'&&document.querySelector('#material-course').value==='course_4'&&document.activeElement.dataset.materialPage==='0'&&document.querySelector('#modal').scrollTop===materialScroll","material query/page/exact course/focus/scroll survive observed completion")
shot("02-polled-materials")
act("document.querySelector('#material-results [data-file=\"native-exact-file\"]').click()")
until("document.querySelector('#toast').textContent.includes('打开本地 PDF')")
qa();jscheck("qaReceipt.calls.filter(a=>a.action==='download_file').length===1&&qaReceipt.calls.some(a=>a.action==='open_local_file'&&a.key==='native-exact-file')&&!document.querySelector('#download-modal')","Open targets exact current file identity without second consent/download")
jscheck("qaReceipt.calls.filter(a=>a.action==='task').length===1&&qaReceipt.stored_note!=='Native unsaved exact-file draft'&&qaReceipt.source_facts_unchanged","file operations cause no implicit plan save or source mutation")
act("document.querySelector('[data-material-return]').click()")
until("!document.querySelector('#modal').open&&document.activeElement.matches('[data-task-course-files]')")
jscheck("drawer.key==='course_4/assignments/1002'&&livePlan===document.querySelector('#task-edit')&&livePlan.elements.note.value==='Native unsaved exact-file draft'","closing materials returns to exact task and original dirty form")
act("document.querySelector('.detail-attachments [data-download=\"native-exact-file\"]').click()")
until("document.querySelector('#toast').textContent.includes('打开本地 PDF')")
qa();jscheck("!document.querySelector('#download-modal')&&qaReceipt.calls.filter(a=>a.action==='download_file').length===1&&qaReceipt.calls.filter(a=>a.action==='open_local_file'&&a.key==='native-exact-file').length===2","stale detail Get button resolves exact cached identity as Open")
let diagnostics=eval("JSON.stringify({errors:nativeQAErrors,toasts:materialToasts,formValid:document.querySelector('#task-edit').checkValidity(),receipt:qaReceipt})") as? String ?? "{}"
try! diagnostics.write(toFile:out+"/web-diagnostics.json",atomically:true,encoding:.utf8)
print("FINAL_DIAG",diagnostics)
jscheck("!materialToasts.some(t=>t==='已保留未保存的个人计划，本次未刷新资料。'||/先保存|必须保存|保存后才能/.test(t))&&nativeQAErrors.length===0","no save-prerequisite toast or JavaScript errors")
_ = eval("JSON.stringify(qaReceipt)").map{try! String(describing:$0).write(toFile:out+"/fixture-final.json",atomically:true,encoding:.utf8)}
receipt(gaps.isEmpty ? "PASS_SCOPED" : "PARTIAL_SCOPED");host.applicationWillTerminate(Notification(name:NSApplication.willTerminateNotification));host.window.orderOut(nil)
print("NATIVE_DONE",checks.count,out)
