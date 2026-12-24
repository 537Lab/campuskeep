# 功能、依赖与边界

CampusKeep 是通用 Canvas 高校学习工作台（内置 36 所高校官方域名，支持任意 Canvas 院校链接自动识别），属于独立、免费开源、本地优先的学习系统；它不是任何高校的官方项目，未获校方背书或官方认证。此处仅描述软件定位与数据源，不是许可或政策解释。有关课程要求与截止时间，请以所在高校的官方 Canvas 页面和校方通知为准。系统采用“本地核心 + 可选接入”的设计；“可选”表示关闭该接入后，本地同步核心仍应运行，不表示该功能在任何电脑或 ChatGPT 账号上都能直接使用。用户需填入自己学校的 HTTPS Canvas 根地址（或从内置 36 所高校列表中选择）。发布包中的实现状态应以仓库代码和本页的“状态”栏为准。

## 数据流与依赖

| 功能 | 输入与输出 | 依赖 | 失败时的行为 / 验收方法 |
|---|---|---|---|
| Canvas 课程发现 | Canvas 当前用户的注册课程、学期和 enrollment 状态 → 本地数据库 | Canvas REST API、用户自己的 API token、网络 | 失败必须记为同步错误；不能把失败当作“没有新内容”或删除 |
| Canvas 课程采集 | 课程信息、Modules/Items、Announcements、Assignments 和本人提交、Pages、Discussions、Files/Folders、Quizzes、Rubrics、Calendar、教师/TA 等 → 本地原始快照和摘要 | 具体 API endpoint 及课程权限 | 每个 endpoint 单独记录成功时间和错误；403/404 可能表示资源不存在或权限不足，不可推断原因 |
| Group 采集 | 用户可见的 group、成员/成员关系、文件、页面、讨论和日历 → 本地记录 | Canvas 返回用户可见的 group 及相应端点 | 名单和成员关系作为原始 API 数据留在本地数据库/快照；云镜像不包含这些原始名单。镜像的课程资源或用户生成阅读材料仍可能提到 group 名称或项目内容；不读取或绕过未授权内容 |
| 本地文件镜像 | 可访问的课程文件及新版本 → 本地按版本保存 | Canvas 文件权限、磁盘空间 | 先完成下载并核对大小/哈希；失败或内容消失不删除旧文件 |
| 历史与状态 | 每轮运行、原始快照、对象版本、最后观察时间、首次缺失和可证明原因 → 本地数据库与人类可读状态 | 本地存储 | `first_missing` 只应由成功且完整的发现结果产生；原因没有证据时标为 `unknown` |
| 本地备份 | 数据库、配置副本、状态；可选复制文件类数据、`assistant_shared` 与原始录音 → 指定本机/外接磁盘目录 | 独立的可写目标目录、足够空间；建议加密备份介质 | 数据库做 SQLite integrity_check；manifest 记录类别和源数据大小，尚无逐文件校验；邮件正文和课堂笔记属于敏感数据；实际恢复需手动演练 |
| 任务和变化界面 | 作业、Canvas 截止时间、提交状态、变化记录 → 本地网页界面 | 本地服务/浏览器；前端与后端版本一致 | 不把勾选个人待办误作 Canvas 提交；需要显示原始链接和最后同步时间 |
| 定时运行 | 固定时间或登录后计划 → 自动触发本地同步 | macOS `launchd` 或其他操作系统计划任务 | 睡眠/关机/无网络时会延迟；唤醒后应进行补跑；用健康页和运行日志确认，不凭“计划已安装”宣称同步成功 |
| 数据时效显示 | Canvas endpoint 的最后成功时间与索引/摘要/云盘生成时间分开显示 | 最近同步状态可用 | 公告、作业、文件等核心源超过 6 小时应标记过期；新索引时间不能刷新失败端点的数据时效 |
| 云盘镜像 | 默认关闭；本地文件夹模式发布支持格式的课程文件和 `assistant_shared` 内容；rclone 模式发布已下载的 Canvas 课程文件及 `assistant_shared` 阅读副本 → 云盘 | 个人云盘客户端或 rclone + 用户自有 OAuth 登录；目标必须由用户新建为空的专用目录 | 原始 API 快照、SQLite 历史（含 group 成员/关系名单）、raw `summaries/`、根目录 `LATEST_CHANGES.txt`、完整 `STUDY_INDEX`、邮件正文、原始录音和凭证排除；云镜像可能含公告/作业文本、姓名、课程/group 上下文、用户笔记等个人信息，没有自动匿名化保证。镜像器不是清理工具，不会清除目标中的无关旧文件；首次配置前手动确认目标为空。`remote_check_passed` 表示执行过 rclone 单向核对，具体校验强度因服务而异 |
| ChatGPT/GPT 读取 | 已上传的课程阅读副本 → ChatGPT 搜索/读取 | 独立 ChatGPT 云盘 App/Connector，且有相应账号和地域支持 | 以 ChatGPT 能找到并打开一个唯一测试文件为验收；上传成功不能替代此检查 |
| 录音转写 | `recordings_root/<课程>/01_原始录音/<录音文件>` → 本地机器转写与时间轴；默认根目录为 `~/Documents/Class Recordings` | 独立安装的离线 ASR 引擎、模型权重、足够算力和空间；目录中的课程名用于匹配 Canvas 课程资料 | 当前 workbench 按目录发现录音，不是任意文件选择器；结果写到同课程目录下的 `02_转写/<录音名>_<原音哈希>/`。失败只标记转写未完成；保留原音和已完成分段；ASR 文本必须标注为机器结果。集成未通过公开发布端到端验收 |
| 转写匹配课件 | 时间轴片段 → 同课程的通知/课件文字候选 | 已成功转写；课程阅读索引 | 相似度只产生候选，不表示匹配正确；人工核对原音、原文、文件版本 |
| Apple Reminders | 重要截止事项 → macOS 提醒事项条目 | macOS 原生桥接程序、提醒事项权限、版本匹配的 Swift/SDK 工具链 | 实验性；Swift bridge 源码存在，但公开安装器不构建/安装该桥，真实创建、更新与读回仍待 release 验收；不随仓库分发预编译 app |
| 翻译、摘要、步骤 | 指定公告/作业文本 → 中文摘要、分段翻译和有证据的步骤 | 用户配置的 AI provider；密钥安全存储；用户同意发送范围 | 实验性；provider 错误不得阻断同步；缓存应按源内容版本；必须保留原文和模型失败状态；配置示例和本地单测不代表真实 provider 已验收 |
| 重要程度分类与提醒策略 | Canvas 分值、原始通知和用户复核 → 优先级、全文/摘要策略和待办步骤 | 本地规则可用；高质量翻译/步骤需要启用受支持的模型 provider；系统提醒需 native bridge | 正分值事项保持最高优先级；不计分仍可重要；模型判断要显示证据并允许人工核对 |
| Gmail 本地缓存 | Gmail 搜索结果与邮件正文 → 独立本地缓存 | 用户自建 Google OAuth Desktop client、只读 Gmail OAuth、配置搜索 query | 默认关闭；每 15 分钟轮询，最多每轮 200 条；不显示在 Canvas 界面、不自动跨源去重、不发给 GPT、不上传云盘；需要单独验收 OAuth 和限量行为 |

