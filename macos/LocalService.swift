import Foundation
import CryptoKit
import Darwin

// Signed bundle settings keep the RC's entire native trust boundary separate.
enum DesktopProfile {
    static var userHome:URL {
        if let owner=getpwuid(getuid()),let directory=owner.pointee.pw_dir {return URL(fileURLWithPath:String(cString:directory))}
        return FileManager.default.homeDirectoryForCurrentUser
    }
    static let channel = Bundle.main.object(forInfoDictionaryKey:"CampusKeepChannel") as? String
    static var channelBuild:Bool {channel == "beta" || channel == "stable"}
    static var notificationsEnabled:Bool { !demo && (!channelBuild || (channel == "beta" && Bundle.main.object(forInfoDictionaryKey:"CampusKeepNotificationsEnabled") as? Bool == true)) }
    static let offlineRC = Bundle.main.object(forInfoDictionaryKey:"CampusKeepOfflineRC") as? Bool == true
    static let demo = Bundle.main.object(forInfoDictionaryKey:"CampusKeepDemo") as? Bool == true
    static let manualSyncRC = !demo && (Bundle.main.object(forInfoDictionaryKey:"CampusKeepManualSyncRC") as? Bool == true)
    static var port = channelBuild ? 0 : (offlineRC ? (Bundle.main.object(forInfoDictionaryKey:"CampusKeepRCPort") as? Int ?? 18591) : 18474)
    static let scheme = Bundle.main.object(forInfoDictionaryKey:"CampusKeepURLScheme") as? String ?? (Bundle.main.object(forInfoDictionaryKey:"CFBundleURLTypes") as? [[String:Any]])?.first?["CFBundleURLSchemes"].flatMap { ($0 as? [String])?.first } ?? "campuskeep"
    static let name = offlineRC ? (Bundle.main.object(forInfoDictionaryKey:"CFBundleDisplayName") as? String ?? "CampusKeep RC1") : "CampusKeep"
    static var serviceFlags:[String] { offlineRC ? ["--offline-rc"] : [] }
}

struct ServiceManifest: Codable {
    let version: Int
    let python_executable: String
    let python_sha256: String
    let release_directory: String
    let files: [String:String]
    let code_resources_sha256: String
    let root: String
    let root_identity: String
    let root_device: UInt64
    let root_inode: UInt64
    let config_path: String
    let config_identity: String
    let server_sha256: String
    let source_commit: String
}
func serviceHash(_ data: Data) -> String { SHA256.hash(data:data).map { String(format:"%02x",$0) }.joined() }

