import json
from pathlib import Path
import subprocess
import unittest

ROOT=Path(__file__).resolve().parents[1]

class NotificationUI(unittest.TestCase):
    def evaluate(self, expression):
        script='''const fs=require('fs'),vm=require('vm');const ctx={S:{application:{channel:'beta',notifications:'user_opt_in'}},document:{addEventListener(){}},window:{addEventListener(){}},setInterval(){},Date,$:()=>null,localStorage:{getItem(){}}};vm.createContext(ctx);vm.runInContext(fs.readFileSync(process.argv[1],'utf8').split("let nativeNotificationState=")[1].replace(/^/,'let nativeNotificationState='),ctx);console.log(JSON.stringify(vm.runInContext(process.argv[2],ctx)));'''
        p=subprocess.run(['node','-e',script,str(ROOT/'src/web/daily-driver.js'),expression],text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr)
        return json.loads(p.stdout)

    def test_opt_in_controls_keep_permission_visible_and_offer_bounded_test(self):
        html=self.evaluate('notificationControls()')
        self.assertIn('system-notification-permission',html)
        self.assertIn('notification-enable',html)
        self.assertIn('notification-test',html)
        self.assertIn('notification-settings',html)

    def test_registration_error_keeps_the_disable_control_available(self):
        html=self.evaluate("window.campuskeepNotificationStatus('enabled');window.campuskeepNotificationStatus('error');notificationControls()")
        self.assertIn('关闭系统通知',html)

    def test_ai_call_timeout_allows_bounded_provider_response(self):
        code=(ROOT/'src/web/app.js').read_text()
        functions=code[code.index('async function localJSON'):code.index('function serviceRecovery')]
        script="const vm=require('vm');let budgets=[];const c={S:{token:'synthetic'},AbortController,fetch:async()=>({ok:true,json:async()=>({ok:true})}),setTimeout:(f,n)=>{budgets.push(n);return 1},clearTimeout(){}};vm.createContext(c);vm.runInContext(process.argv[1],c);vm.runInContext(\"api({action:'ai_summarize'})\",c).then(()=>console.log(JSON.stringify(budgets)))"
        run=subprocess.run(['node','-e',script,functions],text=True,capture_output=True,check=True)
        self.assertEqual(json.loads(run.stdout),[45000])

if __name__=='__main__':unittest.main()
