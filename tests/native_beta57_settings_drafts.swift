// Actual DesktopHost + product WKWebView document; synthetic HTTP state/save only.
import AppKit
import WebKit
import UserNotifications

enum DesktopProfile {
 static let offlineRC=true,manualSyncRC=true,notificationsEnabled=false
 static let name="CampusKeep · 设置草稿隔离验收",scheme="campuskeep-beta"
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
let suite="CampusKeep.SettingsDraft."+UUID().uuidString
let defaults=UserDefaults(suiteName:suite)!
defer{defaults.removePersistentDomain(forName:suite)}
let host=DesktopHost(notificationCenter:NoOSCenter(),notificationDefaults:defaults,notificationCapable:false)
func eval(_ js:String)->Any?{var result:Any?,done=false;host.web.evaluateJavaScript(js){v,e in result=v;done=true;if let e=e{print("JS_ERROR",e.localizedDescription)}};let end=Date().addingTimeInterval(5);while !done && Date()<end{spin(0.02)};return result}
func until(_ js:String){let end=Date().addingTimeInterval(10);while Date()<end{if eval(js) as? Bool == true{return};spin()};print("NATIVE_DIAGNOSTIC",host.web.url?.absoluteString ?? "no-url",host.statusLabel.stringValue,"visible",host.window.isVisible,"occlusion",host.window.occlusionState.rawValue,"active",app.isActive);if CommandLine.arguments.count>2{let p=Process();p.executableURL=URL(fileURLWithPath:"/usr/sbin/screencapture");p.arguments=["-x","-l",String(host.window.windowNumber),CommandLine.arguments[2]];try? p.run();p.waitUntilExit()};print("DOM_DIAGNOSTIC",String(describing:eval("JSON.stringify({ready:window.campuskeepPageReady,state:typeof S,visibility:document.visibilityState,focus:document.hasFocus(),forms:document.forms.length,scriptErrors:window.qaErrors||[]})")));preconditionFailure("Synthetic DOM predicate timed out: "+js)}
var checks:[String]=[]
func check(_ v:@autoclosure()->Bool,_ label:String){precondition(v(),label);checks.append(label);print("PASS "+label)}
host.createWindow()
let timerFrames=ProcessInfo.processInfo.environment["CAMPUSKEEP_TEST_TIMER_FRAMES"]=="1"
// Locked console suspends WebKit display frames. Test-only clock, never product code.
if timerFrames{host.web.configuration.userContentController.addUserScript(WKUserScript(source:"window.requestAnimationFrame=callback=>setTimeout(()=>callback(performance.now()),16)",injectionTime:.atDocumentStart,forMainFrameOnly:true))}
host.web.configuration.userContentController.addUserScript(WKUserScript(source:"window.qaErrors=[];window.addEventListener('error',e=>qaErrors.push(e.message))",injectionTime:.atDocumentStart,forMainFrameOnly:true));host.show("settings?section=ai")
until("window.campuskeepPageReady===true && !!document.querySelector('#ai-settings-form')")
_ = eval("window.qaForm=document.querySelector('#ai-settings-form');qaForm.elements.enabled.checked=true;qaForm.elements.enabled.dispatchEvent(new Event('change',{bubbles:true}));qaForm.elements.provider.value='compatible';qaForm.elements.provider.dispatchEvent(new Event('change',{bubbles:true}));qaForm.elements.model.value='synthetic-native-draft';qaForm.elements.base_url.value='https://model.invalid/v1';qaForm.elements.model.dispatchEvent(new Event('input',{bubbles:true}));qaForm.elements.api_key.value='synthetic-ephemeral-not-a-key';qaForm.elements.api_key.dispatchEvent(new Event('input',{bubbles:true}));void 0")
let before=LocalService.connections
host.applicationDidBecomeActive(Notification(name:NSApplication.didBecomeActiveNotification));spin()
until("!refreshPromise")
check(LocalService.connections>before,"foreground invokes actual native service recheck")
check(eval("document.querySelector('#ai-settings-form')===qaForm && qaForm.elements.model.value==='synthetic-native-draft' && qaForm.elements.base_url.value==='https://model.invalid/v1' && qaForm.elements.enabled.checked && qaForm.elements.api_key.value==='synthetic-ephemeral-not-a-key'") as? Bool == true,"actual native foreground refresh retains unsaved product AI form")
host.workspaceDidWake(Notification(name:NSWorkspace.didWakeNotification));spin();until("!refreshPromise")
check(eval("document.querySelector('#ai-settings-form')===qaForm") as? Bool == true,"simulated wake retains same product settings node")
host.window.performClose(nil);spin();host.show(host.route);spin();until("!refreshPromise")
check(eval("document.querySelector('#ai-settings-form')===qaForm") as? Bool == true,"native close and reopen retain live unsaved settings")
_ = eval("qaForm.requestSubmit();void 0")
until("document.querySelector('#ai-settings-form')!==qaForm && S.ai_settings.model==='synthetic-native-draft'")
check(eval("document.querySelector('#ai-settings-form').elements.api_key.value===''") as? Bool == true,"synthetic successful save clears key and renders saved product settings")
_ = eval("window.qaForm=document.querySelector('#ai-settings-form');void 0")
host.applicationDidBecomeActive(Notification(name:NSApplication.didBecomeActiveNotification));spin();until("!refreshPromise")
check(eval("document.querySelector('#ai-settings-form')!==qaForm") as? Bool == true,"saved settings permit subsequent native foreground rerender")
_ = eval("location.hash='settings?section=sync';void 0")
until("!!document.querySelector('#canvas-connection-form')")
_ = eval("window.qaCanvas=document.querySelector('#canvas-connection-form');qaCanvas.elements.canvas_token.value='synthetic-ephemeral-not-a-token';qaCanvas.elements.canvas_token.dispatchEvent(new Event('input',{bubbles:true}));window.qaAuto=document.querySelector('#auto-settings');qaAuto.elements.interval.value='60';qaAuto.elements.interval.dispatchEvent(new Event('change',{bubbles:true}));void 0")
host.applicationDidBecomeActive(Notification(name:NSApplication.didBecomeActiveNotification));spin();until("!refreshPromise")
check(eval("document.querySelector('#canvas-connection-form')===qaCanvas && qaCanvas.elements.canvas_token.value==='synthetic-ephemeral-not-a-token' && document.querySelector('#auto-settings')===qaAuto && qaAuto.elements.interval.value==='60'") as? Bool == true,"native foreground retains adjacent Canvas and automatic-check drafts")
// No secret fields in screenshots, reports, durable settings, or real user data.
_ = eval("qaCanvas.elements.canvas_token.value='';location.hash='settings?section=ai';void 0");spin()
if CommandLine.arguments.count>2{let p=Process();p.executableURL=URL(fileURLWithPath:"/usr/sbin/screencapture");p.arguments=["-x","-l",String(host.window.windowNumber),CommandLine.arguments[2]];try! p.run();p.waitUntilExit();precondition(p.terminationStatus==0)}
host.applicationWillTerminate(Notification(name:NSApplication.willTerminateNotification));host.window.orderOut(nil)
let report:[String:Any]=["status":"PASS","checks":checks,"native_host":"Actual DesktopHost and WKWebView/product JS","state_save":"Synthetic loopback only","test_only_timer_frames":timerFrames,"visual_acceptance":false,"real_os_authorization":0,"real_os_delivery":0,"real_ai":false,"real_sleep":false]
print(String(data:try! JSONSerialization.data(withJSONObject:report,options:[.sortedKeys]),encoding:.utf8)!)
