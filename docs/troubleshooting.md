# 故障排查

先打开本地状态页，区分 Canvas、下载、云桥、模型、转写和提醒桥的状态。一次运行的 `partial` 或 provider 错误不能自动解释为“没有新变化”。保留本地数据，先检查最近成功时间和错误类别。

| 现象 | 可能原因 | 建议处理 |
|---|---|---|
| 未发现课程 | Canvas 地址错误、token 无效/过期、当前用户没有 enrollment、Canvas API 暂时不可用 | 在浏览器确认可登录正确学校 Canvas；本机更新 HTTPS 基址和 token；查看账户发现 endpoint 状态。不要把 token 发给维护者 |
| 部分课程显示 403/404 | 课程端点未开放、课程没有该资源、角色权限不够、资源被隐藏或访问受限 | 查 Canvas 网页是否能打开该对象；记录 endpoint 和状态码；保留旧本地内容。不要推断被删除，不要试图绕过课程权限 |
| 同步失败但仍有旧数据 | 网络、分页、访问权限、Canvas 限流或后台运行超时 | 检查 `last_success`；确认下一轮重试是否结束；只有显示本轮成功的资源才当作新鲜数据 |
| 新文件没下载 | 当前 Canvas 账户看不到文件、文件被锁定、签名链接超时、空间不足或网络断开 | 从 Canvas 网页确认访问；检查失败 endpoint 和下载进度；清理磁盘前先备份。既有文件应保留 |
| 本地课程文件被报告为“缺失” | Canvas 完整列表中未出现；也可能是端点失败或课程权限变化 | 查 `first_missing`、端点完整状态、last_seen 和 reason；若缺少证据应是 `unknown`。不要自动删除本地文件 |
| 云盘未更新 | rclone 认证过期、remote/路径拼错、客户端同步暂停、API 或网络访问受阻 | 在云桥设置中查上传与远端核对时间；用无隐私测试文件手动验证 remote。不要复制/发送 `rclone.conf` |
| ChatGPT 找不到已镜像资料 | 云盘 Connector 未连接、索引延迟、账号或 workspace 不支持、访问权限不匹配、文件类型不可检索 | 先确认文件真的存在于远端；在 ChatGPT 里重连正确云盘账号并搜索唯一测试文件；若测试文件仍不可读取，标记桥接未验收 |
| 定时任务似乎没运行 | 电脑关机/睡眠、用户未登录、任务计划未注册、系统隐私权限拒绝、旧进程占用 | 检查最近执行时间、任务服务和日志；开盖联网后手动运行一次；不要仅凭服务显示 loaded 就认定成功 |
| 翻译/摘要失败 | provider 未配置或过期、余额/配额耗尽、地区网络或模型拒绝请求 | 保留原文并查看 provider 状态；不因翻译失败重跑 Canvas 全量同步；先用无隐私测试文本验证服务 |
| Apple Reminders 无提醒 | 原生桥仍属实验功能且默认未安装；也可能是 macOS 权限未授予、条目已删除、iCloud 或通知关闭 | 先确认是否按发布验收指南自行构建并安装了匹配版本的桥；否则这不是 Canvas 同步错误。安装后再检查“提醒事项”与通知权限，以及 iCloud 和其他设备的同步设置 |
| 转写暂停/失败 | 睡眠/电源条件、引擎或模型缺失、录音格式不支持、空间不足 | 保留原音和部分分段；检查引擎依赖与错误；按界面恢复未完成任务，不重复处理已完成录音 |
| 转写与课件匹配不准确 | ASR 听错、术语差异、资料版本不同，或候选排序不足 | 点击时间码回听原音，检查完整段落和课件版本；把匹配当线索，不要按分数认定事实 |
| 本机网页打不开 | 本地后台未运行、端口配置不同、防火墙/浏览器缓存问题 | 查看运行状态与日志；用安装器重新启动服务；确认浏览器访问的本地地址与配置一致 |

## 提交 issue 前

