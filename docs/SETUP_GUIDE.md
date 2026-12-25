# CampusKeep 3 分钟保姆级配置教程（含全流程逐步图例）

**简体中文** | [English](SETUP_GUIDE.en.md) | [返回主页](../README.md)

> 从下载安装、申请 Canvas API Token、一键自动配置云盘同步，到让 **ChatGPT / Gemini / WorkBuddy / NotebookLM** 直接通读你整门课的所有课件、作业和公告——全程无需敲命令行，跟着图例 3 分钟一次配好，后续版本更新所有配置自动继承。

---

## 目录

1. [第 0 步：下载与安装（macOS / Windows）](#第-0-步下载与安装macos--windows)
2. [第 1 步：30 秒申请并绑定 Canvas Access Token](#第-1-步30-秒申请并绑定-canvas-access-token)
3. [第 2 步：10 秒一键配置云盘自动同步](#第-2-步10-秒一键配置云盘自动同步)
4. [第 3 步：调整自动同步频率与上传策略](#第-3-步调整自动同步频率与上传策略)
5. [第 4 步：接入 ChatGPT / Gemini / WorkBuddy / NotebookLM](#第-4-步接入-chatgpt--gemini--workbuddy--notebooklm)
6. [期末复习 / 写作业直接照抄的开场提示词](#期末复习--写作业直接照抄的开场提示词)
7. [常见问题 FAQ](#常见问题-faq)

---

## 第 0 步：下载与安装（macOS / Windows）

前往本仓库右侧 **[Releases 页面](https://github.com/537Lab/campuskeep/releases/latest)** 下载对应系统的现成安装包（无需安装 Python）：

| 系统 | 下载文件 | 安装方法 |
|---|---|---|
| **macOS（Apple Silicon M1/M2/M3/M4）** | `CampusKeep-macOS-arm64.zip` | 解压后把 `CampusKeep.app` 拖进 `应用程序 (Applications)` 文件夹，双击打开 |
| **Windows（x64）** | `CampusKeep-Windows-x64.zip` | 解压到任意文件夹，双击运行里面的 `CampusKeep.exe` |

### macOS 首次打开如提示「无法验证开发者 / 已损坏」怎么办？
开源独立软件未使用付费 Apple 商业公证证书，macOS 首次拦截属于正常现象，任选以下一种方式放行（只需操作一次）：
1. **图形化放行（推荐）**：双击尝试打开一次后，打开 **系统设置 → 隐私与安全性**，滑到底部点击 **「仍要打开」** 即可（macOS 14 及更早版本也可右键 `CampusKeep.app` → 打开）。
2. **终端一行放行**：
   ```sh
   xattr -dr com.apple.quarantine /Applications/CampusKeep.app
   ```

### Windows 首次打开如遇 SmartScreen 蓝色提示怎么办？
独立开源软件暂未购买商业代码签名证书，Windows Defender SmartScreen 首次拦截属于常见提示；确认安装包下载自 **537Lab/campuskeep 官方 Releases 页面**后，按以下步骤放行（只需一次）：
1. 在 SmartScreen 弹窗中点击 **「更多信息」**；
2. 点击底部出现的 **「仍要运行」** 即可正常启动（无需关闭 Windows 安全中心）。

> **版本升级说明**：以后下载新版本直接覆盖替换 `CampusKeep.app`（或 Windows 程序目录）即可，你的 Canvas 凭据、已选课程、同步频率与云盘设置全部保存在独立用户数据目录和系统钥匙串中，**升级后 100% 自动继承，无需重新配置**。

---

## 第 1 步：30 秒申请并绑定 Canvas Access Token

> **为什么需要自己点一下生成 Token？** 各高校 Canvas 均接入校园单点登录（SSO）和二次验证（2FA），且 Canvas 官方禁止脚本静默自动颁发密钥。CampusKeep 提供了**「一键直达学校申请页」**按钮，点一下跳到正确页面，30 秒复制粘贴回来即可。

### 1.1 在 CampusKeep 中输入学校 Canvas 网址并一键跳转
打开 CampusKeep → 点击左下角 **「设置」→「配置凭据」**（首次打开也会直接引导）：
1. 在第 1 栏输入学校 Canvas 网址（**直接粘贴浏览器里任意一页 Canvas 课程链接也可以，软件会自动提取学校主域名**，例如 `https://canvas.university.edu`）；
2. 点击 **「打开学校 Token 申请页 ↗」**，系统浏览器会自动直达你学校的 `https://<你的学校Canvas域名>/profile/settings` 页面。

![CampusKeep 配置 Canvas 连接弹窗图例](assets/guide/01-canvas-setup.png)

### 1.2 在学校 Canvas 网页生成 Access Token
在浏览器登录你的学校账号后，按图例操作：
1. 确认位于左侧导航 **Account（账号） → Settings（设置）**；
2. 将页面一直向下滑动到底部，找到 **Approved Integrations（已批准的集成）** 区域，点击蓝色按钮 **`+ New Access Token`**；
3. 在弹出的表单中：
   - **Purpose（用途）**：填写 `CampusKeep`
   - **Expiration Date（过期日期）**：**建议留空**（表示长期有效，避免期中/期末突然失效）
   - 点击 **`Generate Token`**；
4. **立刻复制**生成的这一长串 Token（Canvas 只会完整显示这一次），切回 CampusKeep 粘贴到第 3 栏，点击 **「保存并获取课程 →」**（或在设置弹窗里点 **「保存并同步」**）。

![Canvas 官方申请 Access Token 逐步图例](assets/guide/02-canvas-token-steps.png)

> **安全说明**：你的 Canvas Access Token 只会加密保存在 **macOS 系统钥匙串（Keychain）** 或 **Windows DPAPI 凭据库** 中，绝不会明文写入任何课件导出文件或上传至第三方服务器。
>
> 勾选本学期课程并保存后，CampusKeep 会自动为你开启推荐的同步策略，立即拉取全部作业 DDL、公告与官方课件目录。

---

## 第 2 步：10 秒一键连接 Google Drive / OneDrive（无需装云盘客户端）

> **哪些云盘真正能接 AI？**
> - **Google Drive（首选推荐）**：**ChatGPT ✅ · Gemini ✅ · NotebookLM ✅ · WorkBuddy ✅**（唯一通吃所有主流 AI！）
> - **OneDrive（微软/学校盘）**：**ChatGPT ✅ · WorkBuddy ✅**
> - **iCloud Drive**：目前 ChatGPT / Gemini / NotebookLM **均不支持直接挂载 iCloud Drive**，因此本软件默认不推荐同步到 iCloud，避免白占空间。
> - **不想用任何云盘**：直接把本地课程目录导入 **WorkBuddy**（或直接把单个 PDF 拖进 AI 对话框）即可，完全零门槛。

### 方式一：有谷歌 / 微软账号即可一键浏览器授权直传（95% 同学首选 · 无需装云盘软件、零命令行）
只要你平时有 **Google 账号（Gmail）** 或 **微软 / 学校 OneDrive 账号**，**不需要下载安装 Google Drive 桌面版、不需要开终端、也不占电脑双倍硬盘空间**：

1. 打开 CampusKeep **「设置」→「本地文件同步与云盘」**：
   - **①** 保持 **「同步后自动下载缺失课件到本地」** 开启（增量下载，已有文件绝不重复下载）；
   - **②** 点击 **「⚡ 一键登录 Google 账号（通吃 ChatGPT / Gemini / NotebookLM）」**（或点右侧 **「⚡ 一键登录微软账号（OneDrive）」**）；
2. 首次点击时，软件会自动下载并校验官方安全传输组件（约 18 MB，仅首次需要），随后自动在你的默认浏览器打开 Google / 微软官方授权登录页；
3. 在浏览器登录你的账号并点击 **「允许」**（只申请访问本软件自己创建的 `CampusKeep` 文件夹最小权限，**完全看不到也碰不到你云盘里原有的任何私人文件**）；
4. 授权成功后切回 CampusKeep，软件会自动在你云盘中建好 `CampusKeep` 文件夹并开始自动增量上传全套课件与 `assistant_shared/` AI 引导索引！

![CampusKeep 一键登录 Google 账号直传云盘图例](assets/guide/03-cloud-oneclick.png)

> **随时可一键关闭**：如果以后不想同步到云盘了，随时点击该区域的 **「关闭云盘同步」** 按钮即可立即切回「仅保存在本机」。
> **非破坏性承诺**：云盘上传严格只增不删，绝不会删除你云盘里原有的任何文件。

### 方式二：电脑已装 Google Drive / OneDrive / Dropbox 桌面版
如果你电脑原本就已经装了 Google Drive、OneDrive 或 Dropbox 桌面同步软件，CampusKeep 也会自动识别其目录并显示一键启用按钮；专业用户也可展开底部的 **「高级云盘设置」** 手动指定目录或自定义 `rclone` 远端。

---

## 第 3 步：调整自动同步频率与上传策略

在 **「设置」→「Canvas 自动同步与上传策略」** 中可以按需自由切换（**默认推荐：打开 + 每 2 小时定时**）：

- **打开 + 每 2 小时定时（推荐默认）**：每次打开软件自动同步，挂在后台时每 2 小时自动检查新课件与 DDL 变更；
- **自定义定时频率**：支持每 **30 / 60 / 120 / 240 分钟** 定时同步；
- **仅每次打开自动同步**：平时零后台请求，只在你打开软件时更新一次；
- **仅手动同步**：完全由你点击「立即同步最新」时才联网。

每次触发同步后，软件都会自动走完完整 4 步流水线：
**`拉取最新作业与公告 → 更新官方多级课件目录 → 自动增量下载本地缺失课件 → 已配置云盘时自动上传镜像`**。

---

## 第 4 步：接入 ChatGPT / Gemini / WorkBuddy / NotebookLM

同步完成后，在 CampusKeep **「设置」→「接入外部 AI 助手（一键直达）」** 卡片中，直接点击对应按钮即可一步跳到各平台连接器设置页，并支持**一键复制「读整门课」开场提示词**：

![CampusKeep 接入外部 AI 助手与自动同步策略图例](assets/guide/06-ai-connectors-and-sync.png)

> **为什么外部 AI 连接器需要点一次确认授权？** ChatGPT、Gemini 等平台连接 Google Drive / OneDrive 涉及账号 OAuth 安全授权，必须由你本人在对应官方页面点一次「允许」。CampusKeep 内置了直达按钮，点开只需授权一次，之后永久生效。

### 4.1 接入 ChatGPT（连接 Google Drive / OneDrive）
1. 在 CampusKeep 设置页点击 **「打开 ChatGPT 云盘连接器 ↗」**（直达 `https://chatgpt.com/settings/plugins-settings`）；
2. 首次使用点击右上角 **①「浏览目录」** 搜索并添加 **Google Drive**（或 OneDrive）；已添加的直接在列表中点击 **②「Google Drive」** 进入详情页；
3. 在详情页点击 **③「连接账户」** 完成一次 Google 账号登录授权；
4. 确认下方技能列表中 **④「Google Drive」开关处于开启状态**（建议顶部权限设为「全部允许」减少反复弹窗确认）。

![ChatGPT 连接 Google Drive 逐步图例](assets/guide/04-chatgpt-connector.png)

之后回到 ChatGPT 对话框，直接粘贴 CampusKeep 一键复制的提示词，即可让 ChatGPT 检索并通读你整门课的所有 PDF 讲义、作业要求和近期公告！

### 4.2 接入 Gemini（开启 Google Workspace 关联应用）
1. 在 CampusKeep 设置页点击 **「打开 Gemini 关联应用（Google Workspace）↗」**（直达 `https://gemini.google.com/customize/connectors`）；
2. 确认顶部位于 **①「关联应用」** 标签页；
3. 开启 **②「Google Workspace」**（开启后 Gemini 即可直接读取你 Google Drive 中的 `CampusKeep` 全部课件与 `assistant_shared/` 索引）；
4. 如需使用笔记本模式，也可顺手开启右侧 **③「Gemini Notebook」**。

![Gemini 开启 Google Workspace 关联应用图例](assets/guide/05-gemini-connector.png)

### 4.3 接入 WorkBuddy（以及 Claude Desktop / Cursor 等本地桌面 AI）
**WorkBuddy 这类本地桌面 AI Agent 甚至不需要云盘中转，直接读取本机课程目录速度最快、最完整！**
1. 在 CampusKeep 设置页点击 **「打开本地目录（供 WorkBuddy 读取）」**，系统文件管理器会直接打开已整理好的课程原件目录（例如 `.../CampusKeep/Stable/data/courses`）；
2. **方式一（推荐长期协同）**：打开 **WorkBuddy** 客户端 → 进入左侧 **【项目】 / 【工作空间】** → 点击 **「导入本地项目 / 添加文件夹」** → 选中刚才打开的课程目录（或单门课程的子文件夹）；
3. **方式二（单次快速问答）**：直接将具体某门课的文件夹或 PDF 讲义**拖入 WorkBuddy 对话框**即可让 AI 梳理；
4. **跨设备云端协同**：如果你已按第 2 步启用了桌面版 Google Drive / OneDrive 同步，也可以直接在 WorkBuddy 里导入云盘挂载的 `CampusKeep` 目录，同时享受多设备云端备份与本地 AI 极速读取。

> 安全提示：导入 WorkBuddy 时只授权课程目录本身即可，不要把整个电脑用户主目录授权给任何第三方工具。

### 4.4 接入 NotebookLM（生成考前播客与知识图谱）
1. 在 CampusKeep 设置页点击 **「打开 NotebookLM ↗」**（`https://notebooklm.google.com/`）；
2. 点击 **「新建笔记本」** → 在添加来源弹窗中选择 **「Google 云端硬盘」**，直接勾选 `CampusKeep` 下对应课程的讲义 PDF（或直接把本地课程文件夹里的 PDF 拖进去）；
3. 即可一键生成整门课的**考试学习指南、音频播客概览、思维导图和溯源问答**。

---

## 期末复习 / 写作业直接照抄的开场提示词

在 CampusKeep 设置页点击 **「复制『读整门课』提示词」** 即可自动带上你的目录名，也可以按场景直接使用以下模板：

### 模板 1：整门课期末复习总纲（推荐）
```text
请先在我的云盘（或本地目录）中打开 "CampusKeep" 文件夹，先阅读 assistant_shared/GPT_START_HERE.md 与 assistant_shared/FILE_INDEX.md 了解本学期课程结构与课件清单。
然后针对【填入课程名/编号】这门课：
1. 结合所有 Lecture Slides 按章节梳理完整知识脉络与高频公式/概念；
2. 结合历次 Assignment / Tutorial 标出老师最可能考的题型与易错点；
3. 所有结论必须标注对应的原始课件文件名与具体页码，未在课件中出现的内容请明确说明。
```

### 模板 2：作业审题 + 对照 Rubric 评分标准防踩坑
```text
请读取我云盘 "CampusKeep" 中【填入课程名】的【填入作业名】要求文档、附件以及对应章节的 Lecture Slides：
1. 用中文逐条列出必交清单、格式限制、字数/代码规范与扣分红线；
2. 对照 Rubric（评分标准）告诉我拿满分的每一项具体得分点；
3. 帮我列一份分步骤执行清单，并指出需要回看哪几页讲义。
```

### 模板 3：快速同步本学期最新动态与 DDL 风险
```text
请阅读我云盘 "CampusKeep" 里的 assistant_shared/USER_TASKS.md 和 assistant_shared/STUDY_NEWS.md，帮我按紧急程度列出未来 14 天内的所有截止作业、最近老师改动过的截止时间或公告要求，并给出本周每天的学习排期建议。
```

---

## 常见问题 FAQ

**Q1：为什么我在学校 Canvas 的 `Settings` 页面底部看不到 `+ New Access Token` 按钮？**
- 少数高校管理员默认关闭了学生自助生成 Personal Access Token 的开关。可联系学校 IT / Canvas 支持部门申请开通个人只读 API 权限；未开通前，你可以直接点击欢迎页的 **「先看示例学期（免登录）」** 完整体验全部界面、考规冲突核对与双栏 A4 打印功能。

**Q2：软件更新新版本后，我需要重新申请 Token 或重新配置云盘吗？**
- **完全不需要**。所有配置、Canvas 凭据、同步策略、已下载课件和个人待办都保存在独立用户数据目录和系统钥匙串里，下载新版覆盖安装后自动无缝继承。

**Q3：软件会修改我的 Canvas 作业或替我提交吗？**
- **绝不会**。CampusKeep 仅对 Canvas 执行只读同步（读取课程、作业、公告和课件），绝不向 Canvas 提交任何写操作；你在软件里勾选个人完成状态只影响本地学习清单，官方提交状态始终以 Canvas 为准。

**Q4：ChatGPT / Gemini 连接云盘时提示找不到文件怎么办？**
- 先在 CampusKeep 设置页确认云盘同步状态为 **「已完成」**（首次同步数 GB 课件可能需要几分钟，后续每次仅增量秒传）；然后确认你在 ChatGPT / Gemini 中登录的 Google 账号与云盘客户端登录的是同一个账号，并在提问时明确写出目录名 `CampusKeep`。
