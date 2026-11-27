# Mac 分发与 Windows 边界 / Distribution readiness

## 当前可用范围 / Current scope

Beta 5.8.1 沿用唯一固定 `CampusKeep Beta.app`、`io.github.537lab.campuskeep.beta` 与 `~/Library/Application Support/CampusKeep/Beta/`。内置 Apple Silicon Python、标准库、扩展模块、CA 证书、pypdf 与依赖许可证。启动不下载解释器，不运行 shell，不要求终端配置。首次空工作区可在「设置 → 同步」保存 Canvas 地址、选择已有 CampusKeep 连接或保存凭据，再按正常 macOS 提示允许访问。只有明确确认才同步或获取一个文件。

English: one fixed Beta identity and version-independent data root; bundled arm64 runtime. A fresh workspace can configure its Canvas origin in App. Existing workspaces cannot silently switch origin. Startup does not read secrets or request permission. There is no claim of clean-machine, Intel, Windows, Developer ID or notarization acceptance.

## 安装、升级、恢复 / Install, upgrade, recover

- 开发构建：`python3 -B tools/develop.py build-beta`；源码先提交、工作树保持 clean。不是下载给最终用户的终端步骤。
- 普通用户：由 Finder 打开同一个 Beta App。迁移到另一个文件夹不应移动用户资料；不同时运行同通道的两个 App。
- 更新前由既有 `tools/data_lifecycle.py`/`src/data_lifecycle.py` 用 SQLite backup API 备份整个 Beta 私有根，验证清单、`integrity_check` 和还原到全新隔离根。只备数据库而不备个人状态/文件并不完整。
- 保留上一版 App。当前 `build-beta` 会先把已存在的 `previous` 迁入唯一 `archive`，再将当前 App 轮换为 `previous`，不重复手工搬移或删除旧包。`rollback-beta` 默认只预览；不会自动还原数据。新 schema 应先使用兼容快照，不能硬降级数据库。
- 已缓存 PDF 可离线打开和 Finder 定位。联网/凭据失败不删除历史课程、个人计划或缓存。
- 启动错误使用原生「重新连接」及「帮助 → 本地服务诊断」，不让用户删除数据目录、重建数据库或关闭系统安全功能。

English: build from committed source, retain both App versions and a verified complete SQLite-API snapshot. Install/promotion is explicit. App rollback and compatible-data restore are separate. Never delete the unique canonical root as a repair shortcut.

## Developer ID 与公证：真实待执行 / Real pending release gate

本轮没有用户 Developer ID 证书和 Apple Developer 公证授权，不执行真实签名或上传。当前 ad-hoc 验签通过不等于可公开分发。以下命令形状已依据本机 `codesign --help`、`xcrun notarytool help submit`、`xcrun stapler help` 核对；参数只是模板，不是已完成结果。

1. 在仓外复制候选 App，保留固定 Beta 原件。用户自行提供 Developer ID Application 身份及单独命名的 notarytool Keychain profile；不复制其他 App 的认证文件。
2. 给全部嵌套 Mach-O（包括 Python 及扩展）按内到外使用 Developer ID、secure timestamp 和 Hardened Runtime 签名。**签名改变可执行文件字节**：先更新 `PythonRuntime.json.files`，再更新 `ServiceManifest.json.python_sha256`，最后封装外层 App。不能对现有 App 直接签名后继续沿用旧哈希，否则原生信任校验会拒绝启动。
3. 逐个核对适用 entitlements；不默认关闭 library validation，也不为消除弹窗放宽 ACL。当前构建器只实现 ad-hoc 路径；正式签名的封装自动化与真实签名后启动仍属待完成工程，不要把这一页称作已验收的发布流水线。
4. 对 staging 副本执行严格验签，再生成仓外 DMG 或临时 notarization archive。正式签名包还需重新跑内置运行时、移动启动、缓存打开和数据保留验收。

```sh
# 模板：APP、ARCHIVE、PROFILE 由正式发布轮次显式提供。
/usr/bin/codesign --verify --deep --strict "$APP"
xcrun notarytool submit "$ARCHIVE" --keychain-profile "$PROFILE" --wait --timeout 20m --output-format json
# 必须先确认服务端 Accepted，而不是仅收到 submission ID。
xcrun stapler staple "$APP"
xcrun stapler validate "$APP"
/usr/sbin/spctl --assess --type execute --verbose=4 "$APP"
```

5. 公证失败保存 submission ID 和去敏日志；超时不代表已失败，不自动重复上传。只有 Accepted、staple/validate、Gatekeeper 与无 CLT 新 Mac 实测均有证据后，才能写公开分发通过。
6. 不安装自动更新服务器；升级继续采用固定身份、可恢复快照和明确替换。真正无 CLT 的新 Mac/新用户、隔离下载的 Gatekeeper 流程仍需单独验收，不卸载开发机 CLT 来伪装新机。

English: Developer ID signing, hardened-runtime entitlements, post-sign digest rebinding, notarization, stapling and clean-Mac Gatekeeper acceptance remain explicit release gates. The commands above are verified templates, not executed notarization. Never label ad-hoc verification as public distribution approval.

## Windows 准备 / Windows preparation

保持现有 Canvas GET 客户端、Store 和网页 UI 的边界；不重写 Mac App。`rc_runtime.dispatch_verified` 是目前的 macOS 文件打开边界，`keychain_setup` 是 macOS 凭据边界，`NativeNotifications.swift` 是原生通知边界，`app_channels.channel_root` 是数据路径边界。未来 Windows 需要分别接系统默认应用、Credential Manager、原生通知和 LocalAppData，再运行真实端到端验收；现有非 macOS 的 `.local/share` 回退**不是** Windows 产品实现。

本轮不引入未用的抽象框架，不创建第二套 Canvas 客户端/Store/数据库，也不声称 Windows 版本可用。下一步应先确定 Windows 原生宿主与单实例/服务生命周期，再把上述边界替换为经过平台测试的实现。

English: existing boundaries are identified for later adapters; Windows is not implemented or tested. No speculative second database, sync framework or permanent service is introduced.
