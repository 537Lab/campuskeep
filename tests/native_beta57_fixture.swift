// Actual product DesktopHost + WKWebView, synthetic service identity/notification boundary.
// Run only with an explicitly prepared isolated service. Never a standalone RC App.
import Foundation
import AppKit
import WebKit
import UserNotifications

enum DesktopProfile {
 static let offlineRC=true,manualSyncRC=true,notificationsEnabled=true
 static let name="CampusKeep · 隔离原生验收",scheme="campuskeep-beta"
 static let port=Int(CommandLine.arguments[1])!
}
final class LocalService {
 static var good=true
 var diagnostic="isolated_fixture",isChecking=false
 func connect(allowStart:Bool,completion:@escaping(Bool,String)->Void){completion(Self.good,"isolated_fixture")}
 func shutdown(){}
 func recordLifecycle(_ event:String,milliseconds:Int){}
}
final class MockCenter:NotificationCenterAdapter {
 var permission="not_requested",permissionRequests=0,adds=0
 var pending:[String:NativeNotificationPlan]=[:]
 func status(_ c:@escaping(String)->Void){c(permission)}
 func authorize(_ c:@escaping(Bool)->Void){permissionRequests+=1;permission="authorized";c(true)}
 func snapshot(_ c:@escaping([NativeNotificationPlan],Set<String>)->Void){c(Array(pending.values),[])}
 func add(_ p:NativeNotificationPlan,completion:@escaping(Bool)->Void){adds+=1;pending[p.id]=p;completion(true)}
 func remove(_ ids:[String]){for id in ids {pending.removeValue(forKey:id)}}
 func removeDelivered(_ ids:[String]){}
}
func emit(_ value:[String:Any]){}
func waitFor<T>(_ op:(@escaping(T)->Void)->Void)->T?{nil}
func spin(_ seconds:Double=0.1){let end=Date().addingTimeInterval(seconds);while Date()<end {if let event=NSApplication.shared.nextEvent(matching:.any,until:Date().addingTimeInterval(0.01),inMode:.default,dequeue:true){NSApplication.shared.sendEvent(event)};NSApplication.shared.updateWindows();RunLoop.current.run(until:Date().addingTimeInterval(0.01))}}
let app=NSApplication.shared;app.setActivationPolicy(.regular);app.finishLaunching()
let center=MockCenter(),suite="CampusKeep.Beta57Fixture."+UUID().uuidString
let defaults=UserDefaults(suiteName:suite)!
defer{defaults.removePersistentDomain(forName:suite)}
let host=DesktopHost(notificationCenter:center,notificationDefaults:defaults,notificationCapable:true)
let output=URL(fileURLWithPath:CommandLine.arguments[2])
func eval(_ js:String)->Any? {
 var result:Any?,done=false
 host.web.evaluateJavaScript(js){v,e in result=v;done=true;if let e=e {print("JS_ERROR",e.localizedDescription)}}
 let deadline=Date().addingTimeInterval(8)
 while !done && Date()<deadline {spin(0.02)}
 return result
}
var checks:[String]=[]
func check(_ v:@autoclosure()->Bool,_ label:String){precondition(v(),label);checks.append(label);print("PASS "+label)}
func until(_ js:String,_ seconds:Double=15){let end=Date().addingTimeInterval(seconds);while Date()<end {if eval(js) as? Bool == true{return};spin()};let debug=String(describing:eval("JSON.stringify({url:location.href,ready:window.campuskeepPageReady,state:typeof S,body:document.body.innerText.slice(0,4000)})"));try? debug.write(to:output.appendingPathComponent("failure-debug.txt"),atomically:true,encoding:.utf8);screenshot("native-fixture-failure");preconditionFailure("Timeout: "+js)}
func screenshot(_ name:String){spin(0.2);let p=Process();p.executableURL=URL(fileURLWithPath:"/usr/sbin/screencapture");p.arguments=["-x","-l",String(host.window.windowNumber),output.appendingPathComponent(name+".png").path];try! p.run();p.waitUntilExit();precondition(p.terminationStatus==0);print("SCREENSHOT",name)}
host.createWindow();host.show("settings?section=reminders")
until("window.campuskeepPageReady===true && !!document.querySelector('#notification-enable')")
_ = eval("S.application.notifications='user_opt_in';S.application.channel='beta';render()")
check(center.permissionRequests==0,"native launch/status never prompts OS permission")
check((eval("document.querySelector('#system-notification-permission').textContent") as? String)=="macOS 尚未授权","native permission state visible")
_ = eval("document.querySelector('#notification-enable').click()")
until("nativeNotificationState==='enabled'")
check(center.permissionRequests==1,"explicit native enable reaches injected adapter once (Mock only)")
_ = eval("window.qaDone=false;api({action:'add_task',title:'【合成测试】原生通知定位',course:'个人',due_at:Date.now()/1000+172800,note:'Synthetic native test only'}).then(r=>{window.qaTaskKey=r.key;return api({action:'task',key:r.key,patch:{reminder_offset:'1'}})}).then(()=>refresh()).then(()=>window.qaDone=true);void 0")
until("window.qaDone===true")
let key=eval("qaTaskKey") as! String
let expected="tasks?key="+(eval("encodeURIComponent(qaTaskKey)") as! String)
check(center.pending.values.contains{$0.route==expected},"native bridge schedules exact synthetic task route")
let adds=center.adds
_ = eval("syncNativeReminders()");spin()
check(center.adds==adds,"native repeated reconciliation does not duplicate request")
host.show(expected);spin()
check((eval("drawer && drawer.key===qaTaskKey") as? Bool)==true,"notification destination opens exact task detail")
_ = eval("document.querySelector('[data-progress=done]').click()")
until("S.tasks.find(t=>t.key===qaTaskKey)?.status==='done'")
check(!center.pending.values.contains{$0.route==expected},"native personal completion cancels scheduled request")
_ = eval("closeDrawer();location.hash='settings?section=reminders'")
host.window.setContentSize(NSSize(width:760,height:650));spin()
screenshot("native-fixture-reminders-narrow")
_ = eval("window.qaDone=false;api({action:'ai_settings',enabled:false,provider:'mock',base_url:'https://api.openai.com/v1',model:'offline-extractive'}).then(()=>refresh()).then(()=>window.qaDone=true);void 0")
until("window.qaDone===true");host.show("settings?section=ai");spin()
check(eval("document.querySelector('#ai-enabled-options').hidden") as? Bool == true,"native AI disabled keeps settings compact")
screenshot("native-fixture-ai-off")
_ = eval("document.querySelector('[name=enabled]').checked=true;document.querySelector('[name=enabled]').dispatchEvent(new Event('change',{bubbles:true}));document.querySelector('#ai-settings-form').requestSubmit()")
until("S.ai_settings.enabled===true")
_ = eval("window.qaPDF=S.local_files.entries.find(f=>f.status==='AVAILABLE'&&/\\.pdf$/i.test(f.name));window.qaSourceTask=S.tasks.find(t=>t.kind==='canvas'&&scope(t)===scope(qaPDF));location.hash='tasks?key='+encodeURIComponent(qaSourceTask.key)")
until("drawer?.key===qaSourceTask.key")
_ = eval("document.querySelector('.ai-disclosure').open=true;let s=aiSelection(qaSourceTask);s.mode='pdf';s.pdfs=[{key:qaPDF.key,start:1,end:1}];showAIConfirm(qaSourceTask.key);void 0")
until("!!document.querySelector('#ai-confirm-call')")
check((eval("document.querySelector('#modal').textContent.includes('第 1–1 页')") as? Bool)==true,"native actual PDF preview shows exact page range")
screenshot("native-fixture-pdf-preview")
_ = eval("document.querySelector('#ai-confirm-call').click()")
until("!aiBusyKeys.size && S.tasks.find(t=>t.key===qaSourceTask.key)?.ai_summary?.status==='ready'")
check(eval("S.tasks.find(t=>t.key===qaSourceTask.key).ai_summary.simulation") as? Bool == true,"native result remains explicitly Mock")
_ = eval("closeDrawer();location.hash='overview'")
LocalService.good=false;host.applicationDidBecomeActive(Notification(name:NSApplication.didBecomeActiveNotification));spin()
check((eval("document.querySelector('#banner').textContent.includes('重新连接')") as? Bool)==true,"native service failure leaves recoverable cached view")
screenshot("native-fixture-service-recovery")
LocalService.good=true;host.applicationDidBecomeActive(Notification(name:NSApplication.didBecomeActiveNotification));spin()
until("document.querySelector('#banner').textContent===''")
host.window.performClose(nil);spin();check(!host.window.isVisible,"fixture closes without background window recreation")
host.show("overview");spin();check(host.window.isVisible,"fixture explicit reopen works")
center.permissionRequests=0
host.applicationWillTerminate(Notification(name:NSApplication.willTerminateNotification));host.window.orderOut(nil)
let report:[String:Any]=["status":"PASS","checks":checks,"native_host":"actual product DesktopHost and WKWebView","notification_center":"injected Mock; not UN OS authorization or delivery","service":"existing product service with restored isolated data; injected host identity","real_os_sleep":false,"external_ai":false]
try! JSONSerialization.data(withJSONObject:report,options:[.prettyPrinted,.sortedKeys]).write(to:output.appendingPathComponent("native-fixture-results.json"))
print("NATIVE_FIXTURE_CHECKS=\(checks.count)")
