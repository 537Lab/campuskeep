// 真实 DesktopHost/WKWebView，服务与页面数据均为隔离的合成 fixture。
import AppKit
import WebKit
import UserNotifications

enum DesktopProfile {
    static let offlineRC=true, manualSyncRC=true, notificationsEnabled=false, demo=true
    static let name="CampusKeep recovery fixture", scheme="campuskeep-beta"
    static var port=Int(CommandLine.arguments[1])!
}
final class LocalService {
    static var events:[String]=[], permissions:[Bool]=[]
    static var hold=false, good=true
    static var pending:[(Bool,String)->Void]=[]
    var diagnostic="synthetic", isChecking=false
    func connect(allowStart:Bool,completion:@escaping(Bool,String)->Void) {
        Self.permissions.append(allowStart)
        if Self.hold {
            isChecking=true
            Self.pending.append { [weak self] good,code in
                self?.isChecking=false
                completion(good,code)
            }
        }
        else { completion(Self.good,Self.good ? "synthetic":"service_failed") }
    }
    func recordLifecycle(_ event:String,milliseconds:Int){Self.events.append(event)}
    func shutdown(){}
}
final class NoOSCenter:NotificationCenterAdapter {
    func status(_ c:@escaping(String)->Void){c("not_requested")}
    func authorize(_ c:@escaping(Bool)->Void){fatalError("禁止系统授权")}
    func snapshot(_ c:@escaping([NativeNotificationPlan],Set<String>)->Void){c([],[])}
    func add(_ p:NativeNotificationPlan,completion:@escaping(Bool)->Void){fatalError("禁止通知发送")}
    func remove(_ ids:[String]){}
    func removeDelivered(_ ids:[String]){}
}
func emit(_ v:[String:Any]){}
func waitFor<T>(_ op:(@escaping(T)->Void)->Void)->T?{nil}
func spin(_ seconds:Double=0.03){RunLoop.current.run(until:Date().addingTimeInterval(seconds))}
func until(_ predicate:()->Bool)->Bool {
    let end=Date().addingTimeInterval(6)
    while Date()<end {if predicate(){return true};spin()};return false
}
var checks:[String]=[], failures:[String]=[]
func check(_ value:@autoclosure()->Bool,_ name:String) {
    if value(){checks.append(name);print("PASS "+name)}else{failures.append(name);print("FAIL "+name)}
}
let app=NSApplication.shared;setbuf(stdout,nil);app.setActivationPolicy(.accessory)
let suite="CampusKeep.RecoveryFixture."+UUID().uuidString
let defaults=UserDefaults(suiteName:suite)!
let host=DesktopHost(notificationCenter:NoOSCenter(),notificationDefaults:defaults,notificationCapable:false)
func eval(_ script:String)->Any? {
    var result:Any?, done=false
    host.web.evaluateJavaScript(script){v,e in result=v;done=true}
    _ = until{done};return result
}
let appearanceDefaults=defaults
func recovered()->Int{LocalService.events.filter{$0=="page_recovered"}.count}
func wake(){host.workspaceDidWake(Notification(name:NSWorkspace.didWakeNotification))}
func mode(_ name:String){_ = eval("window.mode='"+name+"';void 0")}
host.createWindow()
// 无显示帧环境也可跑 Promise 门禁；这不验证真实合成/绘制或物理唤醒。
host.web.configuration.userContentController.addUserScript(WKUserScript(source:"window.requestAnimationFrame=fn=>setTimeout(fn,1)",injectionTime:.atDocumentStart,forMainFrameOnly:true))
host.show("tasks?key=manual%2Frecovery&view=edit")
check(until{LocalService.events.contains("page_presented")},"initial real WK page presented")
check(!host.recoveryStatus.covered,"first presented page hides native status cover")
// The production search action runs against real fixture DOM fields and focuses the active page field.
host.searchPage()
check(until{eval("document.activeElement.id==='due-search'") as? Bool == true},"Cmd+F search action focuses the due search field")
_ = eval("document.getElementById('file-search').focus();void 0")
_ = eval("document.getElementById('due-search').hidden=true;void 0")
host.searchPage()
check(until{eval("document.activeElement.id==='file-search'") as? Bool == true},"Cmd+F search action focuses the file search field")
_ = eval("document.getElementById('due-search').hidden=false;void 0")
_ = eval("window.webkit.messageHandlers.campuskeepAppearance.postMessage({theme:'dark'});void 0")
check(until{NSApp.effectiveAppearance.bestMatch(from:[.darkAqua,.aqua]) == .darkAqua && appearanceDefaults.string(forKey:"CampusKeep.DesktopAppearance")=="dark"},"appearance bridge applies and persists dark preference")
_ = eval("window.webkit.messageHandlers.campuskeepAppearance.postMessage({theme:'light'});void 0")
check(until{appearanceDefaults.string(forKey:"CampusKeep.DesktopAppearance")=="light"},"appearance bridge restores light preference")
// 监听真实 NSView 属性变化，连同两次采样之间的瞬间遮挡也算失败。
var silentPhase:String?="ordinary recheck and wake"
var silentCoverShows:[String]=[]
let coverObservation=host.statusView.superview!.observe(\.isHidden,options:[.new]) { _,change in
    if change.newValue == false,let phase=silentPhase {silentCoverShows.append(phase)}
}
_ = eval("window.savedNode=document.getElementById('draft');savedNode.value='unsaved';window.boot=Object.create(null);void 0")
let originalURL=host.web.url?.absoluteString
let initialNavigationCount=LocalService.events.filter{$0=="navigation_finished"}.count
let starts=LocalService.permissions.filter{$0}.count
// 普通服务复核先挂起，随后唤醒必须升级同一复核，而不是丢掉刷新意图。
mode("delay");LocalService.hold=true
let ordinaryBefore=recovered()
host.show(host.route)
check(LocalService.pending.count==1,"ordinary recheck callback is held before wake")
check(!host.recoveryStatus.covered && !host.recoveryStatus.needsRefresh && recovered()==ordinaryBefore,"ordinary probe keeps loaded page uncovered without requesting refresh")
wake();wake()
check(host.recoveryStatus.needsRefresh,"wake intent survives ordinary recheck guard")
check(LocalService.pending.count==1,"repeated wake merges into held ordinary recheck")
check(!host.recoveryStatus.covered,"wake during held ordinary recheck never covers loaded page")
LocalService.hold=false
if !LocalService.pending.isEmpty {LocalService.pending.removeFirst()(true,"synthetic")}
check(until{eval("window.waiters.length===1") as? Bool == true},"ordinary recheck success starts pending page recovery")
check(!host.recoveryStatus.covered && host.recoveryStatus.needsRefresh && recovered()==ordinaryBefore,"service probe success leaves page uncovered while awaiting actual page recovery")
_ = eval("if(waiters.length)waiters.shift()();void 0")
check(until{recovered()==ordinaryBefore+1 && !host.recoveryStatus.needsRefresh},"ordinary recheck then wake completes actual WK recovery")
mode("success");wake()
check(until{!host.recoveryStatus.recovering && recovered()==ordinaryBefore+2},"wake awaits real async JS ready receipt")
check(!host.recoveryStatus.covered && !host.recoveryStatus.needsRefresh,"ready clears pending refresh while page stays uncovered")
silentPhase=nil
for scenario in ["missing","reject","throw","not_ready"] {
    mode(scenario);wake()
    check(until{host.recoveryStatus.errorVisible && !host.retryButton.isHidden && !host.recoveryStatus.recovering},scenario+" shows nonblocking retry banner")
    check(!host.recoveryStatus.covered,scenario+" failure keeps full-screen cover hidden")
    check(host.recoveryStatus.needsRefresh,scenario+" retains pending refresh")
    let code=scenario == "missing" ? "page_refresh_missing" : (scenario == "not_ready" ? "page_not_ready":"page_refresh_failed")
    check(host.statusLabel.stringValue.contains(code) && host.retryButton.isEnabled,scenario+" exposes actual failure code and enabled native retry")
    mode("success")
    let count=recovered();host.show(host.route)
    check(until{recovered()==count+1},scenario+" serviceNeedsRefresh branch uses recovery")
    check(!host.recoveryStatus.errorVisible && !host.recoveryStatus.covered,scenario+" successful retry hides error banner")
}
silentPhase="delayed Promise and coalesced wake/activation"
mode("delay");let before=recovered();wake()
check(until{eval("window.waiters.length===1") as? Bool == true},"delayed Promise started")
let callsBefore=eval("window.refreshCalls") as? Int
for _ in 0..<4 {wake();host.applicationDidBecomeActive(Notification(name:NSApplication.didBecomeActiveNotification))}
check(!host.recoveryStatus.covered && host.recoveryStatus.needsRefresh && recovered()==before,"delayed Promise keeps loaded page uncovered without committing early")
check(eval("window.waiters.length===1") as? Bool == true,"duplicate wake and activation coalesce")
_ = eval("waiters.shift()();void 0")
check(until{eval("window.waiters.length===1") as? Bool == true},"wake during recovery schedules one subsequent recovery")
check(!host.recoveryStatus.covered && host.recoveryStatus.needsRefresh && recovered()==before,"earlier ready receipt preserves newer wake intent without covering page")
_ = eval("if(waiters.length)waiters.shift()();void 0")
check(until{recovered()==before+1},"delayed ready commits once")
spin(0.15)
check(eval("window.waiters.length===0") as? Bool == true && (eval("window.refreshCalls") as? Int)==callsBefore.map{$0+1},"coalesced wakes finish without infinite recovery loop")
// 第一份回执已成功，但后续唤醒对应的恢复失败，仍必须保留待恢复状态。
mode("delay");wake()
check(until{eval("waiters.length===1") as? Bool == true},"subsequent-failure initial recovery is held")
check(!host.recoveryStatus.covered,"held follow-up refresh stays uncovered until actual failure")
wake();mode("reject");let failedFollowupCount=recovered()
silentPhase=nil
_ = eval("waiters.shift()();void 0")
check(until{host.recoveryStatus.errorVisible && !host.retryButton.isHidden && !host.recoveryStatus.recovering},"newer wake recovery failure retains retry banner")
check(!host.recoveryStatus.covered,"newer wake failure does not cover loaded page")
check(host.recoveryStatus.needsRefresh && recovered()==failedFollowupCount,"older success cannot consume failing newer intent")
mode("success");host.show(host.route)
check(until{recovered()==failedFollowupCount+1 && !host.recoveryStatus.needsRefresh},"ordinary retry consumes intent only after corresponding page success")
check(eval("document.getElementById('draft')===savedNode && savedNode.value==='unsaved' && !!window.boot") as? Bool == true,"same-port recovery preserves exact editor document")
check(host.web.url?.absoluteString==originalURL && LocalService.events.filter{$0=="navigation_finished"}.count==initialNavigationCount,"full query route retained without navigation")
check(LocalService.permissions.filter{$0}.count==starts,"automatic recovery does not gain allowStart permission")

