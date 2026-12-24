# 安装与配置

这份说明适用于 CampusKeep（通用 Canvas 高校学习工作台，内置 36 所高校官方域名，支持任意 Canvas 院校链接自动识别）的公开源码版。安装前请先阅读 [执行契约](../PROJECT_EXECUTION_CONTRACT.md)、[隐私与安全](privacy.md) 和 [功能依赖](features-and-dependencies.md)。此项目面向个人学习数据；请先确认所在高校允许你创建 Canvas API token 和自动下载课程材料。

<a id="canvas"></a>

## 1. 基础环境

1. 初始发布以 macOS 14 或更新版本、Python 3.9–3.12 源码安装为目标；CI 配置覆盖 macOS 14 上的 Python 3.9、3.11 与 3.12（公开 GitHub CI 尚未运行）。可选原生助手仅针对 Apple Silicon (`arm64`) 与 macOS 14+。其他系统暂不应照搬 macOS Keychain、提醒事项或 `launchd` 步骤。
2. 获取公开源码或 release 源码包。此项目以本机从源码安装为主，不随仓库分发个人预编译、签名的 macOS 应用。
3. 在终端进入项目目录并运行：

   ```sh
   python3 install.py --canvas-url https://canvas.example.edu --no-launchd
   ```

   将示例地址换成学校 Canvas 的 HTTPS 域名。安装器把程序、配置和用户数据分开保存；此步骤不注册后台任务。首次联网前先执行安装后的 `app/bin/campuskeep doctor`，只核对配置与凭证元数据。若安装器报告错误，先保留错误信息，不要反复覆盖或删除数据目录。

4. 安装完成后，在本机终端运行随安装提供的隐藏输入入口：

   ```sh
   python3 "$HOME/Library/Application Support/CampusKeep/app/keychain_setup.py"
   ```

   若 `doctor` 已报告凭证 `present`，跳过保存步骤并复用现有凭证。仅确实没有凭证时，才在出现的隐藏提示中粘贴 Canvas token。终端不显示字符是正常的；按 Return 保存。token 不要放进配置文件或聊天。

5. 手动启动一次同步：

   ```sh
   "$HOME/Library/Application Support/CampusKeep/app/bin/campuskeep" sync --profile-only
   "$HOME/Library/Application Support/CampusKeep/app/bin/campuskeep" sync --account-discovery
   "$HOME/Library/Application Support/CampusKeep/app/bin/campuskeep" sync --metadata-only
   ```

   逐个确认脱敏结果。前两个模式不保存，第三个只保存隔离元数据，均不下载文件。需要完整课程文件时，再明确运行不带选项的 `sync`；这可能产生大量下载。`status` 仍显示 canonical 完整同步状态，不能用 metadata 结果替代。要离线查看第三个模式的结果，使用已安装 CLI 的 `status --metadata-only`；它不访问 Canvas，也不读取凭据。

6. 先运行安装后 CLI 的 `serve --no-background`，再在浏览器打开本机界面：<http://127.0.0.1:18474/>。它应只监听本机回环地址；不要配置路由器端口转发或公开代理。

安装器和功能的发布验收仍以本仓库的版本说明为准。运行目录默认位于 `~/Library/Application Support/CampusKeep/`，公开安装不写入个人课程目录。

安装器会在注册后台任务前检查已知的旧版 launchd writer（含历史私人安装标签）。发现仍安装的旧 writer 时，定时安装会停止并说明冲突；不要反复运行，也不要把 `--no-launchd` 当作绕过冲突的修复方式。该公开安装器不迁移旧私人系统的数据库、文件、配置或凭证。应先安排一次性、可回滚的迁移并确保只有一个写入者，再安装公开版。两套后台 writer 并行可能造成重复采集或数据状态冲突。

## 2. Canvas 登录与 token

