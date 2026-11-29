# CampusKeep

**简体中文** | [English](README.en.md) | [版本更新日志](CHANGELOG.md)

一款专为使用 **Canvas LMS** 的高校学生打造的免费开源、本地优先学习工作台，提供 **macOS 与 Windows 独立安装包**。  
自动把分散在 Canvas 里的待交作业、成绩权重、课程公告和全套讲义课件同步整理到本机与个人云盘，既可在软件内直接用大模型翻译与总结作业/通知，也可一键接入 **ChatGPT / Claude / Gemini / WorkBuddy / NotebookLM** 通读整门课。

> **📖 3 分钟图文配置教程（Canvas Token 申请 · 云盘一键同步 · 外部 AI 连接器）**  
> 👉 **[查看完整教程 `docs/SETUP_GUIDE.md`](docs/SETUP_GUIDE.md)**

> **独立开源项目声明**：CampusKeep 为独立学生开源项目，与任何高校及 Instructure / Canvas 无官方隶属关系。所有同步对 Canvas 严格只读，不会替你修改或提交任何作业；官方课程页面始终是最终权威依据。

---

## 核心能力

### 1. 待交作业、成绩分布与周课表
- **DDL 与提交状态一目了然**：集中追踪所选课程的待交、已提交与已评分作业，直达配套附件，老师调整截止日期也能及时察觉；严格区分「Canvas 官方提交状态」与「个人学习进度」。
- **课程成绩与权重视图**：每门课独立提供成绩页，同步 Canvas 官方评分分组与权重占比，直观展示当前综合得分与各项考核明细。
- **可视化周课表**：支持导入高校教务 `.ics` 课表、手动维护上课时间，并自动合并 Canvas 课程日历事件，卡片自动同步课程主题色。
- **原生桌面提醒与系统日历**：个人备注支持设置提醒时间，到期触发系统原生应用通知（macOS 通知中心 / Windows Toast），单条任务支持一键加入 Apple / 系统日历。

### 2. 官方多级目录资料库与增量离线缓存
- **原样保留 Canvas 文件夹结构**：按课程、官方多级目录与类型（讲义 / 作业 / 考试）毫秒级检索数千份课件，一键在本地打开或定位原件。
- **自动增量同步**：支持打开自动同步与每 30 分钟～4 小时定时同步，仅增量下载缺失课件，已缓存文件不重复下载。

### 3. 一键连云盘，喂给主流外部 AI 通读整门课
- **4 大云盘软件内一键授权**：支持 **Google Drive**、**OneDrive**、**Dropbox**、**Box**，无需安装桌面云盘客户端、零命令行，一次授权自动增量上传整理好的整门课资料。
- **覆盖主流 AI 工具**：内置 **ChatGPT / Claude / Gemini / NotebookLM / Perplexity / Grok / Notion AI** 外部连接器快捷入口与一键复制「读整门课」开场提示词；使用 **WorkBuddy / Claude Desktop / Cursor / Obsidian** 等本地 AI 时，直接读取本机课程目录即可，连云盘都省了。

### 4. 软件内免 Key AI 总结与翻译
- **多厂商 OAuth 一键登录 + API / 本地模型**：支持 **ChatGPT / OpenRouter / xAI Grok / MiniMax / Qwen** 账号直接登录，也支持任意 OpenAI 兼容接口（DeepSeek / Gemini 等）与本地 Ollama。
- **按需精细控制**：支持调节思考强度与 Fast 极速模式；每条作业与公告卡片均可在单次调用时临时切换「总结 + 翻译 / 仅总结 / 仅翻译」、模型与速度，短正文作业自动预选配套本地 PDF 附读，逐条附带原文依据。

### 5. 克制极简设计、个性化主题与无感升级
- **浅色 / 深色 / 跟随系统**三档外观，提供 **12 色低饱和预设 + 任意自定义课程主题色**。
- **应用内可选一键更新**：SHA-256 与代码签名双重校验，支持自动检测提醒、自动下载待重启或纯手动三种策略，升级自动保留全部本地数据与配置。

---

## 3 分钟快速上手（下载即用，零命令行）

### 第 1 步：下载对应系统的独立安装包
前往 **[GitHub Releases 最新版](https://github.com/537Lab/campuskeep/releases/latest)** 下载现成压缩包（内置完整运行环境，无需安装 Python）：

- **macOS（macOS 13.0+ · Apple Silicon M1/M2/M3/M4）**：下载 `CampusKeep-macOS-arm64.zip`，解压后拖入「应用程序」双击打开。（首次如遇未公证提示，右键 `CampusKeep.app` → **打开**，或在「系统设置 → 隐私与安全性」底部点 **仍要打开**；暂不支持 Intel x86_64 Mac）
- **Windows（64 位 x64）**：下载 `CampusKeep-Windows-x64.zip`，解压后双击运行 `CampusKeep.exe`。

### 第 2 步：30 秒绑定学校 Canvas
打开 CampusKeep → 左下角 **设置 → Canvas 凭据**：
1. 粘贴学校 Canvas 网址（粘贴任意一页课程链接即可自动提取主域名）；
2. 点击 **「一键打开学校 Canvas Token 申请页 ↗」**，登录后滑到底部 **Approved Integrations → `+ New Access Token`**，用途填 `CampusKeep`，将生成的 Token 粘回软件保存即可自动拉取课程。

![CampusKeep 绑定 Canvas](docs/assets/guide/01-canvas-setup.png)

### 第 3 步：按需开启云盘或软件内 AI
- **接外部 AI 读整门课**：进入 **设置 → 云盘与外部 AI**，点一下 **Google Drive / OneDrive / Dropbox / Box** 在浏览器确认授权即可自动同步课件；或直接点「本地课程目录」喂给 WorkBuddy 等本地桌面 AI。
- **软件内总结翻译作业/公告**：进入 **设置 → 内置 AI 总结**，一键登录 ChatGPT 等账号或填入 API Key / 本地 Ollama 即可使用。

👉 详细逐步图例与期末复习提示词见 **[docs/SETUP_GUIDE.md](docs/SETUP_GUIDE.md)**，历史版本记录见 **[CHANGELOG.md](CHANGELOG.md)**。

---

## 安全与隐私边界

- **系统级密钥存储**：Canvas Access Token 与 AI 密钥仅保存在 **macOS 钥匙串（Keychain）**、**Windows DPAPI** 或 `0600` 权限私有目录中，绝不上传至第三方服务。
- **只读同步 Canvas**：绝不向 Canvas 发送修改或提交请求。
- **非破坏性云盘同步**：云盘上传只增不删，绝不删除云盘中原有的个人文件。
- **严格零内联 CSP**：界面严格执行 `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'`。

更多工程与隐私约定见 [`DATA_INVARIANTS.md`](DATA_INVARIANTS.md) 与 [`docs/privacy.md`](docs/privacy.md)。

---

## 致谢

感谢 [@ldk13856478627-cell](https://github.com/ldk13856478627-cell) 对本项目的实机测试、问题反馈与贡献。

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
  test_batch_download_and_import test_macos_release_packaging test_new_user_e2e_flow \
  test_desktop_sync test_beta57_ai test_v68_upgrades
cd .. && python3 tools/release_audit.py --tree-only --public-files-only

# 构建 macOS 自包含稳定版 .app
python3 tools/develop.py build-stable

# 构建 Windows 独立便携包
python build_windows.py
```

</details>
