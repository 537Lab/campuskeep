#!/usr/bin/env python3
"""Direct sandboxed native PDF open after existing Catalog revalidation.

Only one verified private PDF may be passed to Apple's Preview. No shell.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import sys
REPO=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(REPO/'src'))
import c1_preflight as g
from local_files import Catalog


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser();p.add_argument('--root',required=True);a=p.parse_args()
    root=Path(a.root);g.directory(root,private=True);tempfile.tempdir=str(root/'tmp')
    raw=g.regular_bytes(root/'pdf-inspection.json');inspection=json.loads(raw)
    g.require(inspection['safe_for_local_preview'] is True and inspection['active_features']==[],'pdf_active_features_rejected')
    os.environ['CAMPUSKEEP_CONFIG']=str(root/'config.json')
    import settings
    data=root/'data';catalog=Catalog(data,settings.canvas_url())
    with catalog.open_verified(inspection['catalog_key']) as verified:
        g.require(str(verified.path)==inspection['pdf_file'] and verified.path.suffix.lower()=='.pdf'
                  and hashlib.sha256(verified.stream.read()).hexdigest()==inspection['pdf_sha256'] and verified.unchanged(),'native_pdf_integrity_failed')
        policy=REPO/'docs/migration/c1fr2-20261016/native-no-network.sb'
        g.require(g.regular_bytes(policy)==b'(version 1)\n(allow default)\n(deny network-outbound)\n','native_network_policy_changed')
        command=['/usr/bin/sandbox-exec','-f',str(policy),'/System/Applications/Preview.app/Contents/MacOS/Preview','-ApplePersistenceIgnoreState','YES',str(verified.path)]
        def audit(event,args):
            if event in ('socket.connect','socket.connect_ex','socket.getaddrinfo','os.system'):raise PermissionError('local_open_network_or_shell_denied')
            if event=='subprocess.Popen' and (args[0]!='/usr/bin/sandbox-exec' or list(args[1])!=command):raise PermissionError('unapproved_native_command')
            if event=='sqlite3.connect' and args[0]!=':memory:':
                g.require(str(args[0]).removeprefix('file:').startswith(str(root)),'outside_private_database')
        sys.addaudithook(audit)
        with (root/'native-final-attempt.lock').open('xb'):
            pass
        evidence={'status':'NOT_VERIFIED','pdf_sha256':inspection['pdf_sha256'],
                  'catalog_verified_before':True,'network_policy':'DENY_ALL_OUTBOUND_DIRECT_PREVIEW_BINARY',
                  'actual_visible_window_verified':False}
        try:
            with (root/'native-preview-final-private.log').open('xb') as log:
                result=subprocess.Popen(command,stdout=log,stderr=log,start_new_session=True)
            time.sleep(2)
            evidence.update(pid=result.pid,returncode=result.poll(),metadata_unchanged_after=verified.unchanged())
            # Preview may legitimately add last-used metadata. Reverify exact current path and content.
            with Catalog(data,settings.canvas_url()).open_verified(inspection['catalog_key']) as current:
                evidence['catalog_verified_after']=hashlib.sha256(current.stream.read()).hexdigest()==inspection['pdf_sha256'] and current.unchanged()
            if evidence['returncode'] is None:
                evidence['status']='PROCESS_RUNNING_UI_OBSERVATION_UNAVAILABLE'
            elif evidence['returncode']==0:
                evidence['status']='PROCESS_EXITED_ZERO_NO_VISIBLE_OPEN_PROOF'
            else:
                evidence['status']='NATIVE_PROCESS_EXIT_FAILURE'
        except Exception as error:
            evidence['status']='NATIVE_LOCAL_OPEN_FAILED'
            evidence['failure_type']=type(error).__name__
        (root/'native-open-receipt.json').write_text(json.dumps(evidence,indent=2))
        print(json.dumps(evidence))

if __name__=='__main__':main()
