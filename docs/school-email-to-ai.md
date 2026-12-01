# 小贴士：把学校邮箱自动转发到个人 Gmail，让 AI 一起读教授邮件与教务通知

CampusKeep 默认只通过官方 **Canvas API** 同步你的课程作业、公告与讲义课件，**不会索取你的学校邮箱密码**（不同高校的 Microsoft 365 / SSO / MFA 策略各异，第三方软件直接登录学校邮箱容易被学校 IT 拦截或反复弹窗要求验证）。

如果你想让 **Gemini / ChatGPT / Claude** 在帮你复习课件的同时，也能看到**教授直接发到学校邮箱的补充通知、调课邮件或教务处提醒**，最稳、零代码、全高校通用的办法是下面这 3 步：

---

## 第 1 步：在学校邮箱开启「自动转发」到个人 Gmail

绝大多数高校使用 **Microsoft 365（Outlook 网页版）**，操作只需 30 秒：

1. 打开学校网页邮箱（Outlook on the web），点击右上角 **齿轮图标（设置 / Settings）**。
2. 依次进入 **邮件（Mail） → 转发（Forwarding）**。
3. 打开 **启用转发（Enable forwarding）**，填入你的个人 Gmail 地址（例如 `yourname@gmail.com`）。
4. **务必勾选「保留已转发邮件的副本（Keep a copy of forwarded messages）」**，避免原学校邮箱里找不到邮件。
5. 点击 **保存（Save）**。

> 💡 **如果你的学校邮箱后台禁用了自动转发**：可以改在 Outlook 网页版的 **邮件 → 规则（Rules）** 中新建一条规则，条件选「应用于所有邮件」，操作选「重定向到 / 转发到」你的个人 Gmail；若学校 IT 策略完全关闭了转发，也可以只保留 CampusKeep 的 Canvas 同步，无需折腾。

---

## 第 2 步：在 Gmail 自动贴标签，避免和私人邮件混在一起（可选，强烈推荐）

1. 打开 Gmail，点击顶部搜索框右侧的 **显示搜索选项（滑块图标）**。
2. 在 **收件人（To）** 一栏填入你的学校邮箱地址（例如 `@my.cityu.edu.hk` 或 `@student.xxx.edu`）。
3. 点击 **创建过滤器（Create filter）**。
4. 勾选 **应用标签（Apply the label）** → 新建标签，命名为 `学校邮件`（或 `University`）。
5. 点击 **创建过滤器** 保存。以后所有来自学校的邮件都会自动带标签，既好找又方便让 AI 按标签检索。

---

## 第 3 步：把个人 Gmail 接入你常用的 AI 工具

完成转发后，只需把**个人 Gmail** 连进你已经在用的 AI（配合 CampusKeep 同步到 Google Drive 的 **`我的课程/`** 讲义目录，效果最好）：

- **Gemini（最顺滑）**：打开 [Gemini 扩展设置](https://gemini.google.com/customize/connectors) → 开启 **Google Workspace**（同时涵盖 Google Drive 与 Gmail）。之后直接提问：
  > 「请结合我 Google Drive 里 `CampusKeep / 我的课程` 的讲义，以及我 Gmail 里最近 7 天 `学校邮件` 标签下教授发的邮件，帮我整理本周需要注意的考试范围和作业变动。」
- **ChatGPT**：打开 [ChatGPT 连接器设置](https://chatgpt.com/settings/plugins-settings) → 连接 **Google Drive** 与 **Gmail**，在对话中勾选对应来源即可一起问答。
- **Claude**：打开 [Claude 连接器设置](https://claude.ai/settings/connectors) → 绑定 **Google Drive** 与 **Gmail**，提问时即可同时检索课程讲义与教授邮件。

---

## 隐私与安全说明

- **绝不向任何第三方小工具交出学校统一登录（SSO）密码**；自动转发与官方 AI 连接器均可在邮箱与 Google 账号后台随时一键关闭。
- 如果学校邮件里包含高度敏感的个人证件、账单或隐私信息，建议在第 2 步的转发规则中按发件人域名过滤（仅转发来自学校教学域或教授的邮件）。
