// Actual native DesktopHost + current product JS; synthetic loopback only.
import AppKit
import WebKit
import UserNotifications

enum DesktopProfile {
 static let offlineRC=true,manualSyncRC=true,notificationsEnabled=false
 static let name="CampusKeep · 同步恢复验收",scheme="campuskeep-beta"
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
let suite="CampusKeep.SyncQA."+UUID().uuidString
let defaults=UserDefaults(suiteName:suite)!
defer{defaults.removePersistentDomain(forName:suite)}
let host=DesktopHost(notificationCenter:NoOSCenter(),notificationDefaults:defaults,notificationCapable:false)
func eval(_ js:String)->Any?{var result:Any?,done=false;host.web.evaluateJavaScript(js){v,e in result=v;done=true;if let e=e{print("JS_ERROR",e.localizedDescription)}};let end=Date().addingTimeInterval(5);while !done && Date()<end{spin(0.02)};return result}
func until(_ js:String){let end=Date().addingTimeInterval(10);while Date()<end{if eval(js) as? Bool == true{return};spin()};print("DOM",String(describing:eval("document.body.innerText")));preconditionFailure(js)}
var checks:[String]=[]
func check(_ value:Bool,_ name:String){precondition(value,name);checks.append(name);print("PASS "+name)}
func shot(_ name:String){guard CommandLine.arguments.count>2 else{return};host.window.makeKeyAndOrderFront(nil);app.activate(ignoringOtherApps:true);spin(0.4);let p=Process();p.executableURL=URL(fileURLWithPath:"/usr/sbin/screencapture");p.arguments=["-x","-l",String(host.window.windowNumber),CommandLine.arguments[2]+"/"+name];try! p.run();p.waitUntilExit();precondition(p.terminationStatus==0)}
host.createWindow();host.show("settings?section=sync")
until("window.campuskeepPageReady && !!document.querySelector('#auto-settings')")
check(eval("S.auto_sync.mode==='manual' && document.querySelector('[name=interval]').value==='60' && !document.querySelector('[name=consent]').checked") as? Bool == true,"native one-time consent is off; recommends sixty minutes")
_ = eval("document.querySelector('[name=mode][value=periodic]').click();void 0")
check(eval("!document.querySelector('#auto-scope').hidden && document.querySelectorAll('[name=auto_course]:checked').length===1") as? Bool == true,"native recommended scope uses enabled courses only")
_ = eval("document.querySelector('.auto-settings').scrollIntoView({block:'start'});void 0");spin(1)
shot("01-native-opt-in.png")
_ = eval("location.hash='tasks';void 0");until("!!document.querySelector('[data-task]')")
_ = eval("showTask('course_1/assignments/1');window.kept=document.querySelector('#task-edit');kept.elements.note.value='Unsaved native plan';kept.elements.note.dispatchEvent(new Event('input',{bubbles:true}));void 0")
check(eval("document.querySelector('.canvas-facts').textContent.includes('上次未提交')") as? Bool == true,"native historical negative observation is not a current accusation")
let before=LocalService.connections
host.workspaceDidWake(Notification(name:NSWorkspace.didWakeNotification));spin(0.4)
check(LocalService.connections>before && eval("kept===document.querySelector('#task-edit') && kept.elements.note.value==='Unsaved native plan'") as? Bool == true,"real native wake handler preserves dirty plan")
_ = eval("fetch('/qa/advance',{method:'POST'}).then(()=>localJSON('/api/state')).then(({value})=>{applySyncObservation(value);window.qaAdvanced=true});void 0")
until("window.qaAdvanced===true")
check(eval("document.querySelector('.canvas-facts').textContent.includes('已提交') && kept===document.querySelector('#task-edit') && kept.elements.note.value==='Unsaved native plan' && kept.dataset.dirty==='true'") as? Bool == true,"fresh confirmed submission updates native detail independently of unsaved plan")
shot("02-native-receipt-and-draft.png")
_ = eval("fetch('/qa/fail',{method:'POST'}).then(()=>localJSON('/api/state')).then(({value})=>{applySyncObservation(value);window.qaFailed=true});void 0")
until("window.qaFailed===true")
check(eval("syncLabel().includes('未完成') && S.tasks[0].canvas_status.received && kept===document.querySelector('#task-edit')") as? Bool == true,"native failure exposes outcome and retains positive receipt and draft")
_ = eval("window.dispatchEvent(new Event('offline'));window.dispatchEvent(new Event('online'));void 0")
check(eval("kept.elements.note.value==='Unsaved native plan' && S.tasks[0].canvas_status.received") as? Bool == true,"offline and restored connectivity hints do not erase evidence or save drafts")
shot("03-native-failure-retained.png")
host.window.performClose(nil);spin();host.show(host.route);spin()
check(eval("kept===document.querySelector('#task-edit')") as? Bool == true,"native close/reopen retains unsaved task node")
_ = eval("lastFinishedAt=S.desktop_sync.finished_at;closeDrawer();document.querySelector('#discard-edits').click();void 0")
until("!document.querySelector('.drawer')")
check(eval("document.querySelector('.row-main .submission-state').textContent.includes('已提交')") as? Bool == true,"native discard releases deferred task-list source update without saving")
spin(1);shot("04-native-updated-list.png")
host.applicationWillTerminate(Notification(name:NSApplication.willTerminateNotification));host.window.orderOut(nil)
print(String(data:try! JSONSerialization.data(withJSONObject:["status":"PASS","checks":checks,"real_sleep":false,"real_network_change":false,"real_canvas_requests":0,"test_only_timer_frames":false,"window_id":host.window.windowNumber],options:[.sortedKeys]),encoding:.utf8)!)