## 功能依赖图

```mermaid
flowchart TD
  C[Canvas REST API] --> S[本地同步核心]
  S --> H[本地数据库与原始历史]
  S --> F[本地课程文件]
  H --> U[本地学习界面与待办]
  F --> U
  U --> N[可选 macOS 通知 / Reminders]
  F --> I[本地课程文字索引]
  A[用户本地录音] --> T[可选离线 ASR]
  T --> M[时间轴与课件匹配候选]
  I --> M
  H --> L[可选 AI 翻译与摘要]
  F --> L
  L --> P[外部 AI provider；用户启用后发送选定文本]
  G[Gmail 只读授权] --> GM[独立的本地邮件缓存]
  GM -. 不默认合并或上传 .-> U
  U --> R[可选云盘镜像；需专用空目录]
  F --> R
  R --> G[外部 ChatGPT 云盘 Connector]
```

云盘、AI 和转写都从属于本地资料，而不是 Canvas 同步成功的前提。邮件保持独立本地缓存，不会自动与 Canvas 去重或上传。Reminder 由本机 bridge 操作，不会替用户提交作业。课堂匹配不会自动确认关联文件。

## 推荐启用顺序

1. 只安装本地核心，使用空数据目录和测试/只读 Canvas 凭证完成同步检查。
2. 检查课程范围、端点状态、下载目录及原始历史，再启用定时运行。
3. 如果需要云桥，先新建一个专用空目录（不要复用整个网盘、已有课程目录或共享目录），用临时测试 remote 上传唯一、无私人信息的文件，做远端读回和哈希检查。正式镜像只复制白名单内容，不替用户清理既有云盘文件。
4. 如果需要 ChatGPT 直接查询，另外连接对应的云盘 App，并让 ChatGPT 查找并打开该唯一测试文件。
5. 最后按需启用翻译、提醒、ASR 和录音匹配，并分别授权、验证；代码存在不等于该接入已能由安装器完整配置。