// 点击真实原生重试按钮必须恢复同一文档；等待 Promise 时也不能重新盖住已展示页面。
mode("reject");wake()
check(until{host.recoveryStatus.errorVisible && !host.retryButton.isHidden && !host.recoveryStatus.recovering},"actual refresh failure exposes native retry button")
check(!host.recoveryStatus.covered,"actual refresh failure leaves full-screen cover hidden")
mode("delay");let retryStarts=LocalService.permissions.filter{$0}.count;let retryCount=recovered()
// 点击前已有错误遮罩；从首次隐藏起监听，覆盖点击同步阶段内的重新显示。
var retryCoverHidden=false
var retryCoverShows=0
let retryCoverObservation=host.statusView.superview!.observe(\.isHidden,options:[.new]) { _,change in
    if change.newValue == true {retryCoverHidden=true}
    else if change.newValue == false && retryCoverHidden {retryCoverShows += 1}
}
host.retryButton.performClick(nil)
check(until{eval("waiters.length===1") as? Bool == true},"native retry button starts real async recovery")
check(!host.recoveryStatus.covered && host.recoveryStatus.needsRefresh,"native retry silently waits for delayed Promise")
silentPhase="native retry completion"
_ = eval("waiters.shift()();void 0")
check(until{recovered()==retryCount+1 && !host.recoveryStatus.needsRefresh && !host.recoveryStatus.errorVisible},"native retry consumes intent and hides banner after actual ready receipt")
check(LocalService.permissions.filter{$0}.count==retryStarts+1,"only explicit native retry requests service start permission")
check(eval("document.getElementById('draft')===savedNode && savedNode.value==='unsaved'") as? Bool == true && host.web.url?.absoluteString==originalURL && LocalService.events.filter{$0=="navigation_finished"}.count==initialNavigationCount,"native retry preserves document input and full route without reload")
check(retryCoverHidden && retryCoverShows==0,"native retry never shows error cover again after hiding it")
retryCoverObservation.invalidate()

