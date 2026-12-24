# 隐私与安全

CampusKeep 是通用 Canvas 高校学习工作台（内置 36 所高校官方域名，支持任意 Canvas 院校链接自动识别），属于独立、免费开源项目，不是任何高校的官方服务，未获校方背书或官方认证。它可处理课程内容、提交状态、课程成员信息、作业截止日期、个人笔记、录音和转写。安装者应把数据目录当作个人敏感数据保护。长期保存合法获取的副本不代表取得教师或学校内容的知识产权，也不允许绕过后来失效的访问控制。项目能采取本地最小化和访问控制措施，但无法替代设备加密、账号安全、学校政策或云服务商的数据条款。有关课程要求、截止日期和其他学术信息，请以所在高校发布的最新 Canvas 页面和通知为准。

## 默认边界

- Canvas token 只用于当前用户有权访问的 Canvas API。不得将 token 放入源码、配置模板、Git 历史、issue、日志或模型输入。
- 数据库、raw snapshots、下载文件、课堂录音和个人笔记默认保存在本地；`.gitignore` 应涵盖它们及常见密钥配置。
- Canvas Group API 返回的成员名单与成员关系保存在本地原始快照/SQLite 历史；当前云镜像的来源白名单不上传这些原始记录。课程文件、group 资源、公告/作业阅读页或用户导出材料仍可能含姓名、group 名称、课程上下文或其他个人信息，不能把“成员名单 API 记录不上传”理解成“云盘中没有任何 group 相关信息”。
- 云桥默认关闭。启用 rclone 后会上传已下载 Canvas 课程文件和生成的 `assistant_shared` 阅读副本；本地文件夹模式会发布支持格式的课程文件及 `assistant_shared` 内容。原始 API 快照、SQLite 历史、raw `summaries/`、根目录 `LATEST_CHANGES.txt`、完整 `STUDY_INDEX`、邮件正文、原始录音和凭证应排除。已发布的公告、作业和课程文件可能包含姓名或其他个人信息，系统不承诺匿名化；用户明确导出的课堂文字包可能含课堂笔记并会被镜像。只使用新建的专用空目录；代码的冲突检查不是对整个网盘的完整安全扫描，镜像器也不会替用户删除已有文件。启用前先抽查内容与共享设置。
- 本地备份的 `--include-files` 选项可能包含 raw snapshots、课程文件、邮件正文、课堂材料包和 `assistant_shared` 中的个人笔记；`--include-recordings` 会复制配置中的原始录音目录。请使用加密且由你控制的目标目录。备份配置仅包含非密钥设置。
- AI enrichment 和云盘访问应由用户分别启用。若发送给模型，应明确显示 provider、内容种类和发送动作；密钥不得与文本同包。
- 原始 Canvas 数据和本地文件应保留，以便核对译文、摘要、变化和分类结果。
- 检测到 Canvas 对象缺失时，只有在上游返回了完整、成功的列表后才可记录“首次缺失”。错误、分页中断、权限不足和临时空结果不能作为删除证明。删除原因无证据时必须写 `unknown`。
- 用户原有文件不自动覆盖、移动或删除；完整下载先核对大小/哈希，异常版本另存并保留证据。
- 课堂转写是机器输出；词项匹配仅为候选。产品界面应保留时间戳、原音和资料版本以便复核。

## 传输与外部服务

核心 Canvas API 应使用 HTTPS，并且只在 Canvas 官方域名请求中发送 Canvas Authorization header。遇到跨域文件链接或重定向时，不能泄漏该 header。代码会排除若干已知的敏感原始数据与派生索引，但不会扫描、识别并清除所有课程文件或阅读材料中的姓名、学号、邮件地址、同学信息或其他个人内容。不要把“名单索引被排除”理解成“剩余云镜像已匿名化”；用户必须逐项抽查发布材料。

如果启用云盘，课程资料进入用户个人或机构云账户，受该服务商保留、分享和区域策略约束。程序上传成功不能证明远端访问控制符合用户预期；上线前检查目录共享设置，并使用测试文件验证。

