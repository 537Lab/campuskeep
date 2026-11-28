# CampusKeep

**简体中文** | [English](README.en.md)

一款专为 Canvas 高校学生打造的免费开源、本地优先跨平台学习工作台，原生支持 **macOS 与 Windows 双端**。帮你把分散在 Canvas 里的待交作业、课程公告和全套讲义课件自动整理到本地和云盘，直接接上 **ChatGPT / Gemini / WorkBuddy / NotebookLM** 通读整门课。

> **📖 3 分钟保姆级图文配置教程（含 Canvas API 申请、一键云盘同步、ChatGPT / Gemini / WorkBuddy 连接器全流程真实图例）**
> 👉 **[点击查看完整图文教程 `docs/SETUP_GUIDE.md`](docs/SETUP_GUIDE.md)**

> **独立开源项目声明**：CampusKeep 为独立学生开源项目，与任何高校及 Instructure / Canvas 无官方隶属或认证关系。官方课程页面与 Canvas 通知始终作为最终权威依据；软件仅对 Canvas 执行只读同步，不会替你修改或提交任何作业。

---

## 核心功能

1. **待交作业、DDL 追踪、课程成绩与可视化周课表**
   - 自动汇总所选课程的近期截止作业、提交状态与**已评分记录**，直达对应配套课件，老师修改截止时间也能及时察觉。
   - 课程单页内置**成绩视图**，自动拉取 Canvas 官方评分分组与权重占比，展示当前综合得分与各项考核明细。
   - 新增**可视化周课表**，自动合并 Canvas 官方课程日历事件，支持导入学校教务 `.ics` 课表与手动维护，自动关联课程主题色。
   - 支持**到期原生桌面通知**与单条作业**一键加入 Apple / 系统日历**，严格区分官方提交状态与个人学习进度。
2. **双栏官方目录资料库 + 自动增量下载**
   - 完整保留 Canvas 官方多级文件夹结构，支持按课程、文件夹与分类极速检索，一键在本地文件管理器打开或预览原件。
   - 默认开启「同步后自动增量下载缺失课件」，本地已有的文件绝不重复下载。
3. **关键动态提炼 + 内置多厂商 AI 总结与翻译（支持免 Key OAuth）**
   - 自动提炼课程公告与作业更新；支持 **ChatGPT / OpenRouter / xAI Grok / MiniMax / Qwen 一键 OAuth 登录**，也可按需接入任意 OpenAI 兼容 API（DeepSeek / Gemini 等）或本地 Ollama。
   - 支持**思考强度调节**与 **Fast 极速模式**，支持全局默认策略以及每条作业/公告卡片内的**单次调用临时切换**（总结+翻译 / 仅总结 / 仅翻译 / 模型 / 思考强度 / Fast）。
4. **4 大云盘一键授权 + 覆盖主流外部 AI**
   - 软件内一键登录 **Google Drive**（通吃 ChatGPT / Claude / Gemini / NotebookLM / Perplexity / Grok / Notion AI）、**OneDrive**、**Dropbox**、**Box**，已授权云盘清晰标注状态，随时可一键关闭。
   - 内置 **7 大云端 AI 连接器直达入口**、**本地课程目录一键打开（供 WorkBuddy / Claude Desktop / Cursor / Obsidian 直接读取）** 以及 **一键复制「读整门课」提示词**。
5. **自动同步、应用内一键更新与极简视觉**
   - 默认启用 **打开自动同步 + 每 2 小时定时同步**（支持多档自定义），支持导出离线学期档案与系统日历（`.ics` 一键导出并定位）。
   - **应用内检测与一键更新**：支持自动检测提醒、自动下载待重启、纯手动检测三档自选，SHA-256 + 签名校验与失败自动回滚，所有配置自动继承。
   - **浅色 / 深色 / 跟随系统**三档外观，**12 色低饱和预设 + 任意自定义课程主题色**。

