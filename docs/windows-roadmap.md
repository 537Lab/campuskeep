# Windows implementation path / Windows 后续路径

Keep the universal Canvas learning workbench (36 built-in official university domains, auto-detection for any Canvas URL) and existing Python/SQLite/web models. Do not
create another sync client, task store, or AI requirement model. / 保留现有业务模型，不再造同步、任务或 AI 核心。

| Component / 模块 | Current boundary / 当前边界 | Next Windows work / 后续工作 |
| --- | --- | --- |
| Connector and task semantics | Python; no Swift imports; Canvas read-only client reused | Exercise transport/timezone fixtures on Windows; preserve response/evidence semantics |
| SQLite, AI and dates | Python and standard SQLite; PDF uses vendored pure Python | Ship a pinned Python runtime, pypdf and licenses; verify WAL backup/restore and paths |
| Data directory and credentials | app_channels isolates channel roots/namespaces | Resolve LocalAppData/CampusKeep/{Stable,Beta}; use Credential Manager adapter |
| File access and writer locks | macOS/Linux dir_fd, O_NOFOLLOW, flock and verified descriptors | Implement Windows reparse-point-safe handles and process leases; do not silently drop checks |
| Native host and port | AppKit/WKWebView owns an inherited loopback socket | WebView2 host; choose a Windows-supported socket/pipe handoff with the same owned-service identity contract |
| Open/reveal | Catalog verifies bytes then macOS /usr/bin/open | ShellExecute/Explorer adapter after verified-handle/path revalidation |
| Notifications | macOS UserNotifications; fixed Beta supports explicit user opt-in, Stable disables delivery | Windows toast adapter, initially off; explicit permission/state, channel ownership, cancellation and deduplication |
| Packaging | Local arm64/macOS 14 ad-hoc build | Separate signed Windows installer/update path after runtime and isolation tests |

Low-cost groundwork completed here: channel identity and paths are outside task
models; data manifests use relative paths; no business schema depends on Swift;
Beta/Stable credential namespaces are explicit. The current non-macOS path is a
Linux fallback, **not Windows support**. POSIX filesystem guards, file launch,
Keychain, native notifications, service launch and lock adapters must be ported
before declaring Windows readiness. Top-level POSIX imports also block transitive
imports in the current Python service: `sync`, `workbench_server`, `data_lifecycle`,
`ui_preferences`, `offline_replay` and related modules use `fcntl`/`pwd`; a WebView2
shell alone cannot make them Windows-ready. Runtime/CA/timezone packaging, safe
handles/reparse points, process leases, credentials and suspend/resume require
bounded synthetic and native Windows acceptance, not relaxed safety guards.
/ 本轮只梳理边界、不实现 Windows。顶层 POSIX 导入及其传递依赖同样阻止启动；
不能只换原生壳或跳过安全校验。当前 Mac PASS 不能外推为 Windows PASS。

Implement in this order: platform directory/credential/lock adapters, the same
SQLite backup and core fixtures, a minimal WebView2 cached-data shell, then file
opening and opt-in notifications. Keep automatic networking and AI off until the
Windows-specific acceptance paths pass. / 目录与凭据及锁→数据演练→离线原生壳→文件与提醒，最后另行验收联网。

## Minimal handoff inputs / 最小迁移输入

- Source: `src/`, synthetic `tests/fixtures/` and relevant test runners, `tools/`,
  `config/channels.json`, `config/python-runtime.json`, entrypoints, contracts,
  identifiers and licenses. Keep `macos/` for boundary reference, not Windows
  compilation. The current public exporter omits required Beta configuration;
  its whitelist is not a complete private development transfer manifest.
  / 保留必要源码、通道/运行时配置、合成测试与规范；不能把公开白名单当完整开发包。
- Dependencies: current Mac runtime is pinned arm64 Darwin, not a Windows runtime.
  Later pin Windows Python, pypdf/typing_extensions, licenses, CA and timezone data;
  record Node/Playwright/browser paths for UI tests. No Windows host/project or
  installer build command exists yet. / Windows 工具链与依赖需另定，不能虚构现成命令。
- Safe fixtures: `tests/fixtures/rc2_offline_snapshot/synthetic/`, its synthetic
  updates, `tests/fixtures/u2-course-content.json` and the product-DOM fixtures.
  Runners with `/private/tmp`, `/Applications` or POSIX imports need porting first.
  Never include private databases, recordings, real captures or Keychain items.
  / 只用合成测试；runner 本身也要移植，不搬真实课程数据或凭据。

Git ownership and transfer verification belong to [development.md](development.md).
This roadmap is planning, not Windows implementation or acceptance.
/ Git 流程沿用 development.md，本页不冒充 Windows 完成证明。