1. 在浏览器中登录自己学校的 Canvas。
2. 先运行 `doctor` 核对是否已有匹配当前用户的凭证；已有凭证应复用，访问受限不等于 token 无效。确实需要新凭证时，打开 Canvas 的 **Account / Settings / Approved Integrations / New Access Token**（学校界面名称可能不同）。为 token 写清楚用途，设置可用的最短有效期，并遵守学校的 API 使用政策。
3. 在本地程序提供的**隐藏输入**或操作系统凭证管理器中保存 token。输入不应回显，也不应复制进任何配置 JSON、终端命令、脚本、issue、截图或聊天。
4. 输入 Canvas 官方站点的 HTTPS 根地址，例如 `https://canvas.example.edu`。不要将 API token 发给第三方或填入非学校提供的网页。
5. 运行一次手动同步，确认状态页显示课程发现成功、各 endpoint 的独立状态和下载进度。保留出现的权限错误，先判断其是否为课程权限边界；不要通过更高权限 token 绕过学校控制。
6. 记下 token 的过期时间。过期后在 Canvas 中撤销旧 token、生成新 token，再通过本地隐藏输入更新。

**Token 能读取什么由学校和用户的 Canvas 权限决定。** 课程端点返回 403/404 时，程序应保留历史并标明错误，不能把错误解释为数据删除。

## 3. 本地数据位置

首选把程序放在应用支持目录，把数据放在单独、备份过的资料目录。首次运行时选择一个新的空数据目录。不要将个人数据目录纳入 Git，也不要把目录同步到公共链接。

需要保留的内容通常包括：

- 历史 SQLite 数据库、raw snapshots 和同步状态；
- 下载的课程文件及其版本；
- 本地用户笔记和提醒映射；
- 可选的转写文本、课堂材料包和 provider 缓存。

课堂录音默认根目录是 `~/Documents/Class Recordings`，由配置项 `recordings_root` 控制。录音索引只扫描以下结构，不会遍历整个 Mac 搜索音频：

```text
~/Documents/Class Recordings/
  <课程文件夹>/
    01_原始录音/
      <录音文件>.m4a
    02_转写/
      <录音文件>_<原音SHA256前8位>/
```

将录音放入对应课程的 `01_原始录音/` 后才会出现在课堂工作台。`02_转写/` 保存转写分段、进度和结果；原始录音不会被自动改写或删除。课程目录名用于匹配已同步的课程材料，实际上课日期仍需人工确认。

应用更新时只替换程序文件。迁移前先备份数据目录；不要把程序回滚与删除历史数据绑在一起。

<a id="storage"></a>

### 创建本地备份

提供的备份命令在数据目录之外创建本地快照，不会修改源数据；默认包含两份 SQLite 数据库、当前非密钥配置副本和少量同步状态：

```sh
python3 "$HOME/Library/Application Support/CampusKeep/app/backup.py" --destination "/Volumes/ExampleBackup/CampusKeep"
```

加上 `--include-files` 会额外复制 raw API snapshots、课程文件、课堂材料包、邮件缓存和 `assistant_shared`；这些文件可能含课程内部资料、完整邮件正文或个人课堂笔记。加上 `--include-recordings` 会复制配置指定的整个录音目录。两个选项都只应写到你控制的加密磁盘/目录，不要设到公开或自动共享的云盘文件夹。程序不会在备份中加入 API 凭证。

例如，要把学习资料和原始录音都纳入备份：

```sh
python3 "$HOME/Library/Application Support/CampusKeep/app/backup.py" --destination "/Volumes/ExampleBackup/CampusKeep" --include-files --include-recordings
```

当前备份工具会用 SQLite `integrity_check` 验证源库与复制后的数据库，并在 manifest 中记录复制的类别与源数据大小；它尚不生成逐个文件的校验清单，也不提供一键还原。发布前应在临时目录验证快照完整性并练习恢复，再将它作为灾难恢复方案。

<a id="schedule"></a>

## 4. 定时同步

