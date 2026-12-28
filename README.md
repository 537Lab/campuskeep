# 537Lab CampusKeep

**简体中文** | [English](README.en.md) | **[官网预览 ↗](https://537lab.github.io/campuskeep/)** | **[下载最新版 (macOS / Windows) ↗](https://github.com/537Lab/campuskeep/releases/latest)**

把 Canvas 散落的作业、课件变动和考试规则，收进本机这一页。一款专为高校 Canvas 学生打造的免费开源、本地优先跨平台学习工作台，原生支持 **macOS 与 Windows 双端**。打开即可**免登录一键体验合成示例学期**，连上自己课表后严格只读同步，也支持按需将全套讲义整理到本地与云盘。

![537Lab CampusKeep 今晚先做什么主工作台（合成演示学期真实运行界面，非真实学生账号数据）](site/assets/ck-home-tonight.png)

*上图为合成演示学期真实运行界面（2x 实拍，非真实学生账号数据）。访问项目官网：**[https://537lab.github.io/campuskeep/](https://537lab.github.io/campuskeep/)***。

> **✨ 最新功能亮点（`v6.12.0`）**
> - **首页期末倒计时横带 + 目标总评反推滑杆**：顶部一览全部未来考试剩余天数与占比；成绩页拖动目标总评滑杆，实时反推期末至少需考几分（权重缺失或规则不全时诚实提示，绝不瞎算）。
> - **考规可信化与新旧对照**：把课程大纲（`syllabus_body`）、公告与日历统一接入解析，区分「新公告更新旧规则」与「真实冲突」并附原文出处，彻底修清本地时区与跨年日期偏差。
> - **极简「今晚先做什么」+ 课件暗改单行提醒**：首页只留最重要的最多 3 件事，要求重交的作业自动置顶，课件替换单行提醒不抢位，技术依据按需展开。
> - **免登录一键体验示例学期 + 考前须知单**：无需 Canvas Token 即可零污染体验完整合成学期，支持导出清爽「考前须知单」与 `.md` 底稿。

> **📖 3 分钟保姆级图文配置教程（含 Canvas API 申请、一键云盘同步、ChatGPT / Gemini / WorkBuddy 连接器全流程真实图例）**
> 👉 **[点击查看完整图文教程 `docs/SETUP_GUIDE.md`](docs/SETUP_GUIDE.md)**

> **独立开源项目声明**：CampusKeep 为独立学生开源项目，与任何高校及 Instructure / Canvas 无官方隶属或认证关系。官方课程页面与 Canvas 通知始终作为最终权威依据；软件仅对 Canvas 执行只读同步，不会替你修改或提交任何作业。

---

## 核心功能

1. **待交作业与 DDL 追踪**
   - 自动汇总所选课程的近期截止作业与提交状态，直达对应配套课件，老师悄悄修改截止时间也能及时察觉。
   - 严格区分「Canvas 官方提交状态」与「个人学习进度」，勾选个人待办绝不会伪造官方已提交。
2. **双栏官方目录资料库 + 自动增量下载**
   - 完整保留 Canvas 官方多级文件夹结构，支持按课程、文件夹与分类检索，一键在本地文件管理器打开或预览原件。
   - 默认开启「同步后自动增量下载缺失课件」，本地已有的文件绝不重复下载。
3. **关键动态提炼 + 可选软件内 AI 总结 / 翻译**
   - 自动提炼课程公告与作业更新；按需填入任意 OpenAI 兼容模型（OpenAI / DeepSeek / Gemini / OpenRouter）或本地 Ollama（免 Key），支持 **「一键总结 + 翻译」「仅要点总结」「仅全文中文翻译」** 三选一，以及 **单条手动 / 批量手动 / 同步后自动处理公告 / 自动处理全部** 四档触发策略。
4. **4 大支持 AI 连接器的云盘一键授权 + 覆盖主流外部 AI**
   - **无需安装桌面云盘客户端、零命令行、一次授权永久按策略静默同步**：软件内一键登录 **Google Drive**（通吃 ChatGPT / Claude / Gemini / NotebookLM / Perplexity / Grok / Notion AI）、**OneDrive**、**Dropbox**、**Box**，随时可一键关闭云盘同步。
   - 内置 **7 大云端 AI 连接器直达入口**、**本地课程目录一键打开（供 WorkBuddy / Claude Desktop / Cursor / Obsidian 直接读取，无需云盘）** 以及 **一键复制「读整门课」提示词**。
5. **自动同步、应用内一键更新与个性化外观**
   - 默认启用最优同步策略：**打开自动同步 + 每 2 小时定时同步**（支持 30 / 60 / 120 / 240 分钟 / 仅打开 / 仅手动）；支持导出离线学期档案与 `.ics` 日历。
   - **应用内检测与一键更新（绝不强迫）**：支持「打开时自动检测提醒（推荐）」「自动下载就绪后提示重启」「纯手动检测」三档自选，SHA-256 + 签名校验与失败自动回滚，所有配置 100% 自动继承。
   - **纯炭黑无蓝调深色模式 + 课程主题色自由自选**，默认采用低饱和平静色板，拒绝刺眼告警红。
6. **考前规则核对、防交错自检与一键导出 A4 考场底稿**
   - **官方考试与评分规则**：自动汇总课程的考试安排、开闭卷/计算器/A4 纸规定与权重，遇到多份通知不一致时显式标出冲突。
   - **提交前防交错自检**：识别主/备提交入口，汇总允许的扩展名与命名规范，降低误交风险。
   - **课件变动与本地差异账本**：在课程资料页按需核对疑似静默替换、本地哈希差异与缺失副本，不增加启动耗时。
   - **一键导出 A4 考场底稿 (`.md`) 与双栏 A4 打印复习纸 (`.html`)**：一键生成包含规则、防交错清单、近期公告与课件差异的 Markdown 底稿，以及可直接 `Cmd+P` / `Ctrl+P` 存 PDF 的双栏打印视图。

---

## 3 分钟快速上手（下载即用，零命令行）

### 第 1 步：下载安装包
前往 **[Releases 最新版页面](https://github.com/537Lab/campuskeep/releases/latest)** 下载对应系统的现成安装包（已自带运行环境，无需额外安装 Python）：

- **macOS（Apple Silicon M1/M2/M3/M4，支持 macOS 13.0+）**：下载 `CampusKeep-macOS-arm64.zip`，解压后拖入「应用程序」文件夹双击尝试打开一次；首次如遇未公证拦截，打开 **系统设置 → 隐私与安全性** 底部点 **仍要打开**（或在终端运行 `xattr -dr com.apple.quarantine /Applications/CampusKeep.app`）。
- **Windows（64 位 x64）**：下载 `CampusKeep-Windows-x64.zip`，解压后双击运行 `CampusKeep.exe`。首次如遇 Windows SmartScreen 提示，核实下载自官方 Releases 页面后点击 **「更多信息 → 仍要运行」** 即可。

### 第 2 步：30 秒绑定学校 Canvas（也可先免登录逛示例学期）
打开 CampusKeep → 欢迎页可直接点 **「先看示例学期（免登录）」** 完整体验；决定连上自己课表时，进入左下角 **设置 → 配置凭据**：
1. 粘贴学校 Canvas 网址（直接粘贴任意一页课程链接也可自动识别主域名）；
2. 点击 **「一键打开学校 Canvas Token 申请页 ↗」**，在学校页面登录后滑到底部 **Approved Integrations → `+ New Access Token`**，用途填 `CampusKeep`、过期时间留空，复制生成的密钥粘回软件保存即可自动拉取课程。

> **诚实说明**：少数高校管理员会限制学生自行创建 **`+ New Access Token`**。如果学校页面底部没有新建按钮，则当前无法使用 Token 直连模式；你依然可以随时通过零登录示例学期 **「先看示例学期（免登录）」** 完整浏览并体验全部功能，或向学校 IT 咨询是否支持开通个人只读 API 令牌。CampusKeep 绝不会索取你的学校账号密码。

![CampusKeep 一键跳转申请 Canvas Token](docs/assets/guide/01-canvas-setup.png)

### 第 3 步：10 秒一键连接 Google Drive / OneDrive（不用装云盘客户端）
打开 **设置 → 本地文件同步与云盘**，直接点击 **「⚡ 一键登录 Google 账号（通吃 ChatGPT / Gemini / NotebookLM）」**（或微软 OneDrive），在弹出的浏览器里点一下「允许」即自动把课件同步到你的云盘 `CampusKeep` 文件夹，全程零命令行、无需下载 Google Drive 桌面版（也可随时点「关闭云盘同步」停用；如仅用 WorkBuddy 等本地 AI，直接点「打开本地课程文件夹」即可，无需云盘）。

![一键登录 Google 账号直传 Google Drive](docs/assets/guide/03-cloud-oneclick.png)

👉 **查看带红框标注的完整逐步图例（含 Canvas 网页步骤、ChatGPT / Gemini / WorkBuddy / NotebookLM 接入与期末复习提示词）**：**[docs/SETUP_GUIDE.md](docs/SETUP_GUIDE.md)**

> 💡 **进阶小贴士：想让 AI 同时读教授邮件与教务通知？** 无需给第三方软件交出学校邮箱密码，3 步设置学校邮箱自动转发到个人 Gmail 并接入 Gemini / ChatGPT / Claude → **[查看图文小贴士 `docs/school-email-to-ai.md`](docs/school-email-to-ai.md)**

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

---

## 许可证

本项目采用 [`MITNC-1.0`（MIT + NO CLAUDE License，个人学习与非排除方免费开源）](LICENSE) 许可证。
