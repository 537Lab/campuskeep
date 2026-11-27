"""Offline synthetic persistence/preview bridge. No real configuration."""
import json
import sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import reminder_policy
import time
import reminder_preferences
from workbench_server import Workbench
root=Path(sys.argv[1])
assert root.parent==Path('/private/tmp') and root.name.startswith('campuskeep-reminders-browser-')
with patch('ui_preferences.base_dir',return_value=root):
    try:
        if sys.argv[2]=='save':result=reminder_preferences.save(json.load(sys.stdin))
        elif sys.argv[2]=='read':result=reminder_preferences.snapshot()
        else:
            wb=Workbench.__new__(Workbench);wb.token='synthetic-nonce';wb.root=root
            now=time.time()
            fixture=reminder_policy.preview(reminder_policy.examples(now),reminder_preferences.snapshot()['values'],now=now) | {'dataset':'SYNTHETIC_TEST_ONLY','available':True,'data_status':'UNKNOWN','note':'合成测试示例 / Synthetic test examples, not your export inventory','courses':[{'id':'9001','label':'DEMO1001'},{'id':'9002','label':'DEMO1002'}], 'course_list_status':'UNKNOWN'}
            with patch('reminder_local_candidates.inventory',return_value=fixture):result=wb.reminders_preview()
    except ValueError as error:result={'error':str(error)}
    print(json.dumps(result))