安装器会为当前 macOS 用户注册用户级 `launchd` 同步和本地界面任务；若配置启用 Gmail，也会注册邮件轮询任务。当前默认 Canvas 同步时段为本机时间 08:00、10:00、12:00、14:00、16:00、18:00、20:00、22:00 和 24:00；计划任务每分钟唤醒检查一次。错过多个时段时开机联网后合并为一次补同步，不会在睡眠或关机期间取得新数据。电脑开机但尚未登录时不能假定个人任务一定运行。

通过学习界面里的“最近一次成功”“端点成功时间”“错误”和运行日志验证实效。只有计划任务已注册不是同步成功证据。

初始安装器没有图形化卸载器。只暂停后台任务时，在终端分别执行：

```sh
launchctl bootout "gui/$(id -u)/io.github.537lab.campuskeep.sync"
launchctl bootout "gui/$(id -u)/io.github.537lab.campuskeep.web"
# 只有启用了 Gmail 轮询时，才会有这个任务：
launchctl bootout "gui/$(id -u)/io.github.537lab.campuskeep.mail"
```

这不会删除配置、程序或数据。要移除自动启动任务，先对已注册的标签执行 `bootout`，再把对应 plist 移到废纸篓。公开版标签以 `io.github.537lab.campuskeep.` 开头，包含 `sync`、`web`，以及在 Gmail 轮询启用时的 `mail`。若要完全卸载程序，可在 Finder 中移除 `~/Library/Application Support/CampusKeep/app/`；配置、凭证和数据目录另行保留/清理。先在 Canvas 里撤销 token，再到 macOS“钥匙串访问”移除 `io.github.537lab.campuskeep.canvas-token` 凭证。不要删除 `data/`，除非你确实要永久丢弃本地历史和下载文件。

<a id="cloud"></a>

## 5. 可选云盘镜像与 GPT 读取

本地运行不需要云盘。云桥默认关闭。启用前先在云盘中新建一个**专用空目录**，不要指向整个网盘、已有课程目录或共享目录：rclone 的 `remote` 应直接指向这个空目录；本地文件夹模式会在你选定的同步目录下创建 `CampusKeep/`。镜像器只增加/更新它管理的文件，不替你清理目标中已有的其他内容，因此首次使用必须由你确认目录为空。

理解镜像范围后再启用：rclone 模式会上传所有本机已下载的 Canvas 课程文件和生成的 `assistant_shared` 阅读材料；本地文件夹模式会发布支持格式的课程文件与 `assistant_shared` 内容。原始 Canvas API snapshots 和 SQLite 历史库（其中包含 group 成员/成员关系名单）、raw `summaries/`、根目录 `LATEST_CHANGES.txt`、完整 `STUDY_INDEX`、邮件正文、原始录音和认证凭证不进入云盘。已发布的公告、作业说明、课程资源和阅读材料可能包含姓名、group 名称、课程上下文或其他个人信息；系统不承诺匿名化。明确导出的课堂文字包也可能含个人课堂笔记。启用前先抽查准备发布的材料，不要把目标文件夹设为公共共享目录。代码中的远端安全检查只拒绝少数已知冲突内容，不代替“专用空目录”要求，也不会扫描整个网盘的共享权限。

### 本地同步文件夹

如果云盘桌面客户端在本机创建了同步文件夹，应先在其中新建空的专用父目录，再将其设为云桥输出目录。该模式会在其下创建 `CampusKeep/`，发布支持格式的课程文件、`assistant_shared` 阅读材料和状态文件；邮件正文、原始 group 成员/关系 API 记录、token、原始录音与完整 SQLite 数据库不应发布。课程文件、公告/作业阅读页和用户导出内容仍可能包含姓名或其他个人信息，项目不做通用匿名化。

### rclone：Google Drive / OneDrive

