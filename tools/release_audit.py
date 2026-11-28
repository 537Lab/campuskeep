#!/usr/bin/env python3
"""Report source/history release risks without printing matched secret values."""
import argparse,json,re,subprocess
from pathlib import Path

PATTERNS={
    'personal_absolute_path':re.compile(rb'(?:/(?:Users|home)/(?!example(?:/|\b)|<)[A-Za-z0-9_.-]+/|C:\\\\Users\\\\(?!example(?:\\\\|\b)|<)[A-Za-z0-9_.-]+\\\\)'),
    'temporary_evidence_path':re.compile(rb'/private/(?:tmp|var/folders)/|/tmp/(?:campuskeep|canvas|cityu|poc)[A-Za-z0-9_.-]*/'),
    'credential_signature':re.compile(rb'(?:sk-[A-Za-z0-9_-]{24,}|gh[pousr]_[A-Za-z0-9]{24,}|AIza[A-Za-z0-9_-]{30,}|AKIA[0-9A-Z]{16}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}|\d{3,}~[A-Za-z0-9_-]{40,})'),
    'private_email':re.compile(rb'[A-Za-z0-9_.+-]+@(?!(?:[A-Za-z0-9-]+\.)*(?:example(?:\.(?:com|org|edu|net|invalid))?|invalid)\b|localhost\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}'),
}
FORBIDDEN_SUFFIXES=('.sqlite3','.db','.log','.key','.pem','.p12','.zip','.pdf','.pptx','.docx','.mp3','.m4a','.wav','.pyc')
FORBIDDEN_PARTS={'app','data','raw','courses','recordings','private','secrets','validation_data',
                 'content_briefs','school_mail','__pycache__','backups','metadata-only',
                 'classroom_packets','assistant_shared','summaries','notifications_pending',
                 'ui_validation_data','.venv','.pytest_cache','.aws','dist','build'}
PUBLIC_ROOT_FILES={'campuskeep','.gitignore','LICENSE','NOTICE.md','README.md','README.en.md','SECURITY.md',
                   'CANVAS_SYNC_SPEC.md','DATA_INVARIANTS.md','IDENTIFIER_REGISTRY.md',
                   'PROJECT_EXECUTION_CONTRACT.md','PUBLIC_RELEASE_CHECKLIST.md',
                   'install.py','build_native.py','build_windows.py','config.example.json',
                   'translation_config.example.json','requirements-optional.txt'}
PUBLIC_DIRECTORIES={'src','macos','windows','tests','tools','docs','config','.github'}

def scan_bytes(data):
    return {name:len(pattern.findall(data)) for name,pattern in PATTERNS.items() if pattern.search(data)}

def public_path(name):
    p=Path(name)
    if len(p.parts)==1 and name not in PUBLIC_ROOT_FILES:return False
    if len(p.parts)>1 and p.parts[0] not in PUBLIC_DIRECTORIES:return False
    return not (p.parts[:2]==('docs','migration') or any(x in FORBIDDEN_PARTS for x in p.parts) or p.suffix in FORBIDDEN_SUFFIXES or p.name in ('config.json','translation_config.json','.env'))

def git(root,*args):
    return subprocess.check_output(['git','-C',str(root),*args])

def audit(root,history=True,public_only=False):
    findings=[];count=0
    for raw in git(root,'ls-files','-z').split(b'\0'):
        if not raw:continue
        name=raw.decode();p=root/name
        if public_only and not public_path(name):continue
        count+=1
        if p.is_symlink():findings.append({'file':name,'risks':{'symlink':1}});continue
        risks=scan_bytes(p.read_bytes())
        if not public_path(name) and not name.startswith('docs/migration/'):
            risks['forbidden_runtime_or_binary_path']=1
        if risks:findings.append({'file':name,'risks':risks})
    historical=[];seen=set()
    if history:
        for commit in git(root,'rev-list','--all').decode().splitlines():
            risks=scan_bytes(git(root,'cat-file','commit',commit))
            if risks:historical.append({'commit':commit[:12],'object_type':'commit','risks':risks})
            for line in git(root,'ls-tree','-r','-z',commit).split(b'\0'):
                if not line:continue
                metadata,name=line.split(b'\t',1);mode,kind,oid=metadata.split()
                if oid in seen:continue
                seen.add(oid)
                risks=scan_bytes(git(root,'cat-file','blob',oid.decode()))
                if mode==b'120000':risks['symlink']=1
                if not public_path(name.decode()) and not name.startswith(b'docs/migration/'):
                    risks['forbidden_runtime_or_binary_path']=1
                if risks:historical.append({'commit':commit[:12],'file':name.decode(),'risks':risks})
    return {'tracked_files_checked':count,'tree_findings':findings,'history_findings':historical,'history_checked':history,
            'matched_values_printed':False,'automated_patterns_are_not_complete_secret_detection':True,
            'passed':not findings and not historical}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);p.add_argument('--tree-only',action='store_true');p.add_argument('--public-files-only',action='store_true');p.add_argument('--report',type=Path);a=p.parse_args()
    result=audit(a.root.resolve(),not a.tree_only,a.public_files_only)
    if a.report:a.report.write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
    print(json.dumps(result,sort_keys=True));return 0 if result['passed'] else 1
if __name__=='__main__':raise SystemExit(main())