## 不能从功能名称推断的事

- Canvas API token 只能访问当前用户有权访问的内容；它不会提升课程权限。
- “同步成功”只描述已实现且本轮成功的端点，不证明所有课程内容都能读取。
- `points_possible` 是作业上的分值字段，不一定是课程总评的百分比。重要程度还应结合原文要求、评分结构和用户复核。
- 课程页面、测验题目、评分标准等端点可能被学校隐藏或禁止。不能把 403/404 自动解释为文件已删除。
- 本地通知需电脑工作且系统允许显示；合盖时新事件不会凭空抵达。已同步至 iCloud 的未来提醒可能由其他设备执行，设备设置需自行验证。
- GPT/ChatGPT 的云盘连接和本项目无关，可能因套餐、workspace 策略、学校管理员、地区和 provider 产品变化而不可用。

## Coverage and personal progress / 覆盖与个人进度

The health page lists every locally recorded endpoint, its latest outcome/check, last success and affected feature. OK requires a recent successful observation in the matching completed source generation. A partial generation remains PARTIAL; 403/404 means UNAVAILABLE for that attempt; aged evidence is STALE; legacy, missing or unmatched observations are UNKNOWN. Feature summaries cover only listed observations, never unobserved endpoints. Empty successful lists prove endpoint access, not the presence of resources. File metadata does not prove a download/index succeeded, and course dates do not prove the user's effective DDL. No live account coverage is inferred from these synthetic checks.

健康页列出所有本地已记录接口、最近结果/检查、最后成功及影响功能。OK 需要与已完成来源轮次匹配的近期成功观察；部分轮次为 PARTIAL；403/404 表示本次 UNAVAILABLE；旧证据为 STALE；缺失、不匹配和旧格式为 UNKNOWN。功能汇总只覆盖已列出的观察，不能推断未记录接口。成功空列表不证明有资源；文件元数据不证明下载/索引成功；课程日期不证明个人有效 DDL。合成验证不代表真实账户覆盖。

Task checkboxes and Apple Reminders completion record personal progress in `workbench.sqlite3`. Canvas submission values remain derived from source evidence in `history.sqlite3` and completed generation confirmation. Task cards and exports label the completion basis: a personal edit versus a display default based on Canvas observation. A checked box never submits to Canvas or establishes submission truth.

待办勾选和苹果提醒事项完成只记录 `workbench.sqlite3` 的个人进度。Canvas 提交值来自 `history.sqlite3` 的来源证据及已完成轮次确认。任务卡与导出区分个人编辑和依据 Canvas 观察自动显示的完成；勾选不会向 Canvas 提交，也不证明已提交。

### Personal-plan save recovery / 个人计划保存恢复

If a save reply is interrupted, the editor keeps the draft and checks the exact local save receipt. “Save result not yet confirmed” does not mean the plan was lost. Use “Check save result”, or explicitly retry the same save; typing entered afterwards remains a separate unsaved draft. A later change from another window requires reviewing the saved version before continuing with your draft. A Markdown export warning does not undo a plan already saved locally. Confirmed saves retain their normal Undo action.

保存响应中断时，编辑器保留草稿并核对本机保存回执。“保存结果尚未确认”不等于计划丢失。可以选择“核对保存结果”，或明确“重试本次保存”；后来输入的内容仍是未保存草稿，不随重试提交。另一窗口已修改计划时，先查看已保存版本，再决定是否保留当前草稿继续编辑。Markdown 导出待更新不会撤销已经保存在本机的计划；确认保存后仍可正常撤销。

Local wake recovery exists as 60-second installed scheduler polling of missed slots/retries, with lid/sleep deferral. It is not an unconditional sync on each wake; deferred retries during 00:00–08:00 may wait until 08:00. Installation and physical wake acceptance remain separately unverified.

本地开盖恢复由已安装的调度器每 60 秒检查错过的轮次/重试，并在合盖或休眠时暂停；不是每次唤醒都无条件同步。00:00–08:00 的延期重试可能等到 08:00。实际安装及物理开盖验收仍未验证。

## Task/reminder cache lifetime / 待办与提醒缓存时效

Tasks/DDL reads and task exports revalidate the cached index against the latest matching completed Canvas source generation. CURRENT requires matching index/item generation IDs, a permitted completed Canvas outcome, endpoint scope/identity, mutually consistent observation/check/last-success/item timestamps (2-second tolerance), and observations at most 6 hours old. Missing, malformed, nonregular, future or unmatched evidence is UNKNOWN; old matching observations are STALE; a partial generation or limited relevant endpoint is DEGRADED. A new index timestamp does not refresh Canvas evidence. Successful endpoints in `success_with_limits` may remain CURRENT; unobserved endpoints are never inferred. Submission observations have their own clock, with nested submission evidence allowed only through the matching assignment response.

