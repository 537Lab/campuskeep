# Durable development and local releases / 长期开发与本机发布

Continue in the existing Git history. `main` is the previously confirmed stable
line; new work stays on a feature branch. This milestone uses
`foundation-daily-driver`, based on RC5.3.1 acceptance `86f676e`. No automatic merge,
push, history rewrite, old worktree removal, or installed-App replacement occurs.
/ 在同一 Git 历史上继续开发，功能分支验收后再由用户决定推广；本轮不合并现有 main。

The durable checkout shares the RC53 object directory. **Do not delete its primary
checkout or `.git` directory** while any linked checkout depends on it. Historical
canonical `main` remains in its original repository. A later, separately reviewed
consolidation can retain all refs and use one primary checkout without rewriting
history. / 固定开发工作树复用 RC53 的 Git 对象；共享的主仓库仍须保留。

### Cross-machine source management / 跨机源码管理

Keep one history with independent local clones, one task branch at a time and a
single lead writer for `docs/migration/project-state.json`. Reuse this document
for Git workflow, `windows-roadmap.md` for platform work, and the canonical state
for scoped evidence; do not create a second current-state README.
/ 同一历史、各机独立 clone；任务分支隔离，lead 单写共享状态，不另建平行状态说明。

The current linked checkout also borrows objects through the RC53 store's
`objects/info/alternates` from the historical September repository. Copying the
checkout or just the common `.git` is not a reliable migration. A private offline
bundle must be verified through a fresh clone with no alternates or inherited
object-directory overrides, exact checkpoint/ref checks and object connectivity.
Do not delete old stores to test independence. Full history is private and stays
outside the ordinary evidence ZIP. A private hosted remote still requires separate
user authorization and a sensitive-history review; no automatic remote creation,
upload or push is implied. / 当前 Git 有 linked-worktree 与外借对象双重依赖；用
bundle→独立 clone 验证，原对象库不动。私有远程不等于已脱敏，不自动上传。

Source transfer is not active SQLite/user-library transfer. Preserve LF bytes
(repo-scoped `core.autocrlf=false` is a future receiver choice); do not mass
renormalize, share a live `.git`, or synchronize writable databases via a cloud
folder. Windows machine/path acceptance must be recorded separately, not obtained
by rewriting old `project.repo_path` provenance. / 源码与用户资料分开迁移；保持字节，
不共享活跃仓库/数据库，不为校验全绿改写历史机器身份。

## Active autonomous product development / 当前自主产品研发

The canonical checkout's `docs/migration/project-state.json:active_development`
is a locator to the single active worktree. The referenced file's `product_lead`
record owns the current roadmap, writer, checkpoints, risks and next executable
step. Read actual Git and that record on every continuation. Dated migration
reports remain evidence, never competing current status. Do not reset the dirty
foundation checkout or promote an old report to deployment proof.
/ 从 canonical 状态的 active_development 找到唯一活跃工作树；其 product_lead
字段保存路线图、唯一写入者、检查点与接续动作。每次“继续”先读磁盘，不重开项目，
不清理其他工作树修改，不把历史报告当作当前安装状态。

The November 4 mandate permits bounded local development, integration and safe
personal Beta deployment only when backup/exclusive-writer/network-containment/
rollback conditions hold. It does not permit expanded Canvas consent, submissions,
credential changes, remote push/publication or unrelated system configuration.
/ 本轮授权允许本地研发、集成与满足门禁后的个人 Beta 安全部署，不扩大联网许可、
不提交作业、不改凭据、不推送发布或改无关系统设置。

## Daily loop / 日常流程

1. Make and verify a scoped change; create a local Git commit.
2. Run `./campuskeep-dev build-beta` from this repository. Dirty trees are refused.
3. Run `./campuskeep-dev run-beta`. Use the same channel data on every rebuild.
4. Exercise the changed workflow and run focused regression checks.
5. Run `./campuskeep-dev release-check` and review the recorded source commit.
6. Retain a local `beta/vX.Y.Z` tag at a verified checkpoint. Promotion is a separate
   human decision. / 本机提交→固定 Beta→真实流程验收→检查→用户决定推广。

macOS 14+, arm64 and Command Line Tools/Swift are current **build** prerequisites.
The fixed Beta bundles the pinned Apple Silicon Python runtime from
`config/python-runtime.json`; end-user startup does not require CLT or download
Python. `tools/bundle_python.py` may download the pinned archive at build time if
its verified local cache is absent. `pypdf` and `typing_extensions` are copied with
licenses from an **already installed** dependency environment; set
`CAMPUSKEEP_DEPENDENCY_PYTHON` if necessary. Ad-hoc verification is not Developer ID,
notarization, Intel, Windows or clean-Mac acceptance.
/ 构建需 CLT/Swift，最终 Beta 内置固定 Python；构建缓存缺失时可能下载 runtime，
启动不下载且不要求终端配置。现有依赖从本机环境封装；尚未通过公开签名、公证或干净新机验收。

`config/channels.json` owns version and channel identity. A new version changes
version/build metadata, **never** the bundle ID, URL scheme, or data root.

| Channel / 通道 | App | Identity | Writable root / 可写根 |
| --- | --- | --- | --- |
| Beta | CampusKeep Beta.app | io.github.537lab.campuskeep.beta | ~/Library/Application Support/CampusKeep/Beta |
| Stable | CampusKeep.app | io.github.537lab.campuskeep.app | ~/Library/Application Support/CampusKeep/Stable |