---

## 3 分钟快速上手（下载即用，零命令行）

### 第 1 步：下载安装包
前往 **[Releases 最新版页面](https://github.com/537Lab/campuskeep/releases/latest)** 下载对应系统的现成安装包（已自带运行环境，无需额外安装 Python）：

- **macOS（Apple Silicon M1/M2/M3/M4）**：下载 `CampusKeep-macOS-arm64.zip`，解压后拖入「应用程序」文件夹双击打开。（首次如遇未公证拦截，右键 `CampusKeep.app` → **打开**，或在「系统设置 → 隐私与安全性」底部点 **仍要打开**）
- **Windows（x64）**：下载 `CampusKeep-Windows-x64.zip`，解压后双击运行 `CampusKeep.exe`。

### 第 2 步：30 秒绑定学校 Canvas
打开 CampusKeep → 左下角 **设置 → 配置凭据**：
1. 粘贴学校 Canvas 网址（直接粘贴任意一页课程链接也可自动识别主域名）；
2. 点击 **「一键打开学校 Canvas Token 申请页 ↗」**，在学校页面登录后滑到底部 **Approved Integrations → `+ New Access Token`**，用途填 `CampusKeep`、过期时间留空，复制生成的密钥粘回软件保存即可自动拉取课程。

![CampusKeep 一键跳转申请 Canvas Token](docs/assets/guide/01-canvas-setup.png)

### 第 3 步：10 秒一键连接 Google Drive / OneDrive（不用装云盘客户端）
打开 **设置 → 本地文件同步与云盘**，直接点击 **「⚡ 一键登录 Google 账号（通吃 ChatGPT / Gemini / NotebookLM）」**（或微软 OneDrive），在弹出的浏览器里点一下「允许」即自动把课件同步到你的云盘 `CampusKeep` 文件夹，全程零命令行、无需下载 Google Drive 桌面版（也可随时点「关闭云盘同步」停用；如仅用 WorkBuddy 等本地 AI，直接点「打开本地课程文件夹」即可，无需云盘）。

![一键登录 Google 账号直传 Google Drive](docs/assets/guide/03-cloud-oneclick.png)

👉 **查看带红框标注的完整逐步图例（含 Canvas 网页步骤、ChatGPT / Gemini / WorkBuddy / NotebookLM 接入与期末复习提示词）**：**[docs/SETUP_GUIDE.md](docs/SETUP_GUIDE.md)**

---

## 安全与隐私边界

- **系统级密钥存储**：Canvas Access Token 与 AI API Key 仅加密保存在 **macOS 钥匙串（Keychain）** 或 **Windows DPAPI** 中，绝不写入明文文件或上传至第三方。
- **只读同步 Canvas**：绝不向 Canvas 发送修改或提交请求。
- **非破坏性云盘同步**：云盘同步只增不删，绝不会删除你云盘中原有的任何私人文件。
- **严格零内联 CSP**：前端界面严格执行 `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'`。

更多工程与隐私约定见 [`DATA_INVARIANTS.md`](DATA_INVARIANTS.md) 与 [`docs/privacy.md`](docs/privacy.md)。

---

<details>
<summary>开发者：从源码运行测试与本地打包</summary>

```sh
# 克隆仓库
git clone https://github.com/537Lab/campuskeep.git
cd campuskeep

# 运行跨平台单元测试与安全审计
cd tests && PYTHONPATH=../src python3 -m unittest \
  test_windows_compat test_calendar_export test_semester_archive test_demo_semester \
  test_astra_state test_astra_store test_astra_requirements test_backup \
  test_batch_download_and_import test_macos_release_packaging test_new_user_e2e_flow
cd .. && python3 tools/release_audit.py --tree-only --public-files-only

# 构建 macOS 自包含稳定版 .app
python3 tools/develop.py build-stable

# 构建 Windows 独立便携包
python build_windows.py
```

</details>