// 旧页面 Promise 在关闭后返回，不得提交；新错误也不能被旧结果清除。
mode("delay");wake();_ = until{eval("waiters.length===1") as? Bool == true}
let closedCount=recovered()
silentPhase=nil
host.windowWillClose(Notification(name:NSWindow.willCloseNotification));LocalService.good=false
host.show(host.route)
check(host.statusLabel.stringValue.contains("service_failed"),"new generation reports distinct service error")
let newError=host.statusLabel.stringValue
_ = eval("waiters.shift()();void 0");spin(0.15)
check(recovered()==closedCount && !host.recoveryStatus.covered && host.recoveryStatus.errorVisible && host.recoveryStatus.needsRefresh && host.statusLabel.stringValue==newError,"old page receipt cannot clear new-generation error")
LocalService.good=true;mode("success");host.show(host.route)
check(until{recovered()==closedCount+1},"new generation remains recoverable")
silentPhase="late page receipt after close"
mode("delay");wake();_ = until{eval("waiters.length===1") as? Bool == true}
let onlyClosedCount=recovered();host.windowWillClose(Notification(name:NSWindow.willCloseNotification))
_ = eval("waiters.shift()();void 0");spin(0.15)
check(recovered()==onlyClosedCount && !host.recoveryStatus.covered,"page receipt after close cannot commit or cover previously shown page")
silentPhase=nil

