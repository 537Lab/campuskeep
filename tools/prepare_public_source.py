#!/usr/bin/env python3
"""Export an audited committed tree into a NEW local publication repository.

Never rewrites development history, sets a remote, pushes, or publishes. Refuses
existing destinations. Original development provenance is intentionally excluded.
"""
import argparse,io,json,os,subprocess,tarfile
from pathlib import Path
from release_audit import audit,public_path

def prepare(source,destination):
    source=source.resolve();destination=destination.resolve()
    if destination.exists():raise ValueError('destination_must_be_new')
    if subprocess.check_output(['git','-C',str(source),'status','--porcelain']).strip():raise ValueError('commit_product_changes_before_packaging')
    result=audit(source,history=False,public_only=True)
    if not result['passed']:raise ValueError('public_source_audit_failed')
    paths=[x.decode() for x in subprocess.check_output(['git','-C',str(source),'ls-files','-z']).split(b'\0') if x and public_path(x.decode())]
    archive=subprocess.check_output(['git','-C',str(source),'archive','--format=tar','HEAD','--',*paths])
    destination.mkdir(parents=True,mode=0o700)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        for item in tar.getmembers():
            target=destination/item.name
            if item.issym() or item.islnk() or not target.resolve().is_relative_to(destination) or not (item.isdir() or item.isfile()):raise ValueError('unsafe_source_archive')
            if item.isdir():target.mkdir(parents=True,exist_ok=True);continue
            target.parent.mkdir(parents=True,exist_ok=True)
            with tar.extractfile(item) as incoming:target.write_bytes(incoming.read())
            target.chmod(item.mode & 0o777)
    subprocess.run(['git','init','--initial-branch=main',str(destination)],check=True,capture_output=True)
    subprocess.run(['git','-C',str(destination),'add','.'],check=True)
    subprocess.run(['git','-C',str(destination),'-c','user.name=Codex','-c','user.email=codex@localhost','commit','-m','Prepare CampusKeep public source candidate'],check=True,capture_output=True)
    public_audit=audit(destination,history=True)
    if not public_audit['passed']:raise ValueError('publication_history_audit_failed')
    return {'files':len(paths),'history_audit_passed':True,'remote_configured':False,'pushed':False,'published':False}

def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--source',type=Path,default=Path(__file__).resolve().parents[1]);p.add_argument('--destination',type=Path,required=True);a=p.parse_args()
    print(json.dumps(prepare(a.source,a.destination),sort_keys=True))
if __name__=='__main__':main()
