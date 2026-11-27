#!/usr/bin/env python3
"""Focused synthetic freshness regressions with network creation blocked."""
import json,sys,socket,unittest,ssl,urllib.request,unittest.mock
from pathlib import Path
root=Path(__file__).resolve().parents[1];sys.path[:0]=[str(root/'src'),str(root/'tests')]
attempts=[]
def deny(*args,**kwargs):
    attempts.append('network');raise AssertionError('Network is forbidden in this offline test run')
socket.socket=deny;socket.create_connection=deny
names=['test_deadline_applicability','test_runtime_freshness','test_source_freshness','test_trust_coverage','test_workbench.Core','test_project_state']
suite=unittest.defaultTestLoader.loadTestsFromNames(names)
result=unittest.TextTestRunner(verbosity=2).run(suite)
report={'tests_run':result.testsRun,'failures':[(t.id(),s) for t,s in result.failures], 'errors':[(t.id(),s) for t,s in result.errors],'network_attempts':attempts,'modules':names}
Path(sys.argv[1]).write_text(json.dumps(report,indent=2)+'\n')
raise SystemExit(not result.wasSuccessful() or bool(attempts))