// 窄服务执行边界延迟、重复调用：真正的生产回调接受/拒绝结果。
mode("success");host.show(host.route);_ = until{!host.recoveryStatus.recovering}
LocalService.hold=true;wake()
check(LocalService.pending.count==1,"service callback can be scheduled independently")
let old=LocalService.pending.removeFirst()
host.windowWillClose(Notification(name:NSWindow.willCloseNotification));old(false,"obsolete_closed")
check(!host.statusLabel.stringValue.contains("obsolete_closed"),"service callback after close ignored")
LocalService.hold=false;LocalService.good=false;host.show(host.route)
let latest=host.statusLabel.stringValue;let latestCount=recovered()
old(true,"obsolete_success");old(false,"obsolete_error")
check(host.statusLabel.stringValue==latest && recovered()==latestCount && !host.recoveryStatus.covered,"old service callbacks cannot overwrite new connection")
LocalService.good=true;mode("success");host.show(host.route);_ = until{!host.recoveryStatus.recovering}
LocalService.hold=true;wake();let duplicate=LocalService.pending.removeFirst();let duplicateBefore=recovered()
duplicate(true,"synthetic");duplicate(true,"synthetic");duplicate(false,"duplicate_error")
check(until{recovered()==duplicateBefore+1},"duplicate service callback commits one recovery")
check(!host.recoveryStatus.covered && !host.statusLabel.stringValue.contains("duplicate_error"),"duplicate late error ignored")
LocalService.hold=false
check(silentCoverShows.isEmpty,"loaded-page rechecks wake activation and delayed Promises have zero cover flashes: "+silentCoverShows.joined(separator:", "))
coverObservation.invalidate()

// 换端口仅走既有重新连接和受信任来源路径。
let oldPort=DesktopProfile.port;DesktopProfile.port=Int(CommandLine.arguments[2])!
wake()
check(until{host.web.url?.port==DesktopProfile.port && LocalService.events.filter{$0=="page_presented"}.count==2 && !host.recoveryStatus.covered && !host.recoveryStatus.needsRefresh},"changed port reconnects to trusted loopback")
check(host.web.url?.host=="127.0.0.1" && host.web.url?.scheme=="http" && host.web.url?.fragment==URL(string:originalURL!)?.fragment,"changed port retains complete route and origin checks")
DesktopProfile.port=oldPort
host.applicationWillTerminate(Notification(name:NSApplication.willTerminateNotification));host.window.orderOut(nil)
defaults.removePersistentDomain(forName:suite)

