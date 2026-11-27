"""Affected native host routing only, with product JS and synthetic loopback data.

Compiles a disposable test host, never the fixed App. No Canvas/credentials,
LaunchServices cold trial, OS notification center, permission or persistent data.
"""
import http.server
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


class ColdDestinationHost(unittest.TestCase):
    def test_latest_cold_destination_and_warm_draft(self):
        state = {
            'token':'synthetic', 'application':{'channel':'beta','notifications':'disabled_for_channel'},
            'courses':[], 'tasks':[
                {'key':'manual/'+key,'kind':'manual','title':'Synthetic '+key,'course':'个人',
                 'status':'todo','inbox_group':'needs','action_class':'actionable','note':'saved synthetic'}
                for key in ('first','middle','last')],
            'activities':[], 'workspace_preferences':{'theme':'system'},
            'desktop_sync':{'status':'idle','origin':'https://canvas.invalid','course_catalog':[],
                            'connection':{'status':'saved'}},
            'auto_sync':{'mode':'manual'}, 'ai_settings':{'enabled':False},
            'file_sync':{'status':'idle'}, 'file_download':{'status':'idle'},
        }
        writes = []
        web = ROOT / 'src/web'

        class Fixture(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                path = urlsplit(self.path).path
                if path == '/api/state':
                    body, content_type = json.dumps(state).encode(), 'application/json'
                else:
                    file = web / ('index.html' if path == '/' else path[1:])
                    if file.parent != web or not file.is_file():
                        self.send_error(404); return
                    body = file.read_bytes()
                    content_type = {'.js':'application/javascript','.css':'text/css','.svg':'image/svg+xml'}.get(file.suffix,'text/html')
                self.send_response(200); self.send_header('Content-Type',content_type)
                self.end_headers(); self.wfile.write(body)

            def do_POST(self):
                writes.append(self.path); self.send_error(403)

            def log_message(self, format, *args): pass

        server = http.server.ThreadingHTTPServer(('127.0.0.1',0),Fixture)
        thread = threading.Thread(target=server.serve_forever,daemon=True); thread.start()
        source = r'''
import Foundation
import AppKit
import WebKit
import UserNotifications

enum DesktopProfile {
 static let offlineRC=true,manualSyncRC=true,notificationsEnabled=false
 static let name="CampusKeep Synthetic Cold Destination",scheme="campuskeep-beta"
 static let port=PORT
}
final class LocalService {
 static var events:[String]=[],starts=0
 var diagnostic="synthetic",isChecking=false
 func connect(allowStart:Bool,completion:@escaping(Bool,String)->Void){if allowStart {Self.starts+=1};completion(true,"synthetic")}
 func shutdown(){}
 func recordLifecycle(_ event:String,milliseconds:Int){Self.events.append(event)}
}
final class NoSystemCenter:NotificationCenterAdapter {
 var authorizations=0,adds=0
 func status(_ completion:@escaping(String)->Void){completion("not_requested")}
 func authorize(_ completion:@escaping(Bool)->Void){authorizations+=1;completion(false)}
 func snapshot(_ completion:@escaping([NativeNotificationPlan],Set<String>)->Void){completion([],[])}
 func add(_ plan:NativeNotificationPlan,completion:@escaping(Bool)->Void){adds+=1;completion(false)}
 func remove(_ ids:[String]){}
 func removeDelivered(_ ids:[String]){}
}
func emit(_ value:[String:Any]){}
func waitFor<T>(_ operation:(@escaping(T)->Void)->Void)->T? {return nil}
func spin(_ seconds:Double=0.02){RunLoop.current.run(until:Date().addingTimeInterval(seconds))}
func eval(_ host:DesktopHost,_ js:String)->Any? {
 var answer:Any?,done=false
 host.web.evaluateJavaScript(js){v,error in answer=v;done=true}
 let deadline=Date().addingTimeInterval(3)
 while !done && Date()<deadline {spin()}
 return answer
}
func until(_ predicate:()->Bool)->Bool {
 let deadline=Date().addingTimeInterval(8)
 while Date()<deadline {if predicate(){return true};spin()}
 return false
}
var checks:[String]=[],failures:[String]=[]
func check(_ condition:@autoclosure()->Bool,_ label:String){
 if condition(){checks.append(label);print("PASS "+label)}else{failures.append(label);print("FAIL "+label)}
}
let app=NSApplication.shared;app.setActivationPolicy(.accessory)
let suite="CampusKeep.ColdDestination."+UUID().uuidString
let defaults=UserDefaults(suiteName:suite)!,center=NoSystemCenter()
defer{defaults.removePersistentDomain(forName:suite)}
let first="tasks?key=manual%2Ffirst",middle="tasks?key=manual%2Fmiddle",last="tasks?key=manual%2Flast"
let host=DesktopHost(notificationCenter:center,notificationDefaults:defaults,notificationCapable:false)
host.application(app,open:[URL(string:"campuskeep-beta://"+first)!])
check(host.route==first,"pre-window native URL retains destination")
host.createWindow();host.show(host.route)
check(until{eval(host,"typeof drawer!=='undefined' && drawer?.key==='manual/first'") as? Bool == true},"pre-window destination reaches product detail on initial load")
check(until{LocalService.events.contains("page_presented")},"initial data-backed page uses existing ready transition")
host.applicationWillTerminate(Notification(name:NSApplication.willTerminateNotification));host.window.orderOut(nil)

LocalService.events=[];let startsBefore=LocalService.starts
let pending=DesktopHost(notificationCenter:center,notificationDefaults:defaults,notificationCapable:false)
pending.createWindow()
// Hold only the initial state request: navigation finishes while the actual
// product JS has no data-backed ready signal. No product readiness code changes.
let hold="""
window.qaBoot=Math.random();window.qaReleased=false;
const qaFetch=window.fetch.bind(window);
window.fetch=(url,options)=>url==='/api/state'&&!window.qaReleased?
 new Promise(resolve=>{window.qaRelease=()=>{window.qaReleased=true;resolve(qaFetch(url,options))}}):qaFetch(url,options);
"""
pending.web.configuration.userContentController.addUserScript(WKUserScript(source:hold,injectionTime:.atDocumentStart,forMainFrameOnly:true))
pending.show("overview")
check(until{LocalService.events.contains("navigation_finished") && eval(pending,"typeof qaRelease==='function'") as? Bool == true},"fixture reaches navigation_finished with initial state deliberately held")
check(!LocalService.events.contains("page_presented"),"URL delivery window precedes page_presented")
let boot=eval(pending,"qaBoot") as? Double
pending.application(app,open:[URL(string:"campuskeep-beta://"+middle)!])
pending.application(app,open:[URL(string:"campuskeep-beta://"+last)!])
check(pending.route==last,"last of multiple inflight destinations is retained")
_ = eval(pending,"qaRelease();void 0")
check(until{LocalService.events.contains("page_presented")},"held product data eventually reaches existing ready transition")
check(until{eval(pending,"typeof drawer!=='undefined' && drawer?.key==='manual/last'") as? Bool == true},"last inflight destination is applied after ready")
check(eval(pending,"qaBoot") as? Double==boot,"cold route application does not reload the document")
check(LocalService.starts==startsBefore+1,"inflight destination does not start or reconnect service again")
check(LocalService.events.filter{$0=="navigation_finished"}.count==1,"inflight destination does not replace native navigation")

// Actual product dirty-form logic, not a fake draft implementation.
_ = eval(pending,"showTask('manual/last');window.qaForm=document.getElementById('task-edit');qaForm.elements.note.value='unsaved native synthetic';qaForm.elements.note.dispatchEvent(new Event('input',{bubbles:true}));void 0")
pending.show(last);spin(0.15)
check(eval(pending,"document.getElementById('task-edit')===qaForm && qaForm.elements.note.value==='unsaved native synthetic' && qaForm.dataset.dirty==='true'") as? Bool == true,"warm same-destination show preserves live dirty form")
pending.show(first)
check(until{eval(pending,"document.getElementById('modal').open && !!document.getElementById('keep-editing')") as? Bool == true},"warm other-destination keeps existing unsaved-change confirmation")
check(eval(pending,"document.getElementById('task-edit')===qaForm && qaForm.elements.note.value==='unsaved native synthetic' && drawer.key==='manual/last'") as? Bool == true,"warm route cannot bypass product dirty-draft guard")
_ = eval(pending,"document.getElementById('keep-editing').click();void 0")
check(eval(pending,"qaBoot") as? Double==boot,"warm route never reloads the document")
check(center.authorizations==0 && center.adds==0,"injected adapter performs no OS permission or delivery")
pending.applicationWillTerminate(Notification(name:NSApplication.willTerminateNotification));pending.window.orderOut(nil)
let summary:[String:Any]=["status":failures.isEmpty ? "PASS":"FAIL","checks":checks,"failures":failures,"scope":"Disposable actual DesktopHost + product JS; synthetic loopback only. Not a fixed-App cold trial."]
let data=try! JSONSerialization.data(withJSONObject:summary,options:[.sortedKeys])
print("RESULT_JSON="+String(data:data,encoding:.utf8)!)
exit(failures.isEmpty ? 0:1)
'''.replace('PORT',str(server.server_port))
        try:
            with tempfile.TemporaryDirectory(prefix='campuskeep-cold-host-') as tmp:
                tmp = Path(tmp); (tmp/'main.swift').write_text(source)
                compiled = subprocess.run(['xcrun','swiftc','-module-cache-path',str(tmp/'modules'),str(ROOT/'macos/DesktopHost.swift'),str(ROOT/'macos/NativeNotifications.swift'),str(tmp/'main.swift'),'-o',str(tmp/'check')],text=True,capture_output=True,timeout=120)
                self.assertEqual(compiled.returncode,0,compiled.stderr)
                run = subprocess.run([str(tmp/'check')],text=True,capture_output=True,timeout=65)
                print(run.stdout)
                self.assertEqual(run.returncode,0,run.stdout+run.stderr)
                self.assertEqual(writes,[],'No API writes in native routing fixture')
        finally:
            server.shutdown(); server.server_close(); thread.join(5)


if __name__ == '__main__': unittest.main()