请提供应用版本、操作系统版本、发生时间、错误类型和已移除个人信息的日志片段。不要附带 Canvas 响应、数据库、课程文件、token、OAuth 文件、邮箱正文、录音、转写或屏幕截图中的私人资料。先在测试副本上复现问题。

## Safe local diagnosis / 安全本地诊断

`campuskeep status` reads `RUN_RESULT.json`, or `LAST_COMPLETED_RUN.json` only when the latest record is absent. If the selected file is unreadable, invalid JSON, or not a JSON object, it prints `The saved sync result could not be read.` and exits with code 1. It preserves the files, makes no Canvas request, and does not substitute an old successful record for an invalid latest result. Keep the original record for local diagnosis; do not delete your history or run a full sync just to clear this message.

`campuskeep status` 优先读取 `RUN_RESULT.json`，仅当该记录不存在时才读取 `LAST_COMPLETED_RUN.json`。所选文件无法读取、JSON 损坏或不是 JSON 对象时，命令显示上述错误并以退出码 1 结束。它保留原文件、不访问 Canvas，也不会用旧的成功记录掩盖无效的最新结果。请保留原记录用于本地诊断，不要为消除此提示删除历史或重跑完整同步。

Run the installed CLI's `doctor` first. It checks configuration and credential metadata, reads no password bytes and makes no network request. `present` means lookup succeeded, not that Canvas authentication succeeded; follow it with `sync --profile-only`. `missing` means that exact service/account item was not found, not that the Mac has no Canvas credential. The service is `io.github.537lab.campuskeep.canvas-token`, the account is the OS process owner, and label is unconstrained. Historical CampusKeep source releases use the same service. Diagnose metadata before replacing a working token; the app does not automatically delete or rename legacy credentials.

先执行已安装 CLI 的 `doctor`，再用 `sync --profile-only` 验证认证。`present` 仅证明找到条目；`missing` 仅证明精确查找无结果，不能推断整台 Mac 无可用 token。service 为上述稳定标识，account 使用 OS 进程所属用户，label 不参与查找。历史 CampusKeep 使用同一 service。替换有效 token 前先核对元数据，不自动删除或重命名旧凭证。

A metadata-only `paused` result means the configured budget ended. Rerun the same command within two hours to reuse completed isolated scopes. `success_with_limits` reports permitted collection with inaccessible endpoints (403/404), not a failed transfer. `partial_failure` means unexpected endpoint failures; keep the snapshots and check the fixed diagnostic codes. No metadata-only outcome certifies a full file backup or updates `status`'s canonical result.

仅元数据的 `paused` 表示达到预算上限，可在两小时内重跑同一命令继续；`success_with_limits` 表示存在 403/404 访问限制，文件传输本来就有意跳过。`partial_failure` 才表示非预期接口失败。任何 metadata 结果均不代表完整文件备份，也不会更新 `status` 显示的 canonical 结果。

## Offline metadata status / 离线元数据状态

Use the installed CLI's `status --metadata-only` to inspect the saved result,
or `status --metadata-only --json` for a fixed-field, sanitized summary. The
command reads only `metadata-only/METADATA_RESULT.json` and
`metadata-only/SYNC_CHECKPOINT.json` under the configured data root. It does not
open SQLite, read credentials, contact Canvas, resume work or change any files.
It never substitutes a canonical full-sync result when metadata state is absent
or damaged. Course/scope identifiers, raw errors, URLs and unknown string values
are omitted or replaced with `unknown`.

使用已安装 CLI 的 `status --metadata-only` 查看保存的结果，或加 `--json` 输出固定字段的脱敏汇总。
本命令仅读取上述两个隔离文件，不打开数据库、不查凭据、不联网、不自动续跑、不修改文件。
元数据记录缺失或损坏时不会用完整同步结果替代；不输出课程/范围标识、原始错误、URL 或未知字符串。