// 仅挂起真实 WebKit 计算完毕的首个就绪回执，不替换其结果或生产生命周期逻辑。
final class InitialReceiptWebView: WKWebView {
    var holdReadiness=true
    var receipts:[()->Void]=[]
    override func evaluateJavaScript(_ script:String,completionHandler:((Any?,Error?)->Void)?=nil) {
        super.evaluateJavaScript(script) { [weak self] value,error in
            if let self=self,self.holdReadiness,script=="window.campuskeepPageReady === true",value as? Bool == true {
                self.receipts.append {completionHandler?(value,error)}
            } else {completionHandler?(value,error)}
        }
    }
}
let initialDefaults=UserDefaults(suiteName:suite+".initial")!
let initialHost=DesktopHost(notificationCenter:NoOSCenter(),notificationDefaults:initialDefaults,notificationCapable:false)
initialHost.createWindow()
let initialWeb=InitialReceiptWebView(frame:.zero,configuration:initialHost.web.configuration)
// 与首个宿主使用相同的测试帧调度；第二个真实 WKWebView 也不能依赖不可见窗口绘制。
initialWeb.configuration.userContentController.addUserScript(WKUserScript(source:"window.requestAnimationFrame=fn=>setTimeout(fn,1)",injectionTime:.atDocumentStart,forMainFrameOnly:true))
initialWeb.navigationDelegate=initialHost;initialWeb.uiDelegate=initialHost
initialHost.web.removeFromSuperview()
initialHost.web=initialWeb
initialWeb.translatesAutoresizingMaskIntoConstraints=false
let initialContent=initialHost.window.contentView!
initialContent.addSubview(initialWeb,positioned:.below,relativeTo:nil)
NSLayoutConstraint.activate([
    initialWeb.leadingAnchor.constraint(equalTo:initialContent.leadingAnchor),
    initialWeb.trailingAnchor.constraint(equalTo:initialContent.trailingAnchor),
    initialWeb.topAnchor.constraint(equalTo:initialContent.topAnchor),
    initialWeb.bottomAnchor.constraint(equalTo:initialContent.bottomAnchor)
])
func initialEval(_ script:String)->Any? {
    var value:Any?,done=false
    initialWeb.evaluateJavaScript(script){result,_ in value=result;done=true}
    _ = until{done};return value
}
let initialRecovered=recovered()
let initialPresented=LocalService.events.filter{$0=="page_presented"}.count
initialHost.show("tasks?key=initial%2Freceipt&view=edit")
check(until{!initialWeb.receipts.isEmpty},"initial ready receipt is held after actual WebKit evaluation")
check(!initialHost.recoveryStatus.needsRefresh && initialHost.recoveryStatus.covered,"initial ready receipt has not yet presented page")
_ = initialEval("window.mode='delay';window.savedNode=document.getElementById('draft');savedNode.value='initial unsaved';void 0")
let initialStarts=LocalService.permissions.filter{$0}.count
let initialProbes=LocalService.permissions.filter{!$0}.count
LocalService.hold=true
initialHost.workspaceDidWake(Notification(name:NSWorkspace.didWakeNotification))
initialHost.workspaceDidWake(Notification(name:NSWorkspace.didWakeNotification))
check(initialHost.recoveryStatus.needsRefresh && LocalService.pending.isEmpty,"wake before first ready callback records intent without probing unloaded page")
initialHost.show("tasks?key=latest%2Finitial&view=edit")
initialWeb.holdReadiness=false
let initialReceipts=initialWeb.receipts;initialWeb.receipts=[]
var initialCoverShows=0
let initialCoverObservation=initialHost.statusView.superview!.observe(\.isHidden,options:[.new]) { _,change in
    if change.newValue == false {initialCoverShows += 1}
}
for receipt in initialReceipts {receipt()}
check(LocalService.pending.count==1 && LocalService.permissions.filter{!$0}.count==initialProbes+1,"first ready callback immediately starts one pending wake validation")
check(!initialHost.recoveryStatus.covered && initialHost.recoveryStatus.needsRefresh && recovered()==initialRecovered && LocalService.events.filter{$0=="page_presented"}.count==initialPresented+1,"first ready receipt presents page immediately while preserving pending wake intent")
LocalService.hold=false
if !LocalService.pending.isEmpty {LocalService.pending.removeFirst()(true,"synthetic")}
check(until{initialEval("waiters.length===1") as? Bool == true},"initial wake validation reaches real async page refresh")
check(!initialHost.recoveryStatus.covered && initialHost.recoveryStatus.needsRefresh,"initial follow-up service validation keeps presented page uncovered")
_ = initialEval("if(waiters.length)waiters.shift()();void 0")
check(until{recovered()==initialRecovered+1 && !initialHost.recoveryStatus.covered && !initialHost.recoveryStatus.needsRefresh},"initial pending wake clears only after follow-up page ready receipt")
check(initialEval("refreshCalls===1 && document.getElementById('draft')===savedNode && savedNode.value==='initial unsaved' && location.hash==='#tasks?key=latest%2Finitial&view=edit'") as? Bool == true,"initial wake recovery coalesces and preserves latest route and exact editor document")
check(LocalService.permissions.filter{$0}.count==initialStarts,"initial wake recovery never gains service start permission")
check(initialCoverShows==0 && LocalService.events.filter{$0=="page_presented"}.count==initialPresented+1,"first presentation and pending wake completion have zero cover flashes and one presentation")
initialCoverObservation.invalidate()
initialHost.applicationWillTerminate(Notification(name:NSApplication.willTerminateNotification));initialHost.window.orderOut(nil)
initialDefaults.removePersistentDomain(forName:suite+".initial")
let report:[String:Any] = ["status":failures.isEmpty ? "PASS":"FAIL","checks":checks,"failures":failures,"actual_wkwebview":true,"test_only_timer_frames":true,"physical_sleep":false,"installed_app_acceptance":false,"product_dom":false]
print("RESULT_JSON="+String(data:try! JSONSerialization.data(withJSONObject:report,options:[.sortedKeys]),encoding:.utf8)!)
exit(failures.isEmpty ? 0:1)