1. 从 rclone 官方渠道安装 rclone，并在本机运行 `rclone config`。交互式选中自己的 Google Drive 或 OneDrive 账号完成登录；将授权限制在个人账号允许的最小范围。授权页面、验证码和配置内容都不要发给维护者。
2. 在 rclone 中创建 remote 并检查它是否能列出一个新建的空目录。项目配置用 `cloud_adapter.type` 选择 `rclone`，用 `cloud_adapter.remote` 写 remote 名和目标路径，例如 `mydrive:CampusKeep-test`。正式使用时也必须指向专用空目录；不要把整个 Google Drive/OneDrive 根目录当目标。
3. 确认本机 rclone 配置文件只允许当前用户读取，并且没有被 Git 跟踪。若希望加密 rclone 配置，先运行下面的命令，将加密密码通过隐藏输入保存到 Keychain，再在项目配置中启用 `encrypted_config`：

   ```sh
   python3 "$HOME/Library/Application Support/CampusKeep/app/keychain_setup.py" --service io.github.537lab.campuskeep.rclone-config
   ```

4. 在 `~/Library/Application Support/CampusKeep/config.json` 中编辑云桥设置，例如：

   ```json
   "cloud_adapter": {
     "type": "rclone",
     "remote": "mydrive:CampusKeep",
     "encrypted_config": true
   }
   ```

   如果 rclone 配置文件不在默认位置，再增加 `rclone_config`；如果 rclone 可执行文件不在标准位置，可增加 `rclone_bin`。

5. 执行一次同步/发布，检查状态页 `CLOUD_RESULT.json` 的时间与结果。`remote_check_passed` 表示程序执行了 rclone 单向核对；具体校验强度由后端服务支持决定，不证明 ChatGPT 账号能检索该内容。

本项目的 rclone 模式会镜像所有已下载的课程文件和 `assistant_shared` 阅读材料，不上传原始 API/SQLite 数据、raw `summaries/`、根目录 `LATEST_CHANGES.txt` 或完整 `STUDY_INDEX`，因此 Canvas Group API 返回的原始成员名单与成员关系留在本地。不要据此推断镜像材料绝不包含个人或 group 信息：课程文件、公告/作业阅读页和用户导出的文字包可能带有姓名、group 名称或上下文，项目不做通用匿名化。OneDrive 通过 rclone 是代表用户登录的文件传输，不等于项目内置 OneDrive Graph API 或组织管理员同步。不同 OneDrive 账号类型和地区可能需要不同授权。断开账号、改名 remote 或 token 失效会使云桥失败，但不应影响本地 Canvas 同步。

### ChatGPT 直接读云盘

这需要在 ChatGPT 中另外授权它支持的云盘 app/connector。具体支持取决于 ChatGPT 账号、地区、workspace 和服务商；学校/工作账号还可能需要管理员批准。连接完成后，让 ChatGPT 搜索并打开刚才的唯一测试文件。仅看到“上传完成”或云盘同步客户端显示绿色图标，不能证明 ChatGPT 已读到它。

<a id="ai"></a>

## 6. 可选翻译和摘要

翻译/摘要不是 Canvas 同步的依赖。只在程序中配置确实可用的 provider，并通过本机安全凭证入口保存 API key 或 OAuth 状态。设置要发送的内容种类、预算、缓存策略和启用状态。提供商数据使用条款、地区处理和费用由用户与 provider 决定。

公开版应默认关闭模型调用，或明确显示数据将离开本机并要求用户主动启用。建议从一条不含隐私的示例文本开始验证。同步必须在没有 provider、provider 到期、网络中断、模型配额耗尽时继续工作。

<a id="classroom"></a>

## 7. 可选课堂录音转写和资料匹配

转写功能仍属实验性，公开版尚未完成录音扫描至匹配的端到端验收。录音索引默认扫描 `~/Documents/Class Recordings/<课程>/01_原始录音/`；可在配置的 `recordings_root` 修改根目录。先按上一节所示结构放入录音，工作台才会列出它；输出写到同一课程目录下的 `02_转写/<文件名>_<SHA256前8位>/`，原音只读且不会被自动删除。程序调用本地模型，不会自动下载模型权重。当前源码可选择 Apple Silicon macOS 上的 MLX Whisper，或用户已安装的 `whisper-cli` 与 GGML 模型。若录音格式不是 16 kHz 单声道 PCM WAV，通常还需本机 `ffmpeg` 解码。首次启用前先安装所选引擎、模型，并确认对应许可。

