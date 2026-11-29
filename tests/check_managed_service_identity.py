"""Offline Swift identity admission test; no listeners or native permissions."""
import pathlib
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
HARNESS = r'''
import Foundation
import Darwin
let m=ServiceManifest(version:1,python_executable:"/python",python_sha256:"python",release_directory:"/src",files:["workbench_server.py":"server"],code_resources_sha256:"code",root:"/root",root_identity:"root",root_device:1,root_inode:2,config_path:"/config",config_identity:"config",server_sha256:"server",source_commit:"commit")
let good:[String:Any] = ["application":"CampusKeep","protocol":1,"python_sha256":"python","server_sha256":"server","code_resources_sha256":"code","root_identity":"root","config_identity":"config","no_background":true]
precondition(LocalService.accepts(good,m))
for key in good.keys {
    var missing=good; missing.removeValue(forKey:key)
    precondition(!LocalService.accepts(missing,m),"missing " + key)
    var foreign=good;foreign[key]="foreign"
    precondition(!LocalService.accepts(foreign,m),"foreign " + key)
}
var bg=good;bg["no_background"]=false
precondition(!LocalService.accepts(bg,m))
var protocol2=good;protocol2["protocol"]=2
precondition(!LocalService.accepts(protocol2,m))
precondition(serviceHash(Data("a\0b\n".utf8)) == "c44fd6a430a7bc50fbce1c2e5e59524585d1556808abfbf28b7d791774d30ec9")
let argv=["/python","-I","-B","/src/workbench_server.py","--root","/root","--port","18474","--no-background"]
precondition(LocalService.acceptsProcess(image:"/python",arguments:argv,pid:42,uid:getuid(),ownedPID:42,manifest:m))
precondition(!LocalService.acceptsProcess(image:"/foreign",arguments:argv,pid:42,uid:getuid(),ownedPID:42,manifest:m))
precondition(!LocalService.acceptsProcess(image:"/python",arguments:argv,pid:43,uid:getuid(),ownedPID:42,manifest:m))
precondition(!LocalService.acceptsProcess(image:"/python",arguments:argv,pid:42,uid:getuid()+1,ownedPID:nil,manifest:m))
for index in argv.indices {
    var foreign=argv;foreign[index]="foreign"
    precondition(!LocalService.acceptsProcess(image:"/python",arguments:foreign,pid:42,uid:getuid(),ownedPID:nil,manifest:m))
}
precondition(!LocalService.acceptsProcess(image:"/python",arguments:argv+["--background"],pid:42,uid:getuid(),ownedPID:nil,manifest:m))
for rc in [false,true] {
    precondition(!LocalService.shouldWaitForOwnedReadiness(running:false,beforeDeadline:true,absent:true,pending:true,offlineRC:rc))
    precondition(!LocalService.shouldWaitForOwnedReadiness(running:true,beforeDeadline:false,absent:true,pending:true,offlineRC:rc))
    precondition(!LocalService.shouldWaitForOwnedReadiness(running:true,beforeDeadline:true,absent:false,pending:false,offlineRC:rc))
    precondition(LocalService.shouldWaitForOwnedReadiness(running:true,beforeDeadline:true,absent:true,pending:false,offlineRC:rc))
    precondition(LocalService.shouldWaitForOwnedReadiness(running:true,beforeDeadline:true,absent:false,pending:true,offlineRC:rc))
}
precondition(LocalService.canonicalPath("/tmp") == "/private/tmp")
precondition(LocalService.canonicalPath("/var") == "/private/var")
let tmpManifest = ServiceManifest(version:1,python_executable:"/private/tmp",python_sha256:"python",release_directory:"/src",files:["workbench_server.py":"server"],code_resources_sha256:"code",root:"/root",root_identity:"root",root_device:1,root_inode:2,config_path:"/config",config_identity:"config",server_sha256:"server",source_commit:"commit")
let tmpArgv = ["/tmp","-I","-B","/src/workbench_server.py","--root","/root","--port","18474","--no-background"]
precondition(LocalService.acceptsProcess(image:"/tmp",arguments:tmpArgv,pid:42,uid:getuid(),ownedPID:42,manifest:tmpManifest))
precondition(!LocalService.acceptsProcess(image:"/var",arguments:tmpArgv,pid:42,uid:getuid(),ownedPID:42,manifest:tmpManifest))
print("PASS: 18 HTTP identity + 15 process cases + 10 bounded readiness + 2 canonicalPath cases")
'''

def main():
    import hashlib
    source = HARNESS.replace('c44fd6a430a7bc50fbce1c2e5e59524585d1556808abfbf28b7d791774d30ec9', hashlib.sha256(b'a\0b\n').hexdigest())
    with tempfile.TemporaryDirectory(prefix='campuskeep-identity-') as tmp:
        tmp=pathlib.Path(tmp)
        (tmp/'main.swift').write_text(source)
        command=['xcrun','swiftc','-module-cache-path',str(tmp/'cache'),str(ROOT/'macos/LocalService.swift'),str(tmp/'main.swift'),'-o',str(tmp/'identity')]
        subprocess.run(command,check=True)
        subprocess.run([str(tmp/'identity')],check=True)

if __name__=='__main__':main()