| Checkpoint / 检查点 | Meaning / 含义 |
|---|---|
| `available` | Started less than two hours ago; this is only window eligibility, not guaranteed scope reuse. / 开始未满两小时；仅表示时间窗口，不能保证范围复用。 |
| `expired`, `future`, `complete` | Not eligible for reuse: expired, clock is before its start, or the run finished. / 不可复用：过期、时钟早于开始时间、或运行已完成。 |
| `missing` | No checkpoint is saved; this alone is not an error. / 没有检查点，本身不算错误。 |
| `invalid`, `unreadable`, `unsafe_alias` | Keep the files and investigate locally; do not delete history or run full sync to clear the diagnostic. / 保留文件在本机排查，不要删除历史或重跑完整同步来清除此诊断。 |

`saved_scopes` counts stored checkpoint entries, including entries that sync may
need to fetch again. `remaining_seconds` and normalized UTC timestamps describe
the observed two-hour window, not a live job. Missing result is `not_started`;
an orphan checkpoint never triggers a resume suggestion. A paused/deferred/failed
or partial result with an available window suggests review and a manual
`sync --metadata-only` rerun; that separate command contacts Canvas.

`saved_scopes` 统计保存的条目数，其中可能仍有需要重新采集的范围。剩余秒数及 UTC 时间仅描述
观察到的两小时窗口，不能证明任务正在运行。结果缺失时显示 `not_started`，孤立检查点不建议续跑。
暂停/延后/失败或部分失败且窗口有效时，提示核查后手动重跑 `sync --metadata-only`；后者会访问 Canvas。

Exit 0 means the diagnostic records were readable, even for a saved `failed`
sync. Damaged/unreadable records or unsafe aliases return 1 with fixed diagnostic
codes; invalid CLI usage returns 2. No metadata-only status certifies a complete
file backup or advances full-sync freshness.

退出码 0 表示诊断记录可读，即使保存的是 `failed` 同步；损坏、无法读取或不安全别名返回 1
及固定诊断码，参数用法错误返回 2。任何仅元数据状态均不代表完整文件备份，也不推进完整同步新鲜度。

## Empty offline test suite / 离线测试套件为空

Run `python3 -B tools/run_offline_tests.py` from the source checkout to validate
the offline suite. If partitioning selects 0 tests, the runner reports
`No tests selected for suite=offline` and exits 2, including with `--list`;
it does not execute tests or write a `--report` result. Check the test files and
discovery configuration before retrying. Keep the existing loopback partition;
do not enable loopback to obtain a passing result. Test failures/import errors
and changes to the loopback partition still return a nonzero exit status.

在源码仓库运行上述命令验证离线套件。分区后选中 0 项测试时，会显示上述诊断并返回 2，
`--list` 也适用；不会执行测试或写入 `--report` 结果。请核对测试文件和发现配置后再重试，
保留既有回环分区，不要为得到通过结果而启用回环测试。测试失败、导入错误和回环分区变化
仍返回非零退出码。

## Test report freshness / 测试报告新鲜度

With valid command-line arguments, `--report PATH` removes the previous report
before discovering tests. If discovery, partition validation or empty selection
stops the run, no old success report remains. `--list` also clears the previous
report and does not create a new one: listing tests does not mean they ran.
A completed test run writes its current results, including failures and import
errors. If the old report cannot be removed, the runner exits 2 before discovery
or execution. A report symlink is removed without changing its target; a
directory at the report path is retained and blocks the run. Use a dedicated
report output path. Invalid command-line arguments fail before this reset.
Consumers must check the exit status and the current report; a missing report
does not indicate a successful test run.

命令参数有效时，`--report PATH` 会在发现测试前清除旧报告。发现失败、分区拒绝或
空套件提前结束时，不再残留旧成功报告；`--list` 同样清除旧报告且不生成新报告，列出
测试不代表已经执行。完整测试运行会写入本轮结果，包括测试失败和导入错误。无法清除
旧报告时，入口在发现或执行前返回 2。报告符号链接只移除链接，不改目标文件；报告路径
若为目录，会保留目录并阻止运行。请使用专门的报告输出路径。无效命令参数在清除前报错。
调用方应同时核对退出状态和本轮报告，报告缺失不能视为测试通过。