待办/DDL 读取及任务导出都会重新核对缓存索引与最新已完成 Canvas 来源轮次。CURRENT 需要索引/条目轮次匹配、明确完成的 Canvas 结果、接口范围/身份匹配、观察/检查/最后成功/条目时间一致（容差 2 秒），且观察不超过 6 小时。缺失、格式错误、非普通文件、未来时间或轮次不匹配为 UNKNOWN；匹配但过期为 STALE；部分失败轮次或相关接口受限为 DEGRADED。重新生成索引不能刷新 Canvas 证据。`success_with_limits` 中成功端点仍可为 CURRENT，不能推断未观察接口。提交记录独立计算时效；内嵌提交仅能依赖匹配的作业响应。

Historical dates and submission values remain visible with explicit trust labels; noncurrent tasks move to review and do not count as current upcoming deadlines. Browser rendering also expires observation timestamps, including when automatic API refresh is deferred for editing. Manual completion and personal dates remain separate. Personal/section/group effective deadlines remain UNKNOWN; a CURRENT course default is still not a verified personal DDL.

历史日期和提交值保留并明确标注可信状态；未确认任务转入待核对，不计作当前未来 DDL。界面渲染也重新计算观察年龄，包括因编辑而延迟刷新时。个人完成和目标日期继续独立保存。个人/section/group 有效截止日期仍为 UNKNOWN；CURRENT 的课程默认日期也不能称为已确认个人 DDL。

Native Reminders recheck immediately before applying. Canvas-derived tasks require both relevant assignment and submission evidence; notice follow-ups require their notice evidence. Noncurrent data cannot create or rewrite a reminder. Existing managed source reminders may receive an **alarms-only cancellation**, preserving title, notes, date and completion. Pending personal edits remain pending until source trust returns; manual tasks remain available. Diagnostics report blocked keys/reasons and alarm readback failures. Missing index rows do not prove deletion. The updated helper must be deployed separately: an older helper that cannot handle alarms-only cancellation is detected by alarm readback failure. Existing saved alarms are cleared only after a successful native sync, not merely by viewing a stale card.

苹果提醒事项在应用前再检查一次。Canvas 作业需同时满足作业与提交来源确认；公告核对任务需满足公告来源确认。非当前数据不能创建或重写提醒；已有受管理来源提醒仅可取消自动提醒时间，保留标题、备注、日期和完成状态。个人编辑继续保留为待应用，直到来源恢复；个人任务仍可使用。诊断记录暂停条目/原因及提醒时间读回失败。缺少索引条目不证明删除。更新助手需另行部署；不支持仅清除提醒时间的旧助手会通过读回失败被识别。仅查看过期卡片不会取消已保存的提醒时间，必须成功完成一次原生同步。

Offline synthetic Python/actual UI-function checks and Swift type checking verify source behavior. They do not establish installed helper, EventKit/iCloud delivery, physical wake, real-account access or effective-deadline acceptance.

离线合成 Python 测试、实际界面函数检查和 Swift 类型检查仅验证源码行为，不代表现有安装、EventKit/iCloud 投递、实体唤醒、真实账户权限或有效 DDL 验收。


## Effective deadline applicability / 有效截止适用性

The offline audit proves preservation of returned `due_at`, `all_dates` and personal/section/group override fields; it does not prove applicable identity/membership or precedence. Override capabilities are PARTIAL for retention and UNKNOWN for effective selection. A fresh Canvas date remains a date record: Tasks/exports mark applicability UNKNOWN, keep it in review, and omit it from upcoming/overdue counts and authoritative countdowns. Personal goals remain separate. Existing course-date reminders explicitly ask users to check Canvas; they retain read/apply-time source gates. Installed/live acceptance remains unknown. See the internal deadline-applicability audit (`docs/migration/deadline-applicability-audit.md`, excluded from the public repository) and canonical state for exact scope.

离线核查证明 `due_at`、`all_dates` 及个人/section/group override 字段可保留；身份/成员匹配和优先级仍未知。override 保存能力为 PARTIAL，有效选择为 UNKNOWN。即使来源新鲜，Canvas 日期也仅作为记录：任务/导出标注适用性未知、进入待核对，不计入即将到期/过期及确定性倒计时。个人目标独立保留。已有课程日期提醒明确提示核对 Canvas，继续遵守读取/应用前来源校验。真实账户及安装验收仍未知；详细范围见核查报告与共享状态。