如果启用 AI，课程公告、作业、课件节选、转写材料是否发送，以用户选择和 provider 配置为准。敏感范围包括学号/姓名、同学信息、评分、提交内容、课程内部材料、声音和用户笔记。发布版本应默认不发送，或在首次启用前明确询问并显示确切数据范围。用户须自行阅读 provider 的隐私和保留政策。

## 公开仓库发布检查

发布者应审查**最终 Git tree 和全部历史**，确认没有：

- Canvas token、OAuth access/refresh token、API key、Cookie、Keychain dump 或 rclone 配置；
- 个人邮箱、用户 ID、学校租户 ID、私有云盘目录和本机绝对路径；
- 课程公告/讨论、作业提交、名单、原始数据库、截图、录音、课堂转写或个人笔记；
- 真实 Canvas API 响应、带签名下载 URL，或能反推出用户/学校账号的测试样本；
- 预编译的个人应用状态、钥匙串导出/凭证值、缓存、日志、`__pycache__` 或数据库 WAL/SHM 文件。

只使用合成测试数据。若历史提交曾含凭证，删除当前文件不足以修复；应撤销凭证并清理或重写 Git 历史，再确认公开副本。

## 数据所有权、保留与备份

本地历史记录和课程文件的保留策略由用户配置。云盘不是天然备份；同步删除可能传播删除。对重要资料另做加密备份，并定期抽样恢复。卸载程序不得未经用户明确操作清空数据目录。

## Privacy and security (English)

CampusKeep is independent and unofficial. It keeps legally obtained academic copies under the student's control; it does not transfer copyright or bypass later access restrictions. Follow the institution's current rules and protect the Mac and its backups with encryption and account security.

- Canvas credentials remain in the user's local macOS Keychain. The application uses the process owner's OS account and a stable service; it never puts the credential in source, argv, configuration, logs, exports, or model input. `doctor` reads only item metadata. Profile/discovery commands output aggregate, sanitized results rather than account fields.
- Raw snapshots, history, files, annotations, recordings and transcripts are local by default. Metadata-only results also contain private academic/account data and must not enter Git, issues, CI artifacts or public release packages. Metadata storage/checkpoints never advance canonical full-sync freshness.
- Canvas access uses HTTPS. Authorization is sent only to the configured Canvas origin and removed on cross-origin redirects. Signed URL parameters and credential-bearing response fields are scrubbed from persisted snapshots; this does not anonymize academic content or guarantee removal of every conceivable secret format.
- Cloud, mail and AI are disabled by default. The cloud whitelist excludes raw responses, SQLite, complete internal indexes, group/member API records, mail bodies, original recordings and credentials. Allowed files/reading copies may still contain names, licensed course content and user notes. Review content and sharing permissions, use a new dedicated empty target, and validate cloud readback separately from assistant connector access.
- AI enrichment requires the user's explicit provider/data-sharing choice. Recordings, grading/submissions, names, course text and notes can be sensitive. Optional providers/ASR engines/models have separate costs, licenses and data policies. Machine translations/transcripts/matches require comparison with their original sources.
- A failed or incomplete endpoint never proves deletion. Preserve copies when access disappears; record unknown causes rather than inventing them. UI source times come from completed Canvas source generations/per-endpoint observations, not index generation or a recent failed run.
- The workbench binds loopback and checks Host, Origin and a local request token before writes. This is not a defense against another malicious local process with the same user's access. Do not publish/proxy the workbench onto a network.
- Backups may include full mail bodies, raw snapshots, exported notes and recordings when requested. Keep them private/encrypted. App updates and uninstall must not silently delete the data library.

Before publication, review the exact public tree AND all its Git history. Exclude credentials, private account/course identifiers, personal emails/paths, real responses, notebooks/course exports, databases/journals, recordings/transcripts, logs and personal builds. Automated scans are supplementary; synthetic examples and a manually reviewed whitelist are required. Never paste real data into a security report. Use the reporting instructions in [SECURITY.md](../SECURITY.md).