// One native process owns at most one direct child. No launchd registration,
// inherited shell, path search, provider call or automatic crash restart.
final class LoopbackSessionDelegate: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session:URLSession,task:URLSessionTask,willPerformHTTPRedirection response:HTTPURLResponse,newRequest request:URLRequest,completionHandler:@escaping(URLRequest?)->Void) { completionHandler(nil) }
}
final class LocalService {
    private var child: Process?
    private var lockFD: Int32 = -1
    private var channelLockFD: Int32 = -1
    private var busy = false
    private var waiting: [(Bool,String)->Void] = []
    private var startRequested = false
    private var lifecycleLog: String?
    var isChecking:Bool {busy}
    private var stopped = false
    private(set) var diagnostic = "not_checked"
    private func recordChild(_ process:Process,_ event:String,exited:Bool=false,fields:[String:Any]=[:]) {
        guard DesktopProfile.offlineRC,let log=process.standardError as? FileHandle else {return}
        var value:[String:Any]=fields
        value["native_event"]=event
        if exited && !process.isRunning {
            value["exit_status"]=process.terminationStatus
            value["exit_reason"]=process.terminationReason.rawValue
        }
        if let data=try? JSONSerialization.data(withJSONObject:value,options:[.sortedKeys]) {
            try? log.write(contentsOf:data+Data("\n".utf8))
        }
    }
    private let sessionDelegate=LoopbackSessionDelegate()
    private lazy var session: URLSession = {
        let c=URLSessionConfiguration.ephemeral
        c.timeoutIntervalForRequest=1.5; c.timeoutIntervalForResource=2
        c.connectionProxyDictionary=[:]
        return URLSession(configuration:c,delegate:sessionDelegate,delegateQueue:nil)
    }()
    private func fail(_ code:String) throws -> Never { throw NSError(domain:"CampusKeepLocalService",code:1,userInfo:[NSLocalizedDescriptionKey:code]) }
    /// 使用 POSIX realpath 展开系统级软链（如 /tmp -> /private/tmp、/var -> /private/var），
    /// 避免 macOS Foundation 的 URL.resolvingSymlinksInPath() 漏展开 /var 导致 AppTranslocation 与 /tmp 误判 unsafe_ancestor。
    static func canonicalPath(_ path:String) -> String {
        if let resolved = Darwin.realpath(path, nil) {
            defer { free(resolved) }
            return String(cString: resolved)
        }
        return URL(fileURLWithPath:path).standardized.resolvingSymlinksInPath().path
    }
    private func isExternalVolume(_ path:String) -> Bool {
        return path.hasPrefix("/Volumes/")
    }
    private func resolveCustomPrivateRoot(_ defaultPrivateRoot:URL) throws -> URL {
        let pointer=defaultPrivateRoot.appendingPathComponent("storage-location.json")
        guard FileManager.default.fileExists(atPath:pointer.path) else { return defaultPrivateRoot }
        var st=stat()
        guard lstat(pointer.path,&st)==0, (st.st_mode & S_IFMT)==S_IFREG,
              st.st_uid==getuid(), st.st_mode & 0o002==0 else { return defaultPrivateRoot }
        guard let raw=try? Data(contentsOf:pointer),
              let obj=try? JSONSerialization.jsonObject(with:raw) as? [String:Any],
              let targetStr=(obj["base_dir"] as? String)?.trimmingCharacters(in:.whitespacesAndNewlines),
              targetStr.hasPrefix("/") else { return defaultPrivateRoot }
        if targetStr.hasPrefix("/Volumes/") {
            let parts=targetStr.split(separator:"/")
            if parts.count >= 2 {
                let volPath="/Volumes/"+String(parts[1])
                var isDir:ObjCBool=false
                if !FileManager.default.fileExists(atPath:volPath,isDirectory:&isDir) || !isDir.boolValue {
                    try fail("external_drive_missing")
                }
            }
        }
        return URL(fileURLWithPath:targetStr)
    }
    private func securePath(_ path:String, directory:Bool, mutable:Bool=false, allowExternalVolume:Bool=false) throws -> stat {
        guard path.hasPrefix("/"), URL(fileURLWithPath:path).standardized.path == path,
              Self.canonicalPath(path) == path else { try fail("unsafe_path") }
        let isTranslocated = path.contains("/AppTranslocation/")
        // 允许 /Applications 下由管理员账户安装、当前普通标准账户只读执行的已签名应用包（仍严禁 world-writable 0o002）
        let isSharedAppInstall = !mutable && path.hasPrefix("/Applications/")
        let isExtVol = allowExternalVolume && isExternalVolume(path)
        var ancestor=URL(fileURLWithPath:path).deletingLastPathComponent().path
        while ancestor != "/" {
            var parent=stat()
            guard lstat(ancestor,&parent)==0,parent.st_mode & S_IFMT == S_IFDIR,
                  parent.st_uid==0 || parent.st_uid==getuid() || isTranslocated || isSharedAppInstall,
                  parent.st_mode & 0o002==0 ||
                  (isExtVol && ancestor.hasPrefix("/Volumes/")) ||
                  (ancestor=="/private/tmp" && parent.st_uid==0 && parent.st_mode & S_ISVTX != 0) ||
                  (ancestor=="/Applications" && parent.st_uid==0 && parent.st_gid==80 && parent.st_mode & 0o002 == 0) ||
                  (parent.st_mode & S_ISVTX != 0)
            else {try fail("unsafe_ancestor")}
            ancestor=URL(fileURLWithPath:ancestor).deletingLastPathComponent().path
        }
        var s=stat()
        guard lstat(path,&s)==0, (s.st_mode & S_IFMT) == (directory ? S_IFDIR:S_IFREG),
              s.st_uid == getuid() || s.st_uid == 0 || isTranslocated || isSharedAppInstall,
              (s.st_mode & 0o002 == 0 || isExtVol) else { try fail("unsafe_file_identity") }
        // Config may be atomically replaced; only its location/ownership is bound.
        return s
    }
    func verifiedManifest(verifyBundleSignature:Bool = true, readOnly:Bool = false) throws -> ServiceManifest {
        guard let url=Bundle.main.url(forResource:"ServiceManifest",withExtension:"json") else { try fail("trusted_manifest_missing") }
        if verifyBundleSignature {
            let check=Process();check.executableURL=URL(fileURLWithPath:"/usr/bin/codesign")
            check.arguments=["--verify","--deep","--strict",Self.canonicalPath(Bundle.main.bundlePath)]
            check.standardOutput=FileHandle.nullDevice;check.standardError=FileHandle.nullDevice
            try check.run()
            let sealDeadline=Date().addingTimeInterval(DesktopProfile.offlineRC ? 25 : 20)
            while check.isRunning && Date()<sealDeadline {Thread.sleep(forTimeInterval:0.01)}
            if check.isRunning {check.terminate();try fail("bundle_signature_check_timeout")}
            check.waitUntilExit()
            guard check.terminationStatus == 0 else { try fail("bundle_signature_invalid") }
        }
        var m=try JSONDecoder().decode(ServiceManifest.self,from:Data(contentsOf:url))
        guard [1,2].contains(m.version), !m.files.isEmpty, m.files["workbench_server.py"]==m.server_sha256 else { try fail("manifest_invalid") }
        if m.version==2 {
            guard DesktopProfile.channelBuild,
                  let directory=Bundle.main.object(forInfoDictionaryKey:"CampusKeepDataDirectory") as? String,
                  directory == (DesktopProfile.channel == "beta" ? "Beta":"Stable"),
                  let resources=Bundle.main.resourceURL else {try fail("channel_manifest_invalid")}
            let resolvedResources=URL(fileURLWithPath:Self.canonicalPath(resources.path))
            let release=resolvedResources.appendingPathComponent("service")
            // Current portable builds bind a regular executable inside the signed App.
            // Absolute paths remain readable only for rollback of historic channel builds.
            let python:String
            if m.python_executable.hasPrefix("/") {python=Self.canonicalPath(m.python_executable)}
            else {
                guard m.python_executable.hasPrefix("python/bin/"),
                      !m.python_executable.split(separator:"/").contains("..") else {try fail("channel_python_invalid")}
                python=Self.canonicalPath(resolvedResources.appendingPathComponent(m.python_executable).path)
            }
            let homeCanonical=URL(fileURLWithPath:Self.canonicalPath(DesktopProfile.userHome.path))
            let defaultPrivateRoot=homeCanonical.appendingPathComponent("Library/Application Support/CampusKeep/"+directory)
            let canonicalPrivateRoot:URL
            if readOnly {
                let targetPrivateRoot=try resolveCustomPrivateRoot(defaultPrivateRoot)
                canonicalPrivateRoot=URL(fileURLWithPath:Self.canonicalPath(targetPrivateRoot.path))
                let extVol=isExternalVolume(canonicalPrivateRoot.path)
                guard FileManager.default.fileExists(atPath:canonicalPrivateRoot.path) else {try fail("service_unavailable")}
                _=try securePath(canonicalPrivateRoot.path,directory:true,allowExternalVolume:extVol)
                let marker=canonicalPrivateRoot.appendingPathComponent("channel.json")
                _=try securePath(marker.path,directory:false,allowExternalVolume:extVol)
                let chIdentity=try JSONSerialization.jsonObject(with:Data(contentsOf:marker)) as? [String:Any]
                guard chIdentity?["channel"] as? String == DesktopProfile.channel,chIdentity?["version"] as? Int == 1 else {try fail("channel_identity_mismatch")}
            } else {
                try channelLock(defaultPrivateRoot)
                let targetPrivateRoot=try resolveCustomPrivateRoot(defaultPrivateRoot)
                canonicalPrivateRoot=try initializeChannel(targetPrivateRoot)
            }
            let root=Self.canonicalPath(canonicalPrivateRoot.appendingPathComponent("data").path)
            let config=Self.canonicalPath(canonicalPrivateRoot.appendingPathComponent("config.json").path)
            let identity=try securePath(root,directory:true,allowExternalVolume:true)
            m=ServiceManifest(version:2,python_executable:python,python_sha256:m.python_sha256,
                release_directory:release.path,files:m.files,code_resources_sha256:m.code_resources_sha256,
                root:root,root_identity:serviceHash(Data(root.utf8)),root_device:UInt64(identity.st_dev),root_inode:UInt64(identity.st_ino),
                config_path:config,config_identity:serviceHash(Data(config.utf8)),server_sha256:m.server_sha256,source_commit:m.source_commit)
        }
        _=try securePath(m.python_executable,directory:false)
        guard FileManager.default.isExecutableFile(atPath:m.python_executable) else { try fail("python_not_executable") }
        guard serviceHash(try Data(contentsOf:URL(fileURLWithPath:m.python_executable)))==m.python_sha256 else { try fail("python_digest_mismatch") }
        _=try securePath(m.release_directory,directory:true)
        let root=try securePath(m.root,directory:true,allowExternalVolume:true)
        _=try securePath(m.config_path,directory:false,mutable:true,allowExternalVolume:true)
        guard UInt64(root.st_dev)==m.root_device,UInt64(root.st_ino)==m.root_inode,
              serviceHash(Data(m.root.utf8))==m.root_identity,
              serviceHash(Data(m.config_path.utf8))==m.config_identity else { try fail("root_config_identity_mismatch") }
        var actual=Set<String>()
        guard let enumerator=FileManager.default.enumerator(atPath:m.release_directory) else { try fail("release_unreadable") }
        for case let relative as String in enumerator {
            if relative.split(separator:"/").contains("__pycache__") || relative.hasSuffix(".pyc") { try fail("unbound_python_bytecode") }
            let path=m.release_directory+"/"+relative
            var s=stat();guard lstat(path,&s)==0 else { try fail("release_unreadable") }
            if s.st_mode & S_IFMT == S_IFDIR { _=try securePath(path,directory:true);continue }
            _=try securePath(path,directory:false)
            actual.insert(relative)
            guard let expected=m.files[relative], serviceHash(try Data(contentsOf:URL(fileURLWithPath:path)))==expected else { try fail("release_digest_mismatch") }
        }
        guard actual==Set(m.files.keys) else { try fail("release_inventory_mismatch") }
        let aggregate=m.files.keys.sorted().map { $0+"\0"+m.files[$0]!+"\n" }.joined()
        guard serviceHash(Data(aggregate.utf8))==m.code_resources_sha256 else { try fail("manifest_digest_mismatch") }
        lifecycleLog=URL(fileURLWithPath:m.config_path).deletingLastPathComponent().appendingPathComponent("logs/startup.jsonl").path
        return m
    }
    // Bounded, private phase timings only; never course content or credentials.
    func recordLifecycle(_ event:String,milliseconds:Int) {
        guard let path=lifecycleLog,let directory=try? securePath(URL(fileURLWithPath:path).deletingLastPathComponent().path,directory:true),
              directory.st_uid==getuid(),directory.st_mode & 0o077==0 else {return}
        let fd=open(path,O_WRONLY|O_CREAT|O_APPEND|O_NOFOLLOW|O_NONBLOCK,0o600)
        guard fd>=0 else {return};defer {close(fd)}
        var s=stat()
        guard fstat(fd,&s)==0,s.st_uid==getuid(),s.st_mode & S_IFMT==S_IFREG,s.st_nlink==1,s.st_mode & 0o077==0,s.st_size<262144,
              let data=try? JSONSerialization.data(withJSONObject:["event":event,"elapsed_ms":milliseconds,"pid":getpid()],options:[.sortedKeys]) else {return}
        try? FileHandle(fileDescriptor:fd,closeOnDealloc:false).write(contentsOf:data+Data("\n".utf8))
    }
    private func initializeChannel(_ rawPrivateRoot:URL) throws -> URL {
        let fm=FileManager.default
        let extVol=isExternalVolume(rawPrivateRoot.path)
        let created = !fm.fileExists(atPath:rawPrivateRoot.path)
        if created {try fm.createDirectory(at:rawPrivateRoot,withIntermediateDirectories:true,attributes:[.posixPermissions:0o700])}
        let privateRoot=URL(fileURLWithPath:Self.canonicalPath(rawPrivateRoot.path))
        _=try securePath(privateRoot.path,directory:true,allowExternalVolume:extVol)
        // Never adopt a nonempty, unidentified directory as a new writable channel.
        let marker=privateRoot.appendingPathComponent("channel.json")
        if !fm.fileExists(atPath:marker.path) {
            let contents=try fm.contentsOfDirectory(atPath:privateRoot.path)
            guard created || contents.isEmpty else {try fail("channel_requires_explicit_migration")}
            let body:[String:Any] = ["version":1,"channel":DesktopProfile.channel!]
            try JSONSerialization.data(withJSONObject:body,options:[.sortedKeys]).write(to:marker,options:.atomic)
            try? fm.setAttributes([.posixPermissions:0o600],ofItemAtPath:marker.path)
        }
        _=try securePath(marker.path,directory:false,allowExternalVolume:extVol)
        let identity=try JSONSerialization.jsonObject(with:Data(contentsOf:marker)) as? [String:Any]
        guard identity?["channel"] as? String == DesktopProfile.channel,identity?["version"] as? Int == 1 else {try fail("channel_identity_mismatch")}
        for name in ["data","logs","tmp","preferences","recordings"] {
            let path=privateRoot.appendingPathComponent(name)
            if !fm.fileExists(atPath:path.path) {try fm.createDirectory(at:path,withIntermediateDirectories:false,attributes:[.posixPermissions:0o700])}
            let value=try securePath(path.path,directory:true,allowExternalVolume:extVol)
            if extVol {
                guard access(path.path, R_OK | W_OK) == 0 else {try fail("channel_private_permissions_required")}
            } else {
                guard value.st_uid==getuid(),value.st_mode & 0o077==0 else {try fail("channel_private_permissions_required")}
            }
        }
        let config=privateRoot.appendingPathComponent("config.json")
        if !fm.fileExists(atPath:config.path) {
            let body:[String:Any] = ["canvas_url":"https://canvas.example.invalid","app_channel":DesktopProfile.channel!,
                "data_root":privateRoot.appendingPathComponent("data").path,"recordings_root":privateRoot.appendingPathComponent("recordings").path,
                "rc_offline":true,"rc2_desktop":false,"hide_synthetic_courses":true,"rc4":true,"rc41":true,"rc5":true,"rc52":true,"rc53":true,"rc531":true]
            try JSONSerialization.data(withJSONObject:body,options:[.sortedKeys]).write(to:config,options:.atomic)
            try? fm.setAttributes([.posixPermissions:0o600],ofItemAtPath:config.path)
        }
        return privateRoot
    }
    private func channelLock(_ privateRoot:URL) throws {
        if channelLockFD>=0 {return}
        let rawParent=privateRoot.deletingLastPathComponent()
        try FileManager.default.createDirectory(at:rawParent,withIntermediateDirectories:true,attributes:[.posixPermissions:0o700])
        let parent=URL(fileURLWithPath:Self.canonicalPath(rawParent.path))
        try? FileManager.default.setAttributes([.posixPermissions:0o700],ofItemAtPath:parent.path)
        _=try securePath(parent.path,directory:true)
        let fd=open(parent.appendingPathComponent("."+privateRoot.lastPathComponent+".channel.lock").path,O_RDWR|O_CREAT|O_NOFOLLOW|O_NONBLOCK,0o600)
        var info=stat()
        guard fd>=0,fstat(fd,&info)==0,info.st_uid==getuid(),info.st_mode & S_IFMT==S_IFREG,
              info.st_nlink==1,info.st_mode & 0o077==0,flock(fd,LOCK_EX|LOCK_NB)==0 else {
            if fd>=0 {close(fd)}
            try fail("channel_in_use_or_upgrading")
        }
        _=fcntl(fd,F_SETFD,FD_CLOEXEC);channelLockFD=fd
    }
    private func reserveListener() throws -> FileHandle {
        let fd=socket(AF_INET,SOCK_STREAM,0)
        guard fd>=0 else {try fail("loopback_socket_unavailable")}
        var address=sockaddr_in();address.sin_len=UInt8(MemoryLayout<sockaddr_in>.size)
        address.sin_family=sa_family_t(AF_INET);address.sin_port=0;address.sin_addr.s_addr=inet_addr("127.0.0.1")
        let result=withUnsafePointer(to:&address) { ptr in
            ptr.withMemoryRebound(to:sockaddr.self,capacity:1) { Darwin.bind(fd,$0,socklen_t(MemoryLayout<sockaddr_in>.size)) }
        }
        var length=socklen_t(MemoryLayout<sockaddr_in>.size)
        let named=withUnsafeMutablePointer(to:&address) { ptr in
            ptr.withMemoryRebound(to:sockaddr.self,capacity:1) {getsockname(fd,$0,&length)}
        }
        guard result==0,named==0,listen(fd,16)==0 else {close(fd);try fail("loopback_bind_failed")}
        DesktopProfile.port=Int(UInt16(bigEndian:address.sin_port))
        return FileHandle(fileDescriptor:fd,closeOnDealloc:true)
    }
    static func serviceArguments(_ m:ServiceManifest)->[String] {
        return [m.python_executable,"-I","-B",m.release_directory+"/workbench_server.py","--root",m.root,"--port",String(DesktopProfile.port),"--no-background"] + DesktopProfile.serviceFlags + (m.version==2 ? ["--listen-fd","0"]:[])
    }
    static func accepts(_ identity:[String:Any], _ m:ServiceManifest)->Bool {
        return identity["application"] as? String == "CampusKeep" && identity["protocol"] as? Int == 1 &&
            identity["server_sha256"] as? String == m.server_sha256 &&
            identity["code_resources_sha256"] as? String == m.code_resources_sha256 &&
            identity["python_sha256"] as? String == m.python_sha256 &&
            identity["root_identity"] as? String == m.root_identity &&
            identity["config_identity"] as? String == m.config_identity && identity["no_background"] as? Bool == true
    }
    static func acceptsProcess(image:String,arguments:[String],pid:Int32,uid:UInt32,ownedPID:Int32?,manifest m:ServiceManifest)->Bool {
        guard let rawArg0 = arguments.first else { return false }
        var normalizedArgs = arguments
        // macOS Foundation.Process 在 /private/tmp、/private/var (含 AppTranslocation) 下启动子进程时
        // 会把 argv[0] 映射回 /tmp、/var，因此对 argv[0] 与 image 均按 POSIX realpath 规范化后再严格比对。
        normalizedArgs[0] = canonicalPath(rawArg0)
        return uid==getuid() && (ownedPID==nil || ownedPID==pid) && canonicalPath(image)==m.python_executable &&
            normalizedArgs == serviceArguments(m)
    }
    private func trustedListener(_ m:ServiceManifest) -> Bool {
        func reject(_ stage:String,_ fields:[String:Any]=[:])->Bool {
            if let child=self.child {self.recordChild(child,"listener_"+stage,fields:fields)}
            return false
        }
        let p=Process();p.executableURL=URL(fileURLWithPath:"/usr/sbin/lsof")
        p.arguments=["-nP","-i4TCP@127.0.0.1:\(DesktopProfile.port)","-sTCP:LISTEN","-Fpun"]
        let pipe=Pipe();p.standardOutput=pipe;p.standardError=FileHandle.nullDevice
        do {try p.run()} catch {return reject("inspection_launch_failed")}
        let listenerDeadline=Date().addingTimeInterval(4)
        while p.isRunning && Date()<listenerDeadline {Thread.sleep(forTimeInterval:0.01)}
        if p.isRunning {p.terminate();return reject("inspection_timeout")}
        let data=pipe.fileHandleForReading.readDataToEndOfFile();p.waitUntilExit()
        guard p.terminationStatus==0,let output=String(data:data,encoding:.utf8) else {return reject("inspection_failed",["status":p.terminationStatus])}
        let lines=output.split(separator:"\n").map(String.init)
        let pids=Array(Set(lines.filter {$0.hasPrefix("p")}.compactMap {Int32($0.dropFirst())}))
        let uids=Array(Set(lines.filter {$0.hasPrefix("u")}.compactMap {UInt32($0.dropFirst())}))
        let names=Array(Set(lines.filter {$0.hasPrefix("n")}))
        guard pids.count==1,uids==[getuid()],names==["n127.0.0.1:\(DesktopProfile.port)"] else {
            return reject("snapshot_mismatch",["process_count":pids.count,"uid_matches":uids==[getuid()],"address_matches":names==["n127.0.0.1:\(DesktopProfile.port)"]])
        }
        let pid=pids[0]
        if let owned=child,owned.isRunning,owned.processIdentifier != pid {return reject("owned_pid_mismatch")}
        var mib:[Int32]=[CTL_KERN,KERN_PROCARGS2,pid]
        var size=0
        guard sysctl(&mib,3,nil,&size,nil,0)==0,size>4,size<1024*1024 else {return reject("process_size_unavailable")}
        var bytes=[UInt8](repeating:0,count:size)
        guard sysctl(&mib,3,&bytes,&size,nil,0)==0,
              size>=MemoryLayout<Int32>.size,size<=bytes.count else {return reject("process_arguments_unavailable")}
        let argc=bytes.withUnsafeBytes {$0.loadUnaligned(as:Int32.self)}
        guard argc>0,argc<32 else {return reject("argument_count_invalid")}
        var offset=MemoryLayout<Int32>.size
        func string() -> String? {
            let start=offset
            while offset<size,bytes[offset] != 0 {offset += 1}
            guard offset<size else {return nil}
            let value=String(bytes:bytes[start..<offset],encoding:.utf8);offset += 1;return value
        }
        guard let rawImage=string() else {return reject("image_mismatch")}
        let image=Self.canonicalPath(rawImage)
        guard image==m.python_executable else {return reject("image_mismatch")}
        while offset<size,bytes[offset]==0 {offset += 1}
        var arguments=[String]()
        for _ in 0..<argc {guard let arg=string() else {return reject("argument_encoding_invalid")};arguments.append(arg)}
        let accepted=Self.acceptsProcess(image:image,arguments:arguments,pid:pid,uid:uids[0],ownedPID:child?.isRunning==true ? child?.processIdentifier:nil,manifest:m)
        return accepted ? true : reject("arguments_mismatch")
    }
    static func shouldWaitForOwnedReadiness(running:Bool,beforeDeadline:Bool,absent:Bool,pending:Bool,offlineRC:Bool)->Bool {
        // 只要受管 Python 子进程仍在运行且未超时，冷启动期间 TCP 已绑定但尚未返回响应（transportPending）
        // 或操作系统监听快照短暂延迟（pending）均应继续等待，而非在 1.5s 首探超时后误杀后端。
        return running && beforeDeadline && (absent || pending)
    }
    private func probe(_ m:ServiceManifest, completion:@escaping (Bool,Bool,Bool)->Void) {
        session.dataTask(with:URL(string:"http://127.0.0.1:\(DesktopProfile.port)/api/identity")!) { data,response,error in
            let absent=(error as NSError?)?.code == NSURLErrorCannotConnectToHost
            let value=data.flatMap {try? JSONSerialization.jsonObject(with:$0)} as? [String:Any]
            let identityGood=(response as? HTTPURLResponse)?.statusCode==200 && value.map {Self.accepts($0,m)} == true
            let listenerGood=identityGood && self.trustedListener(m)
            let good=identityGood && listenerGood
            let transportPending=response==nil && error != nil
            let pending=transportPending || (identityGood && !listenerGood)
            if let child=self.child, !good {
                self.recordChild(child,"probe",fields:["identity_matches":identityGood,"listener_matches":listenerGood,
                    "http_status":(response as? HTTPURLResponse)?.statusCode ?? 0,"transport_error":(error as NSError?)?.code ?? 0,
                    "absent":absent,"pending":pending])
            }
            DispatchQueue.main.async { completion(good,absent,pending) }
        }.resume()
    }
    private func channelRuntimePort(_ m:ServiceManifest) throws -> Int {
        let runtimeURL=URL(fileURLWithPath:m.config_path).deletingLastPathComponent().appendingPathComponent("logs/runtime.json")
        guard FileManager.default.fileExists(atPath:runtimeURL.path) else {try fail("service_unavailable")}
        let extVol=isExternalVolume(runtimeURL.path)
        _=try securePath(runtimeURL.path,directory:false,mutable:true,allowExternalVolume:extVol)
        let raw=try Data(contentsOf:runtimeURL)
        guard raw.count <= 65536,
              let obj=try JSONSerialization.jsonObject(with:raw) as? [String:Any],
              let port=obj["port"] as? Int,(1...65535).contains(port) else {try fail("service_unavailable")}
        guard obj["root_identity"] as? String == m.root_identity else {try fail("root_config_identity_mismatch")}
        guard obj["resources"] as? String == m.code_resources_sha256 else {try fail("foreign_or_unverified_service")}
        return port
    }
    private func applicationLock(_ m:ServiceManifest) throws {
        let lockPath=m.root+"/.native-application.lock"
        if lockFD >= 0 {
            var held=stat()
            var target=stat()
            let matches=fstat(lockFD,&held)==0 && lstat(lockPath,&target)==0 &&
                (target.st_mode & S_IFMT)==S_IFREG &&
                held.st_dev==target.st_dev && held.st_ino==target.st_ino
            if matches {return}
            close(lockFD);lockFD = -1
            try fail("application_lock_root_changed")
        }
        let fd=open(lockPath,O_RDWR|O_CREAT|O_NOFOLLOW|O_NONBLOCK,0o600)
        guard fd >= 0 else {try fail("application_lock_unavailable")}
        var s=stat()
        guard fstat(fd,&s)==0,s.st_uid==getuid(),s.st_mode & S_IFMT == S_IFREG,s.st_nlink==1,s.st_mode & 0o077==0,
              flock(fd,LOCK_EX|LOCK_NB)==0 else {close(fd);try fail("another_native_application_owns_root")}
        _=fcntl(fd,F_SETFD,FD_CLOEXEC);lockFD=fd
    }
    private let verifyQueue = DispatchQueue(label: "io.campuskeep.localservice.verify", qos: .userInitiated)
    func connect(allowStart:Bool, readOnly:Bool = false, completion:@escaping (Bool,String)->Void) {
        guard !stopped else {completion(false,"service_stopped");return}
        if busy {waiting.append(completion);startRequested = startRequested || allowStart;return}
        let verifyOnly = readOnly && !allowStart
        startRequested=allowStart
        busy=true
        // 将 codesign 验证与文件清单哈希放到后台串行队列，避免阻塞主线程 UI 及超时保护定时器
        verifyQueue.async { [weak self] in
            guard let self=self else {return}
            let manifestResult: Result<(ServiceManifest, Int?), Error>
            do {
                let m = try self.verifiedManifest(readOnly: verifyOnly)
                let discoveredPort: Int?
                if verifyOnly {
                    discoveredPort = m.version == 2 ? try self.channelRuntimePort(m) : nil
                } else {
                    try self.applicationLock(m)
                    discoveredPort = nil
                }
                manifestResult = .success((m, discoveredPort))
            } catch {
                manifestResult = .failure(error)
            }
            DispatchQueue.main.async { [weak self] in
                guard let self=self,!self.stopped else {return}
                switch manifestResult {
                case .failure(let error):
                    self.finish(false,(error as NSError).localizedDescription,completion)
                case .success(let (m, discoveredPort)):
                    if let port = discoveredPort {
                        DesktopProfile.port = port
                    }
                    let connected: (Bool,Bool,Bool)->Void = { [weak self] good,absent,_ in
                        guard let self=self,!self.stopped else {return}
                        if good {self.finish(true,"verified_existing_service",completion);return}
                        guard absent,self.startRequested else {self.finish(false,absent ? "service_unavailable":"foreign_or_unverified_service",completion);return}
                        if let child=self.child,child.isRunning {self.finish(false,"owned_service_not_ready",completion);return}
                        do {
                            // m.version == 2 为同步直连启动，刚刚已完成完整清单与签名校验，避免 0ms 内重复哈希 17MB Python 与全部源码。
                            if m.version != 2 {
                                _=try self.verifiedManifest(verifyBundleSignature: false)
                            }
                            let p=Process();p.executableURL=URL(fileURLWithPath:m.python_executable)
                            p.currentDirectoryURL=URL(fileURLWithPath:m.release_directory)
                            let listener = m.version==2 ? try self.reserveListener():nil
                            p.arguments=Array(Self.serviceArguments(m).dropFirst())
                            if let listener=listener {p.standardInput=listener}
                            p.environment=["HOME":DesktopProfile.userHome.path,"PATH":"/usr/bin:/bin","LANG":"en_US.UTF-8","PYTHONNOUSERSITE":"1","PYTHONDONTWRITEBYTECODE":"1","CAMPUSKEEP_CONFIG":m.config_path]
                            if DesktopProfile.channelBuild, let resources=Bundle.main.resourceURL {
                                let resolvedResources=URL(fileURLWithPath:Self.canonicalPath(resources.path))
                                if m.python_executable.hasPrefix(resolvedResources.appendingPathComponent("python/bin/").path) {
                                    p.environment?["SSL_CERT_FILE"]=resolvedResources.appendingPathComponent("python/ssl/cert.pem").path
                                }
                            }
                            p.standardOutput=FileHandle.nullDevice;p.standardError=FileHandle.nullDevice
                            let logs=URL(fileURLWithPath:m.config_path).deletingLastPathComponent().appendingPathComponent("logs").path
                            let logsExtVol=self.isExternalVolume(logs)
                            if let directory=try? self.securePath(logs,directory:true,allowExternalVolume:logsExtVol),
                               (logsExtVol ? access(logs, R_OK | W_OK) == 0 : (directory.st_uid==getuid() && directory.st_mode & 0o077==0)) {
                                let fd=open(logs+"/service.log",O_WRONLY|O_CREAT|O_APPEND|O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC,0o600)
                                var info=stat()
                                if fd>=0,fstat(fd,&info)==0,info.st_nlink==1,
                                   info.st_mode & S_IFMT==S_IFREG,
                                   (logsExtVol || (info.st_uid==getuid() && info.st_mode & 0o077==0)) {
                                    p.standardError=FileHandle(fileDescriptor:fd,closeOnDealloc:true)
                                } else {
                                    if fd>=0 {close(fd)}
                                    if DesktopProfile.offlineRC { try self.fail("rc_private_logs_required") }
                                }
                            } else if DesktopProfile.offlineRC {
                                try self.fail("rc_private_logs_required")
                            }
                            self.child=p
                            self.recordChild(p,"launch_requested")
                            try p.run()
                            try? listener?.close()
                            let launchedPID = p.processIdentifier
                            self.recordChild(p,"child_started")
                            self.waitReady(m,process:p,pid:launchedPID,startedAt:Date(),deadline:Date().addingTimeInterval(DesktopProfile.offlineRC ? 35 : 25),completion:completion)
                        } catch {
                            if let p=self.child {self.recordChild(p,"launch_failed")}
                            let detail = (error as NSError).localizedDescription
                            self.finish(false, detail.isEmpty ? "owned_service_start_failed" : detail, completion)
                        }
                    }
                    if !verifyOnly && m.version==2 && self.child?.isRunning != true {connected(false,true,false)}
                    else {self.probe(m,completion:connected)}
                }
            }
        }
    }
    private func finish(_ good:Bool,_ code:String,_ completion:(Bool,String)->Void) {
        let callbacks=waiting;waiting=[];busy=false;startRequested=false;diagnostic=code
        completion(good,code)
        for callback in callbacks {callback(good,code)}
    }
    private func waitReady(_ m:ServiceManifest,process:Process,pid:Int32,startedAt:Date,deadline:Date,completion:@escaping (Bool,String)->Void) {
        guard !stopped else {return}
        probe(m) { [weak self] good,absent,pending in
            guard let self=self,!self.stopped else {return}
            let sameLiveProcess = self.child === process && process.isRunning && process.processIdentifier == pid
            if good && sameLiveProcess {
                self.recordChild(process,"ready")
                self.finish(true,"verified_owned_service",completion);return
            }
            if good && !sameLiveProcess {
                self.recordChild(process,"readiness_process_changed",exited:true)
                self.terminateOwned();self.finish(false,"owned_service_readiness_failed",completion);return
            }
            // Binding precedes Store initialization. A transport timeout or a
            // lagging OS listener snapshot is pending only for this direct owned
            // child. No page loads until the unchanged full trust check passes.
            // A reachable endpoint with a foreign identity still fails immediately.
            guard Self.shouldWaitForOwnedReadiness(running:sameLiveProcess,beforeDeadline:Date()<deadline,
                    absent:absent,pending:pending,offlineRC:DesktopProfile.offlineRC) else {
                self.recordChild(process,"readiness_failed",exited:true)
                self.terminateOwned();self.finish(false,"owned_service_readiness_failed",completion);return
            }
            let interval:Double = Date().timeIntervalSince(startedAt) < 3.0 ? 0.08 : 0.2
            DispatchQueue.main.asyncAfter(deadline:.now()+interval) {self.waitReady(m,process:process,pid:pid,startedAt:startedAt,deadline:deadline,completion:completion)}
        }
    }
    private func terminateOwned() {
        guard let p=child else {return}
        if p.isRunning {
            p.terminate()
            let deadline=Date().addingTimeInterval(2)
            while p.isRunning && Date()<deadline {Thread.sleep(forTimeInterval:0.02)}
            if p.isRunning {
                kill(p.processIdentifier,SIGKILL)
                let killDeadline=Date().addingTimeInterval(0.5)
                while p.isRunning && Date()<killDeadline {Thread.sleep(forTimeInterval:0.02)}
            }
        }
        child=nil
    }
    func shutdown() {stopped=true;session.invalidateAndCancel();terminateOwned();if lockFD>=0 {close(lockFD);lockFD = -1};if channelLockFD>=0 {close(channelLockFD);channelLockFD = -1}}
}
