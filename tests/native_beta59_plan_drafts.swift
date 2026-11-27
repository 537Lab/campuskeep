// Product DesktopHost and WKWebView; delays are harness-only, never product code.
import AppKit
import WebKit
import UserNotifications
enum DesktopProfile {
 static let offlineRC=true,manualSyncRC=true,notificationsEnabled=false,demo=false
 static let name="CampusKeep · 个人计划隔离验收",scheme="campuskeep-beta"
 static let port=Int(CommandLine.arguments[1])!
}
final class LocalService {
 static var connections=0
 var diagnostic="synthetic",isChecking=false
 func connect(allowStart:Bool,completion:@escaping(Bool,String)->Void){Self.connections+=1;completion(true,"synthetic")}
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
func spin(_ seconds:Double=0.1){let end=Date().addingTimeInterval(seconds);while Date()<end{if let event=NSApplication.shared.nextEvent(matching:.any,until:Date().addingTimeInterval(0.01),inMode:.default,dequeue:true){NSApplication.shared.sendEvent(event)};NSApplication.shared.updateWindows();RunLoop.current.run(until:Date().addingTimeInterval(0.01))}}
let app=NSApplication.shared;setbuf(stdout,nil);app.setActivationPolicy(.regular);app.finishLaunching()
let suite="CampusKeep.PlanDraft."+UUID().uuidString
let defaults=UserDefaults(suiteName:suite)!
defer{defaults.removePersistentDomain(forName:suite)}
let host=DesktopHost(notificationCenter:NoOSCenter(),notificationDefaults:defaults,notificationCapable:false)
func eval(_ js:String)->Any?{var result:Any?,done=false;host.web.evaluateJavaScript(js){v,e in result=v;done=true;if let e=e{print("JS_ERROR",e.localizedDescription)}};let end=Date().addingTimeInterval(5);while !done && Date()<end{spin(0.02)};return result}
func until(_ js:String){let end=Date().addingTimeInterval(12);while Date()<end{if eval(js) as? Bool == true{return};spin()};print("DOM_DIAGNOSTIC",String(describing:eval("JSON.stringify({ready:window.campuskeepPageReady,visibility:document.visibilityState,form:document.querySelector('#task-edit')?.dataset,errors:window.qaErrors})")));preconditionFailure("Native predicate timed out: "+js)}
var checks:[String]=[]
func check(_ js:String,_ label:String){precondition(eval(js) as? Bool == true,label);checks.append(label);print("PASS "+label)}
host.createWindow();host.web.configuration.userContentController.addUserScript(WKUserScript(source:"window.qaErrors=[];window.addEventListener('error',e=>qaErrors.push(e.message))",injectionTime:.atDocumentStart,forMainFrameOnly:true));host.show("tasks?key=course_1%2Fassignments%2F1")
until("window.campuskeepPageReady===true && !!document.querySelector('#task-edit')")
// Hold completed loopback responses without altering product assets or API behavior.
_ = eval("window.qaRawJSON=localJSON;window.qaRelease=null;window.qaHold='';localJSON=async function(url,options){const result=await qaRawJSON(url,options);if((qaHold==='state'&&url==='/api/state')||(qaHold==='save'&&url==='/api/action')){qaHold='';await new Promise(resolve=>qaRelease=resolve);qaRelease=null}return result};window.qaEdit=text=>{const n=document.querySelector('#task-edit').elements.note;n.value=text;n.dispatchEvent(new Event('input',{bubbles:true}));n.focus()};qaEdit('submitted native note');qaHold='save';document.querySelector('#task-edit').requestSubmit();void 0")
until("!!qaRelease && savingTask")
_ = eval("qaEdit('newer native draft');window.qaForm=document.querySelector('#task-edit');qaRelease();void 0")
until("!savingTask")
check("document.querySelector('#task-edit')===qaForm && qaForm.elements.note.value==='newer native draft' && qaForm.dataset.dirty==='true'","native Save response retains newer unsaved note and live form")
check("(document.querySelector('#save-state').textContent||'').includes('尚未保存')","newer native edit remains visibly unsaved")
host.applicationDidBecomeActive(Notification(name:NSApplication.didBecomeActiveNotification));spin();host.window.performClose(nil);spin();host.show(host.route);spin()
check("document.querySelector('#task-edit')===qaForm && qaForm.elements.note.value==='newer native draft'","native activation and close-reopen preserve live plan draft")
_ = eval("qaForm.requestSubmit();void 0");until("!savingTask && document.querySelector('#task-edit').dataset.dirty!=='true'")
check("S.tasks[0].note==='newer native draft' && document.querySelector('#task-edit').dataset.dirty!=='true'","explicit second native Save persists newer revision")
_ = eval("qaHold='state';window.qaRefresh=refresh();void 0");until("!!qaRelease")
_ = eval("qaEdit('edit during native GET');window.qaForm=document.querySelector('#task-edit');qaForm.elements.note.setSelectionRange(2,6);window.qaScroll=document.querySelector('.drawer-body').scrollTop;qaRelease();void 0");until("!refreshPromise")
check("document.querySelector('#task-edit')===qaForm && qaForm.elements.note.value==='edit during native GET' && document.activeElement===qaForm.elements.note && qaForm.elements.note.selectionStart===2 && document.querySelector('.drawer-body').scrollTop===qaScroll","native in-flight GET retains form, focus, caret and reading position")
_ = eval("qaHold='save';qaForm.requestSubmit();void 0");until("!!qaRelease")
_ = eval("document.querySelector('[data-target-days=\"1\"]').click();window.qaTarget=qaForm.elements.personal_due.value;qaRelease();void 0");until("!savingTask")
check("document.querySelector('#task-edit')===qaForm && qaForm.elements.personal_due.value===qaTarget && qaForm.dataset.dirty==='true'","native target-date shortcut during Save remains newer unsaved edit")
check("S.tasks[0].canvas_status.state==='unsubmitted' && S.tasks[0].status==='todo'","native plan remains separate from Canvas submission and personal completion")
check("qaErrors.length===0 && localStorage.length===0 && sessionStorage.length===0","no JavaScript errors or second persistent draft store")
if CommandLine.arguments.count>2{let p=Process();p.executableURL=URL(fileURLWithPath:"/usr/sbin/screencapture");p.arguments=["-x","-l",String(host.window.windowNumber),CommandLine.arguments[2]];try! p.run();p.waitUntilExit();precondition(p.terminationStatus==0)}
host.applicationWillTerminate(Notification(name:NSApplication.willTerminateNotification));host.window.orderOut(nil)
let report:[String:Any]=["status":"PASS","checks":checks,"native_host":"Actual DesktopHost + WKWebView, synthetic loopback state/save","test_only_timer_frames":false,"real_os_authorization":0,"real_os_delivery":0,"real_ai":false,"real_sleep":false]
print(String(data:try! JSONSerialization.data(withJSONObject:report,options:[.sortedKeys]),encoding:.utf8)!)