The existing installed App uses older paths and is **not switched** by this table.
The Stable profile is prepared but is not installed or made authoritative. Beta
gets a separate credential namespace; credentials are never copied from an RC.
/ 既有正式 App 与旧数据不切换；Beta 不继承旧凭据。

## Build and replace / 构建与替换

The fixed output is `dist/beta/CampusKeep Beta.app`. The build stages service source
and its four packaged documents directly from the captured commit's Git objects;
ignored data and unfinished local files cannot enter the bundle. It checks every packaged
source byte and the complete source inventory, embeds commit/version/time/dependency versions,
verifies its signed resource inventory, and only then replaces its own previous
Beta. One prior managed build remains under `dist/beta/previous/` for immediate
rollback; an existing previous build is moved to a unique `dist/beta/archive/`
directory before rotation, not deleted. Do not manually duplicate this rotation.
An active channel blocks replacement. The App resolves service resources inside
its own bundle, so moving this new build does not bind it to this checkout.
/ 固定产物、固定身份；替换前校验，previous 用于即时回退，更早包自动归档保留；运行中拒绝替换。

`release-check` reports both `commit_matches_head` (exact commit identity) and
`source_matches_head` (equal committed build inputs). An acceptance-only commit
does not require another build. Changes to service/native source, channel config,
the builder, or bundled help appear in `changed_build_inputs` and require rebuilding.
`working_tree_clean` is reported separately; uncommitted work still blocks a build.
/ 发布检查分别报告提交是否相同、构建输入是否相同；仅补验收记录不必重建，源码、原生宿主、配置、构建工具和包内帮助变化均会列出。

The native host binds loopback port zero, keeps that listener open, and passes it
as the child's standard input. The service adopts the **same socket**; there is
no probe/close/rebind race. Only the owned child with matching source/runtime/data
identity loads in the native WebView. A process lease prevents two writers per
channel. / 端口由系统分配，同一个监听 socket 交给子进程，通道写锁避免双写。

## Backup, promotion, and rollback / 备份、推广与回退

Use `python3 -B tools/data_lifecycle.py --help` for preflight, consistent full backup,
fresh-root migration and restore. `data/` (all SQLite stores and downloaded source
files), private settings, and configured in-root recordings are inventoried by
relative path and SHA-256. SQLite uses its backup API including committed WAL
content; WAL/SHM files are never copied. Keychain stays outside snapshots.
/ 完整备份采用相对清单与 SQLite 一致性备份，不复制 WAL/SHM，不包含钥匙串。

A custom external recordings root is reported by preflight and refused by the
snapshot command until it has its own explicit library-backup plan; it is never
silently omitted. The RC5.3.1/Beta private layouts do not have this limitation.
/ 外部自定义录音库须另做明确备份，工具会拒绝不完整快照；本轮 RC/Beta 资料均在私有根内。

Migration refuses any existing target. It verifies the backup, rebases only exact
verified download mappings, preserves source evidence and personal records, and
retains pre-migration database backups. Imported automatic sync and system
notifications stay off. Imported AI remains off and its connection unverified.
No snapshot becomes a second production authority without an explicit switch.
/ 迁移不覆盖已有目标，不升级来源证据；新通道默认关闭自动联网、AI 与系统通知。

Before promoting Stable, close both Apps, preflight the current authority, make
and restore-test a complete backup, use an explicit new Stable root, compare
personal state/course/file inventories, then review
`./campuskeep-dev install-preview --channel stable`. Copying the App and switching
authority require user promotion. Keep the previous App and original data until
the promoted workflow is accepted. / 正式推广须先关闭写入、备份演练和逐项核对，由用户决定。

For rollback, close the channel, keep a full backup of its latest state, restore
the older snapshot into a fresh temporary root, verify it, and switch that root
into the same channel location while no writer holds either lease. Use the saved
previous App with its compatible snapshot. Newer schema versions are refused
before Store DDL. Never point an old RC at an upgraded channel database.
/ 回退必须同时配对旧 App 与兼容备份；未知高版本数据库在写入前拒绝。

`cleanup-preview` is read-only. Preserve dirty worktrees, primary Git stores with
linked dependents, source snapshots without proven Git fidelity, installed Apps,
and every data root with unique personal/cache evidence. Never equate an ignored
directory with disposable content. / 清理仅预览；忽略目录不等于可删。

For the managed Beta, `./campuskeep-dev rollback-beta` previews the prior build;
`./campuskeep-dev rollback-beta --apply` swaps only the two verified Beta Apps while
holding the channel lease. It preserves the newer build as the next rollback
candidate and refuses unknown newer data schemas. Use
`python3 -B tools/data_lifecycle.py activate-restore --snapshot SNAPSHOT --channel beta`
to preview data recovery, then add `--apply` only with the App closed. The tool
backs up the current Beta, restores and verifies a fresh copy, switches under the
fixed channel lock, and retains the old directory. Stable activation stays
plan-only. / Beta 的应用回退和数据恢复都有预览与显式执行工具；先关闭 App，保留当前状态和旧目录，不切换正式版。


Canvas setup for the isolated channel is available in Settings → Sync → Local
Canvas connection. The password field saves directly to that channel's macOS
Keychain service. Saving a credential performs no Canvas request and never proves
authentication. A later manual sync still requires course selection and consent.
The Beta never copies or reads an old RC credential at startup. / Beta 连接在“设置→同步→本机 Canvas 连接”中配置；只在本机输入，保存不联网，不代表认证成功；实际同步仍需选课并同意。本轮仅用 Mock 验证保存流程，真实凭据待用户自行配置。
