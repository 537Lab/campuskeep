# Synced local files / 已同步本地文件

The course files page lists existing indexed course/group files of all types, including assignment ZIPs and documents. File identity includes course/group scope, Canvas file ID and metadata version. / 课程资料列表覆盖 ZIP、文档和课件，以课程或小组、文件标识及版本区分。

Tasks and notices show attachments only when the exact cached source contains an explicit link to a file in the same course. File changes link by file ID; current attachment lists are not a claim about an old change event. / 任务与公告仅按原始链接关联同课程文件；变化记录不冒用历史附件关系。

Attachment associations also require the visible index to match the cached source's exact object hash and observation time. Older indexes without these fields show mapping unavailable until the normal local index generation runs; these controls never rebuild or sync automatically. / 附件关联须同时匹配索引与原文的哈希、观察时间；旧索引保持待核实，入口不自动重建或同步。

Opening and revealing use an opaque indexed key. The server rechecks the canonical download binding, the fixed synced-file subtree and the original download hash before a native action. It does not accept a browser-supplied path. / 打开与定位只接受索引标识；后端重新核对下载映射、受信范围与文件哈希，不接受浏览器路径。

Missing, undownloaded, ambiguous, unsafe or changed files display an explicit status. A source-missing file with an intact mapped local copy is retained. Nothing is deleted, downloaded or synchronized by these entries. / 未下载、缺失、歧义、危险映射或内容变更均有说明，原件不删除、不自动下载。

On macOS, an explicit user click can open the original or reveal it in Finder. Copying the verified local path is an alternative when native opening is unavailable. / macOS 上显式点击可打开或在 Finder 定位；运行环境不支持时，可复制经验证路径。

Local-file catalog and workbench change-record reads use a stable disposable SQLite/WAL snapshot; unsafe, concurrently changing or oversized metadata is unavailable rather than an empty library. The metadata guard limits each DB/WAL component to 64 MiB; original course-file hashing streams without this size limit. Unreadable change records have a separate unavailable status, preserving personal tasks. Offline tests use only isolated files and mocked native actions. Real user file/app opening remains unverified. / 文件目录与工作台变化记录通过稳定私有快照读取；元数据单文件上限 64 MiB，课程原件流式核验不受此限制；读取失败明确不可用且保留个人待办。测试仅使用隔离文件和模拟打开。

Legacy course-file downloads use the same safely opened descriptor for hash verification and response streaming, and recheck the download metadata before responding. Native Open/Reveal passes the verified pathname to macOS; installed handling and changes made by other processes after this handoff are outside offline acceptance. / 旧文件接口以同一安全文件句柄校验并发送，发送前再核对下载元数据；原生打开仍由 macOS 按已核验路径处理，安装版行为及交接后的外部文件变更不属于离线验收。