1. 先确认已支持的本地 ASR 引擎、平台和模型版本；按引擎许可下载模型权重到本机。
2. 按目录结构将录音放入相应课程的 `01_原始录音/`，刷新 workbench。确认识别到的课程、录音和日期（日期需人工核实）后，开始转写。避免把原音放入公开目录或云同步目录。
3. 在转写完成后查看覆盖时长、失败/暂停分段和机器转写声明。
4. 检查与公告或课件的匹配候选。匹配分数只表示词语相似程度；回听原音并打开对应版本原件确认。
5. 若要让 ChatGPT 整理课堂内容，导出文字证据包并由用户明确选择是否上传。默认不要上传完整录音。

转写可能占用较多磁盘和算力。ASR 准确率依语言、音质、讲话人和术语而不同。机器转写覆盖全部录音不代表内容准确。

<a id="native"></a>

## 8. 可选 Apple Reminders 与系统通知

此项是实验性功能。Swift 桥接源码可单独审阅；通用安装器当前只安装 Canvas 同步和本地界面，原生提醒桥的构建/签名与授权仍未通过 release 验收，也没有预编译应用。未来启用时须用版本匹配的 Xcode Command Line Tools、Swift 和 macOS SDK 在本机编译。不要仅凭 Swift 文件存在就假定提醒可用。桥接程序可用后，第一次请求时在 macOS 隐私设置中授权“提醒事项”和通知，并先用测试事项验证创建、修改、完成和移除流程。

如使用 iCloud Reminders，请在 iPhone/iPad/Mac 各设备确认同一 Apple 账号、提醒事项 iCloud 同步和系统通知都已打开。Mac 本机创建成功不代表其他设备已同步或能弹通知。取消测试事项前先确认只删除测试关联项。

<a id="gmail"></a>

## 9. 邮箱接入

Gmail 缓存是单独的可选数据源，与 Canvas 同步分开。默认关闭；开启后每 15 分钟最多读取查询匹配的 200 封邮件，正文写入本机 `data/school_mail/`。当前邮件缓存不会出现在 Canvas 学习界面、不自动和 Canvas 内容去重、不发送给 AI，也不进入云盘镜像。程序不会发送、修改或删除邮件。邮件正文可能含个人/课程信息，因此请把 Gmail 搜索 query 限定到学校通知的发件人，并注意缓存不会自动过期清除。

1. 在 Google Cloud Console 创建或选择自己的项目，启用 Gmail API，配置 OAuth consent screen，并创建 OAuth 2.0 client，类型选 **Desktop app**。使用 Google 当前要求的授权流程；如果出现应用验证、Google Workspace 管理员批准或账号策略限制，不要尝试绕过。
2. 在本机终端安全保存 OAuth client ID/secret。命令会隐藏输入并将值写到 macOS Keychain：

   ```sh
   python3 "$HOME/Library/Application Support/CampusKeep/app/gmail_readonly.py" configure-client
   ```

3. 开始 Gmail 只读授权：

   ```sh
   python3 "$HOME/Library/Application Support/CampusKeep/app/gmail_readonly.py" authorize
   ```

   终端显示 `LOCAL_AUTH_PAGE_READY` 后，在另一个终端/窗口打开本机授权页面：

   ```sh
   open "$HOME/Library/Application Support/CampusKeep/data/gmail_authorize.html"
   ```

   在 Google 页面确认账号与 **Gmail read-only** 权限。授权完成后回到原终端，等它显示 `CONNECTED_READONLY`。OAuth token 存在 Keychain，不要复制网页 URL、验证码、token 或 client secret 到聊天。

