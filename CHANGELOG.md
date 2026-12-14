# 版本更新日志 (Changelog)

所有正式版本的安装包与校验文件均可在 [GitHub Releases](https://github.com/537Lab/campuskeep/releases) 获取。

## v6.10.32
- **大规模资料与文件索引性能升级**：优化 3,000+ 份资料场景下的目录构建速度（提速约 20%，单文件目录响应降至 3–6 ms），引入 `BIND_DOWNLOAD` 哈希条件 UPSERT 保护防同版本重下覆盖既有记录，并精简 `desktop_files.py` 冗余代码。
- **课表与 ICS 往返健壮性增强**：支持课程本地 ISO 起止日期、周间隔与调停课排除日期，确保跨周与多天考试日程往返导入导出准确无漂移。
- **学生待办防漏交、两层时间缓存与克制通知**：
  - 修复学生手动标记「已处理」或「已归档」后，若教师在 Canvas 明确要求重交时前端遮蔽重交提示的 P1 漏交风险（保留 R4 归档行为并在卡片与详情来源区独立显式展示重交义务）；
  - 新增 `student_state.next_task_change()` 与 `current_until` 接入 `overview` 与 HTTP 两层缓存，跨时间边界自动刷新且离线过期证据不误判新逾期；
  - 通知投递改为按需按键复核并增强每日去重与克制策略。
- **工作台体验与 macOS 原生壳瘦身**：打磨宽/窄屏学生工作台层级与呼吸感，对齐 `tasks?key=` 路由并移除冗余 `send_now`；精简 `DesktopHost.swift` 并通过 macOS 13+ Swift 类型与打包验证。
- **仓库历史清理**：归档并移除 67 个零引用的早期阶段一次性验收与回放脚本，同步新增 14 份离线回归测试套件。

## v6.10.13
- **全面红队加固（覆盖 macOS 13–26 与 Windows 全新用户阻断问题）**：
  - **Windows 关键修复**：修复 Windows 新工作区首次初始化错误写入 `rc2_desktop=True` 导致首次绑定 Canvas 域名必然报错的 P0 阻断，并补全 `keychain_setup.py` 缺失的 `base_dir` 导入（根治 Windows DPAPI 保存 Token 必抛 `NameError`）；同时直接绑定 `('127.0.0.1', 0)` 消除端口竞态并启动后台自动同步调度线程；
  - **macOS 跨版本与环境加固**：最低系统支持扩展至 **macOS 13.0 Ventura+**（新增 EventKit macOS 13/14+ 兼容分支）；过滤 Finder/LaunchServices 传入的 `-psn_` 等系统参数防双击闪退；为 macOS 14+ `WKWebView` 清空代理配置防全局代理劫持本机回环页白屏；`lsof` 精确限定 IPv4 `127.0.0.1` 并去重；兼容 `/Applications` 下管理员安装、普通账户只读运行；`service.log` 增加 `O_NONBLOCK|O_CLOEXEC` 防阻塞；签名前显式规范应用包目录权限；
  - **跨平台运行时修复**：为静态 JS/CSS/HTML 启用固定 MIME 白名单防 Windows 注册表污染导致 `nosniff` 白屏；补齐 `rc_runtime.py` `import re`（修复自定义课程色 `#rrggbb` 报错）与 SQLite URI 特殊字符编码；修复 `discover` 线程初始化异常卡死与 `config.json` 形状容错；
  - **CI 真实门禁升级**：macOS 发布冒烟强制校验 `-psn_` 传参启动 + `startup.jsonl` 出现原生 `service_verified` + 零 `listener_arguments_mismatch`；Windows 发布冒烟强制验证全新工作区 `setup_canvas` + DPAPI 凭据保存。

## v6.10.12
- **决定性修复 macOS App Translocation / `/tmp` / `/var` 下原生窗口报「无法连接本地页面」的最后隐藏根因**：
  - 修复 `LocalService.acceptsProcess()` 未对子进程 `argv[0]` 做 POSIX `realpath` 规范化的问题：macOS `Foundation.Process` 在 `/private/tmp` 或 `/private/var`（含 Gatekeeper App Translocation）启动嵌入式 Python 时会将 `argv[0]` 映射回 `/tmp` 或 `/var`，导致受管监听器校验反复报 `listener_arguments_mismatch` 直至超时终止；
  - 现对 `image` 与 `argv[0]` 均按 POSIX `realpath` 规范化后再与清单严格比对，确保原生 `WKWebView` 窗口在所有安装与下载路径下均秒级呈现界面。

## v6.10.11
- **启动与响应性能优化（零风险微调）**：
  - 去除 macOS 原生冷启动直连通道中同一次启动内重复计算嵌入式 Python 与全部服务文件 SHA-256 的冗余开销；
  - 将冷启动前 3 秒的本机服务就绪探测间隔优化至 80ms，缩短首屏进入等待时间；
  - 将本地回环 JSON 响应压缩等级由 level 4 调整为 level 1 并按文件签名缓存首页静态资源版本哈希，降低多课多课件用户的接口延迟。

## v6.10.10
- **新增新用户首次打开欢迎页与分步配置引导**：
  - 全新用户首次启动自动弹出 4 步向导：**欢迎介绍 → 连接学校 Canvas（内置 30 秒 Token 获取指引与学校网址直达）→ 选择本学期课程与同步习惯 → 外观切换与进阶能力入口**；老用户（已连接 Canvas 或已有课程/待办）升级后不受打扰；
  - 完成后状态持久化至本机配置，不再重复弹出；同时支持在 **「设置 → Canvas 与同步」** 及 **「设置 → 更新与离线档案」** 随时点击「重新打开配置引导」再次查看；
  - 优化未连接 Canvas 时的首屏提示横幅，移除零课程时出现「0/0 已就绪」的冗余提示。

## v6.10.9
- **彻底修复 macOS 新用户首次双击打开报 `unsafe_ancestor` / `http://127.0.0.1:0/` 问题**：
  - 将 Swift 原生路径规范化从 `URL.resolvingSymlinksInPath()` 替换为 POSIX `Darwin.realpath()`，解决 macOS 不展开 `/var -> /private/var`（Gatekeeper App Translocation 路径）与 `/tmp -> /private/tmp` 导致新用户从下载目录直接双击运行时被误判 `unsafe_ancestor` 的根因；
  - 统一 `codesign` 路径、嵌入式 `SSL_CERT_FILE` 证书路径、`KERN_PROCARGS2` 进程路径以及 Python 侧 `channel_root().resolve()` 路径规范化；
  - 补全网页加载失败、HTTP 异常与渲染进程异常时的精确诊断码透出；
  - macOS 发布流水线同步增加 `/tmp` 软链路径与 `/Applications` 双路径零数据首次启动冒烟测试。

## v6.10.8
- **关键修复**：修复 macOS 新用户首次冷启动打开应用时出现「无法连接 CampusKeep 本地页面 / `http://127.0.0.1:0/`」的严重问题：
  - 修复正式版在嵌入式 Python 首次冷启动超过 1.5 秒时被误判就绪失败并提前终止后端进程的核心缺陷；
  - 放宽冷启动签名校验与后端就绪等待超时，移除同一次启动中重复执行全包签名扫描的开销；
  - 兼容 macOS 下载目录直接运行（App Translocation）与常见组写权限目录，防止新用户未拖入 `/Applications` 或使用第三方解压工具时被路径安全检查误拦截；
  - 修复窗口激活重检吞掉诊断码的问题，并将后端异常日志持久化到本机 `logs/service.log`。

## v6.10.7
- 修复「设置 → 外观与课程色」中课程名较长时色板换行导致多门课参差不齐的排版问题，统一左文单行省略与右侧色板严格对齐。
- 优化批量数据组文件夹卡片副文案，保持单行清爽展示。

## v6.10.6
- 资料库与首页「本地课件」智能识别课程作业中的批量数据集 / 图片库 / 特征文件目录（单目录 ≥50 份文件或 ≥25 份同类数据），默认每组在统计中合并计为 1 项，避免上千个碎片文件淹没真实课件数。
- 新增默认收起的「统计口径说明与切换」折叠条：点击可展开查看归并规则、直达对应批量目录，或随时一键在「按组归并」与「原始文件数」间对照切换；所有原文件均原样完整保留。
- 修复左侧「官方文件夹树」深层目录右侧数字可能贴边裁切的排版细节。

## v6.10.5
- 统一「AI 总结与翻译」面板与按钮视觉色系：移除低对比浅紫撞色，统一采用曜石中性灰卡片 + 唯一沉稳冷蓝主按钮 + 柔灰次级「本次选项」按钮，主次层次更清晰。

## v6.10.4
- 优化周课表空态引导文案，去除易造成误解的「未检测到 Canvas 日程」提示。
- 重构中英文 README 为面向新用户的核心功能介绍，版本变更记录独立归档至 `CHANGELOG.md`。

## v6.10.3
- Windows 独立版同步内置多尺寸高清 `CampusKeep.ico` 新图标（16px–256px），优化 Windows 新用户首次启动初始化与默认路由。

## v6.10.2
- macOS 提醒切换为真正的 Swift 原生 `UNUserNotificationCenter` 应用级通知（显示 CampusKeep 图标、支持点击直达与系统通知中心独立管理）。

## v6.10.1
- 修复周课表弹窗表单提交遮蔽问题与 AI 设置草稿防后台刷新覆写保护。
- 短正文作业自动预选配套本地 PDF 附读；自动下载补齐跳过近期受限文件避免重复重试。

## v6.10.0
- 全链路性能优化：消除 `/api/state` 重复全盘文件扫描与重复 PDF 拆解，新增响应底盘指纹缓存与 HTTP `gzip` 压缩，热态响应提速约 50–120×。
- 内置 AI 开放思考强度（自动/关闭/低/中/高/极高）与 Fast 极速模式，作业与公告卡片新增「本次选项」二级菜单。
- 新增可视化周课表（支持 `.ics` 导入、手动维护与 Canvas 日历事件合并）、到期桌面提醒与单条任务一键加入 Apple / 系统日历。
- 修复加密 `rclone` 配置云盘「已授权」识别并防止误触跳转重授权；修复个人备注保存 `task_revision_conflict`。

## v6.9.0
- 全新瑞士极简学士底座图标（macOS `.icns` / Web SVG & PNG）。
- 首页新增「已评分」筛选，课程单页新增「成绩」视图与官方评分分组权重展示。
- 日历导出升级为后端原生保存并自动在 Finder / 资源管理器定位。
- 消除深色模式刺眼纯白反色块与冗余「详情」按钮，修复弹窗开启时 Toast 通知被遮罩模糊。

## v6.8.0 – v6.8.2
- 多厂商 AI 免 Key OAuth 登录（ChatGPT / OpenRouter / xAI Grok / MiniMax / Qwen）与动态模型目录拉取。
- 修复历史 replay head 漂移导致的同步停滞，同步耗时与首屏性能大幅优化。
- 扩展 12 色预设与自定义课程主题色选择器，新增批量已读与翻译/总结独立开关。
