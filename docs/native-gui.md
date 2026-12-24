# 原生窗口与本地服务 / Native window and local service

CampusKeep.app 正常打开后验证签名内的 ServiceManifest、完整 source/resource inventory、现有本机 CLT Python 映像、data/config identity 与 data root inode。18474已有服务必须同时通过 HTTP和OS listener UID/address/image/精确argv身份检查；未运行时App只启动manifest指定的本机回环服务，参数固定`-I -B`、`--no-background`。不需要用户终端管理进程，也不安装后台任务或LaunchAgent。清单缺失、不匹配或端口被未知进程占用时，有限等待后显示重试/诊断；不猜测脚本路径。

Opening CampusKeep.app validates its signed manifest, full source/resource inventory, local CLT Python image, config/data identity and data-root inode. It reuses18474 only after HTTP and OS process identity checks; otherwise it starts only the manifest-bound loopback service with `-I -B --no-background`. No Terminal process management or LaunchAgent is needed. Missing/drifted manifests or foreign listeners fail closed with bounded retry/diagnostics.

运行中每15秒及唤醒事件检查连接。失联保留已有页面；页面现有刷新/重试按钮可通过严格main-frame/local-origin bridge安全重新连接。关闭红色按钮保留服务但窗口保持关闭，主动重新打开才显示；正常退出仅停止App自有child，可信外部服务不误杀。新App flock和Python writer lease只保护协作进程；无锁的外部writer安全仍未证明。

Connection is checked every15 seconds and on wake. Existing pages survive loss; existing refresh/retry buttons can reconnect through a constrained main-frame/local-origin native bridge. Red close keeps the service and window closed until explicit reopen. Normal quit stops only the owned child, never an adopted trusted external service. Locks coordinate cooperating writers only.

本机安装与真实GUI限定验收见内部 P0 报告（`docs/migration/p0-double-click-20261010/acceptance.md`，未随公开仓库分发），回退见内部回退说明（`docs/migration/p0-double-click-20261010/rollback.md`，未随公开仓库分发）。正常App不初始化EventKit，不请求通知权限；自启不做Canvas/GPT/Reminders同步。正式UI保持默认，Rev2仍`?ux=preview`。真实休眠唤醒、退出登录尚未验收；本机CLT Python非可移植自包含runtime，stdlib/dylibs未逐项签入manifest。

See the internal P0 acceptance report (`docs/migration/p0-double-click-20261010/acceptance.md`, excluded from the public repository) and source-only rollback notes (`docs/migration/p0-double-click-20261010/rollback.md`, excluded from the public repository). Normal launch does not initialize EventKit, request notification permission or run provider sync. Formal UI remains default and Rev2 stays opt-in. Actual sleep/login remain untested; the local CLT framework is not a portable bundled runtime, and its stdlib/dylibs are not individually sealed.

## 历史临时 GUI 回归 / Historical temporary GUI regression

以下流程属于旧的manual-service临时bundle验收。当前managed服务版本必须带受信任ServiceManifest；无manifest不会采纳任意synthetic服务。这些历史命令不能替代当前安装版P0验收。 / The commands below describe the historical manual-service fixture. The managed version requires a trusted ServiceManifest and rejects arbitrary synthetic servers; use the current P0 receipts for installed acceptance.

在正常 Mac Terminal 中关闭已有 CampusKeep 后，使用临时 App 验收；不会替换已安装 App。测试要求本机 `18474` 端口空闲，使用短时合成 HTTP 页面，不加载课程数据或真实 Reminders。执行 GUI 自动化需要 Terminal 的现有辅助功能访问；没有图形会话或访问权限时，不得把失败/跳过计为通过。

In a normal Mac Terminal, close any existing CampusKeep and test a disposable app. The installed app is not replaced. Port `18474` must be free; tests use short-lived synthetic HTTP only, without course data or real Reminders. GUI automation requires an available graphical session and Terminal accessibility access. Unavailable access or a skipped test is not acceptance.

```sh
python3 build_native.py --output "$TMPDIR/campuskeep-gui-check/CampusKeep.app"
```

真实 GUI 证据限于被测试临时 bundle。构建/签名检查不能证明 GUI 行为；临时 App 验收也不能证明已安装 App 已更新，或真实服务、EventKit、iCloud 已通过验收。

Real GUI evidence applies only to the tested temporary bundle. Build/signature checks do not prove GUI behavior, and temporary-app acceptance does not prove installed-app updates or real service, EventKit, or iCloud acceptance.

## 2026-10-10 早期 P0 candidate / Earlier source-only candidate

以下是部署授权前的历史状态，已由本页顶部及本轮P0验收覆盖；保留其原证据边界。 / Historical pre-deployment scope, superseded by the current section and P0 acceptance above.

原生首屏等待最多 12 秒；前端本地 JSON 请求（含响应正文）最多 10 秒，不自动重试写请求。首次资料读取与显示偏好读取并行，偏好失联不阻塞工作台。已加载页面失联时保留 DOM，显示重试入口；Settings 有未保存编辑时刷新不会覆盖草稿。原生 Settings 链接已纳入导航白名单，关闭窗口取消等待，显式重开保留当前 hash 路由。打开 App 不再自动请求通知权限。

Native first-load watchdog is 12 seconds; local JSON requests including their bodies are bounded to 10 seconds. Mutations are never automatically retried. Settings drafts and loaded DOM survive failed refreshes. Closing cancels pending connection work; explicit reopen retains the current route. Opening does not request notification permission.

双击自动启动仍未交付：本轮多 Agent 因账户用量限制中断，未能独立验收部署清单与生命周期方案；未经验证的自动启动草稿已移除。默认仍连接已运行的 18474 服务，未修改安装版、旧服务或 LaunchAgent。新增 writer lease 只协调运行这版源码的 Web 服务；不声称旧版服务或 sync writer 已采用该锁，故仍须独立确认数据根后才能部署。

Automatic service startup remains deferred pending independent lifecycle and deployment admission verification. The candidate connects to an already running 18474 service. The writer lease coordinates only servers using this candidate; legacy servers and sync writers have separate coordination. No installed bundle, old service, or LaunchAgent was changed.