4. 编辑 `~/Library/Application Support/CampusKeep/config.json` 的 `mail` 项，例如：

   ```json
   "mail": {
     "enabled": true,
     "query": "from:notifications@example.edu newer_than:14d"
   }
   ```

   将发件人域名/地址换成你学校真实通知来源。不要用过宽的 query 把私人收件箱全部缓存。

5. 回到源码目录重新运行安装器，重新注册启用 Gmail poller：

   ```sh
   python3 install.py
   ```

   poller 每 15 分钟运行一次。可单独手动运行：

   ```sh
   python3 "$HOME/Library/Application Support/CampusKeep/app/mail_poll.py"
   ```

   在 `data/GMAIL_STATUS.json` 和 `data/school_mail/health.json` 检查状态。Google OAuth 与邮箱范围尚需在本机账户上实测；如果授权失败，邮件不应影响 Canvas 同步。

要停用邮箱轮询，将 `mail.enabled` 改回 `false` 后重新运行安装器。缓存留在本地；若需清除，先备份或确认不再需要，然后在 Finder 中单独处理 `data/school_mail/`。不要把 Gmail 密码或应用专用密码写入项目配置。

## 10. 安装器与运行命令

| 操作 | 命令/地址 |
|---|---|
| 在项目目录安装、指定 Canvas HTTPS 域名 | `python3 install.py --canvas-url https://canvas.example.edu` |
| 安全保存 Canvas token（本机终端隐藏输入） | `python3 "$HOME/Library/Application Support/CampusKeep/app/keychain_setup.py"` |
| 本地配置与凭证元数据诊断（不读取 secret、不联网） | `"$HOME/Library/Application Support/CampusKeep/app/bin/campuskeep" doctor` |
| 查看上次保存的同步状态（不联网） | `"$HOME/Library/Application Support/CampusKeep/app/bin/campuskeep" status` |
| 查看隔离元数据结果和续跑窗口（不联网） | `"$HOME/Library/Application Support/CampusKeep/app/bin/campuskeep" status --metadata-only` |
| 手动运行一次 Canvas 同步 | `"$HOME/Library/Application Support/CampusKeep/app/bin/campuskeep" sync` |
| 重新生成并发布已配置的派生资料 | `"$HOME/Library/Application Support/CampusKeep/app/bin/campuskeep" publish` |
| 打开本机学习界面 | <http://127.0.0.1:18474/> |
| 仅复制文件、不注册 launchd | `python3 install.py --canvas-url https://canvas.example.edu --no-launchd` |

`campuskeep` 当前随源码安装在应用目录的 `app/bin/`，不会自动加入全局 PATH。只执行 `campuskeep` 而不带子命令会显示帮助；`status` 读取本机上次记录，不能证明 Canvas 此刻在线或无变化。安装器更新现有程序时会先备份 app 目录，并且保留单独的数据目录。安装前仍应自行备份数据；若已有同名配置，安装器保留它，不会自动改写 Canvas 域名。

## Bounded sync modes / 有界同步模式

These mutually exclusive options remain under `sync`. They contact Canvas when
you run them; the regression fixtures are synthetic and do not require a token.
以下选项互斥，均属于 `sync`；实际执行会访问 Canvas，合成测试无需真实令牌。

```sh
campuskeep sync --profile-only
campuskeep sync --account-discovery
campuskeep sync --metadata-only
```

- **Profile only / 仅个人资料**: uses the configured HTTPS Canvas origin and
  existing Keychain credential handling. Requests only `users/self/profile`;
  prints a minimal sanitized outcome, never profile fields or tokens. No local
  persistence, course discovery, downloads, scheduling, notifications or publishing.
  复用 HTTPS 来源与钥匙串配置；仅请求个人资料，只输出脱敏结果，不保存、不发现课程、不下载、不发布。
