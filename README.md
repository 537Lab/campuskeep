# CampusKeep

**简体中文** | [English](README.en.md)

一款专为 Canvas 高校学生打造的免费开源、本地优先跨平台学习工作台，原生支持 **macOS 与 Windows 双端**。帮你把分散在 Canvas 里的待交作业、课程公告和全套讲义课件自动整理到本地和云盘，直接接上 **ChatGPT / Gemini / WorkBuddy / NotebookLM** 通读整门课。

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
3. **关键动态提炼 + 可选 AI 中文总结**
   - 自动提炼课程公告与作业更新，并支持按需配置兼容 OpenAI 接口的模型（或本地 Ollama / 离线提取）做中文要点提炼与翻译。
4. **一键识别本机云盘 + 接入外部 AI 助手**
   - 自动探测电脑已安装的 **Google Drive / OneDrive / iCloud Drive / Dropbox**，点一下即可持续同步全套课程原件与 AI 友好索引（`assistant_shared/GPT_START_HERE.md`、`FILE_INDEX.md`），也支持进阶 `rclone` 直传。
   - 内置 **ChatGPT / Gemini / NotebookLM 连接器一键直达入口**、**WorkBuddy 本地课程目录一键打开** 以及 **一键复制「读整门课」开场提示词**。
5. **灵活自动同步 + 升级无感继承**
   - 默认启用最优策略：**打开自动同步 + 每 2 小时定时同步**（可在设置中自由切换为每 30 / 60 / 120 / 240 分钟、仅打开同步或仅手动同步）。
   - 支持一键导出零外链离线学期档案（含原件与 `.zip`）以及标准 `.ics` 日历（可导入 Apple 日历 / Outlook / Google 日历）。
   - 所有配置、凭据与同步策略独立保存，以后下载新版本覆盖安装 **100% 自动继承，无需重配**。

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

### 第 3 步：10 秒一键开启云盘自动同步
打开 **设置 → 本地文件同步与云盘**，CampusKeep 会自动扫描本机已安装的 Google Drive / OneDrive / iCloud Drive / Dropbox，点一下 `⚡ 一键启用` 即可自动镜像课件与 AI 索引；同步完成后即可在下方「接入外部 AI 助手」卡片里一键跳到 ChatGPT / Gemini / NotebookLM 授权云盘，或打开本地目录直接导入 WorkBuddy。

![一键自动识别本机云盘](docs/assets/guide/03-cloud-oneclick.png)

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
