"""Actual AppKit/WKWebView host lifecycle with a synthetic loopback and injected service.
No production service/data, Canvas, OS permissions, or system sleep/network change.
"""
import http.server
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest

ROOT=Path(__file__).resolve().parents[1]
HTML='''<!doctype html><meta charset="utf-8"><title>Synthetic lifecycle</title><div id="banner"></div><h1>CampusKeep 合成生命周期验收</h1><input id="draft" value="unchanged"><script>let refreshes=0;function serviceRecovery(){return '重新连接 · Synthetic offline'}function refresh(){refreshes++;document.querySelector('#banner').textContent=''}window.campuskeepPageReady=true;addEventListener('load',()=>webkit.messageHandlers.campuskeepPage.postMessage('ready'));</script>'''

class Lifecycle(unittest.TestCase):
    def test_real_host_recovers_foreground_service_and_webview(self):
        class Fixture(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200);self.send_header('Content-Type','text/html;charset=utf-8');self.end_headers();self.wfile.write(HTML.encode())
            def log_message(self,format,*args):pass
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Fixture)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        source=r'''
import Foundation
import AppKit
import WebKit
import UserNotifications

enum DesktopProfile {
 static let offlineRC=true,manualSyncRC=true,notificationsEnabled=false
 static let name="CampusKeep Synthetic Lifecycle",scheme="campuskeep-beta"
 static let port=PORT
}
final class LocalService {
 static var good=true,connections=0
 var diagnostic="synthetic",isChecking=false
 func connect(allowStart:Bool,completion:@escaping(Bool,String)->Void){Self.connections+=1;completion(Self.good,"synthetic")}
 func shutdown(){}
 func recordLifecycle(_ event:String,milliseconds:Int){}
}
func emit(_ value:[String:Any]){}
func waitFor<T>(_ operation:(@escaping(T)->Void)->Void)->T? {return nil}
func spin(_ seconds:Double=0.2){RunLoop.current.run(until:Date().addingTimeInterval(seconds))}
func eval(_ host:DesktopHost,_ js:String)->Any? {
 var answer:Any?,done=false
 host.web.evaluateJavaScript(js){v,_ in answer=v;done=true}
 let deadline=Date().addingTimeInterval(3)
 while !done && Date()<deadline {spin(0.02)}
 return answer
}
var checks:[String]=[]
func check(_ condition:@autoclosure()->Bool,_ label:String){precondition(condition(),label);checks.append(label);print("PASS "+label)}
let app=NSApplication.shared;app.setActivationPolicy(.accessory)
let suite="CampusKeep.Lifecycle."+UUID().uuidString
let defaults=UserDefaults(suiteName:suite)!
defer{defaults.removePersistentDomain(forName:suite)}
let host=DesktopHost(notificationCenter:nil, notificationDefaults:defaults, notificationCapable:false)
host.show("tasks?key=manual%2Fsynthetic")
check(host.route=="tasks?key=manual%2Fsynthetic","notification route before native window is retained")
host.createWindow();LocalService.good=false;host.show(host.route)
check(!host.retryButton.isHidden,"startup temporarily unavailable offers retry without losing route")
LocalService.good=true;host.reconnect()
let deadline=Date().addingTimeInterval(6)
while Date()<deadline && eval(host,"document.querySelector('#draft')!=null") as? Bool != true {spin(0.05)}
spin()
check(eval(host,"document.querySelector('#draft')!=null") as? Bool == true,"native initial document loads without blank")
_ = eval(host,"document.querySelector('#draft').value='unsaved synthetic'")
host.window.performClose(nil);spin()
check(!host.window.isVisible,"close remains closed")
host.show(host.route);spin()
check(eval(host,"document.querySelector('#draft').value") as? String == "unsaved synthetic","warm reopen retains unsaved draft")
let before=LocalService.connections
host.applicationDidBecomeActive(Notification(name:NSApplication.didBecomeActiveNotification));spin()
check(LocalService.connections>before,"foreground rechecks trusted service")
let beforeWake=LocalService.connections
host.workspaceDidWake(Notification(name:NSWorkspace.didWakeNotification));spin()
check(LocalService.connections>beforeWake,"simulated workspace wake uses the product recovery handler")
LocalService.good=false
host.applicationDidBecomeActive(Notification(name:NSApplication.didBecomeActiveNotification));spin()
check((eval(host,"document.querySelector('#banner').textContent") as? String ?? "").contains("重新连接"),"mid-session failure keeps page with retry")
LocalService.good=true
host.applicationDidBecomeActive(Notification(name:NSApplication.didBecomeActiveNotification));spin()
check(eval(host,"document.querySelector('#banner').textContent") as? String == "","foreground service recovery clears failure banner")
check(eval(host,"document.querySelector('#draft').value") as? String == "unsaved synthetic","service recovery preserves unsaved draft")
_ = eval(host,"location.hash='tasks?key=manual%2Fother'")
host.webViewWebContentProcessDidTerminate(host.web)
check(!host.retryButton.isHidden,"WebView failure exposes native recovery button")
host.reconnect();spin(1)
check(host.web.url?.fragment=="tasks?key=manual%2Fother","WebView recovery returns to exact task route")
host.window.performClose(nil)
host.webViewWebContentProcessDidTerminate(host.web);spin()
check(!host.window.isVisible,"closed-window WebView failure never reopens window")
host.show(host.route);spin(1)
check(eval(host,"document.querySelector('#draft')!=null") as? Bool == true,"closed-window crash recovers on explicit reopen")
host.applicationWillTerminate(Notification(name:NSApplication.willTerminateNotification))
host.window.orderOut(nil)
print("LIFECYCLE_CHECKS=\(checks.count); REAL_SLEEP=NOT_TESTED")
'''.replace('PORT',str(server.server_port))
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp=Path(tmp);(tmp/'main.swift').write_text(source)
                p=subprocess.run(['xcrun','swiftc','-module-cache-path',str(tmp/'modules'),str(ROOT/'macos/DesktopHost.swift'),str(ROOT/'macos/NativeNotifications.swift'),str(tmp/'main.swift'),'-o',str(tmp/'check')],text=True,capture_output=True)
                self.assertEqual(p.returncode,0,p.stderr)
                run=subprocess.run([str(tmp/'check')],text=True,capture_output=True,timeout=35)
                self.assertEqual(run.returncode,0,run.stdout+run.stderr)
                print(run.stdout)
        finally:
            server.shutdown();server.server_close();thread.join(5)

if __name__=='__main__':unittest.main()