- **Account discovery / 账户发现**: profile, own enrollments and the existing nine
  course discovery queries (with normal pagination). Prints aggregate counts and
  failed-request count only; counts may be incomplete if requests fail. No
  per-course crawl, file transfers or persistence.
  仅个人资料、自身选课及九组课程发现查询（保留分页）；输出汇总数量与失败次数，不深度抓取、不下载、不保存。
- **Metadata only / 仅元数据**: collects supported account/course/group metadata,
  including file metadata, but intentionally skips every file-body transfer
  (direct, referenced, module, group and queued/deferred). Skips are not errors
  or evidence of missing/deleted files. Metadata is stored exclusively under
  `data_root/metadata-only/`, with its own database and lock and
  `METADATA_RESULT.json` and an isolated `SYNC_CHECKPOINT.json`. No cloud publishing or notifications. It does not
  read or advance canonical full-sync history, checkpoints, source generation,
  completed-run/result records or freshness. A later full sync still downloads
  files normally. Endpoint failures do not advance successful-list freshness.
  采集支持的元数据但跳过所有文件正文传输；有意跳过不算错误或缺失/删除。
  数据库、锁和结果隔离于上述子目录，不推进完整同步历史、检查点、代次或新鲜度；
  后续完整同步仍正常下载。失败列表不更新成功时间。不发布到云端、不通知。

`campuskeep sync` without flags retains normal full-sync/download behavior.
`campuskeep status` still reports canonical full-sync state, not metadata-only
completion. `campuskeep status --metadata-only` reads the isolated result and
checkpoint without opening the database, looking up credentials, contacting
Canvas, taking a lock or writing state. Add `--json` for a sanitized structured
summary; this option requires `--metadata-only`. Metadata-only success is **not**
a completed full backup.
不带选项时保留原完整同步行为；默认状态命令仍显示完整同步状态。
`campuskeep status --metadata-only` 仅读取隔离结果和检查点，不打开数据库、不查凭据、
不联网、不加锁、不修改状态；可加 `--json` 获取脱敏汇总，该选项要求元数据模式。
仅元数据成功**不代表完整备份已完成**。这些命令说明不构成真实账户运行授权。

## English quick setup and recovery

The supported first release is a macOS 14+ source preview with Python 3.9–3.12. Core sync and the loopback workbench use the standard library. Optional PDF extraction needs `requirements-optional.txt`; transcription engines/model licenses and native permissions are separate. No signed/notarized app or model is bundled.

1. Install from a reviewed source checkout into a new library with `python3 install.py --canvas-url https://canvas.example.edu --no-launchd`. Replace the example with the HTTPS Canvas origin; do not include `/api/v1`, credentials, or URL query parameters.
2. Run `"$HOME/Library/Application Support/CampusKeep/app/bin/campuskeep" doctor`. This makes no Canvas request and reads no password bytes. A present credential should be reused. Unlock/check the local login Keychain if it is unavailable; do not generate a replacement just because lookup failed.
3. Only when an item is genuinely missing, run the installed `keychain_setup.py` in a local Terminal and paste the token at its hidden prompt. The stable service is `io.github.537lab.campuskeep.canvas-token`; account comes from the process owner's OS identity. Label is not a lookup constraint. Shell HOME/USER overrides do not define credential ownership. No diagnostic may display the token.
4. Run `sync --profile-only`, then `sync --account-discovery`, then `sync --metadata-only` through the installed CLI. These validate progressively broader read-only access without course-file downloads. Metadata is sensitive local data; use a dedicated empty root for acceptance rather than a production/full-sync evidence root.
5. Metadata budget exhaustion returns `paused` and nonzero exit, with `resumable=true`. Inspect it offline with `status --metadata-only` (optionally `--json`). Rerun the same sync command within two hours to reuse only completely checked scopes; changed/failed/expired scopes are fetched again. The status reader's exit 0 means the saved diagnostic was readable, even when the recorded sync failed. Metadata results and checkpoints are isolated and never establish canonical full-backup freshness. Nothing schedules an automatic metadata retry.
6. When you explicitly want course-file bodies, run `sync` without flags; this may download the full accessible library. Start the manual web interface with `serve --no-background`, then visit `http://127.0.0.1:18474/`. This mode disables automatic workbench jobs; explicit actions still perform their named tasks.
7. Scheduling is opt-in during this setup sequence: rerun the installer without `--no-launchd` only after reviewing legacy-writer conflicts. Never remove old data/jobs blindly to bypass the guard. The installer preserves config/data and backs up replaced app files; it does not migrate a private legacy installation.

