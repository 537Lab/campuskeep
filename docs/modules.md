# 设置与模块 / Settings and modules

从侧栏进入 **设置与模块 / Settings**，或直接打开工作台的 `/#settings`。本页可以保存三个本地显示偏好；模块状态与集成配置仍只读。查看、刷新和保存偏好不会测试连接、运行同步、请求系统授权或扫描录音。
Open Settings from the sidebar or `/#settings`. Three local display preferences and a shared Reminders export policy can be saved; integration configuration remains read-only. Viewing, refreshing and saving preferences never test connections, synchronize, request permissions or scan recordings.

## 配置目录 / Setup index

- [Canvas 核心同步 / Core sync](setup.md#canvas)
- [定时同步 / Scheduler](setup.md#schedule)
- [云盘镜像与独立 GPT 读取 / Cloud and GPT access](setup.md#cloud)
- [AI 摘要与翻译 / Summaries and translation](setup.md#ai)
- [课堂录音与转写 / Classroom transcription](setup.md#classroom)
- [Apple Reminders、系统通知与原生助手 / Reminders, notifications and native helper](setup.md#native)
- [Gmail 只读缓存 / Read-only mail cache](setup.md#gmail)
- [完整功能与依赖 / Features and dependencies](features-and-dependencies.md)
- [隐私与安全 / Privacy and safety](privacy.md)

模块名称、说明、影响、前提与文档入口集中在 `src/module_registry.py`。上面复用现有安装指南，细节保持一处维护。
Names, purposes, effects, prerequisites and guide links come from `src/module_registry.py`. Detailed instructions remain in the existing setup guide.

## 如何理解状态 / Reading status

- **仓库支持 / Source supported**：仓库实现存在；不证明本机安装、权限、账号连接或实际投递。
- **实验性 / Experimental**：尚未完成独立的真实接入/安装验收，仍需按指南验证。
- **配置文件存在 · 未核验 / File present, not checked**：只检查普通、非别名文件是否存在，不读内容。共用配置存在不证明某个模块已配置。
- **未发现配置文件 / No configuration file found**：当前解析路径没有文件；不搜索旧目录或其他账户，不证明系统没有其他配置。
- **助手文件存在 · 未核验 / Helper present, not checked**：不证明版本、可执行性、系统权限或 iCloud 投递。
- **未知 / Unknown**：启用和运行状态始终未知；本页不读取凭证、配置内容、系统授权或历史运行结果。符号链接、硬链接、目录、FIFO 和无法检查的路径也保留未知。

File existence is only a local clue. Enabled/runtime status remains unknown. Aliases, nonregular files and inaccessible paths cannot establish configuration. No secret values, file paths from user configuration, account identifiers or raw error text are returned.

## 本轮边界 / Scope of this slice

集成没有启用开关。Canvas、Gmail、云镜像、AI 涉及凭证、授权、发送范围或外部服务；定时同步会注册系统任务并自动联网；课堂转写需要引擎与目录权限；Reminders、通知与原生助手需要安装和系统授权。这些模块保留“查看配置说明”，按指南另行配置与验收。显示偏好的保存不代表它们已启用。
Integration controls remain read-only: Canvas/Gmail/cloud/AI require external credentials or consent; scheduling registers system jobs and contacts Canvas; transcription needs an engine and folder access; Reminders/notifications/native require installation and permissions. Use each setup guide and verify separately. Saving display preferences does not activate these modules.

本页不改变 Tasks/DDL、Reminders 的门控与过滤，不宣称个人有效截止日期已验证。源码页面已经可用；安装版本和真实账号验收独立于本轮。
This page preserves Tasks/DDL and Reminders gates and filtering. It does not establish effective personal deadlines. Source availability is separate from installed/live acceptance.

## 可保存的显示偏好 / Writable display preferences

| 控制 / Control | 默认 / Default | 生效范围 / Effect |
| --- | --- | --- |
| 近期变化初始数量 / Initial change cards | 50 | 10–100 整数；进入“通知与变化”时显示的变化事项数量，加载更多仍可用。不是公告总数或保留期限。 / Integer 10–100; initial change cards, with load more retained. Not announcement count or retention. |
| 课堂时间轴初始数量 / Initial timeline windows | 30 | 10–100 整数；打开课堂、搜索或切换重点筛选时的初始时间段数量。 / Integer 10–100; initial windows when opening, searching or filtering a lecture. |
| 打开课堂时只看重点 / Initial highlights filter | 关闭 / Off | 布尔值；打开课堂时应用已有候选重点/已标重点筛选，可临时取消。 / Boolean; applies the existing highlights filter on lecture entry, with temporary override available. |

点击“保存显示偏好”后当前窗口立即采用已保存值；重载和其他窗口下次进入设置或重载时读取同一文件。临时加载更多或课堂筛选不自动改写偏好。所有来源/DDL 警告照常显示。
Saved values apply in the current window and survive reload. Other windows read them on reload or Settings entry. Temporary load-more/filter changes do not persist. Source and deadline warnings remain visible.

唯一偏好文件是 CampusKeep 应用状态根下的 `ui_preferences.json`（macOS：`~/Library/Application Support/CampusKeep/`）。它独立于集成配置，不读取 `config.json` 或 `translation_config.json` 内容，不访问 Keychain，不使用配置环境变量决定写入路径。浏览器只得到严格白名单偏好、保存状态、版本号，以及工作台自身防伪 nonce（不是任何服务凭证）。
The sole preference store is `ui_preferences.json` in the CampusKeep application-state root. It is separate from integration configuration and reads no integration config or Keychain content. Browser requests cannot select a path. The browser receives only allowlisted values, state, revision, and the workbench CSRF nonce, never integration credentials.

保存使用文件锁、版本冲突检查、600 权限临时文件、flush/fsync 和原子替换。无效值、损坏文件、符号/硬链接、非普通文件、危险目录权限或替换失败会拒绝保存并保留旧偏好；多个窗口冲突时刷新后重新编辑。损坏文件不会自动覆盖，请先在本机备份，再检查该偏好文件；不要修改集成配置来修复显示偏好。目录 fsync 不可用时，已完成的原子替换仍视为保存成功；不承诺突然断电下的完整磁盘持久性。
Saves use a file lock, revision checks, mode-600 temporary files, flush/fsync and atomic replacement. Invalid/unsafe files and failed replacement preserve previous preferences. Refresh before retrying a multi-window conflict. Back up and inspect a damaged preference file locally; it is not automatically overwritten. If directory fsync is unavailable after replacement, the save remains committed; full power-loss durability is not claimed.

## Reminders 本地选择策略与预览 / Local reminder selection policy and preview

在设置页打开“Apple Reminders 导出策略”。可选择现有重要程度、事项类型，按完整 Canvas 课程 ID 排除课程，分别排除本轮 Canvas 确认的已提交/已评分/待评阅/豁免事项与个人勾选完成事项。默认选择有正分值、重要、重要程度待核实；一般/自愿不默认纳入。个人待办没有自动重要程度，使用独立类型控制。此默认沿用现有高关注分类，原生输出现在必须经过同一选择契约及计划门控。
Open the Reminders policy section in Settings. Select existing importance categories and item types, exclude exact Canvas course IDs, and independently exclude Canvas-confirmed submission/completion states and completed personal progress. New policy defaults select positive-points, important and review categories, preserving existing high-attention semantics. Manual tasks use their own type control, with no invented importance. Native output now requires the same selection contract and reviewed-plan gate.

本地预览已接入已有课程、作业、公告核对目标和个人待办；显示总数、纳入/排除数和逐项原因，课程按稳定 ID 与名称选择。未保存更改不改变预览。课程清单时效未证明时为 UNKNOWN，来源与提交证据在读取时重新验证；不可用不是零候选，生产路径不回退示例。Reminders 实现已离线闭环；真实应用验收仍 UNKNOWN，须另行明确授权最小测试。本轮不读取集成配置或凭证，不调用 Apple Reminders。真实安装、服务及用户库存验收仍 UNKNOWN。
Local preview now adapts existing courses, assignments, generated notice goals and personal tasks, showing totals, inclusion/exclusion counts and reasons. Course controls use stable IDs and names. Unsaved changes do not change preview. Unproven course-list freshness remains UNKNOWN; source/submission evidence is rechecked at read time. Unavailable does not mean zero candidates; production never falls back to examples. Reminders implementation is COMPLETE_OFFLINE; real application acceptance remains UNKNOWN and needs a separately authorized minimal probe. No integration config, credential or Apple Reminders access occurs. Installed/service/current user inventory acceptance remains UNKNOWN.

未知/降级/过期来源或提交证据始终阻止纳入，不能通过关闭“排除已提交”放行。重要程度“待核实”与来源可信度分开。个人勾选不是 Canvas 提交。Canvas 日期适用性未核实，本预览不启用有效日期权威，也无日期窗口；个人目标和系统公告核对目标继续分别标识。预览只评估本地选择，不生成通知计划或承诺真实输出。
Unknown/degraded/stale source or submission evidence always blocks inclusion; turning off submitted-item exclusion cannot waive that guard. Importance review is distinct from source trust. Personal checkmarks never prove Canvas submission. This preview does not activate effective-date authority or offer date windows; personal targets and notice review goals stay distinct. It evaluates local selection only, with no notification scheduling or export promise.

策略仅保存于应用状态根的独立非凭证文件 reminder_policy.json，与 ui_preferences.json 分离；路径不可从浏览器指定。复用既有目录/文件安全检查，文件锁、版本冲突校验、600 权限、fsync 和原子替换。无效值、损坏文件、别名/非普通文件和替换失败均保留原文件；UNKNOWN 时停用保存并排除全部候选。两种设置表单的草稿与保存状态分别管理。不会创建、更新、删除、清空、取消提醒或安排真实通知。
Policy has one independent noncredential file, reminder_policy.json in the application-state root, separate from ui_preferences.json; browsers cannot choose paths. Existing directory/file guards, locks, revisions, mode 600, fsync and atomic replacement are reused. Invalid/corrupt/aliased/nonregular files and failed replacements preserve original data. UNKNOWN disables saving and excludes all candidates. Display and reminder drafts/save states are independent. No real reminder creation, updates, deletion, clearing, alarm cancellation or notification scheduling.

### Reminders 本地清单预览 / Local inventory preview

Settings 的 Reminders 策略使用已有本地 STUDY_INDEX、已完成来源记录和 workbench 个人状态，只读显示作业、已生成公告核对目标及个人待办。课程按稳定 ID 与本地名称选择；课程清单缺少完整观察绑定时明确 UNKNOWN。缺失、损坏或并发变化时显示不可用，不回退为示例。来源及提交时效在读取时重新检查；未核实 Canvas 日期仍阻止纳入，个人目标和勾选独立。预览与导出共用保存策略及只读候选契约，实际写入仍须明确授权与验收。

The Settings Reminders preview reads existing local index, completed generation and personal workbench state. It includes assignments, existing generated notice review goals and personal tasks. Stable IDs identify courses; unproven course-list freshness stays UNKNOWN. Missing, corrupt or concurrently changed data is unavailable, with no example fallback. Source/submission clocks are rechecked at read time; unverified Canvas dates remain blocked and personal goals/checkmarks stay separate. Preview and export share saved policy and the read-only candidate contract; real writes still require explicit authorization and acceptance. No Canvas request or Apple Reminders operation is performed.

### Reminders 导出计划与应用边界 / Export plan and apply boundary

`/api/reminders-plan` 与 `Bridge.sync()` 只读取本地状态并生成计划，不调用原生助手。计划列出 create/update/leave/skip、原因、信任状态与计数；现有架构不支持 delete。未提供已授权读取的原生库存时，upsert 明确表示待确认，不能应用；不可用不是空库存。预览与导出从同一个只读快照适配器调用同一个 evaluator，读取同一个 reminder_policy.json。未核实 Canvas 日期及 UNKNOWN/DEGRADED/STALE 不能进入完整写入。

`/api/reminders-plan` and `Bridge.sync()` read local state and build a plan without native calls. The plan lists create/update/leave/skip with reasons, trust and counts; deletion is unsupported. Without an explicitly inspected native inventory, upsert means unresolved and apply is blocked; unavailable is not an empty inventory. Preview and export use one read-only snapshot adapter, evaluator and saved reminder_policy.json. Unverified Canvas dates and UNKNOWN/DEGRADED/STALE cannot enter full writer payloads.

实际应用需 authenticated action `reminders_inspect` + `authorize_read: true`、审阅所返回的计划，再使用 `reminders_apply` + `authorize_write: true` + 完全匹配的 plan_digest。Bridge 保留本次计划，120 秒有效；apply 重新读取原生库存、本地来源/个人状态及策略，任何摘要、时效或来源变化均拒绝并要求重新规划。helper 只消费完整摘要绑定的计划 payload，不使用原始 tasks 替代；install 及旧 authorize 队列不会隐式创建列表或写提醒。此门控是应用内明确授权与一致性边界，不是抵御本机恶意进程的认证系统。

Real apply requires an authenticated `reminders_inspect` action with `authorize_read: true`, review of its returned plan, then `reminders_apply` with `authorize_write: true` and the exact plan_digest. Bridge retains the plan for120 seconds. Apply re-reads native inventory, local evidence/personal state and saved policy; any digest, freshness or source drift requires replanning. The helper consumes only the digest-bound contract payload, never raw tasks substitution. Installation and retained authorize jobs cannot implicitly create a list or write reminders. This is an application authorization/consistency boundary, not authentication against a hostile local process.

CampusKeep 仅拥有新建项标题及生成备注、显式个人目标/完成状态与自动闹钟。更新已有项时保留完整原生标题、备注（包括未标记文字及个人备注后缀）、priority、标签及进度字段。原生完成/日期变更作为个人状态导入，绝不改 Canvas；导入有事务及基线检查，完成后须重新审阅计划。缺失日期基线不能把旧 Canvas 日期提升为个人目标；本地 pending 编辑保留优先。策略排除项不送入完整 writer；课程/类型排除项连安全暂停也不送入。策略缩减不删除或改写已存在的提醒，仍可能保留旧闹钟，需真实验收时明确核对。来源失效或未核实日期的既有受管提醒沿用仅清闹钟的安全动作（个人完成或自动停用的预览排除不阻止此安全取消；显式单项停用、课程、类型及重要程度排除仍不进入 writer），不改标题/备注/日期/完成，不消费 pending 编辑；缺失来源不代表删除。

CampusKeep owns create-time titles/generated notes, explicit personal goal/completion changes, and automated alarms. Existing native titles, complete notes (including unmarked text and personal suffix), priority, labels and progress fields are preserved on update. Native completion/date changes import as personal state, never Canvas truth, through a transaction and baseline check; a new reviewed plan is required after import. Missing date baselines cannot promote an old Canvas date into a personal target. Pending local edits retain priority. Excluded items never enter full writer payloads; course/type exclusions also block safety cancellation. Policy reduction leaves existing reminders, potentially including old alarms, unchanged for explicit real acceptance review. Existing managed source reminders with lost trust or unverified dates may receive alarms-only cancellation even when personal completion or automatic disablement excludes them from preview; explicit per-item disablement and course/type/category exclusions still block writer input, without title/notes/date/completion rewrites or acknowledgment of pending edits. Missing source never means deletion.

失败的 writer 或读回不会确认本地 pending 状态；多行个人导入及成功应用的本地记录在一个 SQLite 事务中提交。EventKit 与 SQLite 无跨系统原子事务；若外部提交后读回/本地提交失败，外部结果保持 UNKNOWN，必须重新读取再规划，不能回放旧计划。原生读验后到 EventKit commit 的极短并发窗口仍属真实验收范围。本轮没有任何真实 Reminders 操作；安装、服务、用户库存及跨设备投递仍 UNKNOWN。下一步只在明确授权后做最小真实验收，不继续含糊实现周期；DDL 保持 DEFERRED，后续固定路线不变。

Writer/readback failure never acknowledges pending local state. Multi-row personal imports and successful-apply records commit in one SQLite transaction. EventKit and SQLite have no cross-system atomic transaction: an external commit followed by failed readback/local commit leaves the external outcome UNKNOWN, requiring a fresh read and plan rather than replay. The short concurrent-edit window between native read and EventKit commit remains a real acceptance limit. No real Reminders operation occurred this cycle; installation/service/user inventory/cross-device delivery remain UNKNOWN. Next is only a separately authorized minimal real acceptance probe; effective-DDL stays DEFERRED and the fixed roadmap is unchanged.