Back up to a user-controlled encrypted destination with the installed `backup.py --destination /Volumes/ExampleBackup/CampusKeep`. Adding `--include-files` includes sensitive snapshots, course files, mail cache and user exports; `--include-recordings` includes original recordings. Unloading launchd jobs does not delete data. Uninstall/reset/credential revocation are separate explicit operations. Optional cloud, AI, mail, reminders and transcription must stay disabled until their own consent and acceptance checks pass.

## 工作台本地显示偏好 / Workbench local display preferences

在侧栏进入“设置与模块”，调整近期变化初始数量、课堂时间轴初始数量（均为 10–100 整数）和打开课堂时的重点筛选，再点击保存。默认值为 50、30、关闭。偏好只改变已有本地内容的显示，重载后保留，不启动任何集成。详见 [设置与模块](modules.md)。
Open Settings in the sidebar and save initial change-card count, initial timeline-window count (integers 10–100), and the initial highlights filter. Defaults are 50, 30 and off. Preferences persist after reload and only affect local display. See [Settings and modules](modules.md).

Canvas、Gmail、云镜像、AI、定时同步、转写、Reminders、通知和原生助手仍通过上文对应说明在本机另行配置。设置页面不测试连接、不读取集成配置内容、不触发授权，不将文件存在当成已启用。
Canvas, Gmail, cloud, AI, scheduler, transcription, Reminders, notifications and native setup remain external to the page. Settings never tests connections, reads integration config content or requests permissions; file existence does not establish enablement.

### 本地 Reminders 策略预览 / Local Reminders policy preview

在“设置与模块”打开“Apple Reminders 导出策略”，勾选重要程度与事项类型，按真实本地课程名称与稳定 ID 排除课程，并分别选择 Canvas 已提交状态和个人完成状态的排除方式。点击“保存策略并更新预览”。读取已有本地候选，显示来源时效与原因；未知课程清单时效诚实标注。不可用时不使用示例替代。策略保存于应用状态根的 reminder_policy.json，重载后保留；损坏文件保留且保存停用。保存不触发授权或真实提醒写入。详见[模块说明](modules.md)。
Open the Reminders export policy in Settings, choose importance/types, exclude local courses by name and stable ID, and independently select Canvas-submitted and personal-completion exclusions. Saving updates a read-only preview of existing local candidates with freshness and reasons. Unproven course-list freshness stays UNKNOWN; unavailable inventory has no example fallback. Policy persists in reminder_policy.json in the app-state root; corrupt files are preserved and saving is disabled. No authorization or native writes occur. See [module guidance](modules.md). The only remaining gap is a separately authorized minimal real deployment/application acceptance probe.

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

## Fixed Beta runtime / 固定 Beta 运行时

Beta 5.8 bundles a pinned Apple Silicon Python runtime and its required PDF dependencies inside the signed App. Launch the App normally; no Command Line Tools Python or manual service startup is required. The build may download the hash-pinned redistributable once; App startup never downloads a runtime. macOS 14 or newer is required. The fixed Beta data root remains `~/Library/Application Support/CampusKeep/Beta/data`. Previous builds are archived for rollback. Developer ID signing and notarization remain pending.

Beta 5.8 随 App 提供 Apple Silicon Python 与 PDF 依赖，正常打开 App 即可，无需另装 CLT Python 或手动启动服务。构建时校验固定下载摘要；启动时不下载运行时。数据目录不变，旧 App 保留。当前仅 ad-hoc 签名，未公证。
